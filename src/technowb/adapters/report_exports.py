"""Exporting a report to Excel, CSV and PDF -- FR-1120 to FR-1125.

All three take the same ``ReportResult``, so FR-1123's "totals appear in
every output" is true because there is one definition of what the totals
are, not because three writers were kept in step. The predecessor had totals
in Excel only, written to **hard-coded column indices** -- which is why its
charges total appeared under Net Weight (defect D7).

The PDF carries what FR-1122 asks for and the predecessor's did not: the
company header and GSTIN, the report title, the filter criteria, page
numbers and a printed-on timestamp. A report that does not say how it was
filtered is a page of numbers nobody can reproduce.
"""

from __future__ import annotations

import csv
import logging
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from technowb.core.reporting import Align, Column, ColumnKind, ReportResult
from technowb.ports.ticket_renderer import CompanyHeader

__all__ = ["export_csv", "export_excel", "export_pdf", "suggested_filename"]

log = logging.getLogger(__name__)

_TOTALS_LABEL = "TOTAL"


def suggested_filename(result: ReportResult, extension: str) -> str:
    """FR-1124: one naming convention across all three formats.

    The predecessor suggested a filename for Excel and none at all for PDF,
    so a folder of exports had no order to it.
    """
    stamp = f"{result.generated_at:%Y%m%d-%H%M}"
    slug = result.title.lower().replace(" ", "-").replace("/", "-")
    return f"technowb-{slug}-{stamp}.{extension.lstrip('.')}"


def format_value(column: Column, value: object) -> str:
    """One rendering of a value, shared by every output and the grid."""
    if value is None or value == "":
        return ""
    if column.kind is ColumnKind.DATETIME:
        if isinstance(value, datetime):
            # FR-1110, defect D8: the time is part of it. The predecessor's
            # Time column was permanently blank because its writer never
            # emitted one.
            return f"{value:%d-%m-%Y %H:%M:%S}"
        return str(value)
    if column.kind is ColumnKind.MONEY:
        return f"{Decimal(str(value)):.2f}"
    if column.kind in (ColumnKind.WEIGHT, ColumnKind.INTEGER):
        return f"{int(str(value)):,}"
    return str(value)


# --------------------------------------------------------------- CSV


def export_csv(result: ReportResult, path: Path) -> Path:
    """FR-1120. The format the predecessor did not offer at all.

    Written with a BOM so Excel opens it as UTF-8 rather than mangling a
    party name with an accent in it -- `utf-8-sig` is the difference between
    a file that works when double-clicked and one that does not.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([column.title for column in result.columns])
        for row in result.rows:
            writer.writerow(
                [format_value(column, row.get(column.key)) for column in result.columns]
            )
        writer.writerow([])
        writer.writerow(_totals_row(result))
    return path


def _totals_row(result: ReportResult) -> list[str]:
    """The totals, each under its own column -- FR-1123, defect D7."""
    cells: list[str] = []
    for index, column in enumerate(result.columns):
        total = result.total_for(column)
        if total is not None:
            cells.append(format_value(column, total))
        elif index == 0:
            cells.append(_TOTALS_LABEL)
        else:
            cells.append("")
    return cells


# ------------------------------------------------------------- Excel


def export_excel(result: ReportResult, path: Path) -> Path:
    """FR-1120, FR-1123."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = result.title[:31]  # Excel's sheet-name limit

    sheet.append([result.title])
    sheet["A1"].font = Font(bold=True, size=14)
    sheet.append([f"Generated {result.generated_at:%d-%m-%Y %H:%M}"])
    for criterion in result.criteria:
        sheet.append([criterion])
    sheet.append([f"{result.record_count} record(s)"])
    sheet.append([])

    header_row = sheet.max_row + 1
    sheet.append([column.title for column in result.columns])
    for index in range(1, len(result.columns) + 1):
        cell = sheet.cell(row=header_row, column=index)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")

    for row in result.rows:
        sheet.append([_excel_value(column, row.get(column.key)) for column in result.columns])

    sheet.append([])
    totals_row = sheet.max_row + 1
    sheet.append(_totals_row(result))
    for index in range(1, len(result.columns) + 1):
        sheet.cell(row=totals_row, column=index).font = Font(bold=True)

    for index, column in enumerate(result.columns, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = max(column.width, 10)
    # The header block above the table is frozen out of the way so a long
    # register still shows its column titles when scrolled.
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)

    workbook.save(path)
    return path


