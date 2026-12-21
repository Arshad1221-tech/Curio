from __future__ import annotations

from app.recommendations import engine as ranking
from app.recommendations.engine import recommend, starter_picks
from app.recommendations.features import build_profile, preference_weight
from tests.helpers import content_item


def test_music_recommendations_exclude_remasters_of_saved_titles():
    library = [content_item("Abbey Road", media_type="album", genres=["Rock"])]
    pool = [content_item(title, media_type="album", genres=["Rock"])
            for title in ("Abbey Road (Remastered)", "Abbey Road [2019 Remaster]", "Let It Be")]
    assert [rec.item.title for rec in recommend(library, pool)] == ["Let It Be"]


def test_mixed_suggestions_balance_types_and_fill_spare_slots():
    pool = [ranking.Recommendation(content_item(str(i), kind), 10-i, [])
            for i, kind in enumerate(["song"] * 5 + ["movie", "book"])]
    assert ranking.select_matches(pool, 4) == [pool[0], pool[1], pool[5], pool[6]]
    assert ranking.select_matches(pool[:6], 4) == [pool[0], pool[1], pool[2], pool[5]]
    assert ranking.select_matches(pool[:5], 4) == pool[:4]


CANDIDATES = [
    content_item("Arrival", genres=["Science Fiction", "Drama"], creator="Denis Villeneuve", keywords=["aliens", "language"]),
    content_item("Notting Hill", genres=["Romance", "Comedy"], creator="Roger Michell"),
    content_item("The Dark Knight", genres=["Action", "Crime"], creator="Christopher Nolan"),
    content_item("Dune", media_type="book", genres=["Science Fiction"], creator="Frank Herbert", keywords=["desert"]),
]


def test_preference_weight_orders_ratings():
    assert preference_weight(1, False) < 0 < preference_weight(3, False) < preference_weight(5, False)
    assert preference_weight(5, True) > preference_weight(5, False)
    assert preference_weight(None, False) == 1.0


def test_recommends_items_matching_liked_genres_first():
    library = [
        content_item("Interstellar", genres=["Sci-Fi", "Drama"], creator="Christopher Nolan", rating=5, fav=True),
        content_item("Blade Runner 2049", genres=["Science Fiction"], creator="Denis Villeneuve", rating=4),
    ]
    results = recommend(library, CANDIDATES, limit=10)
    titles = [r.item.title for r in results]
    assert titles[0] == "Arrival"  # shares genre AND director
    assert "Notting Hill" not in titles  # no shared meaningful features
    assert results[0].match_percent == 95
    assert any("Science Fiction" in reason for reason in results[0].reasons)


def test_owned_items_are_excluded():
    library = [content_item("Arrival", genres=["Science Fiction"], rating=5)]
    titles = [r.item.title for r in recommend(library, CANDIDATES)]
    assert "Arrival" not in titles


def test_low_ratings_push_matching_candidates_down():
    library = [
        content_item("Love Actually", genres=["Romance", "Comedy"], rating=1),
        content_item("Alien", genres=["Science Fiction", "Horror"], rating=5),
    ]
    titles = [r.item.title for r in recommend(library, CANDIDATES)]
    assert "Notting Hill" not in titles
    assert "Arrival" in titles


def test_media_type_filter():
    library = [content_item("Foundation", media_type="book", genres=["Science Fiction"], rating=5)]
    results = recommend(library, CANDIDATES, media_type="book")
    assert [r.item.title for r in results] == ["Dune"]


def test_profile_requires_positive_preferences():
    library = [content_item("Bad Movie", genres=["Horror"], rating=1)]
    assert recommend(library, CANDIDATES) == []
    assert build_profile(library)["genre:horror"] < 0


def test_starter_picks_for_cold_start():
    pool = [content_item("A", starter=True), content_item("B"), content_item("C", media_type="book", starter=True)]
    assert [r.item.title for r in starter_picks(pool)] == ["A", "C"]
    assert [r.item.title for r in starter_picks(pool, media_type="book")] == ["C"]
