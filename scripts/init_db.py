"""Create the Curio database tables, or upgrade an existing database.

Usage (from the project root):
    python -m scripts.init_db            # create missing tables and apply upgrades
    python -m scripts.init_db --demo     # also create a demo account with sample data

Upgrades (see app/migrations.py) are safe to run repeatedly; the app also
applies them automatically when it starts.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running as a plain script: `python scripts/init_db.py`
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.engine import make_url  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Initialise the Curio database.")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="create a demo user (username 'demo') with sample items and collections",
    )
    args = parser.parse_args()

    settings = get_settings()
    changes = init_db()
    for change in changes:
        print(f"Upgraded: {change}")
    # Never print the password of a hosted database URL.
    print(f"Database ready: {make_url(settings.database_url).render_as_string(hide_password=True)}")

    if args.demo:
        from app.services.demo_data import create_demo_account

        with SessionLocal() as db:
            _created, message = create_demo_account(db)
        print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
