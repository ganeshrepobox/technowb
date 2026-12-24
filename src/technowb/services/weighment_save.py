"""Completing a weighment: validate, save, render the slip -- FR-400s.

The step between "the operator pressed Save" and "there is a ticket and a
slip". It lives here rather than in the window so the whole sequence can be
tested without Qt, and so the two things that must not come apart -- the
database write and the number it was given -- stay in one transaction.

**The slip is rendered after the commit, never before.** If rendering fails,
the ticket still exists and can be reprinted from stored data (FR-814); if
the order were reversed, a rendering failure would lose a weighment that had
already happened on the deck. The predecessor got this backwards: it wrote
the PDF first and its reports could not see tickets whose PDF had failed
(defect D6).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from technowb.adapters.db.models import Ticket
from technowb.core.types import TicketStatus
from technowb.ports.printer import Printer, PrinterError, PrintJob, PrintTarget
from technowb.ports.ticket_renderer import (
    CompanyHeader,
    PrintLayout,
    TicketRenderer,
    TicketView,
)
from technowb.services.auth import Session
from technowb.services.photo_service import PhotoService, PhotoSet
from technowb.services.ticket_service import TicketService
from technowb.services.weighment_service import WeighmentService

__all__ = ["SaveOutcome", "WeighmentSaver"]

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SaveOutcome:
    """What happened, in terms the cabin screen can show.

    ``slip_path`` is None when the ticket saved but its slip could not be
    rendered. That is a warning, not a failure: the weighment is recorded
    and the slip can be reprinted, and telling the operator the save failed
    would invite them to weigh the truck again.
    """

    ticket_number: str
    status: TicketStatus
    slip_path: Path | None
    warning: str = ""
    #: None when printing was switched off, or when it failed -- in which
    #: case ``warning`` says so. A saved ticket with no print is a normal,
    #: recoverable state; the operator reprints it.
    print_job: PrintJob | None = None
    #: The evidence photographs, in the order the cameras are numbered.
    #: Empty when cameras are off, unreachable, or not fitted -- and in the
    #: unreachable case ``warning`` says so (FR-817).
    photo_paths: tuple[Path, ...] = ()

    @property
    def is_complete(self) -> bool:
        return self.status is TicketStatus.COMPLETED

    @property
    def message(self) -> str:
        what = "completed" if self.is_complete else "saved, awaiting second weight"
        base = f"Ticket {self.ticket_number} {what}."
        return f"{base}  {self.warning}" if self.warning else base


@dataclass
class WeighmentSaver:
    """Ties the in-progress weighment to the ticket store and the printer."""

    weighment: WeighmentService
    tickets: TicketService
    renderer: TicketRenderer
    company: CompanyHeader
    layout: PrintLayout
    slips_dir: Path
    #: The caller's transaction boundary. Injected rather than taken from a
    #: session object so this service never holds a database handle.
    commit: Callable[[], None]
    rollback: Callable[[], None]
    #: Absent means produce the PDF and stop -- the `printing.print_on_save`
    #: setting, and what a site running in parallel with the old software
    #: wants.
    printer: Printer | None = None
    print_target: PrintTarget | None = None
    #: Absent means no cameras -- switched off, or none fitted. Present
    #: means a photograph is taken on every save (FR-815) and recorded
    #: against the ticket (FR-816).
    photos: PhotoService | None = None

    def save(self, session: Session, *, existing: Ticket | None = None) -> SaveOutcome:
        """Write the weighment and produce its slip.

        Validation has already run on the screen (FR-410 puts the focus on
        the offending field there). It runs again here because a save that
        reached this method by any other route must not bypass the rules --
        the predecessor's checks lived only in its button handler.
        """
        result = self.weighment.validate()
        if not result.can_save:
            raise ValueError(result.blocking[0].message)

        status = self.weighment.resulting_status()
        charge, gst, total = self._money()

        try:
            ticket = self.tickets.save(
                session,
                self.weighment.draft,
                status=status,
                weighment_charge=charge,
                total_payable=total,
                gst_amount=gst if gst > 0 else None,
                stored_tare_kg=self.weighment.stored_tare_kg,
                stored_tare_captured_at=self.weighment.stored_tare_captured_at,
                manual_weight=self.weighment.manual_weight_authorised_by is not None,
                manual_weight_reason=self.weighment.manual_weight_reason,
                unstable_capture=self.weighment.captured_unstable,
                simulated=self._is_simulated(),
                existing=existing,
            )
            self.commit()
        except Exception:
            self.rollback()
            raise

        number = ticket.ticket_number
        # Photographs before the slip, because the slip draws them on
        # (FR-800's photo layouts), and after the commit, because a camera
        # must never cost a weighment that happened on the deck.
        captured = self._photograph(ticket)
        slip_path, warning = self._render(ticket, captured)
        job, print_warning = self._print(slip_path, number)
        return SaveOutcome(
            ticket_number=number,
            status=status,
            slip_path=slip_path,
            warning=" ".join(part for part in (captured.warning, warning, print_warning) if part),
            print_job=job,
            photo_paths=captured.paths,
        )

    # ---------------------------------------------------------- photos

    def _photograph(self, ticket: Ticket) -> PhotoSet:
        """Capture and record -- FR-815, FR-816. Never raises.

        The rows are committed separately from the weighment. A photograph
        that cannot be written down is a lesser problem than a ticket that
        disappears because of one, and the files are still on disk under a
        filename that names the ticket (FR-1805).
        """
        if self.photos is None:
            return PhotoSet()
        captured = self.photos.capture_for(ticket.ticket_number)
        if not captured.paths:
            return captured
        try:
            self.photos.record(ticket, captured)
            self.commit()
        except Exception:
            log.exception("could not record the photographs for ticket %s", ticket.ticket_number)
            self.rollback()
        return captured

    # ------------------------------------------------------------ slip

    def _render(self, ticket: Ticket, photos: PhotoSet) -> tuple[Path | None, str]:
        """Render the slip. A failure is reported, never raised.

        FR-817: the operator is told. The predecessor failed silently, so a
        slip that never printed looked exactly like one that did (D25).
        """
        target = self.slips_dir / f"{_safe(ticket.ticket_number)}.pdf"
        try:
            self.slips_dir.mkdir(parents=True, exist_ok=True)
            self.renderer.render(
                self._view(ticket, photos),
                company=self.company,
                layout=self.layout,
                output_path=target,
            )
        except Exception as exc:
            log.exception("could not render the slip for ticket %s", ticket.ticket_number)
            return None, (
                f"The slip could not be produced ({exc}). The ticket is saved -- "
                "reprint it once the problem is fixed."
            )
        return target, ""

    def _print(self, slip_path: Path | None, number: str) -> tuple[PrintJob | None, str]:
        """Send the slip to the printer -- FR-805.

        Never raises. The ticket is already committed, and a jammed printer
        must not make a weighment that happened on the deck disappear. The
        predecessor could not report a failure at all: `os.startfile` returns
        as soon as the shell accepts the request, which is before anything
        has been printed.
        """
        if slip_path is None or self.printer is None or self.print_target is None:
            return None, ""
        try:
            job = self.printer.print_pdf(
                slip_path, self.print_target, title=f"technowb ticket {number}"
            )
        except PrinterError as exc:
            log.warning("could not print ticket %s: %s", number, exc)
            return None, (
                f"The slip did not print ({exc}). The ticket is saved -- "
                "reprint it once the printer is ready."
            )
        except Exception as exc:
            log.exception("unexpected failure printing ticket %s", number)
            return None, (
                f"The slip did not print ({exc}). The ticket is saved -- "
                "reprint it once the problem is fixed."
            )
        return job, ""

    def _view(self, ticket: Ticket, photos: PhotoSet | None = None) -> TicketView:
        """The flat view model the renderer takes -- FR-814.

        Built from the **stored** ticket rather than from the draft, so the
        slip shows what was saved. A slip rendered from the form could differ
        from the record it claims to represent.
        """
        draft = self.weighment.draft
        return TicketView(
            ticket_number=ticket.ticket_number,
            issued_at=ticket.created_at,
            vehicle_number=draft.vehicle_number,
            party_name=draft.party,
            product=draft.product,
            material=draft.material,
            container_no=draft.container_no,
            load_location=draft.load_location,
            unload_location=draft.unload_location,
            transporter=draft.transporter,
            driver_name=draft.driver_name,
            first_weight_kg=ticket.first_weight_kg,
            second_weight_kg=ticket.second_weight_kg,
            net_weight_kg=ticket.net_weight_kg,
            stored_tare_used=ticket.stored_tare_used,
            stored_tare_kg=ticket.stored_tare_kg,
            stored_tare_captured_at=ticket.stored_tare_captured_at,
            weighment_charge=ticket.weighment_charge,
            gst_amount=ticket.gst_amount,
            total_payable=ticket.total_payable,
            rate_per_tonne=ticket.rate_per_tonne,
            is_manual_weight=ticket.manual_weight,
            is_simulated=ticket.simulated,
            reprint_number=ticket.reprint_count,
            # FR-800's photo layouts have drawn this field since the slip
            # renderer was written; until now nothing ever filled it, so
            # A4_SINGLE_LARGE printed two empty boxes.
            photo_paths=photos.paths if photos is not None else (),
        )

    # --------------------------------------------------------- helpers

    def _money(self) -> tuple[Decimal, Decimal, Decimal]:
        breakdown = self.weighment.charge_breakdown()
        if breakdown is None:
            return Decimal("0.00"), Decimal("0.00"), Decimal("0.00")
        taxable, gst, total = breakdown
        return taxable, gst, total

    def _is_simulated(self) -> bool:
        """FR-528: a demo ticket must never be mistaken for a real one."""
        display = self.weighment.display(now=0.0)
        return display.simulated


def _safe(ticket_number: str) -> str:
    """A ticket number as a filename.

    `TSW/26-27/000147` has separators in it that Windows will not accept in a
    path, and the configured separator is per-site -- so this strips whatever
    it happens to be rather than assuming a slash.
    """
    return "".join(character if character.isalnum() else "-" for character in ticket_number)
