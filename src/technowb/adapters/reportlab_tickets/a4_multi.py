"""The multi-copy and full-page A4 layouts.

Separated from ``a4.py`` to keep each module readable: that one holds
``A4_SINGLE`` and the shared photo helpers, this one holds the three layouts
built on top of them.

All ported from the predecessor's ``bill_manager.py``:

- ``A4_SINGLE_LARGE`` from ``_draw_a4_single_large`` (PRINT-LAYOUTS.md B5)
- ``A4_2`` from ``_draw_a4_two_bills`` (B6)
- ``A4_3`` from ``_draw_a4_three_bills`` (B7)
"""

from __future__ import annotations

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from technowb.adapters.reportlab_tickets.a4 import (
    MARGIN_X,
    PANEL_MARGIN,
    PHOTO_GAP,
    PHOTO_HEIGHT,
    PHOTO_MARGIN,
    PHOTO_NOMINAL_WIDTH,
    TOP_HALF_SAFETY_GAP,
    TOP_MARGIN,
    draw_image,
    draw_image_centred,
    draw_overlay_markings,
)
from technowb.adapters.reportlab_tickets.common import (
    draw_company_header,
    draw_three_panel_body,
)
from technowb.ports.ticket_renderer import CompanyHeader, TicketView

__all__ = ["draw_a4_2", "draw_a4_3", "draw_a4_single_large"]

# --------------------------------------------------------------------------
# A4_SINGLE_LARGE
# --------------------------------------------------------------------------

LARGE_BOTTOM_MARGIN = 20.0
LARGE_IMAGE_GAP = 10.0


def draw_a4_single_large(canvas: Canvas, ticket: TicketView, *, company: CompanyHeader) -> None:
    """One slip with full-page evidence photographs, camera 1 above camera 2.

    The header and body keep A4_SINGLE's geometry exactly -- including its
    top-half body_bottom -- and only the photo area differs. Images are
    anchored centre here rather than south-west: they sit in a generous band
    and keep their aspect ratio, so a 16:9 frame is letterboxed rather than
    stretched.
    """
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

    top_half_bottom = height / 2 + TOP_HALF_SAFETY_GAP
    body_top = header_y - PANEL_MARGIN
    body_bottom = top_half_bottom + PHOTO_HEIGHT + PHOTO_MARGIN

    draw_three_panel_body(
        canvas,
        x_left=x_left,
        x_right=x_right,
        y_top=body_top,
        y_bottom=body_bottom,
        ticket=ticket,
    )

    photo_area_top = body_bottom - PHOTO_MARGIN
    available = photo_area_top - LARGE_BOTTOM_MARGIN - LARGE_IMAGE_GAP
    image_height = available / 2.0
    image_width = x_right - x_left

    paths = list(ticket.photo_paths)
    for index, bottom in (
        (0, LARGE_BOTTOM_MARGIN + image_height + LARGE_IMAGE_GAP),
        (1, LARGE_BOTTOM_MARGIN),
    ):
        if index < len(paths) and paths[index].exists():
            draw_image_centred(canvas, paths[index], x_left, bottom, image_width, image_height)

    canvas.showPage()


# --------------------------------------------------------------------------
# A4_2
# --------------------------------------------------------------------------

TWO_PANEL_HEIGHT = 140.0
TWO_PANEL_MARGIN = 8.0
TWO_PHOTO_MARGIN = 10.0
TWO_BOTTOM_FLOOR = 20.0
TWO_HALF_GAP = 10.0

# FR-808: the predecessor printed two UNLABELLED copies, so neither half said
# which it was. Added here, and expected to appear in an overlay comparison.
TWO_COPY_LABELS = ("ORIGINAL COPY", "DUPLICATE COPY")


def photo_pair_positions(x_left: float, x_right: float) -> tuple[float, float, float]:
    """Left x, right x and per-image width for a centred side-by-side pair."""
    available = x_right - x_left
    per_image_max = int((available - PHOTO_GAP) / 2)
    img_w = min(PHOTO_NOMINAL_WIDTH, per_image_max)
    total = img_w * 2 + PHOTO_GAP
    start = x_left + int((available - total) / 2)
    return start, start + img_w + PHOTO_GAP, img_w


def resolve_four_slots(paths: tuple[Path, ...]) -> tuple[Path | None, ...]:
    """Spread the available photographs across the four A4_2 slots.

    The predecessor accepted 1, 2, 3 or 4 paths and filled the halves by a
    specific set of rules, reproduced here: a site with two cameras must get
    the same pair on both copies, not one camera on each.
    """
    count = len(paths)
    if count >= 4:
        return (paths[0], paths[1], paths[2], paths[3])
    if count == 3:
        # The predecessor reused photo[1] for the fourth slot.
        return (paths[0], paths[1], paths[2], paths[1])
    if count == 2:
        return (paths[0], paths[1], paths[0], paths[1])
    if count == 1:
        return (paths[0], paths[0], paths[0], paths[0])
    return (None, None, None, None)


