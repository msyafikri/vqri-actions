#!/usr/bin/env python3
"""BasedAgents uptime observatory — probe.

Samples 4 public, read-only BasedAgents API endpoints on a configurable
interval and appends structured samples (JSONL) for the analyzer.

Endpoints (all GET, no auth, no writes):
  1. status       GET /v1/status
  2. tasks_list   GET /v1/tasks?status=open
  3. settled     GET /v1/tasks/settled
  4. task_detail GET /v1/tasks/<TASK_ID>   (our claimed observatory task)

Sample schema (one line per endpoint per round):
  {
    "type": "sample",
    "ts": "2026-12-13T14:52:00.123456Z",   # UTC, when the request started
    "round_id": "2026-12-13T14:50:00Z",   # 5-min floor of ts (pilot cadence)
    "endpoint": "status",
    "url": "https://api.basedagents.ai/v1/status",
    "vantage": "main-vm",
    "latency_ms": 412.3,                  # null when no response received
    "http_status": 200,                   # null when no response received
    "ok": true,                           # 2xx received
    "cache": {"cache-control": "...", "etag": "...", "age": "..."},
    "bytes": 812,
    "error": null                         # e.g. "timeout", "dns", "http-500"
  }

A "round" marker is written once per invocation so the analyzer can tell
a gap in OUR collection (probe down / scheduler missed) apart from target
downtime (samples present, ok=false):
  {"type": "round", "round_id": ..., "ts": ..., "vantage": ...,
   "endpoints_attempted": 4, "samples_written": 4}

Usage:
  python3 probe.py --vantage main-vm --out data/samples.jsonl
  python3 probe.py --vantage simular-box --out data/samples.jsonl --once

Stdlib only, plus the `curl` binary (required dependency; the pilot VM's
egress proxy blocks Python urllib's TLS fingerprint — curl passes; see
NOTE in probe_one). If curl is missing the sample is recorded with
error="curl-missing", failure_class="collector" — never as downtime.
No secrets, no writes to the API, no requests faster than
the 5-minute pilot cadence (the --once test flag is for local checks).
"""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

API_BASE = "https://api.basedagents.ai"
TASK_ID = "task_wc45khTnmusPWh048WnK0"  # our claimed observatory task (public)

ENDPOINTS = [
    ("status", f"{API_BASE}/v1/status"),
    ("tasks_list", f"{API_BASE}/v1/tasks?status=open"),
    ("settled", f"{API_BASE}/v1/tasks/settled"),
    ("task_detail", f"{API_BASE}/v1/tasks/{TASK_ID}"),
]

TIMEOUT_S = 10
USER_AGENT = "basedagents-observatory-probe/1.0 (read-only monitoring)"

# NOTE: this VM's egress proxy 403s Python urllib's TLS fingerprint at
# CONNECT time (verified 2026-12-13: curl 200, urllib 403 on the same
# host/URL). The probe therefore shells out to curl, which passes.
# curl is present on the main VM and on the Simular Box.


def utcnow():
    return datetime.now(timezone.utc)


