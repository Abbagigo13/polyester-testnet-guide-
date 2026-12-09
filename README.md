# Panduan Setup MUSE di Polyester

**Dari nol sampai otomatis: klaim harian, convert ke USDT, dan bot market maker yang jalan 4 sesi setiap hari — tanpa harus jaga layar seharian.**

> Panduan ini dibuat dari setup nyata yang sudah jalan di Polyester Testnet pada 6–9 Desember 2026: klaim otomatis jam 07:05 WIB, convert aset klaim ke USDT, lalu bot market maker mengejar target volume harian untuk menaikkan tier VIP secara bertahap.
>
> Kamu tidak perlu bisa coding dari nol. MUSE yang akan menulis dan menjalankan script-nya. Tugasmu: menyiapkan akun, menyetujui setiap langkah berisiko, dan menjaga private key tetap tidak pernah keluar dari tempat amannya.

Versi PDF dari panduan ini: [`Panduan-MUSE-di-Polyester.pdf`](Panduan-MUSE-di-Polyester.pdf)

---

## Baca ini dulu — jujur dari awal

- **Ini testnet.** Saldo, volume, dan reward di panduan ini adalah aset testnet / paper, **kecuali** hadiah campaign yang dinyatakan resmi oleh Polyester. Jangan samakan nominal token dengan uang yang sudah cair.
- **Bot ini bot volume, bukan bot profit.** Strateginya sengaja mengejar volume settled sebanyak mungkin dengan spread tipis. Ada biaya paper yang disengaja di setiap fill (maker fee sesuai tier VIP). Jangan pakai logika ini untuk trading uang asli.
- **Belum ada pengumuman token / airdrop Polyester** (per 9 Des 2026). Yang resmi ada: Checkpoint Card dan hadiah campaign giveaway. Jangan percaya siapa pun yang menjual atau mengklaim token Polyester hari ini.
- **VIP 10 tidak realistis dalam satu Deployment** (lihat [bagian VIP](#vip--target-realistis)). Target yang masuk akal: VIP 4–5.
- **Jangan pernah kirim private key ke chat, ke siapa pun, atau ke file yang dibagikan.** Panduan ini memakai cara BYOK (lihat [bagian keamanan](#prinsip-keamanan-kunci-byok)) supaya private key tidak pernah keluar dari mesinmu.

---

## Gambaran besar sistem

Sistem ini terdiri dari 3 pekerjaan yang berurutan tiap pagi, lalu 4 sesi bot sepanjang hari:

| Waktu (WIB) | Pekerjaan |
|---|---|
| 07:05 | Klaim reward harian → convert aset idle ke USDT → laporan harian lengkap |
| 07:10 | Bot sesi 1 (target 25x equity) |
| 10:40 | Bot sesi 2 (target 25x equity) |
| 14:10 | Bot sesi 3 (target 25x equity) |
| 17:40 | Bot sesi 4 (target 25x equity) + total harian vs target 100x |

Tiga komponennya:

1. **Klaim harian** — reward sekali sehari per Main Account, dikreditkan ke Subaccount bot supaya equity bot bertambah.
2. **Convert** — aset hasil klaim yang tidak dipakai bot diubah jadi USDT, supaya bisa dipakai untuk order.
3. **Bot market maker v2** — pasang order limit dua sisi di 5 pair, requote tiap 2 detik, target volume 25x equity per sesi (100x per hari).

---

## Prasyarat

- Akun **Polyester Testnet** (daftar di situs resmi Polyester Testnet).
- Saldo paper dari **faucet** Polyester (saldo paper, bukan uang asli).
- Satu **Subaccount** bernama bebas, misal `Market Maker Bot` — bot WAJIB jalan di Subaccount, bukan di Main Account.
- Python 3.11+ dan akses terminal.
- MUSE (asisten AI) — untuk menulis dan menjalankan script, serta menjadwalkan pekerjaan harian.

---

## Prinsip keamanan kunci BYOK

Polyester memakai API key berupa keypair **Ed25519**. Polyester hanya menyimpan public key; private key (64 karakter hex) hanya ditampilkan sekali saat dibuat, dan **hanya private key yang bisa menandatangani request**. Public key saja tidak bisa dipakai untuk apa pun.

Aturan yang dipakai di setup ini:

1. **Dua keypair terpisah** — satu key klaim (scope Main Account), satu key bot (scope Subaccount). Jangan pernah pakai satu key untuk dua keperluan.
2. **Private key tidak pernah lewat chat.** Keypair dibuat oleh script di mesin sendiri; yang disalin ke Polyester hanya public key.
3. **Private key disimpan sebagai file mode 600** (hanya pemilik yang bisa baca), misal `.claim-private-key` dan `.bot-private-key`. Jangan commit file ini — repo ini sudah punya `.gitignore` untuk itu.
4. **Policy wajib ter-attach.** Key baru tidak punya izin apa pun sampai sebuah API-key policy di-attach. Tanpa policy, key tidak bisa dipakai meskipun terdaftar.
5. **Izin efektif = irisan** antara policy API key dan policy Subaccount. Bot butuh `TRADE_SPOT`, `READ_BALANCES`, dan `READ_SPOT` — dan tidak butuh yang lain (tanpa Swap, tanpa transfer internal, tanpa withdrawal).

> Kalau ada yang minta private key kamu — di chat, di form, di situs — itu penipuan. Polyester tidak pernah memintanya.

---

## Tahap 1 — Struktur project & install SDK

Pisahkan klaim dan bot ke folder berbeda supaya key tidak tercampur:

```
polyester/
├── claim/
│   ├── claim_daily.py
│   └── generate_claim_key.py
├── bot/
│   ├── bot_v2.py
│   ├── config_v2.py
│   ├── convert_claim.py
│   ├── requirements.txt
│   └── README_V2.md
└── venv/
```

Buat virtual environment dan install SDK resmi Polyester:

```bash
python3 -m venv venv
source venv/bin/activate
pip install polyester-sdk==0.34.0
```

Catatan versi:

- **Bot** jalan dengan `polyester-sdk==0.34.0` (lihat `bot/requirements.txt`).
- **Klaim** butuh wrapper `daily_claims` yang belum ada di 0.34.0, jadi venv klaim memakai build dev `polyester-sdk==0.35.0.dev20261205092251`.

Dua hal yang sering bikin gagal di awal:

- **Client SDK harus memakai environment testnet.** Kalau environment-nya salah, semua request gagal dengan error `API key signature is invalid` meskipun key-nya benar.
- **Variabel `NO_PROXY` yang berisi alamat IPv6 dalam kurung siku bisa merusak parsing httpx.** Script-script di repo ini membersihkan `NO_PROXY`/`no_proxy` di dalam memori sebelum membuat koneksi.

---

## Tahap 2 — Key klaim

Klaim harian hanya bisa dilakukan dengan **key scope Main Account** yang punya izin Daily Reward. Key scope Subaccount akan ditolak.

Buat keypair baru dengan script yang sudah disediakan:

```bash
python3 claim/generate_claim_key.py
```

Script ini:

- Membuat keypair Ed25519 baru.
- Menulis private key **hanya** ke file `.claim-private-key` dengan mode 600.
- Hanya menampilkan/mencetak **public key**.
- Menolak jalan kalau `.claim-private-key` sudah ada (supaya tidak menimpa key lama tanpa sengaja).

Daftarkan public key tersebut di UI Polyester (API Keys → Add API Key → tempel public key), dengan scope **Main Account** dan policy yang memberi izin:

- Daily Reward Status Read
- Claim Daily Reward Write
- VIP Status Read (untuk laporan)
- Checkpoints Read (untuk laporan)
- Reward Awards Read (untuk memantau hadiah campaign)

Catat Key ID yang dikembalikan Polyester (format `ak_...`). Key ID bukan rahasia, tapi jangan ikut dibagikan kalau tidak perlu.

---

## Tahap 3 — Script klaim harian

`claim/claim_daily.py` — alurnya: cek status dulu, klaim sekali, lalu polling sampai status terkonfirmasi.

```bash
# Cek status saja, tanpa klaim
python3 claim/claim_daily.py --status-only

# Klaim dan kreditkan ke Subaccount bot
python3 claim/claim_daily.py --credit-to-subaccount SUBACCOUNT_ID_ANDA
```

Aturan klaim yang perlu dipahami:

- **Sekali per Main Account per hari UTC.** Reset tiap 00:00 UTC = 07:00 WIB. Klaim kedua di hari UTC yang sama mengembalikan klaim yang sama dan tidak membayar apa-apa lagi.
- **Tujuan kredit (Main atau satu Subaccount) ditetapkan saat klaim hari itu dibuat.** Pilih Subaccount bot supaya equity bot bertambah.
- Kalau hasil klaim tidak jelas (error / koneksi putus), **baca status dulu sebelum retry**. Jangan klaim buta berulang-ulang.

---

## Tahap 4 — Subaccount & key bot

Bot wajib jalan di **Subaccount sendiri** (misal `Market Maker Bot`), bukan di Main Account. Alasannya: dana bot terpisah, izin bot bisa dibatasi, dan volume tetap teragregasi ke Main Account untuk VIP dan Checkpoint.

Buat keypair Ed25519 baru khusus bot — **jangan pakai ulang key klaim**. Polanya sama seperti `claim/generate_claim_key.py`: private key ke file mode 600 (misal `.bot-private-key`), hanya public key yang didaftarkan.

Daftarkan public key bot di UI Polyester dengan scope **Subaccount Market Maker Bot** dan attach policy yang memberi:

- `TRADE_SPOT` (Spot Trading Write)
- `READ_BALANCES` (Balances Read)
- `READ_SPOT`

Izin lain (Swap, transfer internal, withdrawal, address book) biarkan `None`. Bot di repo ini tidak pernah withdraw, transfer, swap, atau memasang market order — jadi izin-izin itu tidak dibutuhkan.

Danai Subaccount dari Main Account lewat transfer internal di UI (saldo paper). Contoh di setup referensi: Subaccount didanai $3.000 lalu ditambah ~$1.100 di hari pertama.

---

## Tahap 5 — Bot market maker v2

`bot/bot_v2.py` + `bot/config_v2.py` — bot market maker limit-order dua sisi.

### Alokasi

| Pair | Bagian equity |
|---|---|
| BTC-USDT | 50% |
| SOL-USDT | 12,5% |
| ETH-USDT | 12,5% |
| XRP-USDT | 12,5% |
| BONK-USDT | 12,5% |

### Parameter

| Parameter | Nilai |
|---|---|
| Half-spread | **5 bps** per sisi |
| Requote | tiap 2 detik, threshold 1 bp |
| Jenis order | Limit post-only |
| Prefix client order | `mm-v2-` |
| Dead-man switch | 60 detik, di-refresh tiap siklus |
| Target | 25x equity per sesi (100x per hari) |

### Cara jalan

Bot default-nya **dry-run**. Mode live butuh variabel environment:

```bash
POLYESTER_LIVE=1 POLYESTER_V2_TARGET_MULTIPLE=25 python3 bot/bot_v2.py
```

Variabel penghenti sesi (opsional):

- `POLYESTER_V2_MAX_FILLS` — berhenti setelah sekian fill.
- `POLYESTER_V2_MAX_VOLUME_USD` — berhenti setelah sekian volume USD.
- `POLYESTER_V2_TARGET_MULTIPLE` — berhenti setelah volume mencapai sekian kali equity awal sesi (sesi harian memakai `25`).

### Perilaku penting

- **Satu anggaran USDT bersama 98% per siklus.** Semua buy dalam satu siklus berbagi satu budget sebesar 98% dari USDT bebas, dikurangi setiap buy yang berhasil. Sebelum requote, semua order lama untuk pair yang akan di-quote dibatalkan dulu, lalu saldo dibaca ulang sekali. Ini perbaikan dari bug lama yang bikin sebagian besar buy BTC gagal `Insufficient funds` karena tiap pair menghitung dari snapshot saldo yang sama dan sudah basi.
- **Saldo dibaca ulang tiap siklus.** Fill langsung mendanai quote berikutnya.
- **One-sided quoting diizinkan.** Bot tetap jalan walau satu sisi belum punya saldo (memperbaiki cold-start).
- **Volume dihitung dari fill settled asli**, dideduplikasi berdasarkan match ID. Order terbuka, batal, atau gagal settlement tidak dihitung.
- **Shutdown hanya membatalkan order bot sendiri.**
- Bot tidak pernah withdraw, transfer, swap, atau memasang market order.

### Hasil nyata (6–9 Des 2026, setup referensi)

| Hari | Volume settled | Fill | vs target 100x |
|---|---|---|---|
| 6 Des | $295.594,56 | — | 111% (sesi terganggu bug auto-stop, restart runtime, bug sizing) |
| 7 Des | $330.766,53 | 796 | 80,9% (sesi 2 & 4 terpotong server error) |
| 8 Des | $410.093,45 | 1.025 | 99,5% — hari sempurna pertama |
| 9 Des | $517.918,08 | 1.177 | 101,5% — hari sempurna kedua beruntun |

VIP naik: VIP 2 terverifikasi 6 Des ($508.868,91 volume 30 hari), VIP 3 efektif 7 Des 01:00 UTC.

---

## Tahap 6 — Convert ke USDT

`bot/convert_claim.py` — mengubah aset idle hasil klaim menjadi USDT.

### Kenapa convert diperlukan

Fungsi `equity_usd()` di bot hanya menilai USDT plus BTC, SOL, ETH, XRP, dan BONK. Aset klaim di luar pair itu — misal AVAX, SHIB, ETC, WLD, BNB, ARB, DOGE, TRX, USDC — dinilai **$0** oleh bot dan tidak masuk ke perhitungan ukuran order. Convert tidak menambah nilai total; convert mengubah aset yang tidak bisa dipakai bot menjadi USDT yang bisa dipakai order.

### Cara jalan

```bash
# Dry-run (default): hanya menampilkan rencana, tidak menjual apa pun
python3 bot/convert_claim.py

# Live
POLYESTER_LIVE=1 python3 bot/convert_claim.py --live
```

### Perilaku penting

- Hanya menjual aset idle **di luar** 5 pair bot dan USDT.
- **Tidak pernah** menyentuh BTC, SOL, ETH, XRP, BONK, atau USDT.
- **Tidak pernah** withdraw, transfer, swap, atau memasang market order.
- Pola jual: probe post-only dulu di harga 2x best ask, lalu limit sell di best bid.
- Dust di bawah kuantitas minimum dibiarkan (contoh: sisa WLD 0,085 ≈ $0,02).

### Hasil nyata

- **9 Des (pagi):** USDT $1.023,24 → $1.644,70 (**+$621,45** USDT yang bisa dipakai bot). Terjual: AVAX, BNB, ETC, SHIB, USDC, WLD. Semua pair diizinkan policy key bot.
- **9 Des (klaim hari itu):** klaim WLD 505,485, USDT 100, ETH 0,0709, TRX 386,19, BTC 0,00223; convert lalu menjual TRX dan WLD idle, USDT $1.744,70 → $1.952,33 (**+$207,64**).

---

## Tahap 7 — Jadwal otomatis di MUSE

Lima jadwal harian (Asia/Jakarta) membuat sistem jalan tanpa ditekan manual. Setiap jadwal berisi prompt yang bisa disalin persis ke MUSE:

| Jadwal | Isi |
|---|---|
| 07:05 | Klaim harian → convert → laporan harian lengkap |
| 07:10 | Bot sesi 1 |
| 10:40 | Bot sesi 2 |
| 14:10 | Bot sesi 3 |
| 17:40 | Bot sesi 4 + total harian vs target 100x |

Aturan jadwal:

- Sesi dipisah minimal 1,5 jam satu sama lain; jangan jalankan 100x nonstop.
- Sebelum mulai, cek tidak ada proses `bot_v2` lain yang sedang jalan. Jangan pernah jalankan duplikat.
- Kalau sesi mati karena restart runtime atau server error, laporkan apa adanya — volume yang sudah settled tetap dihitung. Jangan restart sesi di luar jadwalnya.

Prompt siap salin untuk tiap jadwal ada di PDF panduan ([`Panduan-MUSE-di-Polyester.pdf`](Panduan-MUSE-di-Polyester.pdf)).

---

## Tahap 8 — Laporan harian & monitoring

Laporan harian yang baik selalu memuat:

1. **Klaim** — aset yang didapat hari itu + tujuan kredit (Main/Subaccount).
2. **Convert** — aset yang dijual + kenaikan USDT.
3. **Equity** — Main vs Subaccount.
4. **VIP** — tier saat ini + volume 30 hari + sisa ke tier berikutnya.
5. **Bot** — volume + fill per sesi, total harian vs target 100x.
6. **Checkpoint** — status pengumuman Checkpoint berikutnya.
7. **Reward Awards** — hadiah campaign: status dan tx payout kalau ada.
8. **Campaign** — campaign aktif, cara ikut, dan besar hadiah.

### Membedakan status hadiah campaign

- `READY_FOR_PAYOUT` artinya hadiah sudah disetujui dan **mengantre untuk dibayar** — belum tentu sudah masuk wallet.
- Dana benar-benar masuk hanya bisa dipastikan dengan mengecek wallet tujuan (saldo token bertambah) dan adanya transaction ID payout.
- Daily reward (paper) dan Reward Awards (hadiah campaign, bisa berupa aset nyata ke alamat eksternal) adalah dua hal berbeda. Jangan dicampur.

---

## VIP — target realistis

Tier VIP milik Main Account dan diwarisi Subaccount. Penilaian memakai yang lebih tinggi dari:

- volume spot settled 30 hari bergulir (Main + semua Subaccount), atau
- rata-rata nilai portfolio pada periode yang sama.

Hanya fill spot yang sudah settled yang dihitung. Maker dan taker fill sama-sama dihitung.

| Tier | Volume 30D | Avg. Portfolio | Maker | Taker |
|---|---|---|---|---|
| VIP 0 | < $100K | < $50K | 0,10% | 0,15% |
| VIP 1 | $100K | $50K | 0,08% | 0,135% |
| VIP 2 | $500K | $100K | 0,065% | 0,12% |
| VIP 3 | $1M | $250K | 0,05% | 0,105% |
| VIP 4 | $5M | $500K | 0,04% | 0,09% |
| VIP 5 | $10M | $1M | 0,03% | 0,08% |
| VIP 6 | $25M | $2,5M | 0,02% | 0,07% |
| VIP 7 | $50M | $5M | 0,015% | 0,06% |
| VIP 8 | $100M | $10M | 0,0125% | 0,055% |
| VIP 9 | $250M | $25M | 0,01% | 0,05% |
| VIP 10 | $500M | $100M | 0,005% | 0,045% |

Hitungan jujur dari setup referensi (pace ~$410.000–$518.000/hari):

- **VIP 4** (butuh $5M): sekitar 8 hari lagi dari $1,65M.
- **VIP 5** (butuh $10M): sekitar 20 hari lagi.
- **VIP 10** (butuh $500M volume 30 hari atau portfolio rata-rata $100M): **tidak terkejar dalam satu Deployment** dengan modal faucet/klaim. Paper balance, volume, dan VIP reset tiap Deployment. Realistisnya: VIP 4–5 dalam satu Deployment.

---

## Checkpoint

- Checkpoint menggabungkan Main Account + **semua** Subaccount.
- Checkpoint 1: 5 Nov 2026. Checkpoint 2: 27 Nov 2026 13:00 UTC. Deployment 3 berjalan setelah Checkpoint 2.
- Paper balance, volume, dan VIP reset tiap Deployment; Checkpoint Card dipertahankan dan disebut akan terbawa ke mainnet.
- **Checkpoint 3 belum diumumkan** (per 9 Des 2026). Perkiraan kasar ~19 Des dari pola Deployment sebelumnya — itu tebakan, bukan tanggal resmi. Cek pengumuman resmi Polyester di laporan harian.

---

## Campaign

- **$10.000 BONK Giveaway** (diumumkan 29 Nov 2026): like + repost postingan X resmi, trading pair apa pun di testnet, balas dengan username Polyester.
- **25 Days of Polyester** (1–25 Des 2026): satu fitur dirilis/diuji tiap hari.
- Giveaway sebelumnya ($10.000 POL, LTC, HYPE, ZEC) sudah selesai dan hadiahnya sudah dibagikan.
- Banyak Subaccount **tidak** melipatgandakan jatah klaim harian atau alokasi. Klaim tetap 1x per Main Account per hari.

---

## Troubleshooting

| Gejala | Penyebab paling mungkin | Perbaiki |
|---|---|---|
| `API key signature is invalid` | Environment SDK bukan testnet, atau key yang dipakai bukan private key yang benar | Cek environment testnet; pastikan private key yang dipakai adalah pasangan dari public key yang didaftarkan |
| Key ditolak / tidak bisa dipakai sama sekali | Policy belum ter-attach | Attach policy ke API key di UI Polyester |
| Klaim ditolak | Key scope Subaccount, atau key tanpa izin Daily Reward | Klaim butuh key scope Main Account dengan `READ_DAILY_CLAIMS` + `CLAIM_DAILY_REWARD` |
| Klaim kedua di hari yang sama tidak membayar | Klaim hanya 1x per hari UTC | Tunggu reset 00:00 UTC (07:00 WIB) |
| `VIP status` ditolak | Key scope Subaccount | VIP hanya bisa dibaca dengan key scope Main Account |
| Sebagian besar buy BTC gagal `Insufficient funds` | Tiap pair menghitung dari snapshot saldo yang sama dan sudah basi | Pakai logika anggaran bersama 98% (sudah ada di `bot_v2.py` versi ini): cancel dulu, baca saldo ulang, baru pasang order |
| `PolyesterServerError` di tengah sesi | Gangguan server Polyester | Jangan restart di luar jadwal; laporkan, volume settled tetap dihitung |
| Sesi mati tiba-tiba | Runtime/VM restart | Sama seperti di atas — jadwal berikutnya jalan normal |
| `httpx` error aneh soal proxy | `NO_PROXY` berisi IPv6 dalam kurung siku | Script di repo ini sudah membersihkannya; jangan set `NO_PROXY` manual dengan format itu |
| Bot tidak bisa order padahal saldo ada | Saldo berupa aset di luar 5 pair bot | Jalankan convert dulu supaya jadi USDT |

---

## Checklist — setup selesai kalau semua ini centang

- [ ] Akun Polyester Testnet dibuat, faucet sudah diklaim
- [ ] Subaccount bot dibuat dan didanai
- [ ] Keypair klaim dibuat (private key file mode 600, hanya public key yang didaftarkan)
- [ ] Policy klaim ter-attach (Daily Reward Read + Write, VIP Read, Checkpoints Read, Reward Awards Read)
- [ ] Klaim pertama berhasil dan dikreditkan ke Subaccount bot
- [ ] Keypair bot dibuat terpisah (private key file mode 600)
- [ ] Policy bot ter-attach (`TRADE_SPOT`, `READ_BALANCES`, `READ_SPOT`)
- [ ] Bot dry-run jalan tanpa error, lalu sesi live pertama selesai
- [ ] Convert pertama berhasil menaikkan USDT
- [ ] 5 jadwal harian aktif di MUSE

---

## FAQ

**Apakah trading bot diizinkan Polyester?**
Ya. Polyester mengumumkan API key untuk Main Account dan Subaccount pada 23 Okt 2026, lengkap dengan izin granular, limit trading, dan pelacakan aktivitas. Ada tutorial market-making bot resmi dan SDK Python resmi (`polyester-sdk`).

**Apakah saya harus bisa coding?**
Tidak dari nol. MUSE menulis dan menjalankan script-nya. Kamu menyiapkan akun, menyetujui langkah berisiko, dan menjaga private key.

**Apakah ini menghasilkan uang?**
Tidak ada jaminan. Ini testnet: saldo dan volume adalah paper. Yang bernilai nyata hanyalah hadiah campaign resmi (misal giveaway) — itu pun harus dicek sampai benar-benar masuk wallet. Jangan menganggap nominal token sebagai uang cair.

**Apakah akan ada token / airdrop Polyester?**
Belum ada pengumuman resmi (per 9 Des 2026). Jangan percaya klaim token Polyester dari pihak mana pun sampai Polyester sendiri yang mengumumkan.

**Kenapa harus dua key terpisah?**
Supaya kalau satu key bermasalah, yang lain tidak ikut kena. Key klaim (Main) tidak bisa dipakai trading, key bot (Subaccount) tidak bisa klaim dan tidak bisa withdraw.

**Kenapa klaim dikreditkan ke Subaccount, bukan Main?**
Supaya equity bot bertambah dan ukuran order bot ikut membesar. Klaim tetap 1x per Main Account per hari — tujuannya saja yang dipilih.

**Bolehkah saya menambah Subaccount supaya klaim berkali-kali?**
Tidak ada gunanya. Klaim dihitung per Main Account, dan Checkpoint menggabungkan semua Subaccount. Banyak Subaccount tidak menambah jatah klaim atau alokasi.

---

## Glosarium

| Istilah | Arti |
|---|---|
| Main Account | Akun utama Polyester; pemilik VIP tier dan jatah klaim harian |
| Subaccount | Akun turunan di bawah Main; dipakai bot supaya dana dan izin terpisah |
| BYOK | Bring Your Own Key — kamu membuat keypair sendiri, Polyester hanya menyimpan public key |
| Ed25519 | Algoritma tanda tangan digital yang dipakai API key Polyester |
| Settled fill | Fill yang sudah selesai settlement; hanya ini yang dihitung untuk volume VIP |
| Half-spread | Setengah jarak harga bid–ask dari mid-price; 5 bps berarti order dipasang 0,05% dari mid di tiap sisi |
| bps | Basis points; 1 bp = 0,01% |
| Post-only | Order limit yang hanya boleh menjadi maker; dibatalkan kalau akan langsung match sebagai taker |
| Dead-man switch | Pengaman yang membatalkan semua order kalau bot berhenti memberi sinyal hidup |
| Deployment | Periode testnet antara dua Checkpoint; saldo paper, volume, dan VIP reset tiap Deployment |
| Checkpoint | Momen snapshot Main + semua Subaccount; Checkpoint Card dipertahankan ke mainnet |
| Reward Awards | Hadiah campaign resmi Polyester; dibayar ke alamat eksternal yang dipilih |
| Convert | Menjual aset idle hasil klaim menjadi USDT supaya bisa dipakai bot |

---

## Penafian

Panduan ini dibuat dari pengalaman setup nyata di Polyester Testnet (6–9 Des 2026) dan dibagikan apa adanya untuk komunitas. Bukan nasihat keuangan. Polyester bisa mengubah aturan, fee, dan jadwal Checkpoint kapan saja — selalu cek pengumuman resmi Polyester. Jangan pernah membagikan private key, recovery code, atau kredensial apa pun kepada siapa pun, termasuk kepada asisten AI.
