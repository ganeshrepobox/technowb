"""Thermal roll and dot-matrix layouts.

Ported from the predecessor's ``_create_pdf_thermal`` and ``_create_pdf_dot``
(PRINT-LAYOUTS.md B10, B11). Neither resembles the A4 family: the thermal slip
is a single narrow column, and the dot-matrix form is 80-column monospace text
where the whole layout is column arithmetic.

Three details that look like inconsistencies and are not -- they are what the
predecessor does, and PRINT-LAYOUTS.md records them as parity requirements:

- **The thermal slip prints the date UNCHANGED**, keeping the alphabetic
  month, while the A4 slip converts it to a numeric one (B10).
- **The dot-matrix form says ``AMOUNT``, not ``Weighment Charges``**, and
  uses an uppercase ``KG`` where the others use lowercase ``kg`` (B11).
- **Both ignore their configured layout value.** The predecessor kept
  ``thermal_layout`` and ``dot_layout`` settings and never read them (B1).
"""

from __future__ import annotations

import textwrap

from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

from technowb.ports.ticket_renderer import CompanyHeader, TicketView

__all__ = [
    "DOT_PAGE_SIZE",
    "THERMAL_PAGE_SIZE",
    "dot_centre",
    "dot_left_right",
    "draw_dot_matrix",
    "draw_thermal",
]

# PRINT-LAYOUTS.md B10: sized to match a driver configured for 80 (76) mm so
# the printer does not re-centre the content.
THERMAL_PAGE_SIZE = (78 * mm, 210 * mm)

# B11: full width, about 5.5 inches tall.
DOT_PAGE_SIZE = (210 * mm, 95 * mm)

_THERMAL_LEFT = 2 * mm
_THERMAL_DIVIDER = "-" * 42
_DOT_COLUMNS = 80
_DOT_LINE_HEIGHT = 11.0
_DOT_SIDE_MAX = 38


def _weight(kilograms: int | None, *, unit: str) -> str:
    return f"{kilograms if kilograms is not None else 0} {unit}"


def _charge(ticket: TicketView) -> str:
    if ticket.weighment_charge is None:
        return ""
    return f"{ticket.weighment_charge:.2f}"


def draw_thermal(canvas: Canvas, ticket: TicketView, *, company: CompanyHeader) -> None:
    """One slip on an 80 mm thermal roll. No photographs, one copy."""
    width, height = THERMAL_PAGE_SIZE
    # 8 mm top margin -- the printer adds its own.
    y = height - 8 * mm

    def left(text: str, *, advance: float = 5 * mm) -> None:
        nonlocal y
        canvas.drawString(_THERMAL_LEFT, y, text)
        y -= advance

    def centred(text: str, *, advance: float) -> None:
        nonlocal y
        canvas.drawCentredString(width / 2, y, text)
        y -= advance

    if company.name:
        canvas.setFont("Helvetica-Bold", 16)
        for line in textwrap.wrap(company.name.upper(), 20):
            centred(line, advance=6 * mm)

    if company.address:
        canvas.setFont("Helvetica", 11)
        for line in textwrap.wrap(company.address, 26):
            centred(line, advance=5 * mm)

    if company.gstin:
        canvas.setFont("Helvetica", 11)
        centred(f"GST: {company.gstin}", advance=5 * mm)

    canvas.setFont("Helvetica-Bold", 10)
    left(_THERMAL_DIVIDER)

    canvas.setFont("Helvetica-Bold", 12)
    left(f"Bill No: {ticket.ticket_number}")

    canvas.setFont("Helvetica-Bold", 11)
    # B10: the alphabetic month is kept here, unlike the A4 slip.
    left(f"Date: {ticket.issued_at.strftime('%d-%b-%Y %I:%M:%S %p')}")
    left(f"Customer: {ticket.party_name}")
    left(f"Vehicle: {ticket.vehicle_number}")

    if ticket.product:
        left(f"Product: {ticket.product}")
    if ticket.material:
        left(f"Material: {ticket.material}")

    left(f"First Weight: {_weight(ticket.first_weight_kg, unit='kg')}")
    left(f"Second Weight: {_weight(ticket.second_weight_kg, unit='kg')}")

    canvas.setFont("Helvetica-Bold", 12)
    left(f"Net Weight: {_weight(ticket.net_weight_kg, unit='kg')}", advance=6 * mm)
    left(f"Weighment Charges: Rs {_charge(ticket)}", advance=6 * mm)

    # FR-1002: the GST total, added below the charge. Omitted when GST does
    # not apply, so an unregistered site's slip is unchanged.
    if ticket.gst_amount is not None and ticket.gst_amount > 0:
        canvas.setFont("Helvetica-Bold", 11)
        left(f"GST: Rs {ticket.gst_amount:.2f}")
        left(f"Total: Rs {ticket.total_payable:.2f}", advance=6 * mm)

    # 12 pt, not the 11 pt used for the fields above. The predecessor sets
    # 12 pt for the Net Weight / Weighment Charges pair and then never resets
    # it, so these three lines inherit it -- they are visibly larger than
    # Customer and Vehicle on a real slip. Accidental in origin, but FR-800
    # is parity with what it prints, not with what it meant to print.
    #
    # Set explicitly rather than left to inherit, because our GST block above
    # (which the predecessor has no equivalent of) drops the size to 11 pt
    # when it renders; inheriting would then silently diverge for any site
    # that charges GST.
    canvas.setFont("Helvetica-Bold", 12)
    if ticket.load_location:
        left(f"Load: {ticket.load_location}")
    if ticket.unload_location:
        left(f"Unload: {ticket.unload_location}")
    if ticket.container_no:
        left(f"Container: {ticket.container_no}")

    # FR-811/812: markings the predecessor had no concept of. Plain text on a
    # thermal roll -- a diagonal watermark is not practical at 78 mm.
    for mark in _marks(ticket):
        canvas.setFont("Helvetica-Bold", 12)
        left(mark)

    canvas.setFont("Helvetica-Bold", 10)
    left(_THERMAL_DIVIDER)

    canvas.setFont("Helvetica", 10)
    canvas.drawRightString(width - (8 * mm), y, "Authorised Signature")

    canvas.showPage()


