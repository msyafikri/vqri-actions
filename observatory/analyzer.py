#!/usr/bin/env python3
"""BasedAgents uptime observatory — analyzer.

Reads probe samples (JSONL, see probe.py) and produces the pilot report:
per-endpoint availability %, p50/p95 latency (overall and per vantage),
incident windows, and a clear split between TARGET downtime and our own
COLLECTION problems.

Failure classification (every failed sample gets a class):
  collector — the probe itself could not make the request: dns,
              connect-failed, ssl, curl-56 (recv failure, e.g. a stale
              egress-proxy env), curl-missing, unexpected:*.
              Collector samples are EXCLUDED from availability and from
              incidents; a slot with no target-classified sample for a
              vantage is listed as a probe gap instead.
  target    — the request reached the target (or timed out waiting):
              http-<status>, timeout, empty-reply, too-many-redirects.
              Only target samples count toward availability/incidents.
Samples written by newer probes carry `failure_class` directly; older
samples are classified from their `error` string by the same rule.

Duplicate same-slot samples (a vantage re-ran a round, e.g. after a
collector failure) are de-duplicated per (endpoint, vantage, round_id),
keeping the last target-classified sample; the count removed is reported
as `duplicate_samples_deduped`. `total_requests` stays the raw sample
count, so nothing is hidden.

Incidents: every failure window per endpoint, single-slot windows
included. A window is a run of consecutive 5-minute slots in which at
least one vantage saw a target failure; it is split by any slot with no
failure and by any probe-gap slot (no vantage observing), so windows
never bridge gaps in our own collection. Each slot records the failing
and observing vantages, the agreement ratio (e.g. "1/2"), and the
responses seen per vantage.

Usage:
  python3 analyzer.py --in data/pilot/merged.jsonl --out report.json
  python3 analyzer.py --in data/pilot/merged.jsonl   # prints summary

Stdlib only.
"""

import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

INTERVAL_S = 300  # 5-minute pilot cadence

COLLECTOR_ERRORS = {
    "dns", "connect-failed", "connect", "ssl", "curl-56", "curl-missing",
}


def failure_class(sample):
    """'collector' | 'target' | None (sample ok)."""
    if sample.get("ok"):
        return None
    cls = sample.get("failure_class")
    if cls in ("collector", "target"):
        return cls
    err = sample.get("error") or ""
    if err in COLLECTOR_ERRORS or err.startswith("unexpected:"):
        return "collector"
    return "target"


def parse_ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").replace(
        tzinfo=timezone.utc)


def parse_rid(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)


