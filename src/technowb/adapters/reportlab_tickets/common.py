"""Shared A4 drawing primitives -- the company header and the three-panel body.

**Ported coordinate-for-coordinate from the predecessor's
``utils/bill_manager.py``**, because FR-800 makes exact parity a hard business
requirement and these two functions are what every A4 layout is built from.

docs/PRINT-LAYOUTS.md records the structure -- 38/30/32 panel widths, the font
sizes, the exact strings. It does NOT record every vertical delta, because it
was written as a specification rather than a transcription. Those deltas are
here, taken from the source, and they are what makes an overlay comparison
pass rather than merely look close:

- header: 22 pt after a single-line company name, 18 pt per wrapped line,
  14 pt after each address line, 16 pt after GST and after Phone
- left panel: 18 pt after Bill No, 14 pt per date line, then **11 pt** per
  field line -- tighter than the date's 14, which is easy to miss
- middle panel: 20 after WEIGHTS, 16 after each label, 22 / 24 after the
  first two values, 18 before the net value
- right panel: 24 after CHARGES, 20 after the label, then 40 before the
  signature line

Do not "tidy" these numbers. They are the layout.
"""

from __future__ import annotations

import textwrap
from datetime import datetime
from decimal import Decimal

from reportlab.pdfgen.canvas import Canvas

from technowb.ports.ticket_renderer import CompanyHeader, TicketView

__all__ = [
    "CM_TO_PT",
    "cm",
    "draw_company_header",
    "draw_three_panel_body",
    "format_slip_datetime",
]

CM_TO_PT = 72.0 / 2.54

# Panel split -- PRINT-LAYOUTS.md B3.
_COL1_SHARE = 0.38
_COL2_SHARE = 0.30

# Narrow-header thresholds. The company name wraps only in the cramped boxes
# of A4_3; wide layouts keep it on one line even if it overruns slightly.
_NARROW_WIDTH = 320
_VERY_NARROW_WIDTH = 260


def cm(value: float) -> float:
    """Centimetres to points."""
    return value * CM_TO_PT


def format_slip_datetime(moment: datetime) -> str:
    """The A4 slip's date format.

    PRINT-LAYOUTS.md B3.1: the slip shows a NUMERIC month,
    ``%d-%m-%Y %I:%M:%S %p``, while the grid and exports keep the alphabetic
    one. The predecessor reformatted on the way to the page; reproduce it.
    """
    return moment.strftime("%d-%m-%Y %I:%M:%S %p")


def draw_company_header(
    canvas: Canvas,
    *,
    x_left: float,
    x_right: float,
    y: float,
    company: CompanyHeader,
    center: bool = True,
) -> float:
    """Draw the header and return the new y.

    Wrapping is width-dependent and deliberately asymmetric: the name wraps
    only below 320 pt, the address wraps at 80 characters when centred and 40
    when left-aligned.
    """
    width = x_right - x_left
    mid_x = x_left + width / 2

    def place(text: str) -> None:
        if center:
            canvas.drawCentredString(mid_x, y, text)
        else:
            canvas.drawString(x_left, y, text)

    if company.name:
        canvas.setFont("Helvetica-Bold", 20)
        if width < _NARROW_WIDTH:
            max_chars = 22 if width < _VERY_NARROW_WIDTH else 28
            for line in textwrap.wrap(company.name.upper(), max_chars):
                place(line)
                y -= 18
        else:
            place(company.name.upper())
            y -= 22

    if company.address:
        canvas.setFont("Helvetica", 11)
        for line in textwrap.wrap(company.address, 80 if center else 40):
            place(line)
            y -= 14

    if company.gstin:
        canvas.setFont("Helvetica", 11)
        place(f"GST: {company.gstin}")
        y -= 16

    if company.phone:
        canvas.setFont("Helvetica", 11)
        place(f"Phone: {company.phone}")
        y -= 16

    return y


def _weight_text(kilograms: int | None) -> str:
    """Weights print with a lowercase ``kg`` suffix (PRINT-LAYOUTS.md B13).

    A missing weight prints as ``0 kg``, which is what the predecessor did --
    a pending slip shows ``0 kg`` for the second weight rather than a blank.
    """
    return f"{kilograms if kilograms is not None else 0} kg"


def _charge_text(amount: Decimal | None) -> str:
    """``Rs`` as an ASCII prefix, not the rupee sign (PRINT-LAYOUTS.md B13).

    The predecessor printed whatever free text the operator typed. The amount
    is now validated and Decimal (FR-409), so it formats to two places.
    """
    if amount is None:
        return "Rs "
    return f"Rs {amount:.2f}"


