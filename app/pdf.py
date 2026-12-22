"""PDF exports: cover downloads, page drawing and the finished document."""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime
from io import BytesIO
from threading import Lock
from urllib.parse import urljoin, urlsplit
from xml.sax.saxutils import escape

import httpx
from fastapi.responses import Response
from PIL import Image, ImageOps
from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    KeepTogether,
    NextPageTemplate,
    PageTemplate,
    Paragraph,
    Spacer,
)

from app.config import (
    APP_NAME,
    ASSETS_DIR,
    get_settings,
    media_meta,
    SQUARE_ARTWORK_TYPES,
    STATIC_DIR,
    STATUSES,
    TAGLINE,
    USER_AGENT,
)
from app.models import Item
from app.utils import TTLCache


logger = logging.getLogger("curio.pdf")


# Cover downloads (trusted hosts only)
ALLOWED_HOSTS = frozenset({
    "image.tmdb.org",
    "books.google.com",
    "books.googleusercontent.com",
    "covers.openlibrary.org",
    "archive.org",
})
ALLOWED_HOST_SUFFIXES = (".mzstatic.com", ".us.archive.org")  # iTunes artwork; Open Library's storage

MAX_BYTES = 6 * 1024 * 1024
MAX_PIXELS = 40_000_000  # refuse absurd images before decoding them
MAX_REDIRECTS = 3
DEADLINE_SECONDS = 5.0  # Shared across all cover downloads in one export.
WORKERS = 8
THUMB_WIDTH = 240  # pixels
PORTRAIT, SQUARE = 1.5, 1.0  # height / width

_thumbnails = TTLCache(ttl_seconds=12 * 3600, max_entries=1000)
_failures = TTLCache(ttl_seconds=10 * 60, max_entries=1000)  # don't retry a broken cover on every export
_client: httpx.Client | None = None
_client_lock = Lock()


def is_allowed(url: str | None) -> bool:
    """Allow approved HTTPS image hosts without credentials or custom ports."""
    if not url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return False
    return host in ALLOWED_HOSTS or any(host.endswith(suffix) for suffix in ALLOWED_HOST_SUFFIXES)


def _http() -> httpx.Client:
    global _client
    with _client_lock:
        if _client is None:
            _client = httpx.Client(
                timeout=httpx.Timeout(6.0, connect=3.0),
                headers={"User-Agent": USER_AGENT},
                follow_redirects=False,  # each hop is checked against the allowed hosts first
                limits=httpx.Limits(max_connections=WORKERS * 2, max_keepalive_connections=WORKERS),
            )
        return _client


def _download(url: str) -> bytes | None:
    for _ in range(MAX_REDIRECTS + 1):
        if not is_allowed(url):
            return None
        with _http().stream("GET", url) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            if response.status_code != 200:
                return None
            if not response.headers.get("content-type", "").lower().startswith("image/"):
                return None
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_BYTES:
                return None
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    return None
            return bytes(body)
    return None


def _thumbnail(data: bytes, ratio: float) -> bytes | None:
    """Crop and resize a cover for PDF export."""
    with Image.open(BytesIO(data)) as image:
        if image.width * image.height > MAX_PIXELS:
            return None
        image.draft("RGB", (THUMB_WIDTH * 2, int(THUMB_WIDTH * 2 * ratio)))  # faster JPEG decoding
        image = ImageOps.exif_transpose(image)
        if image.mode in ("RGBA", "LA", "P"):
            image = image.convert("RGBA")
            backdrop = Image.new("RGB", image.size, (238, 231, 218))  # --ivory-200 behind transparency
            backdrop.paste(image, mask=image.getchannel("A"))
            image = backdrop
        else:
            image = image.convert("RGB")
        image = ImageOps.fit(image, (THUMB_WIDTH, round(THUMB_WIDTH * ratio)), Image.Resampling.LANCZOS)
        out = BytesIO()
        image.save(out, "JPEG", quality=82, optimize=True)
        return out.getvalue()


def _fetch(key: str, url: str, ratio: float) -> None:
    try:
        data = _download(url)
        thumb = _thumbnail(data, ratio) if data else None
    except Exception as exc:  # noqa: BLE001 - fall back to a tile
        logger.info("PDF cover not available (%s): %s", type(exc).__name__, urlsplit(url).hostname)
        thumb = None
    if thumb:
        _thumbnails.set(key, thumb)
    else:
        _failures.set(key, True)


def fetch_covers(wanted: Iterable[tuple[str | None, bool]]) -> dict[tuple[str, bool], bytes]:
    """Return available thumbnails keyed by URL and shape."""
    if not get_settings().pdf_covers:
        return {}
    found: dict[tuple[str, bool], bytes] = {}
    todo: dict[str, tuple[str, float, tuple[str, bool]]] = {}
    for url, square in wanted:
        if not is_allowed(url):
            continue
        key = f"{'square' if square else 'portrait'}|{url}"
        cached = _thumbnails.get(key)
        if cached:
            found[(url, square)] = cached
        elif not _failures.get(key):
            todo[key] = (url, SQUARE if square else PORTRAIT, (url, square))
    if todo:
        pool = ThreadPoolExecutor(max_workers=min(WORKERS, len(todo)), thread_name_prefix="pdf-cover")
        futures = [pool.submit(_fetch, key, url, ratio) for key, (url, ratio, _) in todo.items()]
        wait(futures, timeout=DEADLINE_SECONDS)
        pool.shutdown(wait=False, cancel_futures=True)  # stragglers still fill the cache for next time
        for key, (_, _, wanted_key) in todo.items():
            thumb = _thumbnails.get(key)
            if thumb:
                found[wanted_key] = thumb
    return found


