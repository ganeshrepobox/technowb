"""A5_DOUBLE -- two compact slips side by side on one A4 sheet.

Ported from the predecessor's ``_draw_a5_double`` (PRINT-LAYOUTS.md B9).

A different design from the three-panel body: a stack of bordered boxes with
a three-column weight table, at much smaller font sizes. No photographs.

**The predecessor labelled BOTH slips ``ORIGINAL COPY``.** FR-809 corrects the
second to ``DUPLICATE COPY`` -- the intent was clearly original plus duplicate,
and two slips both claiming to be the original defeats the point of printing
two. This is a visible change to a slip customers already receive, so
PRINT-LAYOUTS.md B9 flags it as needing the owner's sign-off before release.
"""

from __future__ import annotations

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from technowb.adapters.reportlab_tickets.a4 import draw_overlay_markings
from technowb.ports.ticket_renderer import CompanyHeader, TicketView

__all__ = ["COPY_LABELS", "draw_a5_double", "wrap_to_width"]

TOP_OFFSET = 35.0
MARGIN = 16.0
GAP = 10.0
ROW_HEIGHT = 18.0

# FR-809. The predecessor used ("ORIGINAL COPY", "ORIGINAL COPY").
COPY_LABELS = ("ORIGINAL COPY", "DUPLICATE COPY")


def wrap_to_width(canvas: Canvas, text: str, max_width: float, font: str, size: float) -> list[str]:
    """Wrap on measured width rather than a character count.

    The predecessor's ``_wrap_text``. Unlike the A4 header, which wraps at a
    fixed character count, this measures each candidate line -- the boxes here
    are narrow enough that a character count would overflow on wide glyphs.
    """
    words = str(text).split()
    if not words:
        return []

    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if canvas.stringWidth(candidate, font, size) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _weight_value(kilograms: int | None) -> str:
    """The weight table prints bare numbers -- the unit is the column header."""
    return "" if kilograms is None else str(kilograms)


def _draw_slip(
    canvas: Canvas,
    ticket: TicketView,
    *,
    company: CompanyHeader,
    x1: float,
    x2: float,
    top_y: float,
    label: str,
) -> None:
    width = x2 - x1
    center_x = (x1 + x2) / 2
    max_width = width - 10
    y = top_y

    # ---------------- Header ----------------
    canvas.setFont("Helvetica-Bold", 10)
    for line in wrap_to_width(canvas, company.name, max_width, "Helvetica-Bold", 10):
        canvas.drawCentredString(center_x, y, line)
        y -= ROW_HEIGHT

    canvas.setFont("Helvetica-Bold", 8)
    for line in wrap_to_width(canvas, company.address, max_width, "Helvetica-Bold", 8):
        canvas.drawCentredString(center_x, y, line)
        y -= ROW_HEIGHT - 2

    canvas.drawCentredString(center_x, y, f"GST: {company.gstin}   PH: {company.phone}")
    y -= ROW_HEIGHT + 2

    # ---------------- Copy label ----------------
    canvas.setFont("Helvetica-Bold", 8)
    canvas.drawCentredString(center_x, y, label)
    y -= ROW_HEIGHT

    # ---------------- Bill info box ----------------
    box_h = 36.0
    canvas.rect(x1, y - box_h, width, box_h)
    canvas.setFont("Helvetica-Bold", 7)
    canvas.drawString(x1 + 4, y - 10, f"Bill No : {ticket.ticket_number}")
    canvas.drawRightString(
        x2 - 4, y - 10, f"Date : {ticket.issued_at.strftime('%d-%b-%Y %I:%M:%S %p')}"
    )
    canvas.drawString(x1 + 4, y - 20, f"Vehicle : {ticket.vehicle_number}")
    canvas.drawString(x1 + 4, y - 32, f"Customer : {ticket.party_name}")
    y -= box_h + 16

    # ---------------- Product box ----------------
    box_h = 36.0
    canvas.rect(x1, y - box_h, width, box_h)
    canvas.drawString(x1 + 4, y - 10, f"Product : {ticket.product}")
    canvas.drawString(x1 + 4, y - 20, f"Material : {ticket.material}")
    canvas.drawString(x1 + 4, y - 32, f"Container : {ticket.container_no}")
    y -= box_h + 5

    # ---------------- Weight table ----------------
    table_h = 60.0
    canvas.rect(x1, y - table_h, width, table_h)
    col1 = x1 + (width / 3)
    col2 = x1 + ((width / 3) * 2)
    canvas.line(col1, y, col1, y - table_h)
    canvas.line(col2, y, col2, y - table_h)
    canvas.line(x1, y - 16, x2, y - 16)

    canvas.setFont("Helvetica-Bold", 7)
    canvas.drawCentredString((x1 + col1) / 2, y - 11, "FIRST WT")
    canvas.drawCentredString((col1 + col2) / 2, y - 11, "SECOND WT")
    canvas.drawCentredString((col2 + x2) / 2, y - 11, "NET WT")

    canvas.setFont("Helvetica-Bold", 9)
    canvas.drawCentredString((x1 + col1) / 2, y - 31, _weight_value(ticket.first_weight_kg))
    canvas.drawCentredString((col1 + col2) / 2, y - 31, _weight_value(ticket.second_weight_kg))
    canvas.drawCentredString((col2 + x2) / 2, y - 31, _weight_value(ticket.net_weight_kg))
    y -= table_h + 5

    # ---------------- Charges box ----------------
    box_h = 28.0
    canvas.rect(x1, y - box_h, width, box_h)
    canvas.setFont("Helvetica-Bold", 7)
    canvas.drawString(x1 + 4, y - 11, "Weighment Charges")
    canvas.setFont("Helvetica-Bold", 10)
    charge = "" if ticket.weighment_charge is None else f"{ticket.weighment_charge:.2f}"
    canvas.drawRightString(x2 - 6, y - 11, f"Rs {charge}")

    # FR-1002: the GST total on the second line of the same box, which has the
    # room for it. Omitted when GST does not apply.
    if ticket.gst_amount is not None and ticket.gst_amount > 0:
        canvas.setFont("Helvetica-Bold", 7)
        canvas.drawString(x1 + 4, y - 22, f"incl. GST Rs {ticket.gst_amount:.2f}")
        canvas.drawRightString(x2 - 6, y - 22, f"Total Rs {ticket.total_payable:.2f}")

    y -= box_h + 30

    # ---------------- Footer ----------------
    canvas.setFont("Helvetica", 6)
    canvas.drawString(x1 + 4, y, "Driver Signature")
    canvas.drawRightString(x2 - 4, y, "Authorised Signature")
    y -= 10
    canvas.drawCentredString(center_x, y, "Thank You Visit Again")


def draw_a5_double(canvas: Canvas, ticket: TicketView, *, company: CompanyHeader) -> None:
    """Two compact slips side by side. No photographs."""
    width, height = A4
    draw_overlay_markings(canvas, ticket, width, height)

    top_y = height - TOP_OFFSET
    usable = width - (2 * MARGIN) - GAP
    box_width = usable / 2

    left_x1 = MARGIN
    left_x2 = left_x1 + box_width
    right_x1 = left_x2 + GAP
    right_x2 = right_x1 + box_width

    canvas.setLineWidth(1.0)
    _draw_slip(
        canvas, ticket, company=company, x1=left_x1, x2=left_x2, top_y=top_y, label=COPY_LABELS[0]
    )
    _draw_slip(
        canvas,
        ticket,
        company=company,
        x1=right_x1,
        x2=right_x2,
        top_y=top_y,
        label=COPY_LABELS[1],
    )

    canvas.showPage()
