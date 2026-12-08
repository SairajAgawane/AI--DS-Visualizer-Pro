"""Safe CLI script to initialize or reset the administrator account in the configured database."""
from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from app.api.auth_router import ensure_admin_account  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402


def main() -> int:
    Base.metadata.create_all(bind=engine)
    default_email = os.getenv("ADMIN_EMAIL", "admin@visualizer.pro").strip().lower()
    email = input(f"Admin email [{default_email}]: ").strip().lower() or default_email
    password = os.getenv("ADMIN_PASSWORD", "").strip()
    if not password:
        password = getpass.getpass("New admin password (min 8 chars): ").strip()
    if len(password) < 8:
        print("Error: Admin password must be at least 8 characters.")
        return 1
    with SessionLocal() as db:
        res = ensure_admin_account(db, email_override=email, password_override=password)
        print("Admin account synchronized:", res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
