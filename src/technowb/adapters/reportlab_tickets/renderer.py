"""The ticket renderer -- dispatches a layout to its drawing routine.

Implements ``ports.ticket_renderer.TicketRenderer``.

All eight layouts are ported. **Ported is not verified**: FR-800 requires an
overlay comparison against a reference slip from the predecessor, and those do
not exist yet. ``tests/fixtures/reference_slips/PARITY.md`` records the state
per layout; see the `print-parity` skill.
"""

from __future__ import annotations

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from technowb.adapters.reportlab_tickets.a4 import draw_a4_single
from technowb.adapters.reportlab_tickets.a4_multi import (
    draw_a4_2,
    draw_a4_3,
    draw_a4_single_large,
)
from technowb.adapters.reportlab_tickets.a5_double import draw_a5_double
from technowb.adapters.reportlab_tickets.roll import (
    DOT_PAGE_SIZE,
    THERMAL_PAGE_SIZE,
    draw_dot_matrix,
    draw_thermal,
)
from technowb.ports.ticket_renderer import (
    CompanyHeader,
    PrinterType,
    PrintLayout,
    TicketView,
)

__all__ = ["ReportLabTicketRenderer", "layout_for_printer", "page_size_for"]

# PRINT-LAYOUTS.md B8: A5_SINGLE is an ALIAS of A4_SINGLE, not a second
# implementation -- the predecessor called the same renderer for both.
_DRAW: dict[PrintLayout, object] = {
    PrintLayout.A4_SINGLE: draw_a4_single,
    PrintLayout.A5_SINGLE: draw_a4_single,
    PrintLayout.A4_SINGLE_LARGE: draw_a4_single_large,
    PrintLayout.A4_2: draw_a4_2,
    PrintLayout.A4_3: draw_a4_3,
    PrintLayout.A5_DOUBLE: draw_a5_double,
    PrintLayout.THERMAL: draw_thermal,
    PrintLayout.DOT: draw_dot_matrix,
}

# Only these two depart from A4. Everything in the LASER family uses an A4
# sheet, including the misleadingly named A5_* layouts (B1).
_PAGE_SIZES: dict[PrintLayout, tuple[float, float]] = {
    PrintLayout.THERMAL: THERMAL_PAGE_SIZE,
    PrintLayout.DOT: DOT_PAGE_SIZE,
}


def layout_for_printer(printer: PrinterType, configured: PrintLayout) -> PrintLayout:
    """Resolve the layout a printer type will actually use.

    PRINT-LAYOUTS.md B1: THERMAL and DOT ignore their configured layout value
    entirely -- the predecessor kept `thermal_layout` and `dot_layout` settings
    and never read them. Preserved so migration carries the old values across
    without pretending they do anything.
    """
    if printer is PrinterType.THERMAL:
        return PrintLayout.THERMAL
    if printer is PrinterType.DOT:
        return PrintLayout.DOT
    return configured


def page_size_for(layout: PrintLayout) -> tuple[float, float]:
    """The page size a layout draws on."""
    return _PAGE_SIZES.get(layout, A4)


class ReportLabTicketRenderer:
    """Renders slips with ReportLab.

    ReportLab is retained from the predecessor precisely because its layout
    code ports across almost unchanged, which is what makes FR-800's exact
    parity achievable at all (docs/TECH-STACK.md 2.1).
    """

    def render(
        self,
        ticket: TicketView,
        *,
        company: CompanyHeader,
        layout: PrintLayout,
        output_path: Path,
    ) -> Path:
        draw = _DRAW.get(layout)
        if draw is None:  # pragma: no cover -- every PrintLayout is mapped
            raise NotImplementedError(f"No renderer registered for layout {layout}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        canvas = Canvas(str(output_path), pagesize=page_size_for(layout))
        canvas.setTitle(f"Weighment slip {ticket.ticket_number}")
        canvas.setSubject(layout.value)

        draw(canvas, ticket, company=company)  # type: ignore[operator]

        canvas.save()
        return output_path
