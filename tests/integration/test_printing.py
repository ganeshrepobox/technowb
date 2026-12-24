"""Printing a slip on Windows -- FR-803 to FR-805.

Discovery, the failure paths and the page placement run everywhere. The tests
that send a **real** print job are opt-in, enabled by naming a printer in
``TECHNOWB_PRINT_TEST`` -- see below for why.

None of this replaces printing on the site's own hardware. Driver page setup
decides the physical margins on the thermal roll and the dot-matrix form, and
PRINT-LAYOUTS.md §B15 requires a physical print before sign-off.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from technowb.adapters.reportlab_tickets.renderer import ReportLabTicketRenderer
from technowb.adapters.win32_printing import Win32Printer, printing_available
from technowb.ports.printer import PrinterError, PrintTarget
from technowb.ports.ticket_renderer import CompanyHeader, PrintLayout, TicketView

#: Set to a printer name to run the tests that send a real print job:
#:
#:     set TECHNOWB_PRINT_TEST=Cabin Laser
#:     python -m pytest tests/integration/test_printing.py
#:
#: Off by default because CI has no printers, and because the obvious
#: candidate on a developer machine is a trap. **Do not point this at a
#: print-to-file driver.** `Microsoft Print to PDF` and similar prompt for
#: an output filename: with no one to answer, the job stalls for about a
#: minute and then fails in `StartDoc`, and the COM machinery behind the
#: prompt raises a handled first-chance exception that pytest's faulthandler
#: prints as "Windows fatal exception". None of that is a fault in the
#: adapter -- a single job to the same printer outside pytest completes --
#: but it makes for a test that is slow, noisy and wrong about what failed.
#:
#: Use a real printer, or leave this to the hardware acceptance step that
#: PRINT-LAYOUTS.md §B15 requires anyway.
LIVE_PRINTER = os.environ.get("TECHNOWB_PRINT_TEST", "")

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not printing_available(),
    reason="printing is Windows-only; the product ships for Windows only",
)

live_print = pytest.mark.skipif(
    not LIVE_PRINTER,
    reason="set TECHNOWB_PRINT_TEST=<printer name> to send real print jobs",
)

COMPANY = CompanyHeader(
    name="Techno Scale Weighing Solutions",
    address="No 14 Jaya Nagar Annex, Korattur North, Chennai 600076",
    gstin="GSTIN : 12345678901029",
    phone="9176220471",
)


@pytest.fixture
def printer() -> Win32Printer:
    return Win32Printer()


@pytest.fixture
def slip(tmp_path: Path) -> Path:
    """A real rendered slip, not a stub PDF."""
    target = tmp_path / "slip.pdf"
    ReportLabTicketRenderer().render(
        TicketView(
            ticket_number="TSW/26-27/000147",
            issued_at=datetime(2026, 6, 1, 8, 39, 35),
            vehicle_number="TN38AB1234",
            party_name="Sri Venkateswara Traders",
            material="River Sand",
            first_weight_kg=32500,
            second_weight_kg=12000,
            net_weight_kg=20500,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        ),
        company=COMPANY,
        layout=PrintLayout.A4_SINGLE,
        output_path=target,
    )
    return target


@pytest.fixture
def live_printer(printer: Win32Printer) -> Iterator[str]:
    """The printer named by TECHNOWB_PRINT_TEST, if it exists."""
    if LIVE_PRINTER not in printer.available_printers():
        pytest.skip(f"{LIVE_PRINTER!r} is not installed on this machine")
    yield LIVE_PRINTER


# ----------------------------------------------------------- discovery


class TestDiscovery:
    def test_printers_can_be_listed(self, printer: Win32Printer) -> None:
        """FR-803: the Settings dropdown is populated from this."""
        names = printer.available_printers()
        assert isinstance(names, list)
        assert all(isinstance(name, str) and name for name in names)

    def test_the_list_is_sorted_and_free_of_duplicates(self, printer: Win32Printer) -> None:
        """A dropdown that lists the same printer twice, in arrival order,
        is a dropdown an operator picks the wrong entry from."""
        names = printer.available_printers()
        assert names == sorted(set(names))

    def test_the_default_printer_is_reported(self, printer: Win32Printer) -> None:
        """Blank is a legitimate answer on a machine with no printers, so
        this asserts the type rather than a value."""
        assert isinstance(printer.default_printer(), str)


# ------------------------------------------------------------ printing


@live_print
class TestPrinting:
    def test_a_slip_prints(self, printer: Win32Printer, slip: Path, live_printer: str) -> None:
        """The whole path: open the device, render at its DPI, blit, close."""
        job = printer.print_pdf(slip, PrintTarget(name=live_printer), title="test slip")

        assert job.printer == live_printer
        assert job.pages == 1
        assert job.copies == 1
        assert live_printer in job.description

    def test_copies_are_honoured(
        self, printer: Win32Printer, slip: Path, live_printer: str
    ) -> None:
        """FR-804. Independent of the copies-per-sheet a layout provides:
        A4_2 already prints two slips on one sheet, and a site may still
        want two of those sheets."""
        job = printer.print_pdf(slip, PrintTarget(name=live_printer, copies=2), title="two")
        assert job.copies == 2
        assert job.pages == 1, "pages is per copy, so the count stays readable"

    def test_an_empty_printer_name_uses_the_windows_default(
        self, printer: Win32Printer, slip: Path, live_printer: str
    ) -> None:
        """The predecessor's only behaviour, kept as the fallback for a
        single-printer site -- but now a choice rather than the only option."""
        if not printer.default_printer():
            pytest.skip("this machine has no default printer")
        job = printer.print_pdf(slip, PrintTarget(), title="default")
        assert job.printer == printer.default_printer()


# ------------------------------------------------------- FR-805 failures


class TestFailuresAreReported:
    def test_an_unknown_printer_is_reported_clearly(
        self, printer: Win32Printer, slip: Path
    ) -> None:
        """A printer renamed or removed since it was chosen in Settings is
        the common case, so the message says that rather than surfacing a
        Windows error code."""
        with pytest.raises(PrinterError, match="(?i)could not open printer"):
            printer.print_pdf(slip, PrintTarget(name="No Such Printer"), title="x")

    def test_a_missing_slip_is_reported(self, printer: Win32Printer, tmp_path: Path) -> None:
        """Checked before the device is opened, so this needs no printer."""
        with pytest.raises(PrinterError, match="no slip to print"):
            printer.print_pdf(tmp_path / "absent.pdf", PrintTarget(name="anything"), title="x")

    @live_print
    def test_a_corrupt_slip_is_reported_not_crashed(
        self, printer: Win32Printer, tmp_path: Path, live_printer: str
    ) -> None:
        """A truncated PDF -- a disk that filled while it was being written."""
        broken = tmp_path / "broken.pdf"
        broken.write_bytes(b"%PDF-1.7\nnot actually a pdf")
        with pytest.raises(PrinterError):
            printer.print_pdf(broken, PrintTarget(name=live_printer), title="x")


class TestPrintTarget:
    def test_copies_must_be_at_least_one(self) -> None:
        """Zero copies would print nothing and report success, which is the
        shape of failure FR-805 exists to prevent."""
        with pytest.raises(ValueError, match="at least 1"):
            PrintTarget(copies=0)

    def test_a_target_describes_itself_for_the_operator(self) -> None:
        from technowb.ports.printer import PrintJob

        job = PrintJob(printer="Cabin Thermal", pages=1, copies=2)
        assert job.description == "2 page(s) sent to Cabin Thermal"


# -------------------------------------------------------------- scaling


class TestPlacement:
    def test_a_slip_larger_than_the_page_is_scaled_down(self) -> None:
        from technowb.adapters.win32_printing import _fit

        left, top, right, bottom = _fit((2000, 3000), (1000, 1500))
        assert (right - left, bottom - top) == (1000, 1500)

    def test_a_slip_smaller_than_the_page_is_not_stretched(self) -> None:
        """A thermal slip is 78 mm wide. Blown up to fill an A4 sheet it
        would be unreadable, and it would not be the geometry that was
        verified against the predecessor (FR-800)."""
        from technowb.adapters.win32_printing import _fit

        left, top, right, bottom = _fit((400, 1200), (2480, 3508))
        assert (right - left, bottom - top) == (400, 1200)

    def test_the_slip_is_centred(self) -> None:
        from technowb.adapters.win32_printing import _fit

        left, top, right, bottom = _fit((400, 1200), (2480, 3508))
        assert left == (2480 - 400) // 2
        assert top == (3508 - 1200) // 2

    def test_aspect_ratio_is_preserved(self) -> None:
        from technowb.adapters.win32_printing import _fit

        left, top, right, bottom = _fit((1000, 2000), (900, 3000))
        width, height = right - left, bottom - top
        assert abs(width / height - 0.5) < 0.01

    def test_the_hardware_margin_is_compensated(self) -> None:
        """The driver reports the printable area but the DC's origin is the
        physical corner of the sheet, so without this everything prints
        shifted by the margin."""
        from technowb.adapters.win32_printing import _offset

        assert _offset((100, 200, 300, 400), 10, 20) == (90, 180, 290, 380)
