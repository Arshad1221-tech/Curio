"""Find cover art for every item that doesn't have one yet.

Usage (from the project root):
    python -m scripts.fetch_covers

Covers are also filled in automatically while you browse; this script simply
does it for the whole database in one go (useful after importing or seeding data).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.models import Item  # noqa: E402
from app.services.cover_service import fill_missing_covers  # noqa: E402


def main() -> int:
    if not get_settings().auto_covers:
        print("CURIO_AUTO_COVERS is turned off; nothing to do.")
        return 0
    init_db()
    with SessionLocal() as db:
        missing = list(db.scalars(select(Item).where(Item.image_url.is_(None))).all())
        print(f"Looking up covers for {len(missing)} item(s)...")
        found = fill_missing_covers(db, missing)
    print(f"Done: {found} cover(s) found, {len(missing) - found} without a confident match.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
