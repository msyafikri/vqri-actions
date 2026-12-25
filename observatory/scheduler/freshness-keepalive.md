---
id: observatory-pilot-freshness
title: 'Observatory pilot 48 jam: cek data segar + repair'
enabled: false
owner: goal:task-earning-hunt
mode: task
schedule:
  kind: interval
  timezone: Asia/Jakarta
  at: 2026-12-16T00:56:40
  every: 20m
  - metadata:
  tags: [cron:automatic-interval-anchor]
    presentation_locale: id-ID
---
OBSERVATORY PILOT RESTART (BasedAgents task task_wc45khTnmusPWh048WnK0) — user order 2026-12-15 22:34 WIB: "Gas, ulang pilot observatory 48 jam sekarang". Pilot jalan 2026-12-15 22:40 WIB s/d 2026-12-17 22:40 WIB, 2 vantage (main VM + Simular Box), probe 5 menit, 4 endpoint. Deadline deliver 2026-12-20 21:44 WIB. Bahasa laporan Indonesia register bro singkat ke chat WhatsApp ini.

Pelajaran: timer systemd main VM di /etc hilang tiap VM replacement (deployment sering). Sejak 16 Des 05:26 WIB probe main jalan via cron runtime observatory-probe-main-5m (persisten), timer systemd SENGAJA dimatikan biar tidak dobel ronde. JANGAN pasang ulang timer systemd main.
Pelajaran 2 (16 Des 05:40 WIB): nilai proxy egress di .run/main-env ikut basi tiap VM replacement. File lama bikin ronde 05:30 + 05:35 WIB gagal instan curl-56 0/4 — itu downtime PALSU dari sisi kita, bukan BasedAgents; dua ronde itu wajib ditandai invalid/dikecualikan saat finalize. Probe cron sekarang SELALU regenerate main-env tiap run. Timestamp segar saja TIDAK cukup sehat — cek juga ok count ronde terakhir.

TIAP RUN (selama pilot; bila sekarang > 2026-12-17 22:45 WIB, pilot selesai — jangan repair, cukup diam, finalize cron yang urus):
1. MAIN VM: cek ~/workspace/basedagents/observatory/data/pilot/main-vm.jsonl — timestamp sample terakhir < 15 menit, baris bertambah, DAN ronde terakhir bukan 0/4 curl-56 instan. Bila basi atau 0/4 curl-56: jalankan satu ronde manual (cd ~/workspace/basedagents/observatory; SELALU regenerate .run/main-env dari environment run ini walau file ada, chmod 600, jangan print; set -a; . ./.run/main-env; set +a; python3 probe.py --vantage main-vm --out data/pilot/main-vm.jsonl), verifikasi sample baru + ok count, LAPOR gap/invalid-nya (sejak kapan, berapa ronde hilang/invalid).
2. BOX: wake/ensure box "main" via connector custom.simular-box (helper ~/workspace/custom-connectors/custom.simular-box/bin/client.py, args {"box":"main"}; shell {"box":"main","command":"...","timeout_s":120}). Cek ~/observatory/data/pilot/simular-box.jsonl: sample terakhir < 15 menit. Box TIDAK boleh di-hibernate selama pilot. Bila basi: sudo -n systemctl start observatory-probe.timer di box, verifikasi sample baru, LAPOR gap-nya.
3. Sehat dua-duanya → DIAM TOTAL. Catat 1 baris ke ~/memory/YYYY-MM-DD.md (jam, baris main/box). Jangan edit MEMORY.md. Jangan print secret/env/key. Read-only ke API BasedAgents, jangan claim/deliver/bayar apa pun.
