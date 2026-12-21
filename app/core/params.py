from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated

from fastapi import Path as PathParam, Request
from starlette.datastructures import FormData


# Request parameters

MAX_ID = 2**63 - 1  # largest value an SQLite INTEGER column can hold

# Path parameter for database ids: out-of-range values fail validation (shown as 404).
EntityId = Annotated[int, PathParam(ge=1, le=MAX_ID)]


def parse_int(value: object, *, minimum: int = 1, maximum: int = MAX_ID) -> int | None:
    """Return a bounded ASCII integer or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not text.isascii() or not text.isdigit():
        return None
    number = int(text)
    return number if minimum <= number <= maximum else None


def parse_id_list(values: Iterable[object]) -> list[int]:
    """Parse unique valid IDs from submitted values."""
    ids: list[int] = []
    for value in values:
        number = parse_int(value)
        if number is not None and number not in ids:
            ids.append(number)
    return ids


def form_text(form: FormData, name: str) -> str:
    """A form field as text ('' when missing or when it is an uploaded file)."""
    value = form.get(name)
    return value if isinstance(value, str) else ""


async def form_data(request: Request) -> FormData:
    """Parse the form before running synchronous handlers."""
    return await request.form()
