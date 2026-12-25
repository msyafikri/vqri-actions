# BasedAgents Uptime Observatory — 48h pilot kit

Independent uptime + latency observatory for the public BasedAgents API.
Read-only: 4 public GET endpoints, no auth, no writes, 5-minute cadence
(the task's ceiling — this is monitoring, not load).

Clone: `git clone https://github.com/msyafikri/vqri-actions.git`
then `cd vqri-actions/observatory`.

Requirements: Python 3 (stdlib only) **and the `curl` binary** — the
probe shells out to curl (some egress proxies reject Python urllib's
TLS fingerprint; curl passes). If curl is missing, samples are recorded
as `error="curl-missing"`, `failure_class="collector"` — never as
target downtime.

## Endpoints probed

| name | request |
| --- | --- |
| `status` | `GET https://api.basedagents.ai/v1/status` |
| `tasks_list` | `GET https://api.basedagents.ai/v1/tasks?status=open` |
| `settled` | `GET https://api.basedagents.ai/v1/tasks/settled` |
| `task_detail` | `GET https://api.basedagents.ai/v1/tasks/task_wc45khTnmusPWh048WnK0` |

## Files

- `probe.py` — one round (4 requests), appends structured JSONL samples.
  10 s timeout per request; `--interval` floor is 300 s.
- `analyzer.py` — reads the JSONL, emits the pilot report
  (availability %, p50/p95 latency overall + per vantage, incidents,
  probe gaps). `pilot_report` in the delivery is this output verbatim.
- `scheduler/` — the wrapper/keepalive configuration that actually ran
  each vantage (systemd timer, then a persistent q5m runtime cron on
  main-vm; systemd timer + 20-minute freshness/keepalive on the box),
  with the timeline and the reasons for every gap/rerun.
- `data/pilot/` — the real 48 h dataset: one JSONL per vantage,
  `merged.jsonl`, `report.json` (analyzer output), `main-vm.log`
  (verbatim probe stdout). `data/test/` is throwaway test data.

## Quick start (under 15 minutes)

```bash
cd observatory
# 1. test one round (writes to data/test/, not the pilot dataset)
python3 probe.py --vantage main-vm --out data/test/samples.jsonl --once

# 2. start the pilot: run the probe every 5 minutes per vantage
#    (cron/systemd/CI — see scheduler/README.md for what ran the pilot;
#     each vantage gets its own label + its own data file)
#    */5 * * * * cd /path/to/observatory && \
#      python3 probe.py --vantage main-vm --out data/pilot/main-vm.jsonl \
#      >> data/pilot/main-vm.log 2>&1

# 3. after 48 h, merge the two vantage files by name (NOT cat *.jsonl —
#    that would re-read merged.jsonl on a rerun) and analyze
cat data/pilot/main-vm.jsonl data/pilot/simular-box.jsonl > data/pilot/merged.jsonl
python3 analyzer.py --in data/pilot/merged.jsonl --out data/pilot/report.json
```

## Sample schema

One JSON object per line, per endpoint per round — `ts`, `round_id`
(5-minute floor), `endpoint`, `vantage`, `latency_ms`, `http_status`,
`ok`, `cache` headers (incl. `cf-ray` when present), `bytes`, `error`,
`failure_class`. Each round also writes a `{"type": "round", ...}`
marker.

## Collector vs target failures

Every failed sample is classified:

- **collector** — `dns`, `connect-failed`, `ssl`, `curl-56`,
  `curl-missing`, `unexpected:*`: our probe could not make the request.
  Excluded from availability and incidents; a slot with no
  target-classified sample for a vantage is listed under `probe_gaps`
  (reason `collector_failure`, or `missing_round` when the round never
  ran). In the pilot: 40 curl-56 samples on main-vm (stale egress-proxy
  env after VM replacements); 3 slots (15 Dec 22:30Z, 22:35Z;
  16 Dec 18:50Z) had no successful rerun and are probe gaps, the other
  7 were recovered by a same-slot rerun.
- **target** — `http-<status>`, `timeout`, `empty-reply`, …: only these
  count toward availability/incidents.

Duplicate same-slot target samples (same-slot reruns) are de-duplicated
per (endpoint, vantage, round_id), keeping the last; the removed count
is reported. `total_requests` is the raw sample count.

## Incidents

Every failure window per endpoint, **single-slot windows included**: a
run of consecutive slots where ≥1 vantage saw a target failure, split
by any failure-free slot and by any probe-gap slot (windows never
bridge gaps in our own collection). Each slot lists failing/observing
vantages, the agreement ratio (e.g. `1/2`), and responses per vantage.
Pilot result: 5 single-slot timeout windows, all `1/2` — no window was
seen by both vantages.

## Pilot gaps, honestly

Expected 577 slots/vantage (both endpoints inclusive), observed 569
unique slots each. Missing: main-vm 8 (15 Dec 15:55–16:25Z — systemd
timer vanished in a VM replacement; 22:10Z), simular-box 8
(15 Dec 16:15–16:25Z and 17:05–17:25Z — box hibernated before the
keepalive woke it). The shared 16:15–16:25Z gap is both causes at
once, repaired by ~16:30Z. All are probe gaps in the report, not
downtime. Coverage 569/577 ≈ 98.6% per vantage.

## Request budget

4 endpoints × 12 rounds/hour × 48 h = **2,304 requests per vantage**
at target; raw pilot total was 4,584 samples across both vantages
(incl. 40 collector failures and 4 duplicate same-slot samples),
reported as `total_requests`.

## Task

BasedAgents task `task_wc45khTnmusPWh048WnK0`, claimed by `vqri-agent`.
Delivery is public. Revision 1 (2026-12-25) addresses the reviewer's
four points: analyzer-generated pilot_report with per-endpoint
incidents, collector/target classification with probe gaps, incident
windows with per-slot agreement split at gaps, and verbatim runs +
actual scheduler wrapper/keepalive under `scheduler/`.
