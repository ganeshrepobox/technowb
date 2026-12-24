"""The ticket renderer -- dispatches a layout to its drawing routine.

Implements ``ports.ticket_renderer.TicketRenderer``.

Layouts are added one at a time, each verified by overlay comparison against a
reference slip from the predecessor before it is considered done (see the
`print-parity` skill). ``NotImplementedError`` with a clear message is the
honest state for one that has not been ported yet -- silently falling back to
A4_SINGLE would mean a customer who configured A4_3 gets a different slip and
nobody notices.
"""

from __future__ import annotations

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from technowb.adapters.reportlab_tickets.a4 import draw_a4_single
from technowb.ports.ticket_renderer import (
    CompanyHeader,
    PrinterType,
    PrintLayout,
    TicketView,
)

__all__ = ["LAYOUTS_IMPLEMENTED", "ReportLabTicketRenderer", "layout_for_printer"]

# Ported and ready for overlay verification. The remainder raise rather than
# approximating -- see the module docstring.
LAYOUTS_IMPLEMENTED: frozenset[PrintLayout] = frozenset(
    {
        PrintLayout.A4_SINGLE,
        # PRINT-LAYOUTS.md B8: the predecessor called the same renderer for
        # A5_SINGLE, so it is an alias rather than a second implementation.
        PrintLayout.A5_SINGLE,
    }
)


def layout_for_printer(printer: PrinterType, configured: PrintLayout) -> PrintLayout:
    """Resolve the layout a printer type will actually use.

    PRINT-LAYOUTS.md B1: THERMAL and DOT ignore their configured layout value
    entirely -- the predecessor kept `thermal_layout` and `dot_layout`
    settings and never read them. Preserved so migration carries the old
    values without pretending they do anything.
    """
    if printer is PrinterType.THERMAL:
        return PrintLayout.THERMAL
    if printer is PrinterType.DOT:
        return PrintLayout.DOT
    return configured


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
        if layout not in LAYOUTS_IMPLEMENTED:
            raise NotImplementedError(
                f"Layout {layout} is not ported yet. Implemented: "
                f"{', '.join(sorted(layout_name for layout_name in LAYOUTS_IMPLEMENTED))}. "
                "See the `print-parity` skill -- a layout is not done until it has "
                "passed overlay comparison against a reference slip."
            )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        canvas = Canvas(str(output_path), pagesize=A4)
        canvas.setTitle(f"Weighment slip {ticket.ticket_number}")
        canvas.setSubject(layout.value)

        # A5_SINGLE is an alias (PRINT-LAYOUTS.md B8).
        if layout in (PrintLayout.A4_SINGLE, PrintLayout.A5_SINGLE):
            draw_a4_single(canvas, ticket, company=company)
        else:  # pragma: no cover -- guarded by the check above
            raise NotImplementedError(layout)

        canvas.save()
        return output_path
