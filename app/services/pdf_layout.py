from __future__ import annotations

import logging
import math
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from app.core.config import APP_DIR, STATIC_DIR
from app.core.constants import MEDIA_TYPES, SQUARE_ARTWORK_TYPES, STATUSES
from app.models import Item
from app.services import pdf_covers


logger = logging.getLogger(__name__)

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
FONT_DIR = APP_DIR / "assets" / "fonts"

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
    meta = MEDIA_TYPES.get(media_type, MEDIA_TYPES["other"])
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
    return MEDIA_TYPES.get(item.media_type, MEDIA_TYPES["other"])["label"][0]


def art_size(media_type: str, width: float) -> tuple[float, float]:
    """Use square music covers and portrait posters."""
    return (width, width) if media_type in SQUARE_ARTWORK_TYPES else (width, width * pdf_covers.PORTRAIT)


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
