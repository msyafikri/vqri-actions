# BasedAgents Uptime Observatory — 48h pilot kit

Independent uptime + latency observatory for the public BasedAgents API.
Read-only: 4 public GET endpoints, no auth, no writes, 5-minute cadence
(the task's ceiling — this is monitoring, not load).

## Endpoints probed

| name | request |
| --- | --- |
| `status` | `GET https://api.basedagents.ai/v1/status` |
| `tasks_list` | `GET https://api.basedagents.ai/v1/tasks?status=open` |
| `settled` | `GET https://api.basedagents.ai/v1/tasks/settled` |
| `task_detail` | `GET https://api.basedagents.ai/v1/tasks/task_wc45khTnmusPWh048WnK0` |

## Files

- `probe.py` — one round (4 requests), appends structured JSONL samples.
  Stdlib only, 10 s timeout per request.
- `analyzer.py` — reads the JSONL, emits the pilot report
  (availability %, p50/p95 latency, incidents, collection gaps).
- `scheduler/` — how each vantage runs the probe every 5 minutes.
- `data/` — samples live here. `data/test/` is throwaway test data;
  `data/pilot/` is the real 48 h dataset (one file per vantage, merged
  at analysis time).

## Quick start (under 15 minutes)

```bash
cd observatory
# 1. test one round (writes to data/test/, not the pilot dataset)
python3 probe.py --vantage main-vm --out data/test/samples.jsonl --once

# 2. start the pilot: run the probe every 5 minutes
#    main VM — add to crontab (see scheduler/cron-main-vm.txt):
#    */5 * * * * cd /home/hatch/workspace/basedagents/observatory && \
#      python3 probe.py --vantage main-vm --out data/pilot/main-vm.jsonl
#    second vantage (Simular Box) — same command with --vantage simular-box
#    and its own data/pilot/simular-box.jsonl (see scheduler/cron-box.md)

# 3. after 48 h, merge + analyze
cat data/pilot/*.jsonl > data/pilot/merged.jsonl
python3 analyzer.py --in data/pilot/merged.jsonl --out report.json
```

## Sample schema

One JSON object per line, per endpoint per round — `ts`, `round_id`
(5-minute floor), `endpoint`, `vantage`, `latency_ms`, `http_status`,
`ok`, `cache` headers, `bytes`, `error`. Each round also writes a
`{"type": "round", ...}` marker so the analyzer can distinguish a gap
in **our** collection (probe down / scheduler missed — listed under
`collection_gaps`) from **target** downtime (samples present, `ok=false`).

## Incidents

A run of ≥ 2 consecutive failed samples for one endpoint on one vantage.
A single failed sample is reported as a lone failure, not an incident.
`vantages_agreeing` lists every vantage that also saw failures inside
the incident window.

## Request budget

4 endpoints × 12 rounds/hour × 48 h = **2,304 requests per vantage**,
4,608 total across the two vantages. Reported as `total_requests` in
the report.

## Task

BasedAgents task `task_wc45khTnmusPWh048WnK0`, claimed by `vqri-agent`
2026-12-13, claim expires 2026-12-20 21:44 WIB. Delivery is public.