def clear_cache() -> None:
    _thumbnails.clear()
    _failures.clear()


# PDF palette
EMERALD_850 = HexColor("#0d2a1f")  # deep band
EMERALD_700 = HexColor("#154431")  # band glow
NIGHT_TEXT = HexColor("#f6f1e6")
NIGHT_MUTED = HexColor("#b9bdb2")  # --night-muted (74% cream) mixed onto the band: at least 5.7:1 everywhere
NIGHT_GLASS = HexColor("#1b372c")  # white at 6% on the band
NIGHT_LINE = HexColor("#2f483e")  # white at 14% on the band
GOLD_300 = HexColor("#e3c27a")
GOLD_GLOW = HexColor("#e8c983")
GOLD_GLOW_DIM = HexColor("#233a29")  # gold glow at 10% on the band
GOLD_600 = HexColor("#a27a26")  # --star
IVORY_0 = HexColor("#fffdf9")  # cards
IVORY_50 = HexColor("#fbf8f2")  # page
LINE = HexColor("#ebe4d6")
LINE_STRONG = HexColor("#ddd3c1")
INK_900 = HexColor("#1e211d")
INK_800 = HexColor("#2b2f2a")
INK_500 = HexColor("#5f655c")
INK_300 = HexColor("#b6b9b0")
SAGE_700 = HexColor("#4f6449")
TERRA_600 = HexColor("#b0502b")
BLACK = Color(0, 0, 0)
WHITE = Color(1, 1, 1)

# Cover gradients and initial colours.
ART = {
    "book": (HexColor("#3d7259"), HexColor("#142e22"), NIGHT_TEXT),
    "movie": (HexColor("#424840"), HexColor("#161815"), NIGHT_TEXT),
    "tv": (HexColor("#849679"), HexColor("#4f6449"), NIGHT_TEXT),
    "song": (HexColor("#c75f3c"), HexColor("#96401f"), NIGHT_TEXT),
    "album": (HexColor("#bf9238"), HexColor("#6b4e14"), NIGHT_TEXT),
    "other": (HexColor("#d8cdb7"), HexColor("#b6a684"), INK_900),
}
# Accessible colours for the type mix.
SERIES = {
    "book": HexColor("#2e7d4f"),
    "movie": HexColor("#c48a1a"),
    "tv": HexColor("#2f6fa8"),
    "song": HexColor("#c4573a"),
    "album": HexColor("#7b5ea7"),
    "other": HexColor("#8a8f2a"),
}
# Status pills (background, text, outline): the web's .status-pill[data-status].
STATUS_PILL = {
    "wishlist": (HexColor("#faf5e8"), HexColor("#6b4e14"), HexColor("#ecdcb3")),
    "in_progress": (HexColor("#f0f5f1"), HexColor("#214a37"), HexColor("#c3d7ca")),
    "completed": (HexColor("#e9eee3"), HexColor("#4f6449"), None),
}

LOGO = ImageReader(str(STATIC_DIR / "img/logo-mark.png"))
LOGO_RATIO = 171 / 160
FONT_DIR = ASSETS_DIR

PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 18 * mm
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
BOTTOM_MARGIN = 20 * mm
RUNNING_HEADER = 13 * mm
COLUMN_GAP = 4 * mm
ROW_GAP = 3.2 * mm


def _register_display_fonts() -> tuple[str, str]:
    """Register Fraunces, falling back to Times if unavailable."""
    try:
        for name in ("Fraunces-SemiBold", "Fraunces-SemiBoldItalic"):
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / f"{name}.ttf")))
        return "Fraunces-SemiBold", "Fraunces-SemiBoldItalic"
    except Exception:  # pragma: no cover - a deployment without the font files
        logger.warning("Fraunces fonts not found in %s; PDF headings use Times instead", FONT_DIR)
        return "Times-Bold", "Times-BoldItalic"


DISPLAY, DISPLAY_ITALIC = _register_display_fonts()
SANS, SANS_BOLD = "Helvetica", "Helvetica-Bold"


def escape_text(value: str | None) -> str:
    """Escape user text for ReportLab's mini-HTML and keep line breaks."""
    return escape(value or "").replace("\n", "<br/>")


def type_name(media_type: str, count: int) -> str:
    meta = media_meta(media_type)
    return meta["label"] if count == 1 else meta["plural"]


def _in_latin1(text: str) -> bool:
    try:
        text.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


def _display_has(char: str) -> bool:
    font = pdfmetrics.getFont(DISPLAY)
    face = getattr(font, "face", None)
    return ord(char) in face.charToGlyph if face is not None else _in_latin1(char)


def item_font(text: str, bold: bool = False) -> str:
    """Use Fraunces for characters Helvetica cannot display."""
    if _in_latin1(text):
        return SANS_BOLD if bold else SANS
    return DISPLAY


def fit_text(text: str, font: str, size: float, width: float, char_space: float = 0) -> str:
    """Fit text on one line with an ellipsis."""

    def measure(value: str) -> float:
        return pdfmetrics.stringWidth(value, font, size) + char_space * len(value)

    if measure(text) <= width:
        return text
    while text and measure(text + "…") > width:
        text = text[:-1]
    return text.rstrip(" ,·-") + "…"


