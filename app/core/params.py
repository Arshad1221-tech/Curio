"""Safe parsing of numeric request input (path ids, query numbers, form id lists).

Two classes of input used to crash the app with HTTP 500:

* integers larger than SQLite's 64-bit INTEGER (``/items/99999999999999999999``)
  raise ``OverflowError`` inside the database driver;
* Unicode "digits" such as ``²`` pass ``str.isdigit()`` but make ``int()`` raise
  ``ValueError``.

Every id or number that comes from the client goes through this module, so bad
input becomes a 404 page or is simply ignored.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated

from fastapi import Path, Request
from starlette.datastructures import FormData

MAX_ID = 2**63 - 1  # largest value an SQLite INTEGER column can hold

# Path parameter for database ids: out-of-range values fail validation (shown as 404).
EntityId = Annotated[int, Path(ge=1, le=MAX_ID)]


def parse_int(value: object, *, minimum: int = 1, maximum: int = MAX_ID) -> int | None:
    """Parse a plain ASCII integer within ``[minimum, maximum]``; otherwise return ``None``."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not text.isascii() or not text.isdigit():
        return None
    number = int(text)
    return number if minimum <= number <= maximum else None


def parse_id_list(values: Iterable[object]) -> list[int]:
    """Valid, de-duplicated ids from a list of raw form values (invalid entries are skipped)."""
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
    """Dependency that parses the request form once, so endpoints can stay synchronous.

    Synchronous endpoints run in FastAPI's thread pool, which keeps the blocking
    SQLAlchemy calls off the event loop.
    """
    return await request.form()
