"""Check the real metadata APIs with isolated data: python -m scripts.test_live_apis"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Allow direct script execution.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# One well-known title per online media type: (title, creator, release year, genre).
SAMPLES = {
    "book": ("Dune", "Frank Herbert", 1965, "Science Fiction"),
    "movie": ("Interstellar", "Christopher Nolan", 2014, "Science Fiction"),
    "tv": ("Stranger Things", None, 2016, "Drama"),
    "song": ("Blinding Lights", "The Weeknd", None, "Pop"),
    "album": ("Kind of Blue", "Miles Davis", None, "Jazz"),
}
ATTEMPTS = 3
RETRY_SECONDS = 3


def check(condition: object, problem: str) -> None:
    if not condition:
        raise RuntimeError(problem)


def attempt(name: str, action: Callable[[], str]) -> bool:
    """Run one check, retrying brief provider problems, and print its result."""
    for number in range(1, ATTEMPTS + 1):
        try:
            print(f"PASS  {name}: {action()}", flush=True)
            return True
        except Exception as exc:  # noqa: BLE001 - every problem is reported as a failed check
            if number == ATTEMPTS:
                print(f"FAIL  {name}: {type(exc).__name__}: {exc}", flush=True)
                return False
            time.sleep(RETRY_SECONDS)
    return False


def build_checks() -> list[tuple[str, Callable[[], str]]]:
    # Imported here so that the temporary database is configured first.
    from app import auth, library, metadata, pdf, recommendations
    from app.config import SOURCE_FOR_TYPE, SQUARE_ARTWORK_TYPES
    from app.database import SessionLocal
    from app.schemas import ItemIn, UserCreate

    def search(media_type: str) -> str:
        results = metadata.search(media_type, SAMPLES[media_type][0])
        check(results, "no results")
        check(all(r.media_type == media_type and r.title for r in results), "unexpected result type")
        return f"{len(results)} results from {results[0].source}"

    def details(media_type: str) -> str:
        first = metadata.search(media_type, SAMPLES[media_type][0])[0]
        result = metadata.details(media_type, first.source, first.external_id)
        check(result.external_id == first.external_id and result.title, "details do not match the search result")
        return f"{result.title} ({result.release_year})"

    def cover(media_type: str) -> str:
        title, creator, year, _ = SAMPLES[media_type]
        url = metadata.find_cover(media_type, title, creator, year)
        check(url and url.startswith("https://"), "no cover found")
        check(pdf.fetch_covers([(url, media_type in SQUARE_ARTWORK_TYPES)]), "the cover image could not be downloaded")
        return "cover found and downloaded"

    def recommend(media_type: str) -> str:
        with SessionLocal() as db:
            user = auth.get_user_by_username(db, f"live-{media_type}")
            result = recommendations.get_recommendations(db, user, media_type=media_type)
        check(not result.online_errors, "; ".join(result.online_errors))
        check(result.online_used and result.recommendations, "no online recommendations")
        check(all(r.item.origin == "online" and r.reasons for r in result.recommendations), "unexpected origin")
        return f"{len(result.recommendations)} online suggestions, best: {result.recommendations[0].item.title}"

    def open_library() -> str:
        title, creator, _, _ = SAMPLES["book"]
        covers = metadata.open_library_client().search_covers(title, creator)
        check(covers and covers[0].image_url, "no covers found")
        return f"{len(covers)} fallback covers"

    # A separate account per media type, each with one favourite to build a taste profile.
    password = "LiveCheck123"
    with SessionLocal() as db:
        for media_type, (title, creator, year, genre) in SAMPLES.items():
            name = f"live-{media_type}"
            user = auth.register_user(db, UserCreate(
                username=name, email=f"{name}@example.com", password=password, confirm_password=password,
            ))
            library.create_item(db, user, ItemIn(
                media_type=media_type, title=title, creator=creator, release_year=year,
                genres=[genre], rating=5, is_favourite=True,
            ))

    assert set(SAMPLES) == set(SOURCE_FOR_TYPE)
    actions = {"search": search, "details": details, "cover": cover, "recommendations": recommend}
    checks = [
        (f"{media_type} {label}", lambda action=action, media_type=media_type: action(media_type))
        for media_type in SAMPLES for label, action in actions.items()
    ]
    return [*checks, ("Open Library fallback", open_library)]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="curio-live-", ignore_cleanup_errors=True) as folder:
        # Never use the real database, whatever .env says.
        os.environ.update(
            CURIO_ENV="development",
            CURIO_DATABASE_URL=f"sqlite:///{(Path(folder) / 'live.db').as_posix()}",
            CURIO_SECRET_KEY="live-check-only",
            CURIO_AUTO_COVERS="true",
            CURIO_PDF_COVERS="true",
        )
        from app.config import get_settings
        from app.database import engine, init_db

        if not get_settings().tmdb_enabled:
            print("FAIL  Set TMDB_READ_ACCESS_TOKEN or TMDB_API_KEY to check films and TV shows.")
            return 1
        try:
            init_db()
            checks = build_checks()
            with ThreadPoolExecutor(max_workers=4) as pool:
                passed = sum(pool.map(lambda item: attempt(*item), checks))
        finally:
            engine.dispose()
    print(f"\n{passed} of {len(checks)} live checks passed.")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
