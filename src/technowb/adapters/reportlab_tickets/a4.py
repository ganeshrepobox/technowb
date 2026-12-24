"""A4 laser layouts.

``A4_SINGLE`` is ported from the predecessor's ``_draw_a4_single``. Its
defining constraint is that **everything stays in the top half of the sheet**
so one page can be cut into two slips -- a deliberate paper-cost decision by
the business (FR-801), not an oversight to tidy away.

Geometry, from the source rather than from the specification:

    margin_x        40
    top_margin      20          header starts at page_height - 20
    TOP_HALF_BOTTOM page_height / 2 + 15      hard floor, 15 pt safety gap
    panel_margin    10          body_top = header_y - 10
    photo_margin    6
    photo height    5 cm        141.73 pt
    photo width     9 cm        255.12 pt nominal, capped to fit
    img_gap         8           between two photos
"""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from technowb.adapters.reportlab_tickets.common import (
    cm,
    draw_company_header,
    draw_three_panel_body,
)
from technowb.ports.ticket_renderer import CompanyHeader, TicketView

__all__ = [
    "draw_a4_single",
    "draw_image",
    "draw_image_centred",
    "draw_overlay_markings",
]

MARGIN_X = 40.0
TOP_MARGIN = 20.0
TOP_HALF_SAFETY_GAP = 15.0
PANEL_MARGIN = 10.0
PHOTO_MARGIN = 6.0
PHOTO_HEIGHT = cm(5.0)
PHOTO_NOMINAL_WIDTH = cm(9.0)
PHOTO_GAP = 8.0

# Watermark font bounds -- see draw_overlay_markings.
MARK_FONT_MAX = 44.0
MARK_FONT_MIN = 14.0


def draw_overlay_markings(canvas: Canvas, ticket: TicketView, width: float, height: float) -> None:
    """Diagonal watermarks for a ticket that is not a pristine original.

    PRINT-LAYOUTS.md B14. None of these existed in the predecessor, and their
    absence is a real exposure: a reprint was byte-identical to the original,
    which is how a weighbridge gets defrauded (FR-811, FR-812).

    Drawn first so the body overprints it, and in light grey so it marks the
    slip without making it unreadable.
    """
    marks: list[str] = []
    if ticket.is_cancelled:
        marks.append("CANCELLED")
    if ticket.reprint_number > 0:
        marks.append(f"REPRINT {ticket.reprint_number}")
    if ticket.is_simulated:
        marks.append("SIMULATED")
    if ticket.is_trial:
        marks.append("TRIAL VERSION")
    if not marks:
        return

    # The font is sized to the longest mark rather than fixed.
    #
    # At a fixed 44 pt the wording "SIMULATED - NOT A REAL WEIGHMENT" ran off
    # both edges of the rotated page and the slip read "ULATED - NOT A REAL
    # WEIGHME". A marking that is itself unreadable fails the requirement it
    # exists to satisfy (FR-528, FR-811, FR-812), so it must fit by
    # construction and not by the author having chosen short enough words.
    usable = (width**2 + height**2) ** 0.5 * 0.8
    longest = max(marks, key=len)
    font_size = MARK_FONT_MAX
    while (
        font_size > MARK_FONT_MIN
        and canvas.stringWidth(longest, "Helvetica-Bold", font_size) > usable
    ):
        font_size -= 2

    canvas.saveState()
    canvas.setFillGray(0.85)
    canvas.setFont("Helvetica-Bold", font_size)
    canvas.translate(width / 2, height * 0.72)
    canvas.rotate(30)
    for index, mark in enumerate(marks):
        canvas.drawCentredString(0, -index * (font_size * 1.2), mark)
    canvas.restoreState()


def _draw_photos(
    canvas: Canvas,
    *,
    photo_paths: tuple[Path, ...],
    x_left: float,
    x_right: float,
    bottom: float,
) -> None:
    """One photo centred, or two side by side as a centred pair.

    A missing or unreadable file is skipped silently HERE -- the slip must
    still print. The operator is warned separately (FR-817), which the
    predecessor failed to do: a ticket printed without its evidence
    photograph and nobody was told (defect D25).
    """
    available = x_right - x_left
    existing = [p for p in photo_paths if p.exists()]
    if not existing:
        return

    if len(existing) == 1:
        img_w = min(PHOTO_NOMINAL_WIDTH, available)
        img_left = x_left + int((available - img_w) / 2)
        draw_image(canvas, existing[0], img_left, bottom, img_w, PHOTO_HEIGHT)
        return

    per_image_max = int((available - PHOTO_GAP) / 2)
    img_w = min(PHOTO_NOMINAL_WIDTH, per_image_max)
    total_w = img_w * 2 + PHOTO_GAP
    start_left = x_left + int((available - total_w) / 2)

    draw_image(canvas, existing[0], start_left, bottom, img_w, PHOTO_HEIGHT)
    draw_image(canvas, existing[1], start_left + img_w + PHOTO_GAP, bottom, img_w, PHOTO_HEIGHT)


def draw_image(canvas: Canvas, path: Path, x: float, y: float, width: float, height: float) -> None:
    # A corrupt or unreadable JPEG must not lose the ticket; the operator is
    # warned separately (FR-817), which the predecessor failed to do.
    with suppress(Exception):
        canvas.drawImage(
            str(path), x, y, width=width, height=height, preserveAspectRatio=True, anchor="sw"
        )


def draw_a4_single(canvas: Canvas, ticket: TicketView, *, company: CompanyHeader) -> None:
    """Draw one slip confined to the top half of an A4 sheet."""
    width, height = A4
    x_left = MARGIN_X
    x_right = width - MARGIN_X

    draw_overlay_markings(canvas, ticket, width, height)

    header_y = draw_company_header(
        canvas,
        x_left=x_left,
        x_right=x_right,
        y=height - TOP_MARGIN,
        company=company,
        center=True,
    )

    # The hard floor. Nothing in this layout goes below it.
    top_half_bottom = height / 2 + TOP_HALF_SAFETY_GAP

    body_top = header_y - PANEL_MARGIN
    body_bottom = top_half_bottom + PHOTO_HEIGHT + PHOTO_MARGIN
    # The predecessor's clamp, kept: a very tall header must not push the
    # panels below the mid-page line.
    body_bottom = max(body_bottom, top_half_bottom)

    draw_three_panel_body(
        canvas,
        x_left=x_left,
        x_right=x_right,
        y_top=body_top,
        y_bottom=body_bottom,
        ticket=ticket,
    )

    _draw_photos(
        canvas,
        photo_paths=ticket.photo_paths,
        x_left=x_left,
        x_right=x_right,
        bottom=top_half_bottom,
    )

    # No footer on A4_SINGLE -- the predecessor omitted it deliberately.
    canvas.showPage()


def draw_image_centred(
    canvas: Canvas, path: Path, x: float, y: float, width: float, height: float
) -> None:
    """As :func:`draw_image` but anchored centre.

    Used by A4_SINGLE_LARGE, whose photographs sit in a generous band: centring
    letterboxes a 16:9 frame rather than stretching it.
    """
    with suppress(Exception):
        canvas.drawImage(
            str(path), x, y, width=width, height=height, preserveAspectRatio=True, anchor="c"
        )