def draw_three_panel_body(
    canvas: Canvas,
    *,
    x_left: float,
    x_right: float,
    y_top: float,
    y_bottom: float,
    ticket: TicketView,
) -> float:
    """Draw the body panels and return the bottom actually used.

    Three vertical panels inside a rounded rectangle: details, WEIGHTS,
    CHARGES. This is the shape customers and auditors recognise.
    """
    width = x_right - x_left
    col1_w = width * _COL1_SHARE
    col2_w = width * _COL2_SHARE

    col1_x = x_left
    col2_x = col1_x + col1_w
    col3_x = col2_x + col2_w

    panel_bottom = y_bottom

    canvas.setLineWidth(1.3)
    canvas.roundRect(x_left, panel_bottom, width, y_top - panel_bottom, 8, stroke=1, fill=0)
    canvas.line(col2_x, panel_bottom, col2_x, y_top)
    canvas.line(col3_x, panel_bottom, col3_x, y_top)

    pad = 12

    # ---------------- Left panel: details ----------------
    y = y_top - pad - 4
    left_x = col1_x + pad

    canvas.setFont("Helvetica-Bold", 13)
    canvas.drawString(left_x, y, f"Bill No: {ticket.ticket_number}")
    y -= 18

    canvas.setFont("Helvetica-Bold", 11)
    for line in textwrap.wrap(f"Date: {format_slip_datetime(ticket.issued_at)}", 28):
        canvas.drawString(left_x, y, line)
        y -= 14

    # NOTE: 11 pt per line here, not 14. Taken from the source.
    canvas.setFont("Helvetica-Bold", 11)
    for label, value in (
        ("Customer", ticket.party_name),
        ("Vehicle", ticket.vehicle_number),
        ("Product", ticket.product),
        ("Material", ticket.material),
        ("Load Location", ticket.load_location),
        ("Unload Location", ticket.unload_location),
        ("Container No", ticket.container_no),
    ):
        for line in textwrap.wrap(f"{label}: {value or ''}", 28):
            canvas.drawString(left_x, y, line)
            y -= 11

    # BR-403: a customer must be able to see their net came from a stored
    # figure rather than two live weighings. The predecessor had no such mode,
    # so this line is new -- it appears only when the mode was used.
    if ticket.stored_tare_used and ticket.stored_tare_captured_at is not None:
        captured = ticket.stored_tare_captured_at.strftime("%d-%m-%Y")
        for line in textwrap.wrap(f"Stored tare {ticket.stored_tare_kg} kg of {captured}", 28):
            canvas.drawString(left_x, y, line)
            y -= 11

    # ---------------- Middle panel: WEIGHTS ----------------
    mid_x = col2_x + pad
    y_mid = y_top - pad - 4

    canvas.setFont("Helvetica-Bold", 13)
    canvas.drawString(mid_x, y_mid, "WEIGHTS")
    y_mid -= 20

    canvas.setFont("Helvetica-Bold", 11)
    canvas.drawString(mid_x, y_mid, "First Weight:")
    y_mid -= 16
    canvas.setFont("Helvetica-Bold", 16)
    canvas.drawString(mid_x, y_mid, _weight_text(ticket.first_weight_kg))
    y_mid -= 22

    canvas.setFont("Helvetica-Bold", 11)
    canvas.drawString(mid_x, y_mid, "Second Weight:")
    y_mid -= 16
    canvas.setFont("Helvetica-Bold", 16)
    canvas.drawString(mid_x, y_mid, _weight_text(ticket.second_weight_kg))
    y_mid -= 24

    canvas.setFont("Helvetica-Bold", 11)
    canvas.drawString(mid_x, y_mid, "Net Weight:")
    y_mid -= 18
    canvas.setFont("Helvetica-Bold", 18)
    canvas.drawString(mid_x, y_mid, _weight_text(ticket.net_weight_kg))

    # ---------------- Right panel: CHARGES ----------------
    right_x = col3_x + pad
    y_right = y_top - pad - 4

    canvas.setFont("Helvetica-Bold", 13)
    canvas.drawString(right_x, y_right, "CHARGES")
    y_right -= 24

    canvas.setFont("Helvetica-Bold", 11)
    canvas.drawString(right_x, y_right, "Weighment Charges:")
    y_right -= 20

    canvas.setFont("Helvetica-Bold", 20)
    canvas.drawString(right_x, y_right, _charge_text(ticket.weighment_charge))

    # FR-1002: the GST breakdown is an addition to the predecessor's panel,
    # inserted below the charge and above the signature so the recognisable
    # shape is preserved. Shown only when GST actually applies.
    if ticket.gst_amount is not None and ticket.gst_amount > 0:
        y_right -= 18
        canvas.setFont("Helvetica", 9)
        canvas.drawString(right_x, y_right, f"Taxable: Rs {ticket.gst_taxable:.2f}")
        y_right -= 11
        if ticket.igst_amount and ticket.igst_amount > 0:
            canvas.drawString(right_x, y_right, f"IGST: Rs {ticket.igst_amount:.2f}")
            y_right -= 11
        else:
            canvas.drawString(right_x, y_right, f"CGST: Rs {ticket.cgst_amount:.2f}")
            y_right -= 11
            canvas.drawString(right_x, y_right, f"SGST: Rs {ticket.sgst_amount:.2f}")
            y_right -= 11
        canvas.setFont("Helvetica-Bold", 11)
        canvas.drawString(right_x, y_right, f"Total: Rs {ticket.total_payable:.2f}")
        y_right -= 11

    y_right -= 40

    canvas.setFont("Helvetica-Bold", 10)
    canvas.drawString(right_x, y_right, "Authorised Signature")

    return panel_bottom
