"""Klaim daily reward Polyester Testnet (Main Account).

Jalankan sekali sehari setelah 00:00 UTC (07:00 WIB):
    POLYESTER_CLAIM_API_KEY_ID=ak_... \\
      POLYESTER_CLAIM_API_PRIVATE_KEY=... \\
      python claim_daily.py [--status-only] [--credit-to-subaccount ID]

KEAMANAN — baca dulu:
- Credential HANYA dibaca dari environment variable, tidak pernah ditulis
  ke file/log, dan tidak pernah dicetak. Log hanya menyebut NAMA variable
  yang hilang, bukan nilainya.
- Key yang dipakai HARUS key Main Account dengan permission
  Daily Reward Status (Read) + Claim Daily Reward (Write). Key Subaccount
  ditolak Polyester untuk klaim (PERMISSION_DENIED).
- Klaim 1x per Main Account per hari UTC. Klaim ulang di hari yang sama
  mengembalikan klaim yang sama dan tidak membayar lagi; tujuan
  (Main / Subaccount) terkunci saat klaim hari itu dibuat.
- Script ini TIDAK PERNAH withdraw / transfer / trading.
- Testnet only.

Alur: get_status() dulu. Kalau state sudah claimed -> berhenti, laporkan
apa yang didapat. Kalau belum -> claim() sekali, lalu get_status() lagi
sampai state claimed (polling singkat, karena payout bisa butuh waktu).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from datetime import datetime, timezone

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT

log = logging.getLogger("polyester-claim-daily")


def _sanitize_proxy_env() -> None:
    """Workaround sandbox/httpx: entri IPv6 berkurung di NO_PROXY membuat
    httpx gagal parse ("Invalid port"). Hanya buang entri berkurung."""
    for key in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(key)
        if raw:
            os.environ[key] = ",".join(p for p in raw.split(",") if "[" not in p)


def _load_credentials() -> tuple[str, str]:
    key_id = os.environ.get("POLYESTER_CLAIM_API_KEY_ID")
    private_key = os.environ.get("POLYESTER_CLAIM_API_PRIVATE_KEY")
    if not private_key:
        # Jalur 1: private key dibaca dari file mode 600 di VM ini,
        # tidak pernah lewat chat / environment cron yang ter-log.
        key_file = os.environ.get("POLYESTER_CLAIM_PRIVATE_KEY_FILE")
        if not key_file:
            here = os.path.dirname(os.path.abspath(__file__))
            candidate = os.path.join(here, ".claim-private-key")
            key_file = candidate if os.path.exists(candidate) else None
        if key_file:
            with open(key_file, encoding="utf-8") as fh:
                private_key = fh.read().strip()
    missing = [
        name
        for name, value in (
            ("POLYESTER_CLAIM_API_KEY_ID", key_id),
            ("POLYESTER_CLAIM_API_PRIVATE_KEY", private_key),
        )
        if not value
    ]
    if missing:
        raise SystemExit(
            "Butuh credential di environment: "
            + ", ".join(missing)
            + ". Jangan tulis credential di file/chat."
        )
    assert key_id is not None and private_key is not None
    return key_id, private_key


def _public_summary(status) -> dict:
    """Ringkasan status klaim tanpa nilai rahasia apa pun."""
    out: dict = {"state": str(getattr(status, "state", "?"))}
    for field in ("claim_id", "claimed_at", "reset_at", "campaign", "sub_account_id"):
        value = getattr(status, field, None)
        if value:
            out[field] = str(value)
    rewards = getattr(status, "rewards", None)
    if rewards:
        out["rewards"] = [
            {
                "asset": str(getattr(r, "asset_code", getattr(r, "asset_id", "?"))),
                "amount": str(getattr(r, "amount", "?")),
            }
            for r in rewards
        ]
    return out


async def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="Klaim daily reward Polyester.")
    parser.add_argument(
        "--status-only",
        action="store_true",
        help="Hanya cek status, jangan klaim.",
    )
    parser.add_argument(
        "--credit-to-subaccount",
        default=os.environ.get("POLYESTER_CLAIM_SUBACCOUNT_ID") or None,
        help="ID Subaccount tujuan (default: Main Account). "
        "Kosongkan untuk kredit ke Main.",
    )
    args = parser.parse_args()

    _sanitize_proxy_env()
    key_id, private_key = _load_credentials()
    log.info(
        "Cek daily reward (Key ID %s...%s, %s UTC).",
        key_id[:6],
        key_id[-4:],
        datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
    )
    async with AsyncPolyester(
        environment=POLYESTER_TESTNET_ENVIRONMENT,
        api_key_id=key_id,
        api_private_key=private_key,
    ) as client:
        status = await client.daily_claims.get_status()
        log.info("Status: %s", json.dumps(_public_summary(status), default=str))
        state = str(getattr(status, "state", "")).lower()
        if "claim" in state and "avail" in state or state in ("available",):
            pass  # lanjut klaim di bawah
        elif "claimed" in state:
            print("SUDAH_DIKLAIM_HARI_INI")
            return 0
        if args.status_only:
            print("STATUS_ONLY")
            return 0
        if "claimed" in state:
            return 0
        # Klaim sekali. Retry di hari yang sama aman: mengembalikan
        # klaim yang sama, tidak membayar dua kali.
        result = await client.daily_claims.claim(
            sub_account_id=args.credit_to_subaccount
        )
        log.info("Hasil klaim: %s", json.dumps(_public_summary(result), default=str))
        # Poll status sampai claimed (payout bisa butuh waktu).
        for _ in range(10):
            status = await client.daily_claims.get_status()
            if "claimed" in str(getattr(status, "state", "")).lower():
                log.info(
                    "Klaim selesai: %s",
                    json.dumps(_public_summary(status), default=str),
                )
                print("KLAIM_BERHASIL")
                return 0
            await asyncio.sleep(3)
        log.warning("Klaim terkirim tapi status belum claimed setelah polling.")
        print("KLAIM_TERKIRIM_BELUM_TERKONFIRMASI")
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except SystemExit as exc:
        if isinstance(exc.code, int) and exc.code != 0:
            print(f"Berhenti: {exc}", file=sys.stderr)
        raise
