"""Printing a slip on Windows -- FR-803 to FR-805.

The slip is rendered to a bitmap at the printer's own resolution and blitted
onto its device context. That is more work than handing the PDF to a reader,
and it is the reason this works at all:

- **The printer is named.** ``os.startfile(pdf, "print")`` prints to whatever
  Windows considers default, so a cabin with a thermal printer *and* an
  office laser cannot target either reliably (AS-IS §A8.4).
- **No PDF reader is required.** The predecessor depended on one being
  installed and on its print verb behaving; neither is under our control, and
  a machine where that broke could not print at all.
- **Failures are reported.** `startfile` returns as soon as the shell accepts
  the request, which is before anything has been printed, so there was
  nothing to report (FR-805).

**Dot-matrix and thermal output is rasterised like everything else.** Sending
raw ESC/P would be faster on a dot-matrix, but the PDF is the thing that was
verified against the predecessor pixel for pixel (FR-800), and a second
rendering path would be a second thing to verify. Driver page setup still
decides the physical margins, which is why PRINT-LAYOUTS.md §B15 requires a
physical print on the real hardware before sign-off.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from technowb.ports.printer import PrinterError, PrintJob, PrintTarget

__all__ = ["Win32Printer", "printing_available"]

log = logging.getLogger(__name__)

# win32con values, named here so the module imports on a machine without
# pywin32 and `printing_available()` can answer honestly.
_HORZRES = 8
_VERTRES = 10
_LOGPIXELSX = 88
_LOGPIXELSY = 90
_PHYSICALOFFSETX = 112
_PHYSICALOFFSETY = 113

#: Cap on the render resolution. A 1200 dpi laser would otherwise produce a
#: bitmap of roughly 140 million pixels for one A4 page, which is slow and
#: gains nothing: the slips are text and rules, not photographs.
_MAX_RENDER_DPI = 300


def printing_available() -> bool:
    """Whether this machine can print.

    Checked at start-up so a misconfigured install says so on the diagnostics
    screen, rather than at the moment the first slip fails to appear.
    """
    try:
        import win32print  # noqa: F401
        import win32ui  # noqa: F401
    except ImportError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class Win32Printer:
    """Implements ``ports.printer.Printer``."""

    def available_printers(self) -> list[str]:
        try:
            import win32print
        except ImportError:  # pragma: no cover - Windows-only product
            return []
        try:
            flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            return sorted({entry[2] for entry in win32print.EnumPrinters(flags)})
        except Exception:
            log.exception("could not enumerate printers")
            return []

    def default_printer(self) -> str:
        try:
            import win32print
        except ImportError:  # pragma: no cover - Windows-only product
            return ""
        try:
            return str(win32print.GetDefaultPrinter())
        except Exception:
            log.exception("could not read the default printer")
            return ""

    def print_pdf(self, pdf_path: Path, target: PrintTarget, *, title: str) -> PrintJob:
        """Render every page onto the printer and return what was sent."""
        if not pdf_path.is_file():
            raise PrinterError(f"There is no slip to print at {pdf_path}")

        try:
            import pypdfium2 as pdfium
            import win32ui
            from PIL import ImageWin
        except ImportError as exc:  # pragma: no cover - Windows-only product
            raise PrinterError(f"Printing support is not installed: {exc}") from exc

        printer_name = target.name or self.default_printer()
        if not printer_name:
            raise PrinterError(
                "No printer is configured and Windows has no default printer. "
                "Choose one in Settings > Printing."
            )

        device = win32ui.CreateDC()
        try:
            device.CreatePrinterDC(printer_name)
        except Exception as exc:
            raise PrinterError(
                f"Could not open printer {printer_name!r}. It may have been "
                f"renamed or removed since it was chosen in Settings. ({exc})"
            ) from exc

        try:
            width_px = device.GetDeviceCaps(_HORZRES)
            height_px = device.GetDeviceCaps(_VERTRES)
            dpi = (
                min(
                    max(device.GetDeviceCaps(_LOGPIXELSX), device.GetDeviceCaps(_LOGPIXELSY)),
                    _MAX_RENDER_DPI,
                )
                or 203
            )
            # The driver reports the printable area, but the origin of the DC
            # is the physical corner of the sheet -- so without this offset
            # everything prints shifted by the hardware margin.
            offset_x = device.GetDeviceCaps(_PHYSICALOFFSETX)
            offset_y = device.GetDeviceCaps(_PHYSICALOFFSETY)

            pages = 0
            document = pdfium.PdfDocument(str(pdf_path))
            try:
                device.StartDoc(title)
                try:
                    for _copy in range(target.copies):
                        for page in document:
                            image = page.render(scale=dpi / 72).to_pil().convert("RGB")
                            placement = _fit(image.size, (width_px, height_px))
                            device.StartPage()
                            ImageWin.Dib(image).draw(
                                device.GetHandleOutput(),
                                _offset(placement, offset_x, offset_y),
                            )
                            device.EndPage()
                            pages += 1
                finally:
                    device.EndDoc()
            finally:
                document.close()
        except PrinterError:
            raise
        except Exception as exc:
            raise PrinterError(f"Printing to {printer_name!r} failed: {exc}") from exc
        finally:
            device.DeleteDC()

        per_copy = pages // target.copies if target.copies else pages
        log.info("printed %s to %s (%d page(s))", title, printer_name, pages)
        return PrintJob(printer=printer_name, pages=per_copy, copies=target.copies)


def _fit(image: tuple[int, int], page: tuple[int, int]) -> tuple[int, int, int, int]:
    """Centre the page image inside the printable area, keeping its shape.

    Scaled down to fit, never up: a thermal slip is 78 mm wide and stretching
    it across an A4 sheet because that is what the driver offered would be
    absurd. Aspect ratio is preserved because the layouts were verified
    against the predecessor at a fixed geometry (FR-800), and a stretched
    slip is not the slip that was verified.
    """
    image_w, image_h = image
    page_w, page_h = page
    scale = min(page_w / image_w, page_h / image_h, 1.0)
    width = max(1, int(image_w * scale))
    height = max(1, int(image_h * scale))
    left = (page_w - width) // 2
    top = (page_h - height) // 2
    return left, top, left + width, top + height


def _offset(box: tuple[int, int, int, int], dx: int, dy: int) -> tuple[int, int, int, int]:
    left, top, right, bottom = box
    return left - dx, top - dy, right - dx, bottom - dy