def _excel_value(column: Column, value: object) -> object:
    """Numbers stay numbers in Excel; everything else is text.

    A money column written as a string cannot be summed by the person who
    opens the file, which is the first thing an owner does with it.
    """
    if value is None or value == "":
        return ""
    if column.kind is ColumnKind.MONEY:
        return float(Decimal(str(value)))
    if column.kind in (ColumnKind.WEIGHT, ColumnKind.INTEGER):
        return int(str(value))
    if column.kind is ColumnKind.DATETIME and isinstance(value, datetime):
        return value
    return str(value)


# --------------------------------------------------------------- PDF


def export_pdf(
    result: ReportResult, path: Path, *, company: CompanyHeader, landscape_pages: bool = True
) -> Path:
    """FR-1120 to FR-1125.

    Landscape by default: a register with fifteen columns does not fit a
    portrait page, and FR-1125 requires the table to fit the page width
    rather than running off it.
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        BaseDocTemplate,
        Frame,
        PageTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    page_size = landscape(A4) if landscape_pages else A4
    styles = getSampleStyleSheet()
    # FR-1125: cells wrap. A long party name must not overflow or be clipped,
    # which is what a bare string in a ReportLab table does.
    cell_style = ParagraphStyle(
        "cell", parent=styles["BodyText"], fontSize=7, leading=8.5, spaceAfter=0
    )
    header_style = ParagraphStyle(
        "cellHeader", parent=cell_style, fontName="Helvetica-Bold", textColor=colors.white
    )

    def draw_chrome(canvas: object, document: object) -> None:
        """FR-1122: the header and the page number, on every page."""
        canvas.saveState()  # type: ignore[attr-defined]
        width, height = page_size
        canvas.setFont("Helvetica-Bold", 11)  # type: ignore[attr-defined]
        canvas.drawString(15 * mm, height - 12 * mm, company.name)  # type: ignore[attr-defined]
        canvas.setFont("Helvetica", 7.5)  # type: ignore[attr-defined]
        canvas.drawString(15 * mm, height - 16 * mm, company.address)  # type: ignore[attr-defined]
        if company.gstin:
            canvas.drawString(15 * mm, height - 19.5 * mm, company.gstin)  # type: ignore[attr-defined]
        canvas.drawRightString(  # type: ignore[attr-defined]
            width - 15 * mm,
            height - 12 * mm,
            f"Printed {result.generated_at:%d-%m-%Y %H:%M}",
        )
        canvas.drawRightString(  # type: ignore[attr-defined]
            width - 15 * mm,
            10 * mm,
            f"Page {document.page}",  # type: ignore[attr-defined]
        )
        canvas.restoreState()  # type: ignore[attr-defined]

    document = BaseDocTemplate(
        str(path),
        pagesize=page_size,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=24 * mm,
        bottomMargin=15 * mm,
        title=result.title,
    )
    frame = Frame(
        document.leftMargin,
        document.bottomMargin,
        document.width,
        document.height,
        id="body",
    )
    document.addPageTemplates([PageTemplate(id="report", frames=[frame], onPage=draw_chrome)])

    story: list[object] = [
        Paragraph(f"<b>{result.title}</b>", styles["Heading2"]),
    ]
    for criterion in result.criteria:
        story.append(Paragraph(criterion, cell_style))
    story.append(Paragraph(f"<b>{result.record_count}</b> record(s)", cell_style))
    story.append(Spacer(1, 4 * mm))

    data: list[list[object]] = [
        [Paragraph(column.title, header_style) for column in result.columns]
    ]
    for row in result.rows:
        data.append(
            [
                Paragraph(format_value(column, row.get(column.key)), cell_style)
                for column in result.columns
            ]
        )
    totals = _totals_row(result)
    data.append([Paragraph(f"<b>{cell}</b>", cell_style) for cell in totals])

    total_width = sum(column.width for column in result.columns) or 1
    widths = [document.width * column.width / total_width for column in result.columns]

    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#333333")),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#999999")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EEEEEE")),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
            + [
                ("ALIGN", (index, 1), (index, -1), "RIGHT")
                for index, column in enumerate(result.columns)
                if column.align is Align.RIGHT
            ]
        )
    )
    story.append(table)
    document.build(story)
    return path
