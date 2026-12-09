"""Convert aset klaim idle Polyester ke USDT (limit sell spot, testnet).

Latar: bot v2 cuma trade 5 pair (BTC/SOL/ETH/XRP/BONK-USDT) dan
``equity_usd()`` mengabaikan aset tanpa mid — jadi aset klaim di luar
5 pair itu (AVAX, SHIB, ETC, WLD, BNB, USDC, ARB, DOGE, ...) idle dan
tidak masuk sizing bot. Script ini menjual aset-aset idle itu ke USDT
supaya masuk anggaran USDT bot (bid).

KEAMANAN — baca dulu:
- Default = DRY-RUN. Tidak ada order yang dikirim tanpa
  POLYESTER_LIVE=1 (env) + flag --live.
- Credential (Key ID + private key) HANYA dibaca dari environment
  variable, atau fallback file ``.bot-private-key`` (mode 600) di
  folder ini; tidak pernah ditulis ke file/log, dan tidak pernah
  dicetak. ``repr`` credential selalu "<redacted>".
- Script ini TIDAK PERNAH withdraw / transfer / swap / market order.
  Order yang dikirim hanya limit sell:
  * probe: limit sell kecil, post-only, harga 2x best ask (tidak akan
    fill), langsung di-cancel — untuk mengetes apakah policy key
    membolehkan pair itu;
  * convert: limit sell di harga best bid (post_only=False, jadi bisa
    fill langsung sebagai taker).
- HANYA aset idle yang di-convert: semua aset bersaldo KECUALI
  BTC/SOL/ETH/XRP/BONK (inventaris bot) dan USDT. Aset tanpa pair
  *-USDT di katalog dilewati dan dilaporkan.
- Testnet only. Jangan arahkan ke mainnet / dana asli.

Contoh:
    python convert_claim.py                     # dry-run
    python convert_claim.py --probe-only        # dry-run probe
    POLYESTER_LIVE=1 python convert_claim.py --live --probe-only
    POLYESTER_LIVE=1 python convert_claim.py --live
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from datetime import datetime, timezone

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT
from polyester.models import ClientOrderId

from pricing import ledger_to_decimal, ticks_to_decimal

log = logging.getLogger("polyester-convert")

CONVERT_PREFIX = "mm-convert-"
# Aset yang TIDAK BOLEH disentuh: inventaris bot + USDT.
PROTECTED = {"BTC", "SOL", "ETH", "XRP", "BONK", "USDT"}
DEFAULT_KEY_ID = "ak_KEY_ID_BOT_ANDA"
DEFAULT_ACCOUNT_ID = "ACCOUNT_ID_ANDA"
DEFAULT_SUBACCOUNT_ID = "SUBACCOUNT_ID_ANDA"
WAIT_AFTER_SELL_SEC = 30.0


def _sanitize_proxy_env() -> None:
    """Workaround sandbox/httpx: entri IPv6 berkurung di NO_PROXY membuat
    httpx gagal parse ("Invalid port"). Hanya buang entri berkurung;
    tidak menyentuh nilai proxy apa pun dan tidak mencetak apa pun."""
    for key in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(key)
        if raw:
            os.environ[key] = ",".join(p for p in raw.split(",") if "[" not in p)


@dataclass
class Credentials:
    """Credential API key. Sengaja tidak pernah tampil di log/repr."""

    api_key_id: str
    api_private_key: str

    def __repr__(self) -> str:  # noqa: D105 - redaksi disengaja
        return "Credentials(api_key_id='<redacted>', api_private_key='<redacted>')"


@dataclass
class PairRules:
    symbol: str
    symbol_id: int
    tick_size: Decimal
    step_size: Decimal
    min_qty_base: Decimal
    min_notional_quote: Decimal
    max_order_notional_quote: Decimal
    reference_price_scale: int


def snap_down(value: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        return value
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def snap_up(value: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        return value
    return (value / step).to_integral_value(rounding=ROUND_UP) * step


def load_credentials() -> Credentials:
    key_id = os.environ.get("POLYESTER_API_KEY_ID") or DEFAULT_KEY_ID
    secret = os.environ.get("POLYESTER_API_PRIVATE_KEY") or ""
    if not secret:
        key_file = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), ".bot-private-key"
        )
        with open(key_file, "r", encoding="utf-8") as fh:
            secret = fh.read().strip()
    if not secret:
        raise SystemExit("Private key tidak ditemukan (env / .bot-private-key).")
    return Credentials(api_key_id=key_id, api_private_key=secret)


class Converter:
    def __init__(self, live: bool) -> None:
        self.live = live
        self.client: AsyncPolyester | None = None
        self.rules: dict[str, PairRules] = {}
        self.started_at_ns = time.time_ns()
        self.last_error = ""

    async def build_client(self) -> AsyncPolyester:
        _sanitize_proxy_env()
        # Dry-run tetap autentikasi (saldo/book butuh auth) — yang
        # membedakan dry-run vs live hanyalah: dry-run TIDAK PERNAH
        # mengirim order (dijaga di create_order).
        creds = load_credentials()
        log.info(
            "%s: auth Ed25519 (Key ID tidak dicetak).",
            "Mode LIVE" if self.live else "DRY-RUN",
        )
        kwargs: dict = {
            "environment": POLYESTER_TESTNET_ENVIRONMENT,
            "api_key_id": creds.api_key_id,
            "api_private_key": creds.api_private_key,
            "default_account_id": os.environ.get("POLYESTER_ACCOUNT_ID")
            or DEFAULT_ACCOUNT_ID,
            "default_sub_account_id": os.environ.get("POLYESTER_SUBACCOUNT_ID")
            or DEFAULT_SUBACCOUNT_ID,
        }
        return AsyncPolyester(**kwargs)

    def _field(self, raw: dict, snake: str, camel: str):
        # Katalog mencampur snake_case dan camelCase antar field.
        if snake in raw:
            return raw[snake]
        return raw[camel]

    async def load_catalog(self) -> None:
        assert self.client is not None
        await self.client.wait_for_catalogs()
        catalog = self.client.catalogs.spot_config or {}
        pairs = {p.get("symbol"): p for p in catalog.get("pairs", [])}
        for symbol, raw in pairs.items():
            if not symbol or not str(symbol).endswith("-USDT"):
                continue
            try:
                self.rules[str(symbol)] = PairRules(
                    symbol=str(symbol),
                    symbol_id=int(self._field(raw, "symbol_id", "symbolId")),
                    tick_size=Decimal(str(self._field(raw, "tick_size", "tickSize"))),
                    step_size=Decimal(str(self._field(raw, "step_size", "stepSize"))),
                    min_qty_base=Decimal(
                        str(self._field(raw, "min_qty_base", "minQtyBase"))
                    ),
                    min_notional_quote=Decimal(
                        str(self._field(raw, "min_notional_quote", "minNotionalQuote"))
                    ),
                    max_order_notional_quote=Decimal(
                        str(
                            self._field(
                                raw,
                                "max_order_notional_quote",
                                "maxOrderNotionalQuote",
                            )
                        )
                    ),
                    reference_price_scale=int(
                        self._field(raw, "reference_price_scale", "referencePriceScale")
                    ),
                )
            except Exception:  # noqa: BLE001 - pair rusak dilewati, bukan fatal
                continue
        log.info("Katalog: %d pair *-USDT termuat.", len(self.rules))

    def _asset_map(self) -> dict[int, str]:
        out: dict[int, str] = {}
        catalog = self.client.catalogs.spot_config if self.client else {}
        for row in catalog.get("assets", []) or []:
            ledger_id = row.get("ledgerId") or row.get("ledger_id")
            symbol = row.get("asset")
            if ledger_id is not None and symbol:
                out[int(ledger_id)] = str(symbol)
        for symbol in ("BTC", "ETH", "SOL", "XRP", "BONK", "USDT"):
            ledger_id = self.client.catalogs.ledger_id_for_asset(symbol)
            if ledger_id is not None:
                out.setdefault(int(ledger_id), symbol)
        return out

    async def read_balances(self) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
        """Saldo trading + tersedia, per simbol aset."""
        assert self.client is not None
        asset_map = self._asset_map()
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

    async def best_bid_ask(self, symbol: str) -> tuple[Decimal, Decimal] | None:
        assert self.client is not None
        rules = self.rules[symbol]
        book = await self.client.orderbook.get(symbol=symbol, depth=1)
        if not book.available or not book.bids or not book.asks:
            return None
        scale = rules.reference_price_scale
        return (
            ticks_to_decimal(book.bids[0].price.ticks, scale),
            ticks_to_decimal(book.asks[0].price.ticks, scale),
        )

    async def create_order(
        self, symbol: str, qty: Decimal, price: Decimal, post_only: bool, tag: str
    ) -> str | None:
        assert self.client is not None
        client_order_id = f"{CONVERT_PREFIX}{symbol}-{tag}-{uuid.uuid4().hex[:8]}"
        if not self.live:
            log.info(
                "[DRY-RUN] %s SELL %s @ %s (post_only=%s, id=%s).",
                symbol, qty, price, post_only, client_order_id,
            )
            return client_order_id
        try:
            result = await self.client.orders.create(
                symbol=symbol,
                side="sell",
                order_type="limit",
                tif="gtc",
                qty=str(qty),
                price=str(price),
                post_only=post_only,
                client_order_id=client_order_id,
            )
            log.info(
                "Order %s SELL %s @ %s (status=%s, id=%s).",
                symbol, qty, price, getattr(result, "status", "?"), client_order_id,
            )
            return client_order_id
        except Exception as exc:  # noqa: BLE001 - laporkan, jangan retry buta
            self.last_error = str(exc)
            log.warning(
                "Order %s SELL gagal: %s: %s (qty=%s @ %s).",
                symbol, type(exc).__name__, str(exc)[:200], qty, price,
            )
            return None

    async def cancel_order(self, client_order_id: str) -> None:
        assert self.client is not None
        if not self.live:
            log.info("[DRY-RUN] Cancel %s.", client_order_id)
            return
        try:
            await self.client.orders.cancel(key=ClientOrderId(client_order_id))
            log.info("Cancel %s OK.", client_order_id)
        except Exception as exc:  # noqa: BLE001 - idempotent jika sudah terminal
            log.warning("Cancel %s gagal: %s.", client_order_id, type(exc).__name__)

    async def cancel_my_open_orders(self) -> None:
        """Batalkan hanya order convert milik script ini (prefix)."""
        assert self.client is not None
        try:
            result = await self.client.orders.list_open()
        except Exception as exc:  # noqa: BLE001
            log.warning("Baca open order gagal: %s.", type(exc).__name__)
            return
        for order in result.orders:
            cid = getattr(order, "client_order_id", None)
            if cid and str(cid).startswith(CONVERT_PREFIX):
                await self.cancel_order(str(cid))

    async def probe_pair(self, symbol: str) -> str:
        """Satu limit sell kecil jauh di atas pasar + cancel segera.

        Mengembalikan: 'ok' (policy membolehkan), 'blocked' (ditolak
        policy), 'error' (gagal karena alasan lain).
        """
        assert self.client is not None
        rules = self.rules[symbol]
        book = await self.best_bid_ask(symbol)
        if book is None:
            log.warning("%s: book kosong, probe dilewati.", symbol)
            return "error"
        _, best_ask = book
        probe_price = snap_up(best_ask * 2, rules.tick_size)
        # Qty probe harus lolos BOTH min qty DAN min notional ($5):
        # kalau cuma min qty, order ditolak validasi (bukan policy).
        need_qty = rules.min_notional_quote / probe_price
        probe_qty = snap_up(max(rules.min_qty_base, need_qty), rules.step_size)
        log.info(
            "Probe %s: SELL %s @ %s (2x ask, post-only, notional ~$%s), lalu cancel.",
            symbol, probe_qty, probe_price, f"{probe_qty * probe_price:,.2f}",
        )
        oid = await self.create_order(symbol, probe_qty, probe_price, True, "probe")
        if oid is None:
            msg = (self.last_error or "").lower()
            if any(k in msg for k in ("policy", "denied", "permission", "not allowed", "unauthorized", "forbidden")):
                return "blocked"
            return "error"
        # Di dry-run create_order hanya pura-pura; anggap ok.
        if not self.live:
            return "ok"
        await self.cancel_order(oid)
        return "ok"

    async def convert_one(
        self, asset: str, available_qty: Decimal
    ) -> dict[str, str]:
        """Jual seluruh saldo idle satu aset ke USDT di best bid.

        Satu percobaan + satu retry setelah re-read saldo. Mengembalikan
        ringkasan {asset, status, sold_qty, usdt_gained}.
        """
        symbol = f"{asset}-USDT"
        rules = self.rules[symbol]
        out = {"asset": asset, "status": "gagal", "sold_qty": "0", "usdt_gained": "0"}
        _, avail_now = await self.read_balances()
        qty = snap_down(avail_now.get(asset, Decimal(0)), rules.step_size)
        if qty < rules.min_qty_base:
            out["status"] = "dust-di-bawah-minimum"
            return out
        usdt_before = (await self.read_balances())[1].get("USDT", Decimal(0))
        for attempt in (1, 2):
            book = await self.best_bid_ask(symbol)
            if book is None:
                log.warning("%s: book kosong (percobaan %d).", symbol, attempt)
                break
            best_bid, _ = book
            price = snap_down(best_bid, rules.tick_size)
            if price <= 0 or qty * price < rules.min_notional_quote:
                out["status"] = "di-bawah-min-notional"
                break
            log.info(
                "%s: jual %s @ %s (percobaan %d, notional ~$%s).",
                symbol, qty, price, attempt, f"{qty * price:,.2f}",
            )
            oid = await self.create_order(symbol, qty, price, False, f"sell{attempt}")
            if oid is None:
                out["status"] = "order-ditolak"
                break
            if not self.live:
                out["status"] = "dry-run"
                out["sold_qty"] = str(qty)
                return out
            await asyncio.sleep(WAIT_AFTER_SELL_SEC)
            _, avail_after = await self.read_balances()
            remaining = avail_after.get(asset, Decimal(0))
            sold = qty - remaining if remaining < qty else Decimal(0)
            if sold > 0:
                out["sold_qty"] = str(Decimal(out["sold_qty"]) + sold)
            if remaining < rules.min_qty_base or (
                remaining * best_bid < rules.min_notional_quote
            ):
                out["status"] = "selesai"
                break
            # Sisa masih berarti: cancel order lama, coba sekali lagi.
            await self.cancel_my_open_orders()
            qty = snap_down(remaining, rules.step_size)
            if attempt == 2:
                out["status"] = "selesai-sebagian"
        if self.live:
            _, avail_end = await self.read_balances()
            usdt_after = avail_end.get("USDT", Decimal(0))
            out["usdt_gained"] = str(usdt_after - usdt_before)
        return out

    async def run(self, probe_only: bool) -> int:
        self.client = await self.build_client()
        async with self.client:
            return await self._run_inner(probe_only)

    async def _run_inner(self, probe_only: bool) -> int:
        try:
            await self.load_catalog()
            trading, available = await self.read_balances()
            usdt_before = available.get("USDT", Decimal(0))
            log.info("USDT sebelum: $%s.", f"{usdt_before:,.2f}")
            idle = {
                a: q
                for a, q in available.items()
                if a not in PROTECTED and q > 0
            }
            log.info(
                "Aset idle terdeteksi: %s.",
                ", ".join(f"{a}={q}" for a, q in sorted(idle.items())) or "-",
            )
            results: list[dict[str, str]] = []
            for asset in sorted(idle):
                symbol = f"{asset}-USDT"
                if symbol not in self.rules:
                    log.warning("%s: tidak ada pair %s di katalog, dilewati.", asset, symbol)
                    results.append({"asset": asset, "status": "tidak-ada-pair", "sold_qty": "0", "usdt_gained": "0"})
                    continue
                probe = await self.probe_pair(symbol)
                if probe != "ok":
                    log.warning("%s: probe %s, pair dilewati.", asset, probe)
                    results.append({"asset": asset, "status": f"probe-{probe}", "sold_qty": "0", "usdt_gained": "0"})
                    continue
                if probe_only:
                    results.append({"asset": asset, "status": "probe-ok", "sold_qty": "0", "usdt_gained": "0"})
                    continue
                results.append(await self.convert_one(asset, idle[asset]))
            if not probe_only and self.live:
                await self.cancel_my_open_orders()
            _, avail_end = await self.read_balances()
            usdt_after = avail_end.get("USDT", Decimal(0))
            log.info("=== RINGKASAN CONVERT ===")
            for r in results:
                log.info(
                    "%s: %s (terjual %s, USDT +$%s).",
                    r["asset"], r["status"], r["sold_qty"], r["usdt_gained"],
                )
            log.info(
                "USDT sebelum $%s -> sesudah $%s (delta $%s).",
                f"{usdt_before:,.2f}", f"{usdt_after:,.2f}",
                f"{usdt_after - usdt_before:,.2f}",
            )
            failed = [r for r in results if r["status"] not in ("selesai", "probe-ok", "dry-run")]
            return 1 if failed else 0
        finally:
            pass  # client ditutup oleh `async with` di run()


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Kirim order live (butuh POLYESTER_LIVE=1).")
    parser.add_argument("--probe-only", action="store_true", help="Hanya probe policy per pair, tanpa convert.")
    args = parser.parse_args()
    live = bool(os.environ.get("POLYESTER_LIVE") == "1" and args.live)
    if args.live and not live:
        raise SystemExit("Mode live butuh POLYESTER_LIVE=1 + flag --live.")
    converter = Converter(live=live)
    raise SystemExit(await converter.run(probe_only=args.probe_only))


if __name__ == "__main__":
    asyncio.run(main())