def fmt_rid(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    idx = math.ceil(p / 100 * len(ordered)) - 1
    return ordered[max(0, min(idx, len(ordered) - 1))]


def stats(samples):
    n = len(samples)
    n_ok = sum(1 for s in samples if s["ok"])
    lat = [s["latency_ms"] for s in samples
           if s["ok"] and s["latency_ms"] is not None]
    return {
        "samples": n,
        "ok": n_ok,
        "failed": n - n_ok,
        "availability_pct": round(100.0 * n_ok / n, 2) if n else None,
        "p50_ms": percentile(lat, 50),
        "p95_ms": percentile(lat, 95),
    }


def analyze(path, interval_s=INTERVAL_S):
    samples = []
    rounds = []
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

    if not samples:
        return {"error": "no samples", "total_requests": 0}

    samples.sort(key=lambda s: s["ts"])
    tss = [parse_ts(s["ts"]) for s in samples]
    window = {
        "start": min(tss).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end": max(tss).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    vantages = sorted({s["vantage"] for s in samples}
                      | {v for _, v in rounds})
    endpoints = sorted({s["endpoint"] for s in samples})

    collector = [s for s in samples if failure_class(s) == "collector"]
    target_raw = [s for s in samples if failure_class(s) != "collector"]

    deduped = {}
    for s in target_raw:
        deduped[(s["endpoint"], s["vantage"], s["round_id"])] = s
    target = sorted(deduped.values(), key=lambda s: s["ts"])
    n_deduped = len(target_raw) - len(target)

    all_rids = sorted({s["round_id"] for s in samples}
                      | {rid for rid, _ in rounds})
    first, last = parse_rid(all_rids[0]), parse_rid(all_rids[-1])
    grid = []
    cur = first
    while cur <= last:
        grid.append(fmt_rid(cur))
        cur += timedelta(seconds=interval_s)

    rounds_present = {(rid, v) for rid, v in rounds}
    target_slots = {(s["round_id"], s["vantage"], s["endpoint"])
                    for s in target}
    probe_gaps = []
    collection_gaps = []
    for v in vantages:
        missing, collector_only = [], []
        for rid in grid:
            gap_eps = [ep for ep in endpoints
                       if (rid, v, ep) not in target_slots]
            if not gap_eps:
                continue
            if (rid, v) in rounds_present:
                reason = "collector_failure"
                collector_only.append(rid)
            else:
                reason = "missing_round"
                missing.append(rid)
            probe_gaps.append({"vantage": v, "round_id": rid,
                               "reason": reason, "endpoints": gap_eps})
        collection_gaps.append({
            "vantage": v,
            "expected_rounds": len(grid),
            "missing_rounds": len(missing),
            "missing_round_ids": missing,
            "collector_gap_rounds": len(collector_only),
            "collector_gap_round_ids": collector_only,
        })

    by_slot = defaultdict(dict)
    for s in target:
        by_slot[(s["endpoint"], s["round_id"])][s["vantage"]] = s

    per_endpoint = []
    for ep in endpoints:
        ep_target = [s for s in target if s["endpoint"] == ep]
        ep_collector = [s for s in collector if s["endpoint"] == ep]
        entry = {"endpoint": ep}
        entry.update(stats(ep_target))
        entry["collector_samples"] = len(ep_collector)
        entry["per_vantage"] = {
            v: stats([s for s in ep_target if s["vantage"] == v])
            for v in vantages
        }

        incidents = []
        window_slots = []

        def flush():
            if not window_slots:
                return
            incidents.append({
                "start": window_slots[0]["round_id"],
                "end": fmt_rid(parse_rid(window_slots[-1]["round_id"])
                               + timedelta(seconds=interval_s)),
                "first_failed_ts": min(
                    s["ts"] for slot in window_slots
                    for s in slot["_failed"]),
                "last_failed_ts": max(
                    s["ts"] for slot in window_slots
                    for s in slot["_failed"]),
                "slots": [{k: v for k, v in slot.items()
                           if not k.startswith("_")}
                          for slot in window_slots],
                "failed_samples": sum(len(slot["_failed"])
                                      for slot in window_slots),
                "failing_vantages": sorted(
                    {v for slot in window_slots
                     for v in slot["failing_vantages"]}),
                "responses_seen": sorted(
                    {resp for slot in window_slots
                     for resp in slot["responses"].values()}),
            })
            window_slots.clear()

        for rid in grid:
            slot_samples = by_slot.get((ep, rid), {})
            observing = sorted(slot_samples)
            failing = sorted(v for v, s in slot_samples.items()
                             if not s["ok"])
            if not observing or not failing:
                flush()
                continue
            window_slots.append({
                "round_id": rid,
                "failing_vantages": failing,
                "observing_vantages": observing,
                "agreement": f"{len(failing)}/{len(observing)}",
                "responses": {
                    v: (slot_samples[v]["error"]
                        or f"http-{slot_samples[v]['http_status']}")
                    for v in failing
                },
                "_failed": [slot_samples[v] for v in failing],
            })
        flush()
        entry["incidents"] = incidents
        per_endpoint.append(entry)

    return {
        "generated_at": datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "window": window,
        "total_requests": len(samples),
        "target_samples": len(target),
        "collector_samples": len(collector),
        "duplicate_samples_deduped": n_deduped,
        "overall": stats(target),
        "per_endpoint": per_endpoint,
        "probe_gaps": probe_gaps,
        "collection_gaps": collection_gaps,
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
    print(f"window {report.get('window')}  "
          f"total_requests={report.get('total_requests')} "
          f"target={report.get('target_samples')} "
          f"collector={report.get('collector_samples')} "
          f"deduped={report.get('duplicate_samples_deduped')}")
    ov = report.get("overall") or {}
    print(f"  overall avail={ov.get('availability_pct')}% "
          f"({ov.get('ok')}/{ov.get('samples')}) "
          f"p50={ov.get('p50_ms')}ms p95={ov.get('p95_ms')}ms")
    for ep in report.get("per_endpoint", []):
        print(f"  {ep['endpoint']:<12} n={ep['samples']} "
              f"avail={ep['availability_pct']}% p50={ep['p50_ms']}ms "
              f"p95={ep['p95_ms']}ms collector={ep['collector_samples']} "
              f"incidents={len(ep['incidents'])}")
        for inc in ep["incidents"]:
            print(f"    incident {inc['start']}..{inc['end']} "
                  f"slots={len(inc['slots'])} "
                  f"agreement={[s['agreement'] for s in inc['slots']]} "
                  f"responses={inc['responses_seen']}")
    for g in report.get("collection_gaps", []):
        print(f"  probe gaps {g['vantage']}: {g['missing_rounds']} missing "
              f"+ {g['collector_gap_rounds']} collector-failure "
              f"of {g['expected_rounds']} rounds")
    return 0


if __name__ == "__main__":
    sys.exit(main())
