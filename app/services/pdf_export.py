from __future__ import annotations

import re
import unicodedata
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
from app.services import pdf_covers, pdf_layout as layout
from app.services.pdf_components import CardRow, CoverBand, EmptyState, NumberedCanvas, TypeHeading


def safe_filename(name: str, default: str = "collection") -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_name).strip("-").lower()
    return f"curio-{slug or default}.pdf"


def _page_background(c: Canvas, date_text: str) -> None:
    c.saveState()
    c.setFillColor(layout.IVORY_50)
    c.rect(0, 0, layout.PAGE_WIDTH, layout.PAGE_HEIGHT, stroke=0, fill=1)
    c.setStrokeColor(layout.LINE_STRONG)
    c.setLineWidth(0.5)
    c.line(layout.MARGIN, 13.5 * mm, layout.PAGE_WIDTH - layout.MARGIN, 13.5 * mm)
    c.setFillColor(layout.INK_800)
    c.setFont(layout.DISPLAY, 8.5)
    c.drawString(layout.MARGIN, 9 * mm, APP_NAME)
    c.setFillColor(layout.INK_500)
    c.setFont(layout.SANS, 7.5)
    c.drawString(layout.MARGIN + pdfmetrics.stringWidth(APP_NAME, layout.DISPLAY, 8.5) + 2 * mm, 9 * mm,
                 f"·  Exported {date_text}")
    c.restoreState()


def _running_header(c: Canvas, title: str) -> None:
    """The slim emerald strip at the top of every page after the first."""
    c.saveState()
    c.setFillColor(layout.EMERALD_850)
    c.rect(0, layout.PAGE_HEIGHT - layout.RUNNING_HEADER, layout.PAGE_WIDTH, layout.RUNNING_HEADER, stroke=0, fill=1)
    c.setStrokeColor(layout.GOLD_GLOW)
    c.setStrokeAlpha(0.6)
    c.setLineWidth(0.8)
    c.line(0, layout.PAGE_HEIGHT - layout.RUNNING_HEADER + 0.4, layout.PAGE_WIDTH, layout.PAGE_HEIGHT - layout.RUNNING_HEADER + 0.4)
    logo_h = 6 * mm
    y = layout.PAGE_HEIGHT - layout.RUNNING_HEADER / 2
    x = layout.MARGIN
    c.drawImage(layout.LOGO, x, y - logo_h / 2, width=logo_h * layout.LOGO_RATIO, height=logo_h, mask="auto")
    x += logo_h * layout.LOGO_RATIO + 2 * mm
    c.setFillColor(layout.NIGHT_TEXT)
    c.setFont(layout.DISPLAY, 11.5)
    c.drawString(x, y - 3.6, APP_NAME)
    c.setFillColor(layout.NIGHT_MUTED)
    c.setFont(layout.DISPLAY_ITALIC, 9.5)
    c.drawRightString(layout.PAGE_WIDTH - layout.MARGIN, y - 3, layout.fit_text(title.replace("'", "’"), layout.DISPLAY_ITALIC, 9.5, 110 * mm))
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
    covers = pdf_covers.fetch_covers({layout.cover_key(item) for item in items if item.image_url})
    now = datetime.now()
    date_text = f"{now.day} {now:%B %Y}"
    buffer = BytesIO()
    doc = BaseDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=layout.MARGIN,
        rightMargin=layout.MARGIN,
        topMargin=0,
        bottomMargin=layout.BOTTOM_MARGIN,
        title=f"{title} - {APP_NAME}",
        author=owner_name,
        subject=TAGLINE,
        creator=APP_NAME,
    )
    frame_args = {"leftPadding": 0, "rightPadding": 0, "topPadding": 0, "bottomPadding": 0}
    first = Frame(layout.MARGIN, layout.BOTTOM_MARGIN, layout.CONTENT_WIDTH, layout.PAGE_HEIGHT - layout.BOTTOM_MARGIN, id="first", **frame_args)
    later = Frame(layout.MARGIN, layout.BOTTOM_MARGIN, layout.CONTENT_WIDTH, layout.PAGE_HEIGHT - layout.BOTTOM_MARGIN - layout.RUNNING_HEADER - 8 * mm,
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
            heading = ParagraphStyle("CurioNotesHeading", fontName=layout.DISPLAY, fontSize=15, leading=18,
                                     textColor=layout.INK_900, spaceBefore=7 * mm, spaceAfter=pad + 3 * mm, keepWithNext=1)
            note = ParagraphStyle("CurioNote", fontName=layout.SANS, fontSize=9, leading=13, textColor=layout.INK_800,
                                  backColor=layout.IVORY_0, borderColor=layout.LINE, borderWidth=0.6, borderRadius=2.6 * mm,
                                  borderPadding=(pad, 4 * mm), leftIndent=4 * mm, rightIndent=4 * mm,
                                  spaceAfter=2 * pad + 3 * mm)
            story.append(Paragraph(f'Personal <font name="{layout.DISPLAY_ITALIC}" color="#b0502b">notes</font>', heading))
            for item in noted:
                title_font = layout.item_font(item.title, bold=True)
                story.append(Paragraph(
                    f'<font name="{title_font}" color="#1e211d">{layout.escape_text(item.title)}</font>'
                    f'<font color="#5f655c" size="7.5">  ·  {layout.escape_text(item.media_label)}</font><br/>{layout.escape_text(item.notes)}',
                    note,
                ))

    doc.build(story, canvasmaker=NumberedCanvas)
    return buffer.getvalue()