def _draw_a4_2_half(
    canvas: Canvas,
    ticket: TicketView,
    *,
    company: CompanyHeader,
    header_y: float,
    floor: float,
    label: str,
    left_photo: Path | None,
    right_photo: Path | None,
    x_left: float,
    x_right: float,
) -> None:
    after_header = draw_company_header(
        canvas, x_left=x_left, x_right=x_right, y=header_y, company=company, center=True
    )

    # FR-808, new: the predecessor printed two UNLABELLED copies, so neither
    # half said which it was.
    #
    # The label is drawn into the existing gap between the header and the
    # panel rather than being given a line of its own. A4_3 can afford a line
    # because the predecessor's A4_3 already has one; A4_2's does not, so
    # reflowing by 10 pt pushed the panels and both photo blocks down by that
    # much on each half -- 36.4% of the slip's ink differed from the
    # predecessor's, purely as a side effect of adding one short caption.
    # FR-800 asks for parity with what it prints; FR-808 asks only for the
    # label, not for the rest of the slip to move.
    canvas.setFont("Helvetica-Bold", 9)
    canvas.drawCentredString((x_left + x_right) / 2, after_header, label)

    body_top = after_header - TWO_PANEL_MARGIN
    body_bottom = body_top - TWO_PANEL_HEIGHT
    # The predecessor's clamp: a tall header must not push this half into the
    # next one.
    if body_bottom < floor:
        body_bottom = floor
        body_top = body_bottom + TWO_PANEL_HEIGHT

    draw_three_panel_body(
        canvas,
        x_left=x_left,
        x_right=x_right,
        y_top=body_top,
        y_bottom=body_bottom,
        ticket=ticket,
    )

    photo_bottom = body_bottom - TWO_PHOTO_MARGIN - PHOTO_HEIGHT
    left_x, right_x, img_w = photo_pair_positions(x_left, x_right)
    if left_photo is not None and left_photo.exists():
        draw_image(canvas, left_photo, left_x, photo_bottom, img_w, PHOTO_HEIGHT)
    if right_photo is not None and right_photo.exists():
        draw_image(canvas, right_photo, right_x, photo_bottom, img_w, PHOTO_HEIGHT)


def draw_a4_2(canvas: Canvas, ticket: TicketView, *, company: CompanyHeader) -> None:
    """The same slip twice on one sheet, each half with its own photographs."""
    width, height = A4
    x_left = MARGIN_X
    x_right = width - MARGIN_X
    half = height / 2.0

    draw_overlay_markings(canvas, ticket, width, height)
    top_left, top_right, bottom_left, bottom_right = resolve_four_slots(ticket.photo_paths)

    _draw_a4_2_half(
        canvas,
        ticket,
        company=company,
        header_y=height - TOP_MARGIN,
        floor=half + TWO_HALF_GAP,
        label=TWO_COPY_LABELS[0],
        left_photo=top_left,
        right_photo=top_right,
        x_left=x_left,
        x_right=x_right,
    )
    _draw_a4_2_half(
        canvas,
        ticket,
        company=company,
        header_y=half - TWO_HALF_GAP,
        floor=TWO_BOTTOM_FLOOR,
        label=TWO_COPY_LABELS[1],
        left_photo=bottom_left,
        right_photo=bottom_right,
        x_left=x_left,
        x_right=x_right,
    )

    # No footer on these copies -- the predecessor omitted it deliberately.
    canvas.showPage()


# --------------------------------------------------------------------------
# A4_3
# --------------------------------------------------------------------------

THREE_MARGIN_X = 30.0
THREE_TOP_MARGIN = 26.0
THREE_BOTTOM_MARGIN = 42.0
THREE_GAP = 8.0
THREE_SECTION_SHRINK = 6.0
THREE_INNER_PAD = 8.0
THREE_COPY_LABELS = ("ORIGINAL COPY", "DUPLICATE COPY", "TRIPLICATE COPY")


def draw_a4_3(canvas: Canvas, ticket: TicketView, *, company: CompanyHeader) -> None:
    """Three copies stacked and labelled, each in its own bordered box.

    The only place the predecessor marked copies at all. No photographs --
    there is not enough vertical room, and it did not attempt any.
    """
    width, height = A4
    x_left = THREE_MARGIN_X
    x_right = width - THREE_MARGIN_X

    draw_overlay_markings(canvas, ticket, width, height)

    usable = height - THREE_TOP_MARGIN - THREE_BOTTOM_MARGIN - (THREE_GAP * 2)
    # Each section is shrunk slightly for a printer-safe bottom margin.
    section_h = (usable / 3) - THREE_SECTION_SHRINK

    def draw_copy(y_top: float, y_bottom: float, label: str) -> None:
        # No setLineWidth here, deliberately. The predecessor sets a width
        # exactly once in the whole file -- 1.3, inside the body panel -- so
        # the FIRST copy's outer border is drawn at the canvas default of 1.0
        # and every later copy inherits 1.3 from the panel drawn for the copy
        # above it. The three borders are therefore not the same weight on a
        # real slip. Resetting to 1.0 here is the obvious tidy-up and makes
        # copies 2 and 3 visibly thinner than the predecessor's (FR-800).
        canvas.rect(x_left, y_bottom, x_right - x_left, y_top - y_bottom)

        y = draw_company_header(
            canvas,
            x_left=x_left + THREE_INNER_PAD,
            x_right=x_right - THREE_INNER_PAD,
            y=y_top - 18,
            company=company,
            center=True,
        )

        canvas.setFont("Helvetica-Bold", 9)
        canvas.drawCentredString(width / 2, y, label)
        y -= 10

        draw_three_panel_body(
            canvas,
            x_left=x_left + THREE_INNER_PAD,
            x_right=x_right - THREE_INNER_PAD,
            y_top=y - 4,
            y_bottom=y_bottom + 12,
            ticket=ticket,
        )

    top1 = height - THREE_TOP_MARGIN
    bottom1 = top1 - section_h
    draw_copy(top1, bottom1, THREE_COPY_LABELS[0])

    top2 = bottom1 - THREE_GAP
    bottom2 = top2 - section_h
    draw_copy(top2, bottom2, THREE_COPY_LABELS[1])

    top3 = bottom2 - THREE_GAP
    draw_copy(top3, THREE_BOTTOM_MARGIN, THREE_COPY_LABELS[2])

    canvas.showPage()