def wrap_text(text: str, font: str, size: float, width: float, max_lines: int) -> list[str]:
    """Wrap and truncate text to the line limit."""
    lines: list[str] = []
    for line in simpleSplit(text, font, size, width) or [""]:
        while len(line) > 1 and pdfmetrics.stringWidth(line, font, size) > width:
            cut = len(line) - 1
            while cut > 1 and pdfmetrics.stringWidth(line[:cut], font, size) > width:
                cut -= 1
            lines.append(line[:cut])
            line = line[cut:]
        lines.append(line)
    if len(lines) > max_lines:
        lines = lines[: max_lines - 1] + [fit_text(" ".join(lines[max_lines - 1:]), font, size, width)]
    return lines


def fit_size(text: str, font: str, size: float, width: float, minimum: float) -> float:
    """The largest font size, down to ``minimum``, at which text fits on one line."""
    while size > minimum and pdfmetrics.stringWidth(text, font, size) > width:
        size -= 0.5
    return size


def _initial(item: Item) -> str:
    for char in item.title:
        if char.isalnum() and _display_has(char.upper()):
            return char.upper()
    return item.media_label[0]


def art_size(media_type: str, width: float) -> tuple[float, float]:
    """Use square music covers and portrait posters."""
    return (width, width) if media_type in SQUARE_ARTWORK_TYPES else (width, width * PORTRAIT)


Covers = dict[tuple[str, bool], bytes]


def cover_key(item: Item) -> tuple[str, bool]:
    return item.image_url or "", item.media_type in SQUARE_ARTWORK_TYPES


def cover_for(covers: Covers, item: Item) -> bytes | None:
    return covers.get(cover_key(item)) if item.image_url else None


def clip_round_rect(c: Canvas, x: float, y: float, w: float, h: float, r: float) -> None:
    path = c.beginPath()
    path.roundRect(x, y, w, h, r)
    c.clipPath(path, stroke=0, fill=0)


def draw_art(c: Canvas, item: Item, x: float, y: float, w: float, h: float, letter_size: float,
              cover: bytes | None = None) -> None:
    """Draw a cover or a placeholder tile."""
    radius = min(w, h) * 0.09
    if cover:
        c.saveState()
        clip_round_rect(c, x, y, w, h, radius)
        c.drawImage(ImageReader(BytesIO(cover)), x, y, width=w, height=h)
        c.restoreState()
        c.saveState()
        c.setStrokeColor(BLACK)
        c.setStrokeAlpha(0.12)
        c.setLineWidth(0.5)
        c.roundRect(x + 0.25, y + 0.25, w - 0.5, h - 0.5, radius, stroke=1, fill=0)
        c.restoreState()
        return
    top, bottom, ink = ART.get(item.media_type, ART["other"])
    c.saveState()
    clip_round_rect(c, x, y, w, h, radius)
    c.linearGradient(x, y + h, x + w * 0.4, y, (top, bottom), extend=True)
    if item.media_type == "book":
        c.setFillColor(BLACK)
        c.setFillAlpha(0.2)
        c.rect(x, y, w * 0.075, h, stroke=0, fill=1)
        c.setFillColor(WHITE)
        c.setFillAlpha(0.14)
        c.rect(x + w * 0.075, y, 0.35, h, stroke=0, fill=1)
    c.restoreState()
    c.saveState()
    c.setStrokeColor(WHITE)
    c.setStrokeAlpha(0.14)
    c.setLineWidth(0.5)
    c.roundRect(x + 0.25, y + 0.25, w - 0.5, h - 0.5, radius, stroke=1, fill=0)
    c.setFillColor(ink)
    c.setFillAlpha(0.92)
    c.setFont(DISPLAY_ITALIC, letter_size)
    c.drawString(x + w * 0.16, y + h * 0.1, _initial(item))
    c.restoreState()


def draw_star(c: Canvas, cx: float, cy: float, radius: float, filled: bool) -> None:
    path = c.beginPath()
    for point in range(10):
        angle = math.pi / 2 + point * math.pi / 5
        reach = radius if point % 2 == 0 else radius * 0.45
        px, py = cx + reach * math.cos(angle), cy + reach * math.sin(angle)
        path.moveTo(px, py) if point == 0 else path.lineTo(px, py)
    path.close()
    if filled:
        c.setFillColor(GOLD_600)
        c.drawPath(path, stroke=0, fill=1)
    else:
        c.setStrokeColor(INK_300)
        c.setLineWidth(0.55)
        c.setLineJoin(1)
        c.drawPath(path, stroke=1, fill=0)


def draw_heart(c: Canvas, cx: float, cy: float, size: float, colour: Color) -> None:
    """A filled heart drawn from two circles and a point (no icon font needed)."""
    lobe = size * 0.27
    c.saveState()
    c.setFillColor(colour)
    for side in (-1, 1):
        c.circle(cx + side * size * 0.235, cy + size * 0.13, lobe, stroke=0, fill=1)
    path = c.beginPath()
    path.moveTo(cx - size * 0.485, cy + size * 0.07)
    path.lineTo(cx, cy - size * 0.45)
    path.lineTo(cx + size * 0.485, cy + size * 0.07)
    path.lineTo(cx, cy + size * 0.2)
    path.close()
    c.drawPath(path, stroke=0, fill=1)
    c.restoreState()


