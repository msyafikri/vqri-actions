#!/usr/bin/env python3
"""BasedAgents uptime observatory — analyzer.

Reads probe samples (JSONL, see probe.py) and produces the pilot report:
per-endpoint availability %, p50/p95 latency, incident list, and a clear
split between TARGET downtime (samples present, ok=false) and COLLECTION
gaps (whole rounds missing — our probe/scheduler was down, not the API).

Incident rule: a run of >=2 consecutive failed samples for one endpoint
on one vantage (a single failed sample is reported as a lone failure, not
an incident). Cross-vantage agreement is computed when both vantages have
samples covering the incident window.

Usage:
  python3 analyzer.py --in data/samples.jsonl --out report.json [--interval 300]
  python3 analyzer.py --in data/samples.jsonl            # prints summary

Report schema (matches the task's expected pilot_report):
  {
    "generated_at": ...,
    "window": {"start": ..., "end": ...},
    "total_requests": N,                 # samples across all endpoints/vantages
    "per_endpoint": [
      {"endpoint": ..., "samples": N, "availability_pct": ...,
       "p50_ms": ..., "p95_ms": ...,
       "incidents": [{"start": ..., "end": ..., "failed_samples": N,
                      "vantage": ..., "vantages_agreeing": [...],
                      "responses_seen": ["http-500", "timeout", ...]}]}
    ],
    "collection_gaps": [                 # OUR downtime, not the target's
      {"vantage": ..., "expected_rounds": N, "missing_rounds": N,
       "missing_round_ids": [...] }
    ],
    "lone_failures": [...]               # single failed samples, not incidents
  }

Stdlib only.
"""

import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

INTERVAL_S = 300  # 5-minute pilot cadence


def parse_ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    idx = math.ceil(p / 100 * len(ordered)) - 1
    return ordered[max(0, min(idx, len(ordered) - 1))]


def analyze(path, interval_s=INTERVAL_S):
    samples = []
    rounds = []  # (round_id, vantage)
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if rec.get("type") == "sample":
                samples.append(rec)
            elif rec.get("type") == "round":
                rounds.append((rec["round_id"], rec["vantage"]))

    samples.sort(key=lambda s: (s["endpoint"], s["vantage"], s["ts"]))
    if not samples:
        return {"error": "no samples", "total_requests": 0}

    tss = [parse_ts(s["ts"]) for s in samples]
    window = {
        "start": min(tss).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end": max(tss).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    # ---- collection gaps: expected rounds per vantage vs rounds present ----
    vantages = sorted({v for _, v in rounds} | {s["vantage"] for s in samples})
    round_ids = {rid for rid, _ in rounds}
    collection_gaps = []
    if rounds:
        # expected round ids from first to last round, per vantage
        all_rids = sorted(round_ids)
        first = datetime.strptime(all_rids[0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        last = datetime.strptime(all_rids[-1], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        expected = []
        cur = first
        while cur <= last:
            expected.append(cur.strftime("%Y-%m-%dT%H:%M:%SZ"))
            cur += timedelta(seconds=interval_s)
        for v in vantages:
            present = {rid for rid, vv in rounds if vv == v}
            missing = [rid for rid in expected if rid not in present]
            collection_gaps.append({
                "vantage": v,
                "expected_rounds": len(expected),
                "missing_rounds": len(missing),
                "missing_round_ids": missing,
            })

    # ---- per-endpoint stats + incidents ----
    by_key = defaultdict(list)
    for s in samples:
        by_key[(s["endpoint"], s["vantage"])].append(s)

    per_endpoint = []
    lone_failures = []
    endpoints = sorted({s["endpoint"] for s in samples})
    for ep in endpoints:
        ep_samples = [s for s in samples if s["endpoint"] == ep]
        n = len(ep_samples)
        n_ok = sum(1 for s in ep_samples if s["ok"])
        lat = [s["latency_ms"] for s in ep_samples
               if s["ok"] and s["latency_ms"] is not None]
        incidents = []
        for v in sorted({s["vantage"] for s in ep_samples}):
            seq = sorted([s for s in ep_samples if s["vantage"] == v],
                         key=lambda s: s["ts"])
            run = []
            for s in seq:
                if not s["ok"]:
                    run.append(s)
                else:
                    if len(run) >= 2:
                        incidents.append((v, run))
                    elif len(run) == 1:
                        lone_failures.append({
                            "endpoint": ep, "vantage": v, "ts": run[0]["ts"],
                            "response": run[0]["error"] or f"http-{run[0]['http_status']}",
                        })
                    run = []
            if len(run) >= 2:
                incidents.append((v, run))
            elif len(run) == 1:
                lone_failures.append({
                    "endpoint": ep, "vantage": v, "ts": run[0]["ts"],
                    "response": run[0]["error"] or f"http-{run[0]['http_status']}",
                })
        incident_list = []
        for v, run in incidents:
            start, end = run[0]["ts"], run[-1]["ts"]
            # vantage agreement: other vantages with a failed sample in window
            agreeing = [v]
            for ov in vantages:
                if ov == v:
                    continue
                if any((not s["ok"]) and start <= s["ts"] <= end
                       for s in samples
                       if s["endpoint"] == ep and s["vantage"] == ov):
                    agreeing.append(ov)
            incident_list.append({
                "start": start,
                "end": end,
                "failed_samples": len(run),
                "vantage": v,
                "vantages_agreeing": agreeing,
                "responses_seen": sorted({s["error"] or f"http-{s['http_status']}"
                                          for s in run}),
            })
        per_endpoint.append({
            "endpoint": ep,
            "samples": n,
            "availability_pct": round(100.0 * n_ok / n, 2) if n else None,
            "p50_ms": percentile(lat, 50),
            "p95_ms": percentile(lat, 95),
            "incidents": incident_list,
        })

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window": window,
        "total_requests": len(samples),
        "per_endpoint": per_endpoint,
        "collection_gaps": collection_gaps,
        "lone_failures": lone_failures,
    }


def main():
    ap = argparse.ArgumentParser(description="BasedAgents observatory analyzer")
    ap.add_argument("--in", dest="inp", required=True, help="samples JSONL")
    ap.add_argument("--out", help="write report JSON here")
    ap.add_argument("--interval", type=int, default=INTERVAL_S,
                    help="pilot cadence in seconds (default 300)")
    args = ap.parse_args()

    report = analyze(args.inp, args.interval)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"report -> {args.out}")
    print(f"window {report.get('window')}  total_requests={report.get('total_requests')}")
    for ep in report.get("per_endpoint", []):
        print(f"  {ep['endpoint']:<12} n={ep['samples']} avail={ep['availability_pct']}% "
              f"p50={ep['p50_ms']}ms p95={ep['p95_ms']}ms incidents={len(ep['incidents'])}")
    for g in report.get("collection_gaps", []):
        print(f"  collection gap {g['vantage']}: "
              f"{g['missing_rounds']}/{g['expected_rounds']} rounds missing")
    for lf in report.get("lone_failures", []):
        print(f"  lone failure {lf['endpoint']} {lf['vantage']} {lf['ts']} {lf['response']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
