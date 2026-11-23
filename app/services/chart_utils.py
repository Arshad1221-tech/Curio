"""Dependency-free helpers that turn numbers into dashboard chart geometry."""

from __future__ import annotations

import math
from collections.abc import Sequence


def axis_ticks(max_value: int) -> list[int]:
    """Clean integer y-axis ticks starting at 0 that cover ``max_value``.

    Picks 3-5 intervals with a 1/2/2.5/5 x 10^n step and keeps the lowest top,
    so bars use as much of the plot height as possible:
    ``axis_ticks(7) -> [0, 2, 4, 6, 8]``, ``axis_ticks(12) -> [0, 5, 10, 15]``.
    """
    if max_value <= 0:
        return [0, 1]
    if max_value <= 4:
        return list(range(max_value + 1))
    best: tuple[float, float, int] | None = None
    for intervals in (3, 4, 5):
        raw = max_value / intervals
        magnitude = 10 ** math.floor(math.log10(raw))
        step = next(
            m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw and float(m * magnitude).is_integer()
        )
        top = step * intervals
        if best is None or top < best[0]:
            best = (top, step, intervals)
    assert best is not None
    _, step, intervals = best
    return [int(step * i) for i in range(intervals + 1)]


def percentages(values: Sequence[int]) -> list[int]:
    """Whole-number shares that always add up to exactly 100 (largest-remainder method)."""
    total = sum(values)
    if total <= 0:
        return [0] * len(values)
    raw = [value * 100 / total for value in values]
    shares = [math.floor(r) for r in raw]
    leftover = 100 - sum(shares)
    by_remainder = sorted(range(len(values)), key=lambda i: raw[i] - shares[i], reverse=True)
    for index in by_remainder[:leftover]:
        shares[index] += 1
    return shares


def share_of(part: int, whole: int) -> int:
    """Rounded percentage of ``part`` in ``whole`` (0 when the whole is empty)."""
    return round(100 * part / whole) if whole > 0 else 0