def draw_pill(c: Canvas, x: float, cy: float, status: str) -> float:
    """A status pill whose left edge is at x; returns its width."""
    label = STATUSES.get(status, status)
    background, ink, outline = STATUS_PILL.get(status, STATUS_PILL["completed"])
    size, height = 6.3, 4.2 * mm
    width = 1.6 * mm + 1.1 * mm + 1.1 * mm + pdfmetrics.stringWidth(label, SANS_BOLD, size) + 1.8 * mm
    c.saveState()
    c.setFillColor(background)
    if outline is not None:
        c.setStrokeColor(outline)
        c.setLineWidth(0.5)
    c.roundRect(x, cy - height / 2, width, height, height / 2, stroke=1 if outline is not None else 0, fill=1)
    c.setFillColor(ink)
    c.circle(x + 1.6 * mm + 0.55 * mm, cy, 0.55 * mm, stroke=0, fill=1)
    c.setFont(SANS_BOLD, size)
    c.drawString(x + 1.6 * mm + 2.2 * mm, cy - size * 0.35, label)
    c.restoreState()
    return width


# Page components
class CoverBand(Flowable):
    """The deep emerald opening band on page one; it bleeds to the page edges."""

    TOP = 12 * mm
    BRAND = 8 * mm
    BOTTOM = 11 * mm
    STATS = 18.5 * mm

    def __init__(self, *, eyebrow: str, title: str, accent: str | None, description: str | None,
                 items: Sequence[Item], date_text: str, covers: Covers) -> None:
        super().__init__()
        self.eyebrow = eyebrow.upper()
        self.title = title
        self.accent = accent
        self.description = description
        self.items = list(items)
        self.date_text = date_text
        self.covers = covers
        # Prefer real covers, then favourites and high ratings.
        self.fan = sorted(self.items, key=lambda i: (cover_for(covers, i) is None, not i.is_favourite,
                                                     -(i.rating or 0)))[:3]
        counts = Counter(item.media_type for item in self.items)
        self.mix = counts.most_common()
        rated = [item.rating for item in self.items if item.rating]
        years = sorted(item.release_year for item in self.items if item.release_year)
        self.stats = [
            ("Items", str(len(self.items)), ""),
            ("Favourites", str(sum(1 for item in self.items if item.is_favourite)), ""),
            ("Average rating", f"{sum(rated) / len(rated):.1f}" if rated else "–", "/ 5" if rated else "not rated yet"),
            ("Released", (f"{years[0]}–{years[-1]}" if years[0] != years[-1] else str(years[0])) if years else "–", ""),
        ]

    # Layout
    def _title_markup(self) -> str:
        title = self.title.replace("'", "’")
        accent = (self.accent or "").replace("'", "’")
        if accent and title.endswith(accent) and len(title) > len(accent):
            head = title[: -len(accent)]
            return f'{escape_text(head)}<font name="{DISPLAY_ITALIC}" color="#e8c983">{escape_text(accent)}</font>'
        return escape_text(title)

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        self.inner = CONTENT_WIDTH
        self.art_w = 50 * mm if self.fan else 0
        self.text_w = self.inner - (self.art_w + 6 * mm if self.fan else 0)
        size = 32 if len(self.title) <= 34 else 26 if len(self.title) <= 70 else 22
        title_style = ParagraphStyle("CurioCoverTitle", fontName=DISPLAY, fontSize=size, leading=size * 1.08,
                                     textColor=NIGHT_TEXT)
        self.title_para = Paragraph(self._title_markup(), title_style)
        self.title_h = self.title_para.wrap(self.text_w, available_height)[1]
        self.desc_para, self.desc_h = None, 0.0
        if self.description:
            desc_style = ParagraphStyle("CurioCoverLead", fontName=SANS, fontSize=10, leading=14.5,
                                        textColor=NIGHT_MUTED)
            self.desc_para = Paragraph(escape_text(self.description), desc_style)
            self.desc_h = self.desc_para.wrap(min(self.text_w, 140 * mm), available_height)[1]
        self.text_h = 4 * mm + 3.5 * mm + self.title_h + (3.5 * mm + self.desc_h if self.desc_para else 0)
        self.fan_h = 44 * mm if self.fan else 0
        self.hero_h = max(self.text_h, self.fan_h)
        self.legend_rows = self._legend_rows()
        lower = 0.0
        if self.items:
            lower = 9 * mm + self.STATS + 7 * mm + 2.2 * mm + 2.8 * mm + len(self.legend_rows) * 4.4 * mm
        self.height = self.TOP + self.BRAND + 13 * mm + self.hero_h + lower + self.BOTTOM
        self.width = available_width
        return available_width, self.height

    def _legend_rows(self) -> list[list[tuple[str, str, float]]]:
        rows: list[list[tuple[str, str, float]]] = [[]]
        used = 0.0
        for media_type, count in self.mix:
            label = f"{count} {type_name(media_type, count)}"
            width = 3.2 * mm + pdfmetrics.stringWidth(label, SANS, 7.6) + 5 * mm
            if rows[-1] and used + width > self.inner:
                rows.append([])
                used = 0.0
            rows[-1].append((media_type, label, width))
            used += width
        return rows if self.mix else []

    # Drawing
    def draw(self) -> None:
        c = self.canv
        c.saveState()
        c.translate(-MARGIN, 0)
        height = self.height
        self._background(c, height)
        x0 = MARGIN
        y = height - self.TOP

        # Brand row: the Curio mark and name, the export date on the right.
        logo_h = 7.2 * mm
        c.drawImage(LOGO, x0, y - logo_h, width=logo_h * LOGO_RATIO, height=logo_h, mask="auto")
        c.setFillColor(NIGHT_TEXT)
        c.setFont(DISPLAY, 15)
        c.drawString(x0 + logo_h * LOGO_RATIO + 2.4 * mm, y - logo_h + 1.9 * mm, APP_NAME)
        c.setFillColor(NIGHT_MUTED)
        c.setFont(SANS, 7.8)
        c.drawRightString(x0 + self.inner, y - logo_h + 2.3 * mm, self.date_text)
        y -= self.BRAND + 13 * mm

        # Eyebrow, title and description, with the artwork fan on the right.
        hero_top = y
        c.setStrokeColor(GOLD_300)
        c.setLineWidth(0.9)
        c.line(x0, y - 1.6 * mm, x0 + 6 * mm, y - 1.6 * mm)
        eyebrow_font = item_font(self.eyebrow, bold=True)
        eyebrow = fit_text(self.eyebrow, eyebrow_font, 7.2, self.text_w - 8.5 * mm, char_space=1.25)
        text = c.beginText(x0 + 8.5 * mm, y - 1.6 * mm - 7.2 * 0.35)
        text.setFont(eyebrow_font, 7.2)
        text.setCharSpace(1.25)
        text.setFillColor(GOLD_300)
        text.textOut(eyebrow)
        text.setCharSpace(0)  # tracking is part of the text state and would carry on to later text
        c.drawText(text)
        y -= 4 * mm + 3.5 * mm
        self.title_para.drawOn(c, x0, y - self.title_h)
        y -= self.title_h
        if self.desc_para is not None:
            y -= 3.5 * mm
            self.desc_para.drawOn(c, x0, y - self.desc_h)
        if self.fan:
            self._fan(c, x0 + self.inner - self.art_w / 2, hero_top - self.fan_h / 2 - 1 * mm)
        y = hero_top - self.hero_h

        if self.items:
            y -= 9 * mm
            self._stat_tiles(c, x0, y)
            y -= self.STATS + 7 * mm
            self._mix(c, x0, y)
        c.restoreState()

    def _background(self, c: Canvas, height: float) -> None:
        bleed = 2 * mm
        c.setFillColor(EMERALD_850)
        c.rect(0, 0, PAGE_WIDTH, height + bleed, stroke=0, fill=1)
        c.saveState()
        path = c.beginPath()
        path.rect(0, 0, PAGE_WIDTH, height + bleed)
        c.clipPath(path, stroke=0, fill=0)
        c.radialGradient(PAGE_WIDTH - 14 * mm, height + bleed, 112 * mm, (EMERALD_700, EMERALD_850), extend=False)
        c.radialGradient(10 * mm, 0, 86 * mm, (GOLD_GLOW_DIM, EMERALD_850), extend=False)
        c.restoreState()
        c.saveState()
        c.setStrokeColor(GOLD_GLOW)
        c.setStrokeAlpha(0.6)
        c.setLineWidth(0.8)
        c.line(0, 0.4, PAGE_WIDTH, 0.4)
        c.restoreState()

    def _fan(self, c: Canvas, cx: float, cy: float) -> None:
        """Arrange up to three covers in a fan."""
        placements = [(-11.5 * mm, -1.2 * mm, 9), (11.5 * mm, -1.2 * mm, -9), (0, 1 * mm, 0)]
        order = {1: [2], 2: [0, 2], 3: [1, 0, 2]}[len(self.fan)]
        picks = list(reversed(self.fan))  # back tiles first, the top pick last (in front)
        for item, slot in zip(picks, order, strict=True):
            dx, dy, angle = placements[slot]
            w, h = art_size(item.media_type, 25 * mm if item.media_type not in SQUARE_ARTWORK_TYPES else 30 * mm)
            c.saveState()
            c.translate(cx + dx, cy + dy)
            c.rotate(angle)
            c.saveState()
            c.setFillColor(BLACK)
            c.setFillAlpha(0.3)
            c.roundRect(-w / 2 + 0.6 * mm, -h / 2 - 1.6 * mm, w, h, min(w, h) * 0.09, stroke=0, fill=1)
            c.restoreState()
            draw_art(c, item, -w / 2, -h / 2, w, h, letter_size=22, cover=cover_for(self.covers, item))
            c.restoreState()

    def _stat_tiles(self, c: Canvas, x0: float, top: float) -> None:
        gap = 3 * mm
        tile_w = (self.inner - gap * (len(self.stats) - 1)) / len(self.stats)
        for index, (label, value, suffix) in enumerate(self.stats):
            x = x0 + index * (tile_w + gap)
            c.saveState()
            c.setFillColor(NIGHT_GLASS)
            c.setStrokeColor(NIGHT_LINE)
            c.setLineWidth(0.6)
            c.roundRect(x, top - self.STATS, tile_w, self.STATS, 2.6 * mm, stroke=1, fill=1)
            label_text = c.beginText(x + 4 * mm, top - 5.6 * mm)
            label_text.setFont(SANS_BOLD, 6.2)
            label_text.setCharSpace(0.9)
            label_text.setFillColor(NIGHT_MUTED)
            label_text.textOut(label.upper())
            label_text.setCharSpace(0)
            c.drawText(label_text)
            room = tile_w - 8 * mm
            suffix_w = pdfmetrics.stringWidth(suffix, SANS, 7.6) + 1.4 * mm if suffix else 0
            size = fit_size(value, DISPLAY, 20, room - suffix_w, 12)
            c.setFillColor(NIGHT_TEXT)
            c.setFont(DISPLAY, size)
            c.drawString(x + 4 * mm, top - self.STATS + 4.2 * mm, value)
            if suffix:
                c.setFillColor(NIGHT_MUTED)
                c.setFont(SANS, 7.6)
                c.drawString(x + 4 * mm + pdfmetrics.stringWidth(value, DISPLAY, size) + 1.4 * mm,
                             top - self.STATS + 4.2 * mm, fit_text(suffix, SANS, 7.6, room))
            c.restoreState()

    def _mix(self, c: Canvas, x0: float, top: float) -> None:
        """The library mix as one bar (like the overview's donut), with a legend."""
        bar_h, gap = 2.2 * mm, 0.7 * mm
        total = sum(count for _, count in self.mix)
        c.saveState()
        c.setFillColor(NIGHT_LINE)
        c.roundRect(x0, top - bar_h, self.inner, bar_h, bar_h / 2, stroke=0, fill=1)
        clip_round_rect(c, x0, top - bar_h, self.inner, bar_h, bar_h / 2)
        x = x0
        usable = self.inner - gap * (len(self.mix) - 1)
        for media_type, count in self.mix:
            width = usable * count / total
            c.setFillColor(SERIES.get(media_type, SERIES["other"]))
            c.rect(x, top - bar_h, width, bar_h, stroke=0, fill=1)
            x += width + gap
        c.restoreState()
        y = top - bar_h - 2.8 * mm - 2.6 * mm
        for row in self.legend_rows:
            x = x0
            for media_type, label, width in row:
                c.setFillColor(SERIES.get(media_type, SERIES["other"]))
                c.circle(x + 1.1 * mm, y + 0.85 * mm, 1.1 * mm, stroke=0, fill=1)
                c.setFillColor(NIGHT_MUTED)
                c.setFont(SANS, 7.6)
                c.drawString(x + 3.2 * mm, y, label)
                x += width
            y -= 4.4 * mm


