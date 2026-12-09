"""Bot market maker Polyester Testnet v2 (agresif, volume farming).

File v1 (``bot.py``) TIDAK diubah; ini file baru yang berdiri sendiri
(mengimpor fungsi murni dari ``pricing.py`` dan konfigurasi dari
``config_v2.py``).

Strategi v2 — target VOLUME 100x equity/hari (testnet, paper):
- Sizing dinamis: tiap siklus baca saldo, hitung total equity USD
  (USDT + tiap base asset dinilai mid), lalu alokasi 50% ke BTC-USDT
  dan 12,5% ke masing-masing SOL/ETH/XRP/BONK-USDT.
- Pakai semua dana: quote per sisi = alokasi penuh pair itu, dibatasi
  hanya saldo tersedia + max notional katalog. Tanpa batas max order
  $100 dan tanpa batas inventory seperti v1.
- Agresif: half-spread 3 bps/sisi, requote tiap 2 detik, threshold 1 bp.
- Quote satu sisi diizinkan: pair yang hanya pegang USDT pasang bid
  saja, yang hanya pegang base pasang ask saja (perbaikan cold-start v1).
- Compound: hasil fill langsung dipakai quote berikutnya karena saldo
  dibaca ulang tiap siklus.
- Volume dihitung dari FILL RIIL (``trades.list`` sejak bot mulai),
  bukan dari order yang dipasang: order yang dicancel TIDAK kehitung,
  sesuai aturan VIP (settled spot volume).

KEAMANAN — baca dulu:
- Default = DRY-RUN. Tidak ada order yang dikirim sampai POLYESTER_LIVE=1.
- Credential (Key ID + private key) HANYA dibaca dari environment
  variable di mode live, atau fallback file ``.bot-private-key``
  (mode 600) di folder ini; tidak pernah ditulis ke file/log, dan
  tidak pernah dicetak. ``repr`` credential selalu "<redacted>".
- Bot ini TIDAK PERNAH withdraw / transfer / market order / swap.
  Order yang dikirim hanya limit post-only.
- Fee gate v1 MATI di v2 secara default: maker fee VIP 1 (0,08% =
  8 bps) lebih besar dari half-spread 3 bps, jadi gate itu akan
  memblokir semua quote. Di testnet ini disengaja: targetnya volume,
  bukan profit. Nyalakan via POLYESTER_V2_FEE_GATE=1 kalau mau hemat.
- Testnet only. Jangan arahkan ke mainnet / dana asli.

Jalankan dry-run:
    python bot_v2.py
Aktifkan live (hanya setelah Key ID + private key + policy dicek):
    POLYESTER_LIVE=1 POLYESTER_API_KEY_ID=ak_... \\
      POLYESTER_API_PRIVATE_KEY=... POLYESTER_ACCOUNT_ID=... \\
      POLYESTER_SUBACCOUNT_ID=... python bot_v2.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timezone

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT
from polyester.models import ClientOrderId

from config_v2 import BotConfigV2, PairConfigV2, allocate_equity, load_config
from pricing import (
    compute_quotes,
    ledger_to_decimal,
    mid_moved_bps,
    mid_price,
    qty_for_notional,
    ticks_to_decimal,
)

log = logging.getLogger("polyester-mm-v2")

BOT_PREFIX = "mm-v2-"
MAX_CONSECUTIVE_ERRORS = 5
BOOK_STALE_SEC = 30.0
RATE_LIMIT_BACKOFF_SEC = 10.0


def _sanitize_proxy_env() -> None:
    """Workaround sandbox/httpx: entri IPv6 berkurung di NO_PROXY membuat
    httpx gagal parse ("Invalid port"). Hanya buang entri berkurung;
    tidak menyentuh nilai proxy apa pun dan tidak mencetak apa pun."""
    for key in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(key)
        if raw:
            os.environ[key] = ",".join(p for p in raw.split(",") if "[" not in p)


def equity_usd(
    trading_balances: dict[str, Decimal], mids: dict[str, Decimal]
) -> Decimal:
    """Total equity USD dari saldo trading. Fungsi murni (Decimal).

    ``trading_balances``: asset -> jumlah di bucket Trading.
    ``mids``: symbol pair ("BTC-USDT") -> mid price. USDT dinilai 1:1,
    base asset dinilai mid pair-nya. Aset tanpa mid diabaikan (nilai 0).
    """
    total = Decimal(0)
    for asset, amount in trading_balances.items():
        if amount == 0:
            continue
        if asset == "USDT":
            total += amount
        elif f"{asset}-USDT" in mids:
            total += amount * mids[f"{asset}-USDT"]
    return total


def side_qty(
    target_notional_usd: Decimal,
    price: Decimal,
    available_funds_usd: Decimal,
    tick_step: Decimal,
    min_qty_base: Decimal,
    min_notional_quote: Decimal,
    max_notional_quote: Decimal,
) -> Decimal | None:
    """Qty untuk satu sisi quote. Fungsi murni (Decimal).

    Notional yang dipakai = min(target alokasi, dana tersedia sisi itu,
    max notional katalog). Mengembalikan None kalau di bawah minimum pair.
    """
    notional = min(
        target_notional_usd, available_funds_usd, max_notional_quote
    )
    return qty_for_notional(
        notional, price, tick_step, min_qty_base, min_notional_quote
    )


@dataclass
class Credentials:
    """Credential API key. Sengaja tidak pernah tampil di log/repr."""

    api_key_id: str
    api_private_key: str

    def __repr__(self) -> str:  # noqa: D105 - redaksi disengaja
        return "Credentials(api_key_id='<redacted>', api_private_key='<redacted>')"


@dataclass
class PairRules:
    """Aturan pair dari katalog backend (bukan asumsi)."""

    symbol: str
    symbol_id: int
    tick_size: Decimal
    step_size: Decimal
    min_qty_base: Decimal
    min_notional_quote: Decimal
    reference_price_scale: int
    max_order_notional_quote: Decimal
    base_asset: str
    quote_asset: str


class MarketMakerV2:
    def __init__(self, config: BotConfigV2) -> None:
        self.config = config
        self.stop = asyncio.Event()
        self.client: AsyncPolyester | None = None
        self.rules: dict[str, PairRules] = {}
        self.fee_rates: dict[str, dict] = {}
        self.last_mid: dict[str, Decimal] = {}
        self.live_order_ids: dict[str, set[str]] = {}
        self.consecutive_errors = 0
        # Volume tracking (fill riil, live saja).
        self.started_at_ns: int = 0
        self.started_at_wall: float = 0.0
        self.equity_at_start: Decimal | None = None
        self.seen_match_ids: set[str] = set()
        self.volume_by_pair: dict[str, Decimal] = {}
        self.last_volume_log: float = 0.0

    # -- setup ---------------------------------------------------------
    def load_credentials(self) -> Credentials:
        """Baca credential dari environment, hanya untuk mode live.

        Nilai tidak pernah dicetak / ditulis ke mana pun. Pesan error
        hanya menyebut NAMA variable yang hilang, bukan nilainya.
        """
        key_id = os.environ.get("POLYESTER_API_KEY_ID")
        private_key = os.environ.get("POLYESTER_API_PRIVATE_KEY")
        if not private_key:
            # Jalur BYOK: private key dibaca dari file mode 600 di folder
            # bot ini, tidak pernah lewat chat / environment yang ter-log.
            here = os.path.dirname(os.path.abspath(__file__))
            candidate = os.path.join(here, ".bot-private-key")
            if os.path.exists(candidate):
                with open(candidate, encoding="utf-8") as fh:
                    private_key = fh.read().strip()
        missing = [
            name
            for name, value in (
                ("POLYESTER_API_KEY_ID", key_id),
                ("POLYESTER_API_PRIVATE_KEY", private_key),
            )
            if not value
        ]
        if missing:
            raise SystemExit(
                "Mode live butuh credential di environment: "
                + ", ".join(missing)
                + ". Jangan tulis credential di file/chat."
            )
        assert key_id is not None and private_key is not None
        return Credentials(api_key_id=key_id, api_private_key=private_key)

    async def build_client(self) -> AsyncPolyester:
        _sanitize_proxy_env()
        if not self.config.live:
            log.info("DRY-RUN: client tanpa credential (data pasar publik saja).")
            return AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT)
        creds = self.load_credentials()
        log.info("Mode LIVE: auth Ed25519 via environment (Key ID tidak dicetak).")
        kwargs: dict = {
            "environment": POLYESTER_TESTNET_ENVIRONMENT,
            "api_key_id": creds.api_key_id,
            "api_private_key": creds.api_private_key,
        }
        if self.config.account_id:
            kwargs["default_account_id"] = self.config.account_id
        if self.config.subaccount_id:
            kwargs["default_sub_account_id"] = self.config.subaccount_id
        return AsyncPolyester(**kwargs)

    def _asset_map(self) -> dict[int, str]:
        """ledgerId -> simbol aset, dari katalog spot_config."""
        out: dict[int, str] = {}
        catalog = self.client.catalogs.spot_config if self.client else {}
        for row in catalog.get("assets", []) or []:
            ledger_id = row.get("ledgerId") or row.get("ledger_id")
            symbol = row.get("asset")
            if ledger_id is not None and symbol:
                out[int(ledger_id)] = str(symbol)
        return out

    async def load_pair_rules(self) -> None:
        """Gate startup: katalog harus siap sebelum quote apa pun."""
        assert self.client is not None
        await self.client.wait_for_catalogs()
        catalog = self.client.catalogs.spot_config or {}
        pairs = {p.get("symbol"): p for p in catalog.get("pairs", [])}

        def _field(raw: dict, snake: str, camel: str):
            # Katalog mencampur snake_case dan camelCase antar field.
            if snake in raw:
                return raw[snake]
            return raw[camel]

        for pair in self.config.pairs:
            raw = pairs.get(pair.symbol)
            if not raw:
                raise SystemExit(f"Katalog tidak punya pair {pair.symbol}.")
            self.rules[pair.symbol] = PairRules(
                symbol=pair.symbol,
                symbol_id=int(_field(raw, "symbol_id", "symbolId")),
                tick_size=Decimal(str(_field(raw, "tick_size", "tickSize"))),
                step_size=Decimal(str(_field(raw, "step_size", "stepSize"))),
                min_qty_base=Decimal(str(_field(raw, "min_qty_base", "minQtyBase"))),
                min_notional_quote=Decimal(
                    str(_field(raw, "min_notional_quote", "minNotionalQuote"))
                ),
                reference_price_scale=int(
                    _field(raw, "reference_price_scale", "referencePriceScale")
                ),
                max_order_notional_quote=Decimal(
                    str(
                        _field(
                            raw,
                            "max_order_notional_quote",
                            "maxOrderNotionalQuote",
                        )
                    )
                ),
                base_asset=str(_field(raw, "base_asset", "baseAsset")),
                quote_asset=str(_field(raw, "quote_asset", "quoteAsset")),
            )
            rules = self.rules[pair.symbol]
            log.info(
                "Pair %s: tick=%s step=%s min_notional=%s max_notional=%s",
                pair.symbol,
                rules.tick_size,
                rules.step_size,
                rules.min_notional_quote,
                rules.max_order_notional_quote,
            )

    async def load_fee_rates(self) -> None:
        """Baca fee rate dari API (live saja). Jangan hardcode fee."""
        assert self.client is not None
        try:
            result = await self.client.fees.get_spot_fee_rates()
        except Exception as exc:  # noqa: BLE001 - fee bukan gate fatal di v2
            log.warning("Gagal baca fee rate (%s), lanjut tanpa fee gate.", type(exc).__name__)
            return
        for row in result.fee_rates:
            if row.symbol in self.rules:
                self.fee_rates[row.symbol] = {
                    "maker": Decimal(row.maker_fee_rate_percent),
                    "taker": Decimal(row.taker_fee_rate_percent),
                    "vip_tier": row.vip_tier,
                }
                log.info(
                    "Fee %s: maker=%s%% taker=%s%% VIP=%s",
                    row.symbol,
                    row.maker_fee_rate_percent,
                    row.taker_fee_rate_percent,
                    row.vip_tier,
                )

    # -- market data ---------------------------------------------------
    async def fetch_mid(self, symbol: str) -> Decimal | None:
        """Mid dari order book. None kalau book tidak bisa dipakai."""
        assert self.client is not None
        book = await self.client.orderbook.get(symbol=symbol, depth=5)
        if not book.available:
            log.warning("%s: book belum available, lewati siklus.", symbol)
            return None
        if not book.bids or not book.asks:
            log.warning("%s: book kosong satu sisi, lewati siklus.", symbol)
            return None
        if book.ts is not None:
            age = (datetime.now(timezone.utc) - book.ts).total_seconds()
            if age > BOOK_STALE_SEC:
                log.warning("%s: book stale (%.0fs), lewati siklus.", symbol, age)
                return None
        rules = self.rules[symbol]
        best_bid = ticks_to_decimal(
            book.bids[0].price.ticks, rules.reference_price_scale
        )
        best_ask = ticks_to_decimal(
            book.asks[0].price.ticks, rules.reference_price_scale
        )
        try:
            return mid_price(best_bid, best_ask)
        except ValueError as exc:
            log.warning("%s: book tidak valid (%s), lewati siklus.", symbol, exc)
            return None

    def fee_allows_quote(self, pair: PairConfigV2) -> bool:
        """Fee gate v1 — MATI di v2 kecuali POLYESTER_V2_FEE_GATE=1.

        Dengan half-spread 3 bps dan maker fee VIP 1 8 bps, gate ini
        akan memblokir semua quote, jadi default-nya tidak dipakai.
        """
        if not self.config.fee_gate:
            return True
        rates = self.fee_rates.get(pair.symbol)
        if rates is None:
            return True
        maker_fee = rates["maker"]
        half_spread_pct = Decimal(self.config.half_spread_bps) / Decimal(100)
        if maker_fee >= half_spread_pct:
            log.warning(
                "%s: maker fee %s%% >= setengah spread %s%%, quote dilewati.",
                pair.symbol,
                maker_fee,
                half_spread_pct,
            )
            return False
        return True

    # -- balances & equity ----------------------------------------------
    async def read_balances(self) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
        """Saldo trading + saldo tersedia, per simbol aset.

        Mengembalikan (trading, available). None-safe: pair yang saldonya
        tidak terbaca dilewati siklus itu, jangan quote buta.
        """
        assert self.client is not None
        asset_map = self._asset_map()
        # Fallback kalau katalog aset belum termuat: id yang kita kenal.
        for symbol in ("BTC", "ETH", "SOL", "XRP", "BONK", "USDT"):
            ledger_id = self.client.catalogs.ledger_id_for_asset(symbol)
            if ledger_id is not None:
                asset_map.setdefault(int(ledger_id), symbol)
        result = await self.client.balances.list()
        trading: dict[str, Decimal] = {}
        available: dict[str, Decimal] = {}
        for row in result.balances:
            symbol = asset_map.get(int(row.asset_id))
            if symbol is None:
                continue
            trading[symbol] = ledger_to_decimal(row.trading)
            available[symbol] = ledger_to_decimal(row.available)
        return trading, available

    # -- volume tracking (fill riil) ------------------------------------
    def _trade_notional(self, trade) -> Decimal:
        """Notional USD satu fill: price * qty. 0 kalau tidak bisa dibaca."""
        try:
            price = trade.price.as_decimal()
            scale = None
            if self.client is not None:
                scale = self.client.catalogs.base_quantity_scale_for_symbol(
                    self._symbol_for_id(trade.symbol_id)
                )
            qty = trade.qty.as_decimal(scale) if scale is not None else Decimal(trade.qty.scaled) / Decimal(10) ** int(trade.qty.scale or 0)
            return price * qty
        except Exception:  # noqa: BLE001 - satu fill rusak jangan matikan log
            return Decimal(0)

    def _symbol_for_id(self, symbol_id: int) -> str:
        for symbol, rules in self.rules.items():
            if rules.symbol_id == symbol_id:
                return symbol
        return ""

    async def poll_fills(self) -> None:
        """Tarik fill baru sejak bot mulai, tambah ke volume kumulatif.

        Deduplikasi pakai match_id: fill yang sama tidak dihitung 2x.
        Hanya fill SETTLED yang muncul di trades.list, sesuai aturan VIP.
        """
        assert self.client is not None
        if not self.started_at_ns:
            return
        page_token = None
        pages = 0
        while pages < 5:
            pages += 1
            try:
                result = await self.client.trades.list(
                    start_ts_ns=self.started_at_ns,
                    limit=100,
                    page_token=page_token,
                )
            except Exception as exc:  # noqa: BLE001 - volume log bukan fatal
                log.warning("Gagal baca fills (%s).", type(exc).__name__)
                return
            for trade in result.trades:
                match_id = str(getattr(trade, "match_id", ""))
                if not match_id or match_id in self.seen_match_ids:
                    continue
                self.seen_match_ids.add(match_id)
                symbol = self._symbol_for_id(int(trade.symbol_id))
                notional = self._trade_notional(trade)
                if symbol and notional > 0:
                    self.volume_by_pair[symbol] = (
                        self.volume_by_pair.get(symbol, Decimal(0)) + notional
                    )
            page_token = getattr(result, "next_page_token", None)
            if not page_token:
                break

    def log_volume(self, equity_now: Decimal) -> None:
        """Log volume kumulatif + proyeksi harian (tiap ~60 detik, live)."""
        elapsed = max(time.time() - self.started_at_wall, 1.0)
        total = sum(self.volume_by_pair.values(), Decimal(0))
        projected = total * Decimal(86400) / Decimal(str(elapsed))
        target = (
            Decimal(100) * self.equity_at_start
            if self.equity_at_start is not None
            else Decimal(0)
        )
        per_pair = ", ".join(
            f"{s}=${v:,.0f}" for s, v in sorted(self.volume_by_pair.items())
        )
        log.info(
            "VOLUME %.0fs: total=$%s (%s) | equity=$%s | proyeksi/hari=$%s | target 100x=$%s",
            elapsed,
            f"{total:,.2f}",
            per_pair or "-",
            f"{equity_now:,.2f}",
            f"{projected:,.2f}",
            f"{target:,.2f}",
        )

    # -- live: reconciliation -------------------------------------------
    async def reconcile(self) -> set[str]:
        """Baca open order, kembalikan client order ID milik bot ini saja."""
        assert self.client is not None
        result = await self.client.orders.list_open()
        owned = set()
        for order in result.orders:
            client_order_id = getattr(order, "client_order_id", None)
            if client_order_id and str(client_order_id).startswith(BOT_PREFIX):
                owned.add(str(client_order_id))
        return owned

    async def cancel_owned_orders(self, owned: set[str]) -> None:
        """Batalkan hanya order milik bot (targeted). Bukan cancel-all."""
        assert self.client is not None
        for client_order_id in sorted(owned):
            try:
                await self.client.orders.cancel(
                    key=ClientOrderId(client_order_id)
                )
                log.info("Batalkan %s.", client_order_id)
            except Exception as exc:  # noqa: BLE001 - idempotent jika sudah terminal
                log.warning(
                    "Batalkan %s gagal: %s.", client_order_id, type(exc).__name__
                )

    async def arm_deadman_switch(self) -> None:
        """Refresh dead-man switch: backend batalkan order kalau bot mati."""
        assert self.client is not None
        try:
            await self.client.orders.cancel_all_after(
                timeout_sec=self.config.deadman_timeout_sec,
                request_id=f"dms-v2-{uuid.uuid4().hex[:12]}",
            )
        except Exception as exc:  # noqa: BLE001 - jangan crash loop
            log.warning("Dead-man switch gagal di-refresh: %s.", type(exc).__name__)

    async def place_side(
        self,
        pair: PairConfigV2,
        side: str,
        price: Decimal,
        qty: Decimal,
        run_id: str,
    ) -> str | None:
        """Pasang 1 order limit post-only. Mengembalikan client order ID."""
        assert self.client is not None
        rules = self.rules[pair.symbol]
        notional = qty * price
        if notional > rules.max_order_notional_quote:
            log.warning("%s: notional melebihi batas pair, quote dilewati.", pair.symbol)
            return None
        client_order_id = f"{BOT_PREFIX}{pair.symbol}-{side}-{run_id}"
        try:
            result = await self.client.orders.create(
                symbol=pair.symbol,
                side=side,
                order_type="limit",
                tif="gtc",
                qty=str(qty),
                price=str(price),
                post_only=True,
                client_order_id=client_order_id,
            )
            log.info(
                "Order %s %s %s @ %s (status=%s).",
                pair.symbol, side, qty, price,
                getattr(result, "status", "?"),
            )
            self.live_order_ids.setdefault(pair.symbol, set()).add(client_order_id)
            return client_order_id
        except Exception as exc:  # noqa: BLE001 - jangan retry tanpa ubah input
            log.warning(
                "Order %s %s gagal: %s: %s (qty=%s @ %s, notional~$%s).",
                pair.symbol, side, type(exc).__name__,
                str(exc)[:200], qty, price, f"{qty * price:,.2f}",
            )
            return None

    # -- main loop -------------------------------------------------------
    async def quote_cycle(self, mids: dict[str, Decimal], trading: dict[str, Decimal], available: dict[str, Decimal]) -> None:
        """Satu siklus quote semua pair dari mid + saldo saat itu.

        FIX SIZING (opsi A, 6 Des 13:14 WIB — sesi 1: buy BTC gagal
        224/249 'Insufficient funds', volume BTC cuma 8,5% padahal
        alokasi 50%): dulu tiap pair sizing buy dari snapshot saldo awal
        siklus yang sama, seolah tiap pair punya SELURUH USDT bebas
        untuk dirinya sendiri. Sekarang: (1) semua order lama pair
        yang akan di-quote dibatalkan DULU, (2) saldo dibaca ulang
        sekali setelah cancel, (3) semua buy satu siklus berbagi satu
        anggaran USDT yang dikurangi tiap buy berhasil dipasang.
        """
        allocations = allocate_equity(
            equity_usd(trading, mids), self.config.weights
        )
        run_id = uuid.uuid4().hex[:12]
        # Pair mana yang perlu re-quote di siklus ini (mid bergerak
        # melewati threshold; sisanya biarkan quote lama).
        to_quote = []
        for pair in self.config.pairs:
            mid = mids.get(pair.symbol)
            if mid is None:
                continue
            last = self.last_mid.get(pair.symbol)
            if (
                last is not None
                and self.config.requote_threshold_bps > 0
                and mid_moved_bps(last, mid)
                < Decimal(self.config.requote_threshold_bps)
            ):
                continue
            self.last_mid[pair.symbol] = mid
            to_quote.append(pair)
        if self.config.live and to_quote:
            # Fase 1 — CANCEL-REPLACE: batalkan dulu semua order lama
            # pair yang akan di-quote, supaya USDT yang ter-reserve
            # order lama bebas lagi sebelum sizing baru dihitung.
            for pair in to_quote:
                existing = set(self.live_order_ids.get(pair.symbol, set()))
                if existing:
                    await self.cancel_owned_orders(existing)
                    self.live_order_ids[pair.symbol] = set()
            # Fase 2 — baca ulang saldo setelah cancel. Snapshot awal
            # siklus sudah basi: cancel membebaskan USDT, dan order
            # yang terisi di siklus sebelumnya mengubah saldo.
            try:
                _trading, available = await self.read_balances()
            except Exception as exc:  # noqa: BLE001 - fallback snapshot
                log.warning(
                    "Baca ulang saldo gagal: %s, pakai snapshot awal siklus.",
                    type(exc).__name__,
                )
        # Anggaran USDT bersama untuk semua buy di siklus ini. Tiap buy
        # yang berhasil dipasang mengurangi anggaran, jadi total buy
        # satu siklus tidak pernah melebihi USDT yang benar-benar bebas.
        # Haircut 2%: server menolak buy yang notionalnya nyaris sama
        # dengan USDT bebas (probe 6 Des 13:20 WIB: buy $859 = 99%
        # DITERIMA, buy bot ~100% GAGAL) — sisakan margin untuk
        # pergerakan mid + fee.
        usdt_budget = available.get("USDT", Decimal(0)) * Decimal("0.98")
        if self.config.live:
            log.info(
                "Siklus USDT: bebas $%s -> anggaran $%s.",
                f"{available.get('USDT', Decimal(0)):,.2f}",
                f"{usdt_budget:,.2f}",
            )
        for pair in to_quote:
            mid = mids[pair.symbol]
            rules = self.rules[pair.symbol]
            bid, ask = compute_quotes(mid, self.config.half_spread_bps, rules.tick_size)
            target = allocations[pair.symbol]
            if not self.config.live:
                # Dry-run: rencanakan dari saldo simulasi, order TIDAK dikirim.
                bid_qty = side_qty(
                    target, bid, available.get("USDT", Decimal(0)),
                    rules.step_size, rules.min_qty_base,
                    rules.min_notional_quote, rules.max_order_notional_quote,
                )
                ask_qty = side_qty(
                    target, ask,
                    available.get(pair.base_asset, Decimal(0)) * ask,
                    rules.step_size, rules.min_qty_base,
                    rules.min_notional_quote, rules.max_order_notional_quote,
                )
                log.info(
                    "[DRY-RUN] %s mid=%s alokasi=$%s bid=%s qty=%s | ask=%s qty=%s | order TIDAK dikirim.",
                    pair.symbol, mid, f"{target:,.2f}", bid, bid_qty, ask, ask_qty,
                )
                continue
            if not self.fee_allows_quote(pair):
                continue
            # Live: quote satu sisi diizinkan (cold-start v2). Bid
            # dibatasi anggaran USDT sisa siklus ini, bukan snapshot.
            bid_qty = side_qty(
                target, bid, usdt_budget,
                rules.step_size, rules.min_qty_base,
                rules.min_notional_quote, rules.max_order_notional_quote,
            )
            if bid_qty is not None:
                placed = await self.place_side(pair, "buy", bid, bid_qty, run_id)
                if placed is not None:
                    usdt_budget -= bid_qty * bid
                    if usdt_budget < 0:
                        usdt_budget = Decimal(0)
            ask_qty = side_qty(
                target, ask,
                available.get(pair.base_asset, Decimal(0)) * ask,
                rules.step_size, rules.min_qty_base,
                rules.min_notional_quote, rules.max_order_notional_quote,
            )
            if ask_qty is not None:
                await self.place_side(pair, "sell", ask, ask_qty, run_id)
            if bid_qty is None and ask_qty is None:
                log.warning(
                    "%s: kedua sisi di bawah minimum / saldo 0, quote dilewati.",
                    pair.symbol,
                )

    async def run(self) -> None:
        self.client = await self.build_client()
        assert self.client is not None
        try:
            async with self.client:
                await self.load_pair_rules()
                if self.config.live:
                    await self.load_fee_rates()
                    self.started_at_ns = time.time_ns()
                    self.started_at_wall = time.time()
                    self.last_volume_log = self.started_at_wall
                mode = "LIVE" if self.config.live else "DRY-RUN"
                log.info(
                    "Bot v2 jalan (%s). Pair: %s. Half-spread %d bps, requote %.0fs, threshold %d bp.",
                    mode,
                    ", ".join(
                        f"{p.symbol} {p.weight * 100:.1f}%" for p in self.config.pairs
                    ),
                    self.config.half_spread_bps,
                    self.config.requote_interval_sec,
                    self.config.requote_threshold_bps,
                )
                cycle = 0
                while not self.stop.is_set():
                    cycle += 1
                    try:
                        # 1. Mid semua pair (publik, jalan di dry-run juga).
                        mids: dict[str, Decimal] = {}
                        for pair in self.config.pairs:
                            mid = await self.fetch_mid(pair.symbol)
                            if mid is not None:
                                mids[pair.symbol] = mid
                        if not mids:
                            log.warning("Tidak ada mid yang terbaca, lewati siklus.")
                            raise RuntimeError("no mids")
                        # 2. Saldo: live dari API, dry-run dari simulasi.
                        if self.config.live:
                            trading, available = await self.read_balances()
                        else:
                            trading = {"USDT": self.config.dry_run_equity_usd}
                            available = {"USDT": self.config.dry_run_equity_usd}
                        equity_now = equity_usd(trading, mids)
                        if self.config.live and self.equity_at_start is None:
                            self.equity_at_start = equity_now
                            log.info(
                                "Equity awal $%s -> target volume 100x = $%s/hari.",
                                f"{equity_now:,.2f}",
                                f"{equity_now * 100:,.2f}",
                            )
                            if (
                                self.config.target_multiple > 0
                                and self.config.max_volume_usd == 0
                            ):
                                # BotConfigV2 frozen=True: assignment langsung
                                # raise FrozenInstanceError (bug sesi 1, 6 Des
                                # 07:11 WIB) -> pakai object.__setattr__.
                                object.__setattr__(
                                    self.config,
                                    "max_volume_usd",
                                    equity_now * self.config.target_multiple,
                                )
                                log.info(
                                    "Target volume sesi: %sx equity = $%s.",
                                    self.config.target_multiple,
                                    f"{self.config.max_volume_usd:,.2f}",
                                )
                        log.info(
                            "Siklus %d: equity=$%s | %s",
                            cycle,
                            f"{equity_now:,.2f}",
                            ", ".join(
                                f"{s} mid={m}" for s, m in sorted(mids.items())
                            ),
                        )
                        # 3. Rekonsiliasi + dead-man (live saja, sebelum quote).
                        if self.config.live:
                            owned = await self.reconcile()
                            stale = owned - set().union(
                                *self.live_order_ids.values()
                            ) if self.live_order_ids else owned
                            if stale:
                                await self.cancel_owned_orders(stale)
                            await self.arm_deadman_switch()
                        # 4. Quote semua pair.
                        await self.quote_cycle(mids, trading, available)
                        # 5. Volume log (live, tiap ~60 detik).
                        if self.config.live:
                            await self.poll_fills()
                            now = time.time()
                            if now - self.last_volume_log >= self.config.volume_log_interval_sec:
                                self.last_volume_log = now
                                self.log_volume(equity_now)
                            if (
                                self.config.max_fills > 0
                                and len(self.seen_match_ids) >= self.config.max_fills
                            ):
                                total = sum(self.volume_by_pair.values(), Decimal(0))
                                log.info(
                                    "Batas fill tercapai: %d fills, volume total $%s. Berhenti.",
                                    len(self.seen_match_ids),
                                    f"{total:,.2f}",
                                )
                                self.stop.set()
                            total_vol = sum(self.volume_by_pair.values(), Decimal(0))
                            if (
                                self.config.max_volume_usd > 0
                                and total_vol >= self.config.max_volume_usd
                            ):
                                log.info(
                                    "Target volume sesi tercapai: $%s (%d fills). Berhenti.",
                                    f"{total_vol:,.2f}",
                                    len(self.seen_match_ids),
                                )
                                self.stop.set()
                        self.consecutive_errors = 0
                    except Exception as exc:  # noqa: BLE001 - tahan loop
                        self.consecutive_errors += 1
                        name = type(exc).__name__
                        if "RateLimit" in name or "429" in name:
                            log.warning("Rate limit, backoff %ss.", RATE_LIMIT_BACKOFF_SEC)
                            await asyncio.sleep(RATE_LIMIT_BACKOFF_SEC)
                        else:
                            log.warning("Siklus gagal: %s.", name)
                        if self.consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                            log.error("Terlalu banyak error beruntun, berhenti.")
                            self.stop.set()
                    if not self.config.live and cycle >= self.config.dry_run_cycles:
                        log.info(
                            "DRY-RUN selesai (%d siklus, 0 order dikirim).", cycle
                        )
                        break
                    interval = (
                        self.config.dry_run_interval_sec
                        if not self.config.live
                        else self.config.requote_interval_sec
                    )
                    try:
                        await asyncio.wait_for(self.stop.wait(), timeout=interval)
                    except TimeoutError:
                        pass
                # Cleanup di dalam konteks client yang masih terbuka.
                if self.config.live:
                    await self.shutdown_cleanup()
        finally:
            self.client = None

    async def shutdown_cleanup(self) -> None:
        """Batalkan hanya order milik bot, konfirmasi, lalu tutup.

        Dipanggil saat client masih terbuka (di dalam ``async with``).
        Dead-man switch sengaja dibiarkan aktif sebagai jaring pengaman
        kalau ada order yang tidak terkonfirmasi batal.
        """
        assert self.client is not None
        log.info("Shutdown: membersihkan order milik bot...")
        try:
            owned = await self.reconcile()
            if owned:
                await self.cancel_owned_orders(owned)
                remaining = await self.reconcile()
                if remaining:
                    log.warning(
                        "%d order belum terkonfirmasi batal; "
                        "dead-man switch tetap aktif.",
                        len(remaining),
                    )
        except Exception as exc:  # noqa: BLE001 - laporkan, jangan sembunyikan
            log.warning("Cleanup shutdown gagal: %s.", type(exc).__name__)
        log.info("Shutdown selesai. Dead-man switch tetap aktif sebagai pengaman.")


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = load_config()
    bot = MarketMakerV2(config)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, bot.stop.set)
        except NotImplementedError:
            pass
    try:
        await bot.run()
    except KeyboardInterrupt:
        # SIGINT normalnya ditangkap handler di atas (stop event) sehingga
        # cleanup jalan di dalam run(). Kalau sampai ke sini, client sudah
        # tertutup; dead-man switch yang sudah di-arm adalah pengamannya.
        log.warning("Berhenti paksa (KeyboardInterrupt). Periksa order via list_open.")
    # SystemExit dari validasi config (mis. credential hilang) dibiarkan
    # naik apa adanya; pesannya ditangani di __main__ tanpa traceback.


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except SystemExit as exc:
        # Kode keluar dari validasi: tampilkan pesan sekali saja, tanpa
        # traceback dan tanpa mengulang pesan (jangan raise lagi).
        message = str(exc)
        if message:
            print(f"Berhenti: {message}", file=sys.stderr)
        sys.exit(exc.code if isinstance(exc.code, int) else 1)
