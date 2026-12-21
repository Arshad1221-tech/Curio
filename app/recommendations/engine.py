from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.core.utils import display_genre, normalise_label, split_creators
from app.recommendations.features import build_profile, ContentItem, creator_names, feature_vector


@dataclass
class Recommendation:
    item: ContentItem
    score: float
    reasons: list[str]
    match_percent: int = 0


def inverse_document_frequency(vectors: Sequence[dict[str, float]]) -> dict[str, float]:
    total = len(vectors)
    document_frequency: Counter[str] = Counter()
    for vector in vectors:
        document_frequency.update(vector.keys())
    return {feature: math.log((1 + total) / (1 + count)) + 1.0 for feature, count in document_frequency.items()}


def weighted_norm(vector: dict[str, float], idf: dict[str, float]) -> float:
    return math.sqrt(sum((v * idf.get(f, 1.0)) ** 2 for f, v in vector.items()))


def cosine_similarity(
    profile: dict[str, float],
    vector: dict[str, float],
    idf: dict[str, float],
    profile_norm: float | None = None,
) -> tuple[float, dict[str, float]]:
    """Return IDF-weighted cosine similarity and each feature's contribution."""
    contributions: dict[str, float] = {}
    dot = 0.0
    for feature, candidate_value in vector.items():
        profile_value = profile.get(feature)
        if not profile_value:
            continue
        weight = idf.get(feature, 1.0)
        contribution = (profile_value * weight) * (candidate_value * weight)
        contributions[feature] = contribution
        dot += contribution
    if profile_norm is None:
        profile_norm = weighted_norm(profile, idf)
    vector_norm = weighted_norm(vector, idf)
    if profile_norm == 0 or vector_norm == 0:
        return 0.0, {}
    return dot / (profile_norm * vector_norm), contributions


def _quote_list(values: list[str]) -> str:
    quoted = [f"“{v}”" for v in values]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " and " + quoted[-1]


def _join(values: list[str]) -> str:
    return values[0] if len(values) == 1 else ", ".join(values[:-1]) + " and " + values[-1]


def explain(item: ContentItem, contributions: dict[str, float], max_reasons: int = 3) -> list[str]:
    """Turn the strongest positive feature contributions into readable reasons."""
    grouped: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for feature, value in contributions.items():
        if value <= 0:
            continue
        kind, _, name = feature.partition(":")
        if kind == "genre" and name == item.book_subject:
            grouped["subject"].append((value, name))
        elif kind != "type":
            grouped[kind].append((value, name))

    order = sorted(grouped, key=lambda kind: -max(v for v, _ in grouped[kind]))
    original_creators = {normalise_label(n): n for n in split_creators(item.creator)}
    reasons: list[str] = []
    for kind in order:
        names = [name for _, name in sorted(grouped[kind], reverse=True)][:2]
        if kind == "genre":
            reasons.append(f"Matches your taste for {_join([display_genre(n) for n in names])}")
        elif kind == "subject":
            reasons.append(f"Found in Google Books’ {display_genre(names[0])} results")
        elif kind == "creator":
            reasons.append(f"More from {_join([original_creators.get(n, n.title()) for n in names])}")
        elif kind == "tag":
            reasons.append(f"Similar to things you tagged {_quote_list(names)}")
        elif kind == "keyword":
            reasons.append(f"Shares themes like {_quote_list(names)}")
        if len(reasons) >= max_reasons:
            break
    return reasons


def has_positive_preferences(profile: dict[str, float]) -> bool:
    return any(value > 0 for feature, value in profile.items() if not feature.startswith("type:"))


def recommend(
    library: Sequence[ContentItem],
    candidates: Iterable[ContentItem],
    *,
    limit: int | None = 12,
    media_type: str | None = None,
    profile: dict[str, float] | None = None,
) -> list[Recommendation]:
    """Rank unseen matches, optionally reusing a cached profile."""
    if profile is None:
        profile = build_profile(library)
    if not has_positive_preferences(profile):
        return []

    owned: set[str] = set()
    for item in library:
        owned |= item.identity_keys

    pool: list[ContentItem] = []
    seen: set[str] = set()
    for candidate in candidates:
        if media_type and candidate.media_type != media_type:
            continue
        keys = candidate.identity_keys
        if keys & owned or keys & seen:
            continue
        seen |= keys
        pool.append(candidate)

    vectors = [feature_vector(c) for c in pool]
    idf = inverse_document_frequency(vectors + [feature_vector(i) for i in library])
    profile_norm = weighted_norm(profile, idf)

    recommendations: list[Recommendation] = []
    for candidate, vector in zip(pool, vectors, strict=True):
        score, contributions = cosine_similarity(profile, vector, idf, profile_norm)
        meaningful = {f: v for f, v in contributions.items() if v > 0 and not f.startswith("type:")}
        if score <= 0 or not meaningful:
            continue
        recommendations.append(Recommendation(item=candidate, score=score, reasons=explain(candidate, meaningful)))

    recommendations.sort(key=lambda r: (-r.score, r.item.title.lower()))
    top = recommendations if limit is None else recommendations[:limit]

    # Present scores relative to the best match so the strongest suggestion reads ~95%.
    best = top[0].score if top else 0.0
    for rec in top:
        rec.match_percent = max(1, min(99, round(95 * rec.score / best))) if best else 0
    return top


def starter_picks(candidates: Iterable[ContentItem], *, limit: int = 12, media_type: str | None = None) -> list[Recommendation]:
    """Cold-start suggestions when the user has not saved enough to build a profile."""
    picks = [c for c in candidates if c.starter and (not media_type or c.media_type == media_type)]
    return [
        Recommendation(item=c, score=0.0, reasons=["A well-loved pick to start your collection"])
        for c in picks[:limit]
    ]


def top_preferences(
    profile: dict[str, float], library: Iterable[ContentItem] = (), limit: int = 8
) -> list[tuple[str, str]]:
    """Return the strongest positive genres, creators and tags."""
    creator_names: dict[str, str] = {}
    for item in library:
        for name in split_creators(item.creator):
            creator_names.setdefault(normalise_label(name), name)

    ranked = sorted(
        (
            (value, feature)
            for feature, value in profile.items()
            if value > 0 and feature.split(":", 1)[0] in {"genre", "creator", "tag"}
        ),
        reverse=True,
    )
    result: list[tuple[str, str]] = []
    for _, feature in ranked[:limit]:
        kind, _, name = feature.partition(":")
        if kind == "genre":
            label = display_genre(name)
        elif kind == "tag":
            label = f"#{name}"
        else:
            label = creator_names.get(name, name.title())
        result.append((kind, label))
    return result


def select_matches(ranked: list[Recommendation], limit: int) -> list[Recommendation]:
    """Reserve up to half the list for other media without leaving empty slots."""
    if len(ranked) <= limit:
        return ranked[:]
    counts: Counter[str] = Counter()
    selected, overflow = [], []
    for rec in ranked:
        kind = rec.item.media_type
        counts[kind] += 1
        if counts[kind] <= (limit + 1) // 2:
            selected.append(rec)
            if len(selected) == limit:
                return selected
        else:
            overflow.append(rec)
    selected.extend(overflow[:limit - len(selected)])
    return sorted(selected, key=lambda rec: (-rec.score, rec.item.title.lower()))
