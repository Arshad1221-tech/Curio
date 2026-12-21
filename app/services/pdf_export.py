from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    KeepTogether,
    NextPageTemplate,
    PageTemplate,
    Paragraph,
    Spacer,
)

from app.core.config import APP_NAME, TAGLINE
from app.models import Item
from app.services import pdf_covers
from app.services.pdf_layout import (
    _CardRow,
    _cover_key,
    _CoverBand,
    _EmptyState,
    _fit,
    _item_font,
    _NumberedCanvas,
    _text,
    _TypeHeading,
    BOTTOM_MARGIN,
    CONTENT_WIDTH,
    DISPLAY,
    DISPLAY_ITALIC,
    EMERALD_850,
    GOLD_GLOW,
    INK_500,
    INK_800,
    INK_900,
    IVORY_0,
    IVORY_50,
    LINE,
    LINE_STRONG,
    LOGO,
    LOGO_RATIO,
    MARGIN,
    NIGHT_MUTED,
    NIGHT_TEXT,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    RUNNING_HEADER,
    SANS,
)


# Document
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
    c.drawRightString(PAGE_WIDTH - MARGIN, y - 3, _fit(title.replace("'", "’"), DISPLAY_ITALIC, 9.5, 110 * mm))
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
    covers = pdf_covers.fetch_covers({_cover_key(item) for item in items if item.image_url})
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
        _CoverBand(eyebrow=f"{kind} · Curated by {owner_name}", title=title, accent=accent,
                   description=description, items=items, date_text=date_text, covers=covers),
        NextPageTemplate("later"),
        Spacer(1, 9 * mm),
    ]

    if not items:
        story.append(_EmptyState(empty_message))
    for index, (media_type, group) in enumerate(_group_by_type(items)):
        rows = [_CardRow(group[i:i + 2], include_private, covers) for i in range(0, len(group), 2)]
        story.append(KeepTogether([_TypeHeading(media_type, len(group), first=index == 0), rows[0]]))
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
                title_font = _item_font(item.title, bold=True)
                story.append(Paragraph(
                    f'<font name="{title_font}" color="#1e211d">{_text(item.title)}</font>'
                    f'<font color="#5f655c" size="7.5">  ·  {_text(item.media_label)}</font><br/>{_text(item.notes)}',
                    note,
                ))

    doc.build(story, canvasmaker=_NumberedCanvas)
    return buffer.getvalue()
