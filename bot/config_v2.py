"""Konfigurasi bot market maker Polyester Testnet v2 (agresif, volume farming).

v2 TIDAK mengubah file v1 (``config.py`` tetap utuh). Perbedaan utama v2:

- Target volume: 100x equity per hari. Sizing DINAMIS dari equity saat itu
  (dibaca ulang tiap siklus), bukan notional hardcode.
- Alokasi: 50% equity untuk BTC-USDT, 50% sisanya dibagi RATA ke 4 pair:
  SOL-USDT, ETH-USDT, XRP-USDT, BONK-USDT (masing-masing 12,5%).
- Pakai semua dana: quote per sisi = alokasi penuh pair itu, dibatasi hanya
  oleh saldo tersedia + max notional katalog. TIDAK ADA batas max order
  $100 dan TIDAK ADA batas inventory seperti v1.
- Agresif: half-spread 3 bps/sisi, requote 2 detik, threshold 1 bp.
- Quote satu sisi diizinkan (perbaikan cold-start v1): pair yang hanya
  pegang USDT pasang bid saja, yang hanya pegang base pasang ask saja.

Semua nilai dibaca dari environment variable. File ini TIDAK menyimpan
credential apa pun. Credential hanya dibaca di ``bot_v2.py`` (mode live
saja), langsung dari environment / file mode 600, dan tidak pernah
dicetak ke log.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)).strip())


def _env_float(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)).strip())


def _env_flag(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "1" if default else "0").strip() == "1"


# Bobot alokasi per pair (jumlahnya harus 1). BTC 50%, 4 pair lain 12,5%.
DEFAULT_WEIGHTS: dict[str, Decimal] = {
    "BTC-USDT": Decimal("0.50"),
    "SOL-USDT": Decimal("0.125"),
    "ETH-USDT": Decimal("0.125"),
    "XRP-USDT": Decimal("0.125"),
    "BONK-USDT": Decimal("0.125"),
}


def allocate_equity(
    equity_usd: Decimal, weights: dict[str, Decimal] | None = None
) -> dict[str, Decimal]:
    """Bagi equity ke tiap pair sesuai bobot. Fungsi murni (Decimal).

    Contoh: equity $3.000 -> BTC $1.500, SOL/ETH/XRP/BONK masing-masing $375.
    Equity $10.000 -> BTC $5.000, masing-masing $1.250.
    """
    if equity_usd < 0:
        raise ValueError("equity tidak boleh negatif")
    w = weights or DEFAULT_WEIGHTS
    total_weight = sum(w.values())
    if total_weight != Decimal("1"):
        raise ValueError(f"bobot harus berjumlah 1, dapat {total_weight}")
    return {symbol: equity_usd * weight for symbol, weight in w.items()}


@dataclass(frozen=True)
class PairConfigV2:
    """Satu pair v2: bobot alokasi dari equity, bukan notional tetap."""

    symbol: str  # contoh: "BTC-USDT"
    weight: Decimal  # contoh: Decimal("0.50") untuk BTC-USDT
    base_asset: str  # contoh: "BTC"
    quote_asset: str = "USDT"


@dataclass(frozen=True)
class BotConfigV2:
    """Konfigurasi v2. Dry-run adalah default; live harus diaktifkan eksplisit."""

    # Live hanya jika POLYESTER_LIVE=1. Nilai lain apa pun = dry-run.
    live: bool = False
    # ID akun (Profile -> Account ID) dan subaccount bot (opsional).
    # Ini BUKAN credential: hanya penanda akun, boleh tampil di log.
    account_id: str | None = None
    subaccount_id: str | None = None
    pairs: tuple[PairConfigV2, ...] = field(
        default_factory=lambda: (
            PairConfigV2("BTC-USDT", Decimal("0.50"), "BTC"),
            PairConfigV2("SOL-USDT", Decimal("0.125"), "SOL"),
            PairConfigV2("ETH-USDT", Decimal("0.125"), "ETH"),
            PairConfigV2("XRP-USDT", Decimal("0.125"), "XRP"),
            PairConfigV2("BONK-USDT", Decimal("0.125"), "BONK"),
        )
    )
    # Setengah spread, dalam basis poin. bid = mid * (1 - half_spread),
    # ask = mid * (1 + half_spread). Default v2: 5 bps/sisi
    # (diputuskan user 6 Des 02:35 WIB setelah tes banding: 5 bps ~15%
    # lebih cepat dari 6 bps, $42k/30 mnt -> ~$1.600/mnt).
    # PERINGATAN: maker fee VIP 1 = 0,08% = 8 bps, LEBIH BESAR dari
    # half-spread 3 bps. Jadi tiap fill maker secara fee saja sudah
    # "rugi" 5 bps sebelum spread capture. Itu DISENGAJA di v2: targetnya
    # volume (testnet, paper), bukan profit. Jangan nyalakan fee gate
    # (lihat ``fee_gate``) kalau targetnya volume.
    half_spread_bps: int = 5
    # Jeda antar siklus re-quote (detik).
    requote_interval_sec: float = 2.0
    # Re-quote hanya jika mid bergerak lebih dari ini (bps). 0 = selalu.
    requote_threshold_bps: int = 1
    # Dead-man switch: order live dibatalkan backend jika tidak di-refresh
    # dalam waktu ini (detik). Di-refresh tiap siklus.
    deadman_timeout_sec: int = 60
    # Dry-run: berapa siklus simulasi lalu berhenti (0 = jalan terus).
    dry_run_cycles: int = 3
    dry_run_interval_sec: float = 2.0
    # Equity simulasi untuk dry-run (semua USDT), karena dry-run tidak
    # punya credential untuk baca saldo. Bisa diubah via env.
    dry_run_equity_usd: Decimal = Decimal("3000")
    # Fee gate v1 (skip quote kalau maker fee >= setengah spread) MATI
    # secara default di v2, karena dengan half-spread 3 bps gate itu
    # akan memblokir SEMUA quote. Nyalakan hanya kalau mau mode hemat.
    fee_gate: bool = False
    # Interval log volume (detik) di mode live.
    volume_log_interval_sec: float = 60.0
    # Batas fill untuk tes (0 = tanpa batas). Bot berhenti setelah
    # jumlah fill (trade) ini tercapai, lalu cleanup + keluar.
    max_fills: int = 0
    # Batas volume USD per sesi (0 = tanpa batas). Bot berhenti setelah
    # volume kumulatif sesi ini tercapai, lalu cleanup + keluar.
    # Dipakai untuk sesi harian: target 25x equity per sesi.
    max_volume_usd: Decimal = Decimal("0")
    # Kelipatan equity sebagai target volume sesi (0 = mati). Kalau > 0
    # dan max_volume_usd tidak di-set, bot hitung sendiri saat start:
    # target = equity awal sesi x kelipatan ini. Sesi harian: 25
    # (4 sesi x 25x = 100x equity/hari).
    target_multiple: Decimal = Decimal("0")

    @property
    def weights(self) -> dict[str, Decimal]:
        return {p.symbol: p.weight for p in self.pairs}


def load_config() -> BotConfigV2:
    """Baca konfigurasi dari environment. Tidak menyentuh credential."""
    return BotConfigV2(
        live=_env_flag("POLYESTER_LIVE"),
        account_id=os.environ.get("POLYESTER_ACCOUNT_ID") or None,
        subaccount_id=os.environ.get("POLYESTER_SUBACCOUNT_ID") or None,
        half_spread_bps=_env_int("POLYESTER_V2_HALF_SPREAD_BPS", 5),
        requote_interval_sec=_env_float("POLYESTER_V2_REQUOTE_INTERVAL_SEC", 2.0),
        requote_threshold_bps=_env_int("POLYESTER_V2_REQUOTE_THRESHOLD_BPS", 1),
        deadman_timeout_sec=_env_int("POLYESTER_V2_DEADMAN_TIMEOUT_SEC", 60),
        dry_run_cycles=_env_int("POLYESTER_V2_DRY_RUN_CYCLES", 3),
        dry_run_interval_sec=_env_float("POLYESTER_V2_DRY_RUN_INTERVAL_SEC", 2.0),
        dry_run_equity_usd=Decimal(
            os.environ.get("POLYESTER_V2_DRY_RUN_EQUITY_USD", "3000").strip()
        ),
        fee_gate=_env_flag("POLYESTER_V2_FEE_GATE"),
        volume_log_interval_sec=_env_float(
            "POLYESTER_V2_VOLUME_LOG_INTERVAL_SEC", 60.0
        ),
        max_fills=_env_int("POLYESTER_V2_MAX_FILLS", 0),
        max_volume_usd=Decimal(
            os.environ.get("POLYESTER_V2_MAX_VOLUME_USD", "0").strip()
        ),
        target_multiple=Decimal(
            os.environ.get("POLYESTER_V2_TARGET_MULTIPLE", "0").strip()
        ),
    )
