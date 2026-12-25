# Scheduler — what actually ran the pilot

Pilot window: 2026-12-15 22:40 → 2026-12-17 22:40 WIB (15:40Z → 15:40Z),
2 vantages, 5-minute cadence, 4 endpoints/round. This directory contains
the actual wrapper/keepalive configuration that ran, not a generic
example. (The earlier delivery shipped only cron examples; the reviewer
correctly flagged that neither vantage actually ran on plain cron.)

## main-vm (agent VM)

1. **2026-12-15 22:40 → 2026-12-16 ~05:26 WIB — systemd timer.**
   `observatory-probe.timer` (`OnCalendar=*:0/5`, `Persistent=true`) +
   `observatory-probe.service` in this directory, verbatim except paths
   are the pilot machine's. The service loads an `EnvironmentFile`
   (egress-proxy + CA variables, chmod 600, values never committed).
   Problem: the VM is replaced on deployments and `/etc/systemd/system`
   units vanish with it — the timer disappeared repeatedly (rounds lost
   15 Dec 15:55–16:25Z and 22:10Z; see probe gaps in the report).
2. **2026-12-16 05:26 WIB → pilot end — persistent runtime cron, q5m.**
   `main-vm-runtime-cron.md` is the verbatim job body (chat ids removed).
   Each run regenerates `.run/main-env` from its own environment in the
   same shell, then runs one probe round appending to
   `data/pilot/main-vm.jsonl` + `main-vm.log`. Regenerating every run
   matters: the egress-proxy values rotate on VM replacement, and a
   stale env file makes every endpoint fail instantly with curl-56
   (collector failure, rounds 15 Dec 22:30Z/22:35Z and 16 Dec 18:50Z,
   plus 7 same-slot reruns after the wrapper learned to retry in-slot).
   The systemd timer was deliberately disabled at the switch so rounds
   would not double.
   - 577 round markers / 569 unique slots: 7 same-slot reruns are the
     in-slot recovery after a curl-56 collector attempt; the 8th double
     (16 Dec 10:50Z, two valid 4/4 sets 35 s apart) is the freshness
     check's manual round landing in the same slot as the q5m cron.
     The analyzer de-duplicates same-slot target samples (4 removed).

## simular-box (separate cloud box)

- systemd timer + service, same shape as main-vm's units with
  `--vantage simular-box`, own `box-env` EnvironmentFile (chmod 600,
  never committed), appending to `~/observatory/data/pilot/simular-box.jsonl`
  on the box; the file was copied back and merged after the pilot.
- The box hibernates when idle, so a **freshness/keepalive check every
  20 minutes** (`freshness-keepalive.md`, verbatim body, ids removed)
  woke/ensured the box, verified both vantages' last sample was <15 min
  old and not a 0/4 collector round, restarted the box timer if stale,
  and ran a manual main-vm round if that side was stale. That manual
  round is the source of the same-slot reruns above.
- Box gaps (15 Dec 16:15–16:25Z, 17:05–17:25Z) are the box sleeping
  before the keepalive caught it. The shared 16:15–16:25Z gap is both
  vantages down for unrelated reasons at once: main-vm's systemd timer
  had vanished in a VM replacement and the box had hibernated; both
  were repaired by ~16:30Z. It is listed as probe gaps, not downtime.

## Reproducing

Any scheduler that runs one probe round every 5 minutes per vantage
works (cron, systemd timer, CI schedule). Keep the interval at 300 s —
`probe.py --interval` refuses anything faster. If your environment
needs proxy/CA variables, put them in an EnvironmentFile / wrapper env,
never in the dataset.
