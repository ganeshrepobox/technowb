"""The printer port -- FR-803 to FR-805.

The predecessor printed with ``os.startfile(pdf, "print")``: it handed the
file to whatever application Windows had associated with PDFs and hoped. That
means the output goes to the Windows **default** printer, which a cabin with
both a thermal printer and an office laser cannot usefully have (AS-IS §A8.4);
it depends on a PDF reader being installed; and it reports nothing, so a
failure is indistinguishable from a success.

This port exists so the application names the printer it wants, says how many
copies, and finds out what happened.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

__all__ = ["PrintJob", "PrintTarget", "Printer", "PrinterError"]


class PrinterError(RuntimeError):
    """Printing failed.

    Never fatal to a saved ticket. FR-805: the save is already committed by
    the time anything is printed, and a print failure is reported to the
    operator so they can fix it and reprint -- it is not allowed to make the
    weighment disappear.
    """


@dataclass(frozen=True, slots=True)
class PrintTarget:
    """Where to print and how many -- FR-803, FR-804.

    ``name`` empty means the Windows default printer. That is the
    predecessor's behaviour and is the right fallback for a site with one
    printer, but it is now an explicit choice rather than the only option.
    """

    name: str = ""
    copies: int = 1

    def __post_init__(self) -> None:
        if self.copies < 1:
            raise ValueError(f"Copies must be at least 1, got {self.copies}")


@dataclass(frozen=True, slots=True)
class PrintJob:
    """What happened, for the operator and the audit trail."""

    printer: str
    pages: int
    copies: int

    @property
    def description(self) -> str:
        sheets = self.pages * self.copies
        return f"{sheets} page(s) sent to {self.printer}"


class Printer(Protocol):
    """Sends a rendered slip to a physical printer."""

    def print_pdf(self, pdf_path: Path, target: PrintTarget, *, title: str) -> PrintJob:
        """Print every page of ``pdf_path``. Raises ``PrinterError``."""
        ...

    def available_printers(self) -> list[str]:
        """Printer names for the settings dropdown -- FR-803."""
        ...

    def default_printer(self) -> str:
        """The Windows default, or an empty string if there is none."""
        ...
