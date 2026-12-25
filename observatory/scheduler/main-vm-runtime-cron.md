---
id: observatory-probe-main-5m
title: Observatory probe main VM tiap 5 menit
enabled: false
owner: goal:task-earning-hunt
mode: task
schedule:
  kind: interval
  timezone: Asia/Jakarta
  at: 2026-12-16T05:31:48
  every: 5m
  - metadata:
  tags: [cron:automatic-interval-anchor]
    presentation_locale: id-ID
---
OBSERVATORY PROBE MAIN VM — pilot BasedAgents jalan 15 Des 22:40 s/d 17 Des 22:40 WIB. Bila sekarang > 17 Des 22:45 WIB: jangan probe, diam (finalize yang urus).

Jalankan SATU ronde probe main-vm persis seperti unit systemd-nya, karena timer systemd di /etc hilang tiap VM replacement sedangkan cron runtime persisten:
cd ~/workspace/basedagents/observatory
SELALU regenerate .run/main-env dari environment run ini SEBELUM probe, walau file-nya sudah ada (keys http_proxy https_proxy HTTP_PROXY HTTPS_PROXY all_proxy ALL_PROXY no_proxy NO_PROXY SSL_CERT_FILE CURL_CA_BUNDLE REQUESTS_CA_BUNDLE AWS_CA_BUNDLE GIT_SSL_CAINFO NODE_EXTRA_CA_CERTS, chmod 600, JANGAN print nilai). Alasan: nilai proxy egress berubah tiap VM replacement; file lama yang basi bikin semua endpoint gagal instan curl-56 0/4 dan mengotori dataset sebagai downtime palsu (kejadian ronde 05:30 + 05:35 WIB 16 Des 2026, dua ronde itu WAJIB dikecualikan/ditandai invalid saat finalize, bukan downtime BasedAgents).
set -a; . ./.run/main-env; set +a
python3 probe.py --vantage main-vm --out data/pilot/main-vm.jsonl >> data/pilot/main-vm.log 2>&1
Verifikasi baris terakhir data/pilot/main-vm.jsonl timestamp-nya baru. DIAM TOTAL ke user apa pun hasilnya — freshness watch 20 menit yang lapor gap/repair. Jangan edit MEMORY.md, jangan print secret/env.