class TypeHeading(Flowable):
    """Draw a section heading with the media count."""

    def __init__(self, media_type: str, count: int, first: bool) -> None:
        super().__init__()
        self.media_type = media_type
        self.count = count
        self.first = first

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        self.width, self.height = available_width, 10 * mm
        return self.width, self.height

    def getSpaceBefore(self) -> float:  # noqa: N802 - ReportLab API
        return 0 if self.first else 6 * mm

    def draw(self) -> None:
        c = self.canv
        name = type_name(self.media_type, self.count)
        baseline = 3.4 * mm
        c.setFillColor(SERIES.get(self.media_type, SERIES["other"]))
        c.circle(1.3 * mm, baseline + 1.5 * mm, 1.3 * mm, stroke=0, fill=1)
        c.setFillColor(INK_900)
        c.setFont(DISPLAY, 15)
        c.drawString(4.6 * mm, baseline, name)
        x = 4.6 * mm + pdfmetrics.stringWidth(name, DISPLAY, 15) + 2.4 * mm
        count = f"{self.count} item{'s' if self.count != 1 else ''}"
        c.setFillColor(INK_500)
        c.setFont(SANS, 8.2)
        c.drawString(x, baseline + 0.2 * mm, count)
        x += pdfmetrics.stringWidth(count, SANS, 8.2) + 3 * mm
        c.setStrokeColor(LINE_STRONG)
        c.setLineWidth(0.6)
        c.line(x, baseline + 1.3 * mm, self.width, baseline + 1.3 * mm)