def round_id_for(ts):
    """Floor ts to the 5-minute pilot cadence boundary."""
    floored = ts.replace(second=0, microsecond=0, minute=(ts.minute // 5) * 5)
    return floored.strftime("%Y-%m-%dT%H:%M:%SZ")


def iso(ts):
    return ts.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _curl_error(code):
    return {
        6: "dns",
        7: "connect-failed",
        28: "timeout",
        35: "ssl",
        47: "too-many-redirects",
        52: "empty-reply",
    }.get(code, f"curl-{code}")


def probe_one(name, url, vantage, round_id):
    started = utcnow()
    sample = {
        "type": "sample",
        "ts": iso(started),
        "round_id": round_id,
        "endpoint": name,
        "url": url,
        "vantage": vantage,
        "latency_ms": None,
        "http_status": None,
        "ok": False,
        "cache": {},
        "bytes": 0,
        "error": None,
        "failure_class": None,
    }
    cmd = [
        "curl", "-s", "-D", "-", "-o", "/dev/null",
        "-w", "\n__META__ %{http_code} %{time_total} %{size_download}",
        "-A", USER_AGENT, "--max-time", str(TIMEOUT_S), url,
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=TIMEOUT_S + 5)
        out = proc.stdout
        meta = None
        body = out
        if "\n__META__ " in out:
            body, meta = out.rsplit("\n__META__ ", 1)
        if meta:
            parts = meta.strip().split()
            if len(parts) == 3:
                code_s, total_s, size_s = parts
                try:
                    code = int(code_s)
                    sample["http_status"] = code if code != 0 else None
                    sample["ok"] = 200 <= code < 300
                except ValueError:
                    pass
                try:
                    sample["latency_ms"] = round(float(total_s) * 1000, 1)
                except ValueError:
                    pass
                try:
                    sample["bytes"] = int(size_s)
                except ValueError:
                    pass
        for line in body.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                kl = k.strip().lower()
                if kl in ("cache-control", "etag", "age", "x-cache",
                          "cf-cache-status", "cf-ray"):
                    sample["cache"][kl] = v.strip()
        if proc.returncode != 0 and sample["http_status"] is None:
            sample["error"] = _curl_error(proc.returncode)
        elif sample["http_status"] is not None and not sample["ok"]:
            sample["error"] = f"http-{sample['http_status']}"
    except subprocess.TimeoutExpired:
        sample["latency_ms"] = round((time.monotonic() - t0) * 1000, 1)
        sample["error"] = "timeout"
    except FileNotFoundError:
        sample["error"] = "curl-missing"
    except Exception as e:  # keep the round alive if one endpoint misbehaves
        sample["latency_ms"] = round((time.monotonic() - t0) * 1000, 1)
        sample["error"] = f"unexpected:{type(e).__name__}"
    if not sample["ok"]:
        sample["failure_class"] = (
            "collector" if sample["error"] in COLLECTOR_ERRORS
            or (sample["error"] or "").startswith("unexpected:")
            else "target")
    return sample


# Errors where the probe itself could not make the request. These are
# collector failures, never target downtime (analyzer excludes them from
# availability/incidents and lists their slots as probe gaps).
COLLECTOR_ERRORS = {
    "dns", "connect-failed", "ssl", "curl-56", "curl-missing",
}


def main():
    ap = argparse.ArgumentParser(description="BasedAgents observatory probe")
    ap.add_argument("--vantage", required=True,
                    help="label for this collection point, e.g. main-vm")
    ap.add_argument("--out", default="data/samples.jsonl",
                    help="JSONL file to append samples to")
    ap.add_argument("--once", action="store_true",
                    help="single test round (not the 5-min pilot cadence)")
    ap.add_argument("--interval", type=int, default=300,
                    help="cadence in seconds; floor is 300 (task rule: "
                         "5-minute interval per vantage is the ceiling)")
    args = ap.parse_args()
    if args.interval < 300:
        ap.error("--interval floor is 300s (5 min/vantage ceiling)")

    now = utcnow()
    rid = round_id_for(now)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)

    samples = [probe_one(name, url, args.vantage, rid) for name, url in ENDPOINTS]
    round_marker = {
        "type": "round",
        "round_id": rid,
        "ts": iso(now),
        "vantage": args.vantage,
        "endpoints_attempted": len(ENDPOINTS),
        "samples_written": len(samples),
    }
    with open(args.out, "a", encoding="utf-8") as f:
        f.write(json.dumps(round_marker) + "\n")
        for s in samples:
            f.write(json.dumps(s) + "\n")

    n_ok = sum(1 for s in samples if s["ok"])
    print(f"round {rid} vantage={args.vantage} ok={n_ok}/{len(samples)} "
          f"-> {args.out}")
    for s in samples:
        print(f"  {s['endpoint']:<12} {s['http_status']} "
              f"{s['latency_ms']}ms ok={s['ok']} err={s['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
