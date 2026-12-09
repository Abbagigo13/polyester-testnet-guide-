"""Generate Ed25519 keypair untuk klaim daily Polyester (jalur 1).

Private key TIDAK PERNAH dicetak / di-log / dikirim ke chat.
- Private key hex ditulis ke .claim-private-key (mode 600, hanya owner).
- Public key hex ditulis ke claim-public-key.txt (aman dibagikan) dan
  dicetak ke stdout — inilah yang user paste ke Polyester via
  "Bring your own key".
Jalankan sekali:  .venv/bin/python generate_claim_key.py
"""

from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT

HERE = Path(__file__).resolve().parent
PRIVATE_PATH = HERE / ".claim-private-key"
PUBLIC_PATH = HERE / "claim-public-key.txt"


def _sanitize_proxy_env() -> None:
    for key in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(key)
        if raw:
            os.environ[key] = ",".join(p for p in raw.split(",") if "[" not in p)


async def main() -> None:
    _sanitize_proxy_env()
    if PRIVATE_PATH.exists():
        raise SystemExit(
            "Keypair sudah ada (.claim-private-key). Hapus file itu dulu "
            "kalau memang mau generate ulang — jangan generate dua kali "
            "tanpa revoke key lama di Polyester."
        )
    async with AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT) as client:
        kp = client.api_keys.generate_keypair()
    private_hex: str = kp.secret_key_hex.reveal()
    public_hex: str = kp.public_key_hex
    # Tulis private dulu, mode 600, tanpa pernah mencetaknya.
    PRIVATE_PATH.write_text(private_hex + "\n", encoding="utf-8")
    os.chmod(PRIVATE_PATH, stat.S_IRUSR | stat.S_IWUSR)
    PUBLIC_PATH.write_text(public_hex + "\n", encoding="utf-8")
    print(public_hex)


if __name__ == "__main__":
    asyncio.run(main())
