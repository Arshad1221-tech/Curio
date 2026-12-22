"""Create or upgrade the database, load demo data and fetch cover art."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

# Allow direct script execution.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import auth, collections, library, metadata
from app.config import get_settings
from app.database import engine, init_db, SessionLocal
from app.models import Item
from app.recommendations import load_catalogue
from app.schemas import CollectionIn, ItemIn, UserCreate


DEMO_USERNAME = "demo"
DEMO_EMAIL = "demo@curio.local"
DEMO_PASSWORD = "CurioDemo123"

# (title, media_type, rating, favourite, tags, status, note)
DEMO_ITEMS = [
    ("Dune", "book", 5, True, ["space opera", "reread"], "completed", "The world-building still amazes me."),
    ("The Hobbit", "book", 4, False, ["comfort read"], "completed", None),
    ("Project Hail Mary", "book", None, False, ["space opera"], "wishlist", "Recommended by a friend."),
    ("Interstellar", "movie", 5, True, ["mind-bending", "soundtrack"], "completed", "That docking scene!"),
    ("Arrival", "movie", 4, False, ["mind-bending"], "completed", None),
    ("Toy Story", "movie", 3, False, ["family night"], "completed", None),
    ("Stranger Things", "tv", 4, True, ["binge-worthy"], "in_progress", "Currently on season 3."),
    ("Sherlock", "tv", 4, False, ["detective"], "completed", None),
    ("Bohemian Rhapsody", "song", 5, True, ["road trip"], "completed", None),
    ("Blinding Lights", "song", 4, False, ["workout"], "completed", None),
    ("Kind of Blue", "album", 4, False, ["focus"], "completed", "Perfect background for studying."),
]

DEMO_COLLECTIONS = [
    ("Sci-fi favourites", "Stories that make me look up at the stars.", ["Dune", "Interstellar", "Arrival", "Project Hail Mary"], True),
    ("Feel-good evenings", "Comfort picks for a relaxed night in.", ["The Hobbit", "Toy Story", "Bohemian Rhapsody"], False),
]


def fill_missing_covers(db: Session, items: list[Item]) -> int:
    """Look up covers for several items and return how many were found."""
    found = 0
    for item in items:
        if not item.image_url:
            item.image_url = metadata.find_cover(item.media_type, item.title, item.creator, item.release_year)
            found += bool(item.image_url)
    db.commit()
    return found


def create_demo_account(db: Session) -> tuple[bool, str]:
    """Seed the demo account and return its creation status."""
    if auth.get_user_by_username(db, DEMO_USERNAME):
        return False, f"Demo account already exists (username: {DEMO_USERNAME})."

    user = auth.register_user(
        db,
        UserCreate(
            username=DEMO_USERNAME,
            email=DEMO_EMAIL,
            display_name="Demo Curator",
            password=DEMO_PASSWORD,
            confirm_password=DEMO_PASSWORD,
        ),
    )

    catalogue = {(c.media_type, c.title): c for c in load_catalogue()}
    created: dict[str, int] = {}
    for title, media_type, rating, favourite, tags, status, note in DEMO_ITEMS:
        source = catalogue.get((media_type, title))
        if source is None:
            continue
        item = library.create_item(
            db,
            user,
            ItemIn(
                media_type=media_type,
                title=title,
                creator=source.creator,
                release_year=source.release_year,
                description=source.description,
                genres=source.genres,
                keywords=source.keywords,
                tags=tags,
                rating=rating,
                is_favourite=favourite,
                status=status,
                notes=note,
                external_source="catalogue",
                external_id=source.external_id,
            ),
        )
        created[title] = item.id

    # Skip unavailable cover art.
    covers = fill_missing_covers(db, library.all_items(db, user))

    for name, description, titles, shared in DEMO_COLLECTIONS:
        collection = collections.create_collection(db, user, CollectionIn(name=name, description=description))
        collections.add_items(db, user, collection.id, [created[t] for t in titles if t in created])
        if shared:
            collections.enable_sharing(db, user, collection.id)

    return True, (
        f"Demo account created - username: {DEMO_USERNAME} / password: {DEMO_PASSWORD} "
        f"({covers} of {len(created)} covers found online)"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialise the Curio database.")
    parser.add_argument("--demo", action="store_true", help="Create a demo account with sample data")
    parser.add_argument("--fetch-covers", action="store_true", help="Look up missing cover art")
    args = parser.parse_args()

    settings = get_settings()
    for change in init_db():
        print(f"Upgraded: {change}")
    print(f"Database ready: {make_url(settings.database_url).render_as_string(hide_password=True)}")

    if args.demo:
        with SessionLocal() as db:
            _, message = create_demo_account(db)
            print(message)

    if args.fetch_covers:
        if not settings.auto_covers:
            print("CURIO_AUTO_COVERS is turned off; nothing to do.")
            return
        with SessionLocal() as db:
            missing = list(db.scalars(select(Item).where(Item.image_url.is_(None))))
            print(f"Looking up covers for {len(missing)} item(s)...")
            found = fill_missing_covers(db, missing)
            print(f"Done: {found} cover(s) found, {len(missing) - found} without a confident match.")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