class _Card:
    """Lay out one item card."""

    PAD = 3 * mm
    TITLE_SIZE, TITLE_LEADING = 9.6, 11.6
    META_H = 4.2 * mm

    def __init__(self, item: Item, width: float, include_private: bool, cover: bytes | None) -> None:
        self.item = item
        self.cover = cover
        self.width = width
        self.include_private = include_private
        art_width = 19 * mm if item.media_type in SQUARE_ARTWORK_TYPES else 16 * mm
        self.art_w, self.art_h = art_size(item.media_type, art_width)
        self.text_x = self.PAD + self.art_w + 3.4 * mm
        self.text_w = width - self.text_x - self.PAD - 4.2 * mm  # room for the favourite heart
        self.title_font = item_font(item.title, bold=True)
        self.title_lines = wrap_text(item.title, self.title_font, self.TITLE_SIZE, self.text_w, max_lines=2)
        byline = " · ".join(str(part) for part in (item.creator, item.release_year) if part)
        self.byline_font = item_font(byline)
        self.byline = fit_text(byline, self.byline_font, 7.8, self.text_w + 4.2 * mm) if byline else ""
        labels = item.tag_names if include_private else item.genre_list
        label_text = " · ".join(labels[:6])
        self.labels_font = item_font(label_text)
        self.labels = fit_text(label_text, self.labels_font, 7, self.text_w + 4.2 * mm) if label_text else ""
        text_h = len(self.title_lines) * self.TITLE_LEADING
        text_h += (1 * mm + 9.4) if self.byline else 0
        text_h += 2.4 * mm + self.META_H
        text_h += (1.8 * mm + 8.2) if self.labels else 0
        self.height = 2 * self.PAD + max(self.art_h, text_h)

    def draw(self, c: Canvas, x: float, y: float, height: float) -> None:
        item = self.item
        c.saveState()
        c.setFillColor(INK_900)
        c.setFillAlpha(0.045)
        c.roundRect(x, y - 0.7 * mm, self.width, height, 2.6 * mm, stroke=0, fill=1)
        c.restoreState()
        c.setFillColor(IVORY_0)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.roundRect(x, y, self.width, height, 2.6 * mm, stroke=1, fill=1)

        top = y + height - self.PAD
        draw_art(c, item, x + self.PAD, top - self.art_h, self.art_w, self.art_h, letter_size=15, cover=self.cover)
        if item.is_favourite:
            draw_heart(c, x + self.width - self.PAD - 1.7 * mm, top - 1.6 * mm, 3.3 * mm, TERRA_600)

        tx = x + self.text_x
        ty = top - self.TITLE_SIZE * 0.82
        c.setFillColor(INK_900)
        c.setFont(self.title_font, self.TITLE_SIZE)
        for line in self.title_lines:
            c.drawString(tx, ty, line)
            ty -= self.TITLE_LEADING
        ty += self.TITLE_LEADING - self.TITLE_SIZE * 0.18
        if self.byline:
            ty -= 1 * mm + 9.4
            c.setFillColor(INK_500)
            c.setFont(self.byline_font, 7.8)
            c.drawString(tx, ty + 1.6, self.byline)
        meta_mid = ty - 2.4 * mm - self.META_H / 2
        mx = tx
        if item.rating:
            for star in range(1, 6):
                draw_star(c, mx + 1.35 * mm, meta_mid, 1.42 * mm, filled=star <= item.rating)
                mx += 3.05 * mm
            mx += 1.6 * mm
        else:
            c.setFillColor(INK_500)
            c.setFont(SANS, 7.2)
            c.drawString(mx, meta_mid - 2.5, "Not rated")
            mx += pdfmetrics.stringWidth("Not rated", SANS, 7.2) + 2.2 * mm
        if self.include_private:  # statuses are personal: the shared page doesn't show them either
            draw_pill(c, mx, meta_mid, item.status)
        if self.labels:
            c.setFillColor(SAGE_700)
            c.setFont(self.labels_font, 7)
            c.drawString(tx, meta_mid - self.META_H / 2 - 1.8 * mm - 6.2, self.labels)


