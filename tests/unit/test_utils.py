from __future__ import annotations

from app.core.utils import canonical_genres, display_genre, extract_keywords
from app.services.dashboard_service import axis_ticks, percentages, share_of


def test_chart_helpers():
    assert axis_ticks(0) == [0, 1]
    assert axis_ticks(3) == [0, 1, 2, 3]
    assert axis_ticks(7) == [0, 2, 4, 6, 8]
    assert axis_ticks(12) == [0, 5, 10, 15]
    assert axis_ticks(100) == [0, 25, 50, 75, 100]
    assert sum(percentages([1, 1, 1])) == 100
    assert percentages([2, 0, 1]) == [67, 0, 33]
    assert percentages([0, 0]) == [0, 0]
    assert share_of(1, 3) == 33 and share_of(1, 0) == 0


def test_canonical_genres_normalises_synonyms_and_compounds():
    assert canonical_genres(["Sci-Fi & Fantasy"]) == ["science fiction", "fantasy"]
    assert canonical_genres("Fiction / Science Fiction / General") == ["fiction", "science fiction"]
    assert canonical_genres(["Hip-Hop/Rap", "R&B/Soul"]) == ["hip-hop", "rap", "r&b", "soul"]


def test_display_genre():
    assert display_genre("science fiction") == "Science Fiction"
    assert display_genre("r&b") == "R&B"
    assert display_genre("hip-hop") == "Hip-Hop"


def test_extract_keywords_skips_stopwords():
    keywords = extract_keywords("The Martian", "An astronaut is stranded on Mars and must survive on Mars.")
    assert keywords[0] == "mars"
    assert "the" not in keywords and "and" not in keywords
