# Bot Market Maker Polyester Testnet v2 (Agresif — Volume Farming)

File v1 (`bot.py`, `config.py`, `pricing.py`) **tidak diubah**. v2 adalah
file baru (`bot_v2.py`, `config_v2.py`, `test_v2_sizing.py`) yang berdiri
sendiri, memakai fungsi murni dari `pricing.py`. Testnet only — jangan
arahkan ke mainnet / dana asli.

## Target v2 (perintah user, 6 Des 2026)

**Volume 100x equity per hari.** Equity bot sekarang ~$3.000 (USDT
trading) → target ~$300.000 volume/hari. Equity akan naik dari daily
claim, jadi sizing **dinamis dari equity saat itu**, bukan hardcode.

## Yang dilakukan bot v2

- Tiap siklus (2 detik) baca saldo, hitung total equity USD (USDT +
  tiap base asset dinilai mid), lalu alokasi:
  - **BTC-USDT: 50% equity** (equity $3.000 → $1.500)
  - **SOL-USDT, ETH-USDT, XRP-USDT, BONK-USDT: masing-masing 12,5%**
    (equity $3.000 → $375 per pair; equity $10.000 → $1.250)
- **Pakai semua dana, jangan ada sisa:** quote per sisi = alokasi penuh
  pair itu, dibatasi hanya saldo tersedia + max notional katalog
  (5.000.000 semua pair). **Tidak ada** batas max order $100 dan
  **tidak ada** batas inventory seperti v1.
- **Quote satu sisi diizinkan** (perbaikan cold-start v1): pair yang
  hanya pegang USDT pasang bid saja, yang hanya pegang base pasang ask
  saja. Quote tidak pernah di-skip hanya karena satu sisi saldonya 0.
- **Compound:** hasil fill langsung dipakai quote berikutnya karena
  saldo dibaca ulang tiap siklus — modal muter terus tanpa sisa.
- Agresif: half-spread **3 bps/sisi**, requote tiap **2 detik**,
  threshold re-quote **1 bp**, limit **post-only**, dead-man switch
  60 detik di-refresh tiap siklus, shutdown batalkan hanya order milik
  bot (prefix client order ID `mm-v2-`).
- Volume dihitung dari **fill riil** (`trades.list` sejak bot mulai),
  bukan dari order yang dipasang: order yang dicancel **tidak**
  kehitung, sesuai aturan VIP (settled spot volume). Tiap ~60 detik
  bot log volume kumulatif per pair + total, equity saat itu, dan
  proyeksi volume harian.

## Beda v1 vs v2

| | v1 | v2 |
|---|---|---|
| Pair aktif | BTC-USDT (SOL/BONK nonaktif) | BTC, SOL, ETH, XRP, BONK |
| Notional | $10 tetap | Alokasi penuh dari equity |
| Half-spread | 10 bps | 3 bps |
| Requote | 5 detik / threshold 5 bp | 2 detik / threshold 1 bp |
| Max order / inventory | $100 / $500 | Tidak ada (saldo + katalog saja) |
| Quote satu sisi | Tidak (skip kalau satu sisi 0) | Ya |
| Fee gate | Ya (skip kalau fee >= setengah spread) | Mati default (lihat bawah) |
| Volume log | Tidak ada | Fill riil + proyeksi harian |

## Peringatan fee (baca sebelum live)

Maker fee VIP 1 = **0,08% = 8 bps**, lebih besar dari half-spread v2
(3 bps). Per round-trip (bid fill + ask fill):

- Spread yang ditangkap: 3 + 3 = **6 bps**
- Fee maker: 8 + 8 = **16 bps**
- Net sebelum adverse selection: **−10 bps per round-trip**,
  alias **−5 bps dari volume**

Artinya v2 **sengaja rugi paper demi volume** — itu pilihan user
(testnet, equity tidak dipertahankan). Konsekuensinya:

- Di target 100x ($300.000 volume/hari dari equity $3.000), kerugian
  paper ≈ 5 bps × $300.000 ≈ **$150/hari** (~5% equity/hari),
  sebagian tertutup daily claim yang masuk tiap hari.
- Kalau fill jauh lebih cepat dari target (misal tiap 1 menit/sisi),
  equity bisa habis dalam < 1 hari karena fee — tapi sizing dinamis
  membuat quote ikut mengecil saat equity turun, jadi volume akan
  melambat sendiri (self-limiting), bukan langsung nol.
- Kalau mau mode hemat, nyalakan fee gate (`POLYESTER_V2_FEE_GATE=1`)
  atau lebarkan spread — tapi fill akan jauh lebih jarang dan target
  100x kemungkinan tidak tercapai.