class CardRow(Flowable):
    """Two item cards side by side, drawn at the taller card's height."""

    def __init__(self, items: Sequence[Item], include_private: bool, covers: Covers) -> None:
        super().__init__()
        self.items = list(items)
        self.include_private = include_private
        self.covers = covers

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        card_w = (available_width - COLUMN_GAP) / 2
        self.cards = [_Card(item, card_w, self.include_private, cover_for(self.covers, item)) for item in self.items]
        self.width = available_width
        self.height = max(card.height for card in self.cards)
        return self.width, self.height

    def getSpaceAfter(self) -> float:  # noqa: N802 - ReportLab API
        return ROW_GAP

    def draw(self) -> None:
        for index, card in enumerate(self.cards):
            card.draw(self.canv, index * (card.width + COLUMN_GAP), 0, self.height)


class EmptyState(Flowable):
    """A quiet card for an export with nothing in it."""

    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        style = ParagraphStyle("CurioEmpty", fontName=SANS, fontSize=9.5, leading=14, textColor=INK_500, alignment=1)
        self.para = Paragraph(escape_text(self.message), style)
        self.para_h = self.para.wrap(available_width - 40 * mm, available_height)[1]
        self.width, self.height = available_width, 30 * mm + self.para_h
        return self.width, self.height

    def draw(self) -> None:
        c = self.canv
        c.setFillColor(IVORY_0)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.setDash(2, 2)
        c.roundRect(0, 0, self.width, self.height, 3 * mm, stroke=1, fill=1)
        c.setDash()
        c.setFillColor(INK_900)
        c.setFont(DISPLAY_ITALIC, 17)
        c.drawCentredString(self.width / 2, self.height - 13 * mm, "Nothing here yet")
        self.para.drawOn(c, 20 * mm, 9 * mm)


