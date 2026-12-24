"""A weighment with its photographs -- FR-815, FR-816, FR-817.

This is the join the layers never had. The `ticket_photos` table has existed
since the schema was written, `TicketView.photo_paths` has been drawn by the
A4 layouts since the renderer was written, and the camera settings have been
in the registry since Phase 6 -- and nothing ever wrote a row, filled the
field or read a setting. Each layer was correct on its own; the join was
never exercised. That is the same shape as the five earlier defects found
this way, and it is why this file exists at the seam rather than beside any
one of them.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from technowb.adapters.db.models import Ticket, TicketPhoto
from technowb.adapters.fake_camera import FakeCamera
from technowb.adapters.reportlab_tickets.renderer import ReportLabTicketRenderer
from technowb.app_context import AppContext, open_context
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketType
from technowb.core.validation import TicketDraft
from technowb.ports.ticket_renderer import CompanyHeader, PrintLayout
from technowb.services.auth import Session
from technowb.services.photo_service import PhotoService
from technowb.services.weighment_save import WeighmentSaver
from technowb.services.weighment_service import WeighmentService

COMPANY = CompanyHeader(
    name="Techno Scale Weighing Solutions",
    address="No 14 Jaya Nagar Annex, Korattur North, Chennai 600076",
    gstin="GSTIN : 12345678901029",
    phone="9176220471",
)


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password="owner-pass-1")
        yield ctx


@pytest.fixture
def session(context: AppContext) -> Session:
    signed_in = context.sign_in("owner", "owner-pass-1")
    for key in (
        "masters.auto_create_vehicle",
        "masters.auto_create_party",
        "masters.auto_create_material",
    ):
        context.settings.set(signed_in, key, True)
    context.commit()
    return signed_in


@pytest.fixture
def weighment() -> WeighmentService:
    service = WeighmentService()
    service.draft = TicketDraft(
        ticket_type=TicketType.SINGLE_VISIT,
        vehicle_number="TN38AB1234",
        party="Sri Venkateswara Traders",
        product="M Sand",
        material="River Sand",
        movement=Movement.SALES,
        load_unload=LoadUnload.LOAD,
        first_weight=32500,
        second_weight=12000,
        weighment_charge="150.00",
        payment_mode=PaymentMode.CASH,
    )
    return service


def _saver(
    context: AppContext,
    weighment: WeighmentService,
    tmp_path: Path,
    *cameras: object,
    layout: PrintLayout = PrintLayout.A4_SINGLE_LARGE,
) -> WeighmentSaver:
    return WeighmentSaver(
        weighment=weighment,
        tickets=context.ticket_service(),
        renderer=ReportLabTicketRenderer(),
        company=COMPANY,
        layout=layout,
        slips_dir=tmp_path / "slips",
        commit=context.commit,
        rollback=context.rollback,
        photos=PhotoService(
            cameras=list(cameras),  # type: ignore[arg-type]
            photos_dir=tmp_path / "photos",
            data_root=tmp_path,
            now=datetime.now,
        ),
    )


def _ticket(context: AppContext) -> Ticket:
    return context.db.scalars(select(Ticket)).one()


class TestCaptureOnSave:
    def test_a_photograph_is_taken_and_recorded(
        self, context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
    ) -> None:
        """FR-815 and FR-816 together: the file exists **and** the ticket
        knows about it. The predecessor managed only the first half."""
        saver = _saver(context, weighment, tmp_path, FakeCamera(1), FakeCamera(2))
        outcome = saver.save(session)

        assert len(outcome.photo_paths) == 2
        assert all(path.is_file() for path in outcome.photo_paths)

        photos = context.db.scalars(select(TicketPhoto).order_by(TicketPhoto.camera_no)).all()
        assert [photo.camera_no for photo in photos] == [1, 2]
        assert photos[0].ticket_id == _ticket(context).id

    def test_the_recorded_path_finds_the_file_from_the_data_root(
        self, context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
    ) -> None:
        """FR-1607: the row stores a relative path, so the photograph is
        still findable after the data is restored onto another machine --
        which is the whole reason D10 is a defect."""
        saver = _saver(context, weighment, tmp_path, FakeCamera(1))
        saver.save(session)

        photo = context.db.scalars(select(TicketPhoto)).one()
        assert (tmp_path / photo.file_path).is_file()

    def test_the_filename_names_the_ticket(
        self, context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
    ) -> None:
        """FR-1805 re-links an existing site's photographs by parsing this,
        and it is the fallback if a row is ever lost."""
        saver = _saver(context, weighment, tmp_path, FakeCamera(1))
        outcome = saver.save(session)
        assert outcome.photo_paths[0].name.startswith("bill_TSW-26-27-000001_cam1_")

    def test_the_photograph_reaches_the_slip(
        self, context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
    ) -> None:
        """A4_SINGLE_LARGE exists only to carry the photographs. Until now
        nothing filled ``TicketView.photo_paths``, so it printed two empty
        boxes -- the layout was right, the join was missing."""
        with_photos = _saver(context, weighment, tmp_path, FakeCamera(1), FakeCamera(2))
        outcome = with_photos.save(session)
        assert outcome.slip_path is not None
        with_size = outcome.slip_path.stat().st_size

        bare = _saver(context, weighment, tmp_path / "bare")
        bare_outcome = bare.save(session)
        assert bare_outcome.slip_path is not None

        assert with_size > bare_outcome.slip_path.stat().st_size, (
            "the slip with photographs must be larger -- if it is not, the "
            "images never reached the renderer"
        )

    def test_no_cameras_saves_exactly_as_before(
        self, context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
    ) -> None:
        """Most sites have no camera, and they must not notice this phase."""
        outcome = _saver(context, weighment, tmp_path).save(session)
        assert outcome.photo_paths == ()
        assert outcome.warning == ""
        assert context.db.scalars(select(TicketPhoto)).all() == []


class TestFailureDoesNotCostTheWeighment:
    def test_a_failed_camera_still_saves_the_ticket(
        self, context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
    ) -> None:
        """FR-817 and defect D25: told, not hidden -- and not at the cost of
        a weighment that has already happened on the deck."""
        saver = _saver(context, weighment, tmp_path, FakeCamera(1, fails=True))
        outcome = saver.save(session)

        assert outcome.ticket_number == "TSW/26-27/000001"
        assert _ticket(context).ticket_number == "TSW/26-27/000001"
        assert "No photograph was taken" in outcome.warning
        assert outcome.slip_path is not None and outcome.slip_path.is_file()

    def test_the_warning_reaches_the_outcome_message(
        self, context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
    ) -> None:
        """The window shows ``outcome.warning`` in a dialog, so this is the
        wire between a dead camera and the operator seeing it."""
        saver = _saver(context, weighment, tmp_path, FakeCamera(1, fails=True))
        outcome = saver.save(session)
        assert "No photograph" in outcome.message

    def test_one_camera_of_two_failing_keeps_the_other_photograph(
        self, context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
    ) -> None:
        saver = _saver(context, weighment, tmp_path, FakeCamera(1), FakeCamera(2, fails=True))
        outcome = saver.save(session)

        assert len(outcome.photo_paths) == 1
        assert context.db.scalars(select(TicketPhoto)).one().camera_no == 1
        assert "camera 2" in outcome.warning


class TestSettings:
    def test_cameras_off_means_no_cameras(self, context: AppContext, session: Session) -> None:
        """The setting has existed since Phase 6 and nothing read it."""
        assert context.camera_sources() == {}

    def test_a_configured_camera_is_resolved_with_its_password(
        self, context: AppContext, session: Session
    ) -> None:
        """FR-820 end to end: the password is stored as a DPAPI secret,
        decrypted here, and percent-encoded into the URL."""
        context.settings.set(session, "cameras.enabled", True)
        context.settings.set(session, "cameras.one.source", "192.168.1.108:554/cam")
        context.settings.set(session, "cameras.one.username", "admin")
        context.settings.set(session, "cameras.one.password", "Techno@2025")
        context.commit()

        sources = context.camera_sources()
        assert set(sources) == {1}
        assert sources[1].address == "rtsp://admin:Techno%402025@192.168.1.108:554/cam"

    def test_the_stored_password_is_not_in_the_settings_export(
        self, context: AppContext, session: Session
    ) -> None:
        """Defect D14. The export is what the backup archive carries."""
        context.settings.set(session, "cameras.enabled", True)
        context.settings.set(session, "cameras.one.password", "Techno@2025")
        context.commit()
        assert "Techno@2025" not in str(context.settings.export())

    def test_capture_on_save_off_means_nothing_is_photographed(
        self, context: AppContext, session: Session
    ) -> None:
        """FR-815 is conditional: a site may want the previews for watching
        the deck and no photographs on the ticket."""
        context.settings.set(session, "cameras.capture_on_save", False)
        context.commit()
        service = context.photo_service([FakeCamera(1)])
        assert list(service.cameras) == []
        assert service.capture_for("T-1").captures == ()