## Perkiraan volume/hari (teori, alokasi penuh, equity $3.000)

Satu putaran penuh (semua pair, kedua sisi fill sekali) = 2 × $3.000
= **$6.000 volume**. Target 100x ($300.000) = 50 putaran/hari,
alias **satu fill per sisi per pair tiap ~30 menit**.

| Asumsi fill | Volume/hari | Kelipatan equity |
|---|---|---|
| Tiap 30 menit/sisi/pair | ~$288.000 | ~96x (target) |
| Tiap 5 menit/sisi/pair | ~$1.728.000 | ~576x |
| Tiap 1 menit/sisi/pair | ~$8.640.000 | ~2.880x |
| Tiap 30 detik/sisi/pair | ~$17.280.000 | ~5.760x |

Angka di atas **teori**: fill tiap menit/30 detik di semua pair
hampir pasti tidak terjadi terus-menerus (order maker 3 bps tetap
harus disentuh harga, dan antrean book ikut menentukan). Angka yang
benar hanya bisa diukur dari live run — jalankan 1 jam, baca log
`VOLUME`, lalu tune dari data itu.

## Install

Sama seperti v1 (venv yang sama, SDK yang sama):

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt   # polyester-sdk==0.34.0 (stabil, PyPI)
```

Butuh Python 3.11+. Terverifikasi jalan di Python 3.12.3.

## Jalankan dry-run (default, aman)

```bash
python bot_v2.py
```

Dry-run memakai data pasar publik saja + equity simulasi $3.000
(semua USDT, bisa diubah via `POLYESTER_V2_DRY_RUN_EQUITY_USD`),
tanpa credential, dan **tidak mengirim order apa pun**. Default
3 siklus lalu berhenti (`POLYESTER_V2_DRY_RUN_CYCLES=3`). Log
`[DRY-RUN]` menampilkan quote yang *akan* dipasang per pair
(mid → bid/ask/qty + alokasi). Tes unit sizing:

```bash
python test_v2_sizing.py
python -m py_compile config_v2.py bot_v2.py test_v2_sizing.py
```

## Aktifkan live (testnet)

Key bot yang sudah jalan (live test v1 lulus 6 Des 01:12 WIB) dipakai
lagi di v2 — **jangan buat key baru**. Private key-nya sudah ada di
file `.bot-private-key` (mode 600) di folder ini dan dibaca otomatis
sebagai fallback, jadi live run tidak butuh private key di environment:

```bash
export POLYESTER_LIVE=1
export POLYESTER_API_KEY_ID='ak_...'
export POLYESTER_ACCOUNT_ID='...'
export POLYESTER_SUBACCOUNT_ID='...'
python bot_v2.py
```

Kalau mau pakai private key via environment (bukan file), tambahkan:

```bash
export POLYESTER_API_PRIVATE_KEY='...'
```

Jangan tulis credential di file/chat selain file `.bot-private-key`
yang sudah ada. Berhentikan dengan Ctrl+C — bot membatalkan order
miliknya lalu keluar. Dead-man switch tetap aktif sebagai pengaman
kalau ada order yang tidak terkonfirmasi batal.

Syarat key (sudah terpenuhi di live test v1, jangan diubah):
**Spot Trading → Write** (pair BTC/SOL/ETH/XRP/BONK-USDT),
**Balances → Read**, **External Withdrawals / Outgoing Internal
Transfers / Address Book tetap None**, plus **API-key policy
ter-attach** (tanpa policy, semua call ditolak API dengan
`API_KEY_POLICY_REQUIRED` — ini yang sempat menggagalkan tes
pertama key baru).

## Environment variable

| Variable | Default | Keterangan |
| --- | --- | --- |
| `POLYESTER_LIVE` | `0` | `1` = live. Selain itu dry-run. |
| `POLYESTER_API_KEY_ID` | — | Key ID (`ak_...`), live saja. |
| `POLYESTER_API_PRIVATE_KEY` | — | Private key 64-hex, live saja (opsional kalau file fallback ada). |
| `POLYESTER_ACCOUNT_ID` | — | Account ID dari Profile. |
| `POLYESTER_SUBACCOUNT_ID` | — | Subaccount bot. |
| `POLYESTER_V2_HALF_SPREAD_BPS` | `3` | Setengah spread per sisi (bps). |
| `POLYESTER_V2_REQUOTE_INTERVAL_SEC` | `2` | Jeda antar siklus. |
| `POLYESTER_V2_REQUOTE_THRESHOLD_BPS` | `1` | Re-quote kalau mid bergerak > ini. |
| `POLYESTER_V2_DEADMAN_TIMEOUT_SEC` | `60` | Timeout dead-man switch. |
| `POLYESTER_V2_FEE_GATE` | `0` | `1` = nyalakan fee gate v1. |
| `POLYESTER_V2_DRY_RUN_CYCLES` | `3` | Siklus dry-run (`0` = jalan terus). |
| `POLYESTER_V2_DRY_RUN_EQUITY_USD` | `3000` | Equity simulasi dry-run. |
| `POLYESTER_V2_VOLUME_LOG_INTERVAL_SEC` | `60` | Interval log volume (live). |

## Yang sudah diverifikasi (v2, 6 Des 2026)

- `py_compile` semua file v2 OK.
- Tes unit sizing **23/23 lulus** (`test_v2_sizing.py`): alokasi
  equity $3.000 → BTC $1.500 + 4×$375; $10.000 → BTC $5.000 +
  4×$1.250; equity campuran USDT+BTC dinilai mid; sizing dibatasi
  saldo; qty di bawah minimum → None; quote 3 bps.
- Dry-run **3 siklus, 0 order dikirim**: contoh siklus 1 (equity
  simulasi $3.000) — BTC mid 44.077,115 alokasi $1.500 bid 44.063,89
  qty 0,03404147; SOL mid 56,835 alokasi $375 bid 56,81 qty 6,600950;
  ETH mid 1.344,025 alokasi $375 bid 1.343,62 qty 0,279096; XRP mid
  0,74355 alokasi $375 bid 0,7433 qty 504,506928; BONK mid
  0,000001724 alokasi $375 bid 0,000001723 qty 217.643.644.
  Ask qty `None` di dry-run itu benar: saldo simulasi hanya USDT,
  jadi hanya sisi bid yang bisa dipasang (cold-start satu sisi).
- Scan file v2: **0 nilai credential**, tidak ada pemanggilan
  withdraw/transfer/market order/swap — hanya limit post-only
  (`orders.create` dengan `post_only=True`).
- Live tanpa credential: exit 1 dengan pesan bersih (hanya nama
  variable yang hilang).
- **Live test v2 BELUM dilakukan** — itu tugas main agent (butuh key
  live). Yang harus dites: auth dengan key yang sudah jalan, baca
  saldo + equity dinamis, quote 5 pair satu/dua sisi, fill riil +
  log volume, dead-man switch, shutdown cleanup.

## Batas yang diketahui (v2)

- Strategi ini naive sesuai perintah volume farming: tanpa manajemen
  inventory aktif dan tanpa risk management lanjutan. Bukan saran
  finansial. Di testnet ini disengaja.
- Re-quote memakai cancel-lalu-pasang baru per siklus (bukan
  `batch_replace`); ke depannya bisa memakai itu supaya lebih hemat.
- Volume log memakai `trades.list` sejak bot mulai; kalau bot
  restart, volume kumulatif mulai dari 0 lagi (VIP 30 hari tetap
  dihitung server, bukan dari log ini).
- Bot berhenti setelah 5 error beruntun; belum ada auto-restart
  service (systemd/cron) — itu langkah berikutnya kalau live test
  lulus.
- Catatan sandbox: di VM ini `NO_PROXY` bawaan berisi entri IPv6
  berkurung yang membuat httpx gagal parse. `bot_v2.py`
  membersihkan entri itu di memori sebelum membuat client (fungsi
  `_sanitize_proxy_env`). Tidak ada nilai proxy yang dicetak/disimpan.

## Perbaikan sizing (opsi A, 6 Des 13:21 WIB)
- Masalah: buy BTC gagal 224/249 di sesi 1 ("Insufficient funds").
  Penyebab: (1) sizing buy tiap pair pakai snapshot saldo awal siklus
  yang sama; (2) server menolak buy yang notionalnya ~100% USDT bebas.
- Perbaikan di `quote_cycle`: cancel semua order lama pair yang akan
  di-quote dulu, baca ulang saldo sekali, lalu semua buy satu siklus
  berbagi satu anggaran USDT = 98% USDT bebas (haircut 2%), dikurangi
  tiap buy yang berhasil dipasang.
- Log baru: `Siklus USDT: bebas $X -> anggaran $Y` tiap siklus, dan
  notional ikut tercatat di log order yang gagal.
- Terverifikasi live: BTC buy diterima 5x (termasuk $1.298 dan $1.312),
  0 buy gagal dari 19 order diterima, 0 open orders.