class NumberedCanvas(Canvas):
    """Holds pages back until the end so every footer can say "Page 2 of 5"."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._pages: list[dict] = []

    def showPage(self) -> None:  # noqa: N802 - ReportLab API
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self.setFillColor(INK_500)
            self.setFont(SANS, 7.5)
            self.drawRightString(PAGE_WIDTH - MARGIN, 9 * mm, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


# Document
def safe_filename(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_name).strip("-").lower()
    return f"curio-{slug or 'collection'}.pdf"


def _page_background(c: Canvas, date_text: str) -> None:
    c.saveState()
    c.setFillColor(IVORY_50)
    c.rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT, stroke=0, fill=1)
    c.setStrokeColor(LINE_STRONG)
    c.setLineWidth(0.5)
    c.line(MARGIN, 13.5 * mm, PAGE_WIDTH - MARGIN, 13.5 * mm)
    c.setFillColor(INK_800)
    c.setFont(DISPLAY, 8.5)
    c.drawString(MARGIN, 9 * mm, APP_NAME)
    c.setFillColor(INK_500)
    c.setFont(SANS, 7.5)
    c.drawString(MARGIN + pdfmetrics.stringWidth(APP_NAME, DISPLAY, 8.5) + 2 * mm, 9 * mm,
                 f"·  Exported {date_text}")
    c.restoreState()


def _running_header(c: Canvas, title: str) -> None:
    """The slim emerald strip at the top of every page after the first."""
    c.saveState()
    c.setFillColor(EMERALD_850)
    c.rect(0, PAGE_HEIGHT - RUNNING_HEADER, PAGE_WIDTH, RUNNING_HEADER, stroke=0, fill=1)
    c.setStrokeColor(GOLD_GLOW)
    c.setStrokeAlpha(0.6)
    c.setLineWidth(0.8)
    c.line(0, PAGE_HEIGHT - RUNNING_HEADER + 0.4, PAGE_WIDTH, PAGE_HEIGHT - RUNNING_HEADER + 0.4)
    logo_h = 6 * mm
    y = PAGE_HEIGHT - RUNNING_HEADER / 2
    x = MARGIN
    c.drawImage(LOGO, x, y - logo_h / 2, width=logo_h * LOGO_RATIO, height=logo_h, mask="auto")
    x += logo_h * LOGO_RATIO + 2 * mm
    c.setFillColor(NIGHT_TEXT)
    c.setFont(DISPLAY, 11.5)
    c.drawString(x, y - 3.6, APP_NAME)
    c.setFillColor(NIGHT_MUTED)
    c.setFont(DISPLAY_ITALIC, 9.5)
    c.drawRightString(PAGE_WIDTH - MARGIN, y - 3, fit_text(title.replace("'", "’"), DISPLAY_ITALIC, 9.5, 110 * mm))
    c.restoreState()


def _group_by_type(items: Sequence[Item]) -> list[tuple[str, list[Item]]]:
    groups: dict[str, list[Item]] = {}
    for item in items:
        groups.setdefault(item.media_type, []).append(item)
    return list(groups.items())


def build_items_pdf(
    *,
    title: str,
    owner_name: str,
    items: Sequence[Item],
    description: str | None = None,
    include_private: bool = True,
    empty_message: str = "There are no items to show yet.",
    kind: str = "Collection",
    accent: str | None = None,
) -> bytes:
    """Render items as an A4 PDF, omitting private fields for shared copies."""
    covers = fetch_covers({cover_key(item) for item in items if item.image_url})
    now = datetime.now()
    date_text = f"{now.day} {now:%B %Y}"
    buffer = BytesIO()
    doc = BaseDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=0,
        bottomMargin=BOTTOM_MARGIN,
        title=f"{title} - {APP_NAME}",
        author=owner_name,
        subject=TAGLINE,
        creator=APP_NAME,
    )
    frame_args = {"leftPadding": 0, "rightPadding": 0, "topPadding": 0, "bottomPadding": 0}
    first = Frame(MARGIN, BOTTOM_MARGIN, CONTENT_WIDTH, PAGE_HEIGHT - BOTTOM_MARGIN, id="first", **frame_args)
    later = Frame(MARGIN, BOTTOM_MARGIN, CONTENT_WIDTH, PAGE_HEIGHT - BOTTOM_MARGIN - RUNNING_HEADER - 8 * mm,
                  id="later", **frame_args)
    doc.addPageTemplates([
        PageTemplate("first", [first], onPage=lambda c, d: _page_background(c, date_text)),
        PageTemplate("later", [later], onPage=lambda c, d: (_page_background(c, date_text),
                                                           _running_header(c, title))),
    ])

    story: list = [
        CoverBand(eyebrow=f"{kind} · Curated by {owner_name}", title=title, accent=accent,
                   description=description, items=items, date_text=date_text, covers=covers),
        NextPageTemplate("later"),
        Spacer(1, 9 * mm),
    ]

    if not items:
        story.append(EmptyState(empty_message))
    for index, (media_type, group) in enumerate(_group_by_type(items)):
        rows = [CardRow(group[i:i + 2], include_private, covers) for i in range(0, len(group), 2)]
        story.append(KeepTogether([TypeHeading(media_type, len(group), first=index == 0), rows[0]]))
        story.extend(rows[1:])

    if include_private:
        noted = [item for item in items if item.notes]
        if noted:
            # Allow for padding outside the note.
            pad = 3.4 * mm
            heading = ParagraphStyle("CurioNotesHeading", fontName=DISPLAY, fontSize=15, leading=18,
                                     textColor=INK_900, spaceBefore=7 * mm, spaceAfter=pad + 3 * mm, keepWithNext=1)
            note = ParagraphStyle("CurioNote", fontName=SANS, fontSize=9, leading=13, textColor=INK_800,
                                  backColor=IVORY_0, borderColor=LINE, borderWidth=0.6, borderRadius=2.6 * mm,
                                  borderPadding=(pad, 4 * mm), leftIndent=4 * mm, rightIndent=4 * mm,
                                  spaceAfter=2 * pad + 3 * mm)
            story.append(Paragraph(f'Personal <font name="{DISPLAY_ITALIC}" color="#b0502b">notes</font>', heading))
            for item in noted:
                title_font = item_font(item.title, bold=True)
                story.append(Paragraph(
                    f'<font name="{title_font}" color="#1e211d">{escape_text(item.title)}</font>'
                    f'<font color="#5f655c" size="7.5">  ·  {escape_text(item.media_label)}</font><br/>{escape_text(item.notes)}',
                    note,
                ))

    doc.build(story, canvasmaker=NumberedCanvas)
    return buffer.getvalue()


def pdf_response(document: bytes, name: str, headers: dict[str, str]) -> Response:
    """Send a PDF as a download."""
    disposition = f'attachment; filename="{safe_filename(name)}"'
    return Response(document, media_type="application/pdf", headers={"Content-Disposition": disposition, **headers})