def _marks(ticket: TicketView) -> list[str]:
    marks: list[str] = []
    if ticket.is_cancelled:
        marks.append("*** CANCELLED ***")
    if ticket.reprint_number > 0:
        marks.append(f"*** REPRINT {ticket.reprint_number} ***")
    if ticket.is_simulated:
        marks.append("*** SIMULATED ***")
    if ticket.is_trial:
        marks.append("*** TRIAL VERSION ***")
    return marks


def dot_centre(text: object) -> str:
    """Truncate to 80 columns, then centre within them.

    The predecessor's ``center()`` helper, reproduced exactly -- the whole
    dot-matrix layout is column arithmetic over a monospace font, so a
    different padding rule changes every line on the form.
    """
    return str(text)[:_DOT_COLUMNS].center(_DOT_COLUMNS)


def dot_left_right(left: object, right: object) -> str:
    """Left and right text across 80 columns, each truncated to 38.

    The predecessor's ``lr()`` helper. A minimum two-space gap is kept even
    when both sides are at full length.
    """
    left_text = str(left)[:_DOT_SIDE_MAX]
    right_text = str(right)[:_DOT_SIDE_MAX]
    gap = max(2, _DOT_COLUMNS - len(left_text) - len(right_text))
    return left_text + (" " * gap) + right_text


def draw_dot_matrix(canvas: Canvas, ticket: TicketView, *, company: CompanyHeader) -> None:
    """One slip on 80-column continuous stationery.

    Courier-Bold is not a style choice -- the layout depends on every glyph
    having the same width. The printer's own carbon copies provide duplicates,
    so only one copy is drawn.
    """
    width, height = DOT_PAGE_SIZE
    canvas.setFont("Courier-Bold", 10)

    y = height - 15.0

    def line(text: str = "") -> None:
        nonlocal y
        canvas.drawCentredString(width / 2, y, text)
        y -= _DOT_LINE_HEIGHT

    line("=" * _DOT_COLUMNS)
    if company.name:
        line(dot_centre(company.name.upper()))
    for wrapped in textwrap.wrap(company.address, _DOT_COLUMNS):
        line(dot_centre(wrapped))
    line(dot_centre(f"GST: {company.gstin}   PH: {company.phone}"))
    line("-" * _DOT_COLUMNS)

    line(
        dot_left_right(
            f"BILL NO : {ticket.ticket_number}",
            f"DATE : {ticket.issued_at.strftime('%d-%b-%Y %I:%M:%S %p')}",
        )
    )
    line("-" * _DOT_COLUMNS)

    line(dot_left_right(f"VEHICLE : {ticket.vehicle_number}", f"CUSTOMER : {ticket.party_name}"))
    line(dot_left_right(f"PRODUCT : {ticket.product}", f"MATERIAL : {ticket.material}"))
    line(f"CONTAINER : {ticket.container_no}")
    line("-" * _DOT_COLUMNS)

    # B11: uppercase KG here, where the A4 and thermal slips use lowercase kg.
    line(f"FIRST WT  : {_weight(ticket.first_weight_kg, unit='KG')}")
    line(f"SECOND WT : {_weight(ticket.second_weight_kg, unit='KG')}")
    line(f"NET WT    : {_weight(ticket.net_weight_kg, unit='KG')}")
    line("-" * _DOT_COLUMNS)

    # B11: the predecessor labels this AMOUNT, not Weighment Charges.
    line(f"AMOUNT    : Rs {_charge(ticket)}")
    if ticket.gst_amount is not None and ticket.gst_amount > 0:
        line(f"GST       : Rs {ticket.gst_amount:.2f}")
        line(f"TOTAL     : Rs {ticket.total_payable:.2f}")
    line("-" * _DOT_COLUMNS)

    for mark in _marks(ticket):
        line(dot_centre(mark))
    if _marks(ticket):
        line("-" * _DOT_COLUMNS)

    line(" " * 52 + "AUTHORISED SIGNATURE")
    line(dot_centre("THANK YOU VISIT AGAIN"))
    line("=" * _DOT_COLUMNS)

    canvas.showPage()
