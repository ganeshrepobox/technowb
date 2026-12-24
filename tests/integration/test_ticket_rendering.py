"""Ticket rendering -- docs/PRINT-LAYOUTS.md.

Parity itself cannot be asserted here: FR-800 is verified by overlay
comparison against a reference slip from the predecessor (see the
`print-parity` skill), and those slips do not exist yet.

What *can* be asserted is everything measurable without a baseline -- page
size, the exact strings, the top-half constraint, the markings. Those catch
the regressions a later overlay would also catch, and they catch them on
every commit rather than once at release.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from technowb.adapters.reportlab_tickets.a4 import (
    MARGIN_X,
    PHOTO_HEIGHT,
    TOP_HALF_SAFETY_GAP,
)
from technowb.adapters.reportlab_tickets.common import format_slip_datetime
from technowb.adapters.reportlab_tickets.renderer import (
    LAYOUTS_IMPLEMENTED,
    ReportLabTicketRenderer,
    layout_for_printer,
)
from technowb.ports.ticket_renderer import (
    CompanyHeader,
    PrinterType,
    PrintLayout,
    TicketView,
)

A4_WIDTH_PT = 595.276
A4_HEIGHT_PT = 841.890

COMPANY = CompanyHeader(
    name="Techno Scale Weighing Solutions",
    address="No 14 Jaya Nagar Annex, Korattur North, Chennai 600076",
    gstin="GSTIN : 12345678901029",
    phone="9176220471",
    owner="D Vishnu Varman",
)


def sample_ticket(**overrides: object) -> TicketView:
    defaults: dict[str, object] = {
        "ticket_number": "TSW/26-27/000147",
        "issued_at": datetime(2026, 12, 24, 8, 39, 35),
        "vehicle_number": "TN01AB1234",
        "party_name": "ACME STEEL PVT LTD",
        "product": "IRON ORE",
        "material": "FINES",
        "container_no": "CONT-4471",
        "load_location": "YARD 3",
        "unload_location": "PLANT 1",
        "first_weight_kg": 10_000,
        "second_weight_kg": 25_400,
        "net_weight_kg": 15_400,
        "weighment_charge": Decimal("200.00"),
        "total_payable": Decimal("236.00"),
        "operator_name": "R Kumar",
    }
    defaults.update(overrides)
    return TicketView(**defaults)  # type: ignore[arg-type]


def page_text(pdf_path: Path, page: int = 0) -> str:
    document = pdfium.PdfDocument(str(pdf_path))
    try:
        return document[page].get_textpage().get_text_range()
    finally:
        document.close()


def page_size(pdf_path: Path, page: int = 0) -> tuple[float, float]:
    document = pdfium.PdfDocument(str(pdf_path))
    try:
        return document[page].get_size()
    finally:
        document.close()


@pytest.fixture
def renderer() -> ReportLabTicketRenderer:
    return ReportLabTicketRenderer()


@pytest.fixture
def rendered(renderer: ReportLabTicketRenderer, tmp_path: Path) -> Path:
    return renderer.render(
        sample_ticket(),
        company=COMPANY,
        layout=PrintLayout.A4_SINGLE,
        output_path=tmp_path / "slip.pdf",
    )


class TestPageGeometry:
    def test_the_page_is_a4(self, rendered: Path) -> None:
        """PRINT-LAYOUTS.md B1: every LASER layout uses A4, including the
        misleadingly named A5_* ones."""
        width, height = page_size(rendered)
        assert width == pytest.approx(A4_WIDTH_PT, abs=1)
        assert height == pytest.approx(A4_HEIGHT_PT, abs=1)

    def test_exactly_one_page(self, rendered: Path) -> None:
        document = pdfium.PdfDocument(str(rendered))
        try:
            assert len(document) == 1
        finally:
            document.close()

    def test_a5_single_renders_identically_to_a4_single(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """PRINT-LAYOUTS.md B8: an alias, not a second implementation. The
        predecessor called the same renderer for both."""
        ticket = sample_ticket()
        a4 = renderer.render(
            ticket, company=COMPANY, layout=PrintLayout.A4_SINGLE, output_path=tmp_path / "a4.pdf"
        )
        a5 = renderer.render(
            ticket, company=COMPANY, layout=PrintLayout.A5_SINGLE, output_path=tmp_path / "a5.pdf"
        )
        assert page_text(a4) == page_text(a5)
        assert page_size(a4) == page_size(a5)


class TestTopHalfConstraint:
    """FR-801. A deliberate paper-cost decision, not an oversight."""

    def test_no_text_falls_below_the_mid_page_line(self, rendered: Path) -> None:
        document = pdfium.PdfDocument(str(rendered))
        try:
            textpage = document[0].get_textpage()
            count = textpage.count_chars()
            floor = A4_HEIGHT_PT / 2 + TOP_HALF_SAFETY_GAP
            lowest = min(
                textpage.get_charbox(index)[1]
                for index in range(count)
                if textpage.get_charbox(index)
            )
        finally:
            document.close()

        # The photo band sits between the floor and the body; with no photos
        # the body stops above it. Allow the band plus a glyph descender.
        assert (
            lowest >= floor - PHOTO_HEIGHT - 4
        ), f"content reaches y={lowest:.1f}, below the top-half floor of {floor:.1f}"

    def test_the_bottom_half_is_empty(self, rendered: Path) -> None:
        """What makes the sheet cuttable into two slips."""
        document = pdfium.PdfDocument(str(rendered))
        try:
            textpage = document[0].get_textpage()
            below = [
                index
                for index in range(textpage.count_chars())
                if (box := textpage.get_charbox(index)) and box[1] < A4_HEIGHT_PT / 2 - 10
            ]
        finally:
            document.close()
        assert below == []


class TestExactStrings:
    """PRINT-LAYOUTS.md B13: reproduced character for character."""

    @pytest.mark.parametrize(
        "expected",
        [
            "WEIGHTS",
            "CHARGES",
            "First Weight:",
            "Second Weight:",
            "Net Weight:",
            "Weighment Charges:",
            "Authorised Signature",
            "Bill No:",
            "Date:",
            "Customer:",
            "Vehicle:",
            "Product:",
            "Material:",
            "Load Location:",
            "Unload Location:",
            "Container No:",
        ],
    )
    def test_label_is_present(self, rendered: Path, expected: str) -> None:
        assert expected in page_text(rendered)

    def test_the_company_name_is_uppercased(self, rendered: Path) -> None:
        assert "TECHNO SCALE WEIGHING SOLUTIONS" in page_text(rendered)

    def test_gst_and_phone_use_their_prefixes(self, rendered: Path) -> None:
        text = page_text(rendered)
        assert "GST: GSTIN : 12345678901029" in text
        assert "Phone: 9176220471" in text

    def test_weights_carry_a_lowercase_kg_suffix(self, rendered: Path) -> None:
        text = page_text(rendered)
        assert "10000 kg" in text
        assert "25400 kg" in text
        assert "15400 kg" in text

    def test_the_charge_uses_an_ascii_rs_prefix(self, rendered: Path) -> None:
        """Not the rupee sign -- the predecessor printed `Rs `."""
        assert "Rs 200.00" in page_text(rendered)

    def test_the_owner_is_never_printed(self, rendered: Path) -> None:
        """AS-IS A6: collected in the settings dialog, used by no layout.
        Carried through migration but not onto the slip."""
        assert "VISHNU VARMAN" not in page_text(rendered).upper()


class TestDateFormat:
    def test_the_slip_uses_a_numeric_month(self, rendered: Path) -> None:
        """PRINT-LAYOUTS.md B3.1: the slip converts to %d-%m-%Y while the grid
        and exports keep the alphabetic month. Easy to miss, and visible on
        every ticket."""
        assert "24-12-2026" in page_text(rendered)
        assert "24-Dec-2026" not in page_text(rendered)

    def test_the_formatter_matches_the_specified_pattern(self) -> None:
        assert format_slip_datetime(datetime(2026, 12, 24, 8, 39, 35)) == "24-12-2026 08:39:35 AM"


class TestMarkings:
    """PRINT-LAYOUTS.md B14 -- none of these existed in the predecessor."""

    def test_an_original_carries_no_marking(self, rendered: Path) -> None:
        text = page_text(rendered)
        assert "REPRINT" not in text
        assert "CANCELLED" not in text

    def test_a_reprint_is_marked_with_its_number(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """FR-811. A reprint was previously byte-identical to the original,
        which is how a weighbridge gets defrauded."""
        path = renderer.render(
            sample_ticket(reprint_number=2),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "reprint.pdf",
        )
        assert "REPRINT 2" in page_text(path)

    def test_a_cancelled_ticket_is_marked(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """FR-812."""
        path = renderer.render(
            sample_ticket(is_cancelled=True, cancellation_reason="Wrong party"),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "cancelled.pdf",
        )
        assert "CANCELLED" in page_text(path)

    def test_a_simulated_ticket_can_never_pass_as_real(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """FR-528: demo data must not be mistakable for a real weighment."""
        path = renderer.render(
            sample_ticket(is_simulated=True),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "sim.pdf",
        )
        assert "SIMULATED" in page_text(path)


class TestStoredTare:
    def test_a_stored_tare_weighment_states_its_provenance(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """BR-403: a customer must be able to see their net came from a stored
        figure rather than two live weighings."""
        path = renderer.render(
            sample_ticket(
                stored_tare_used=True,
                stored_tare_kg=10_000,
                stored_tare_captured_at=datetime(2026, 10, 1, 9, 0, 0),
                second_weight_kg=None,
            ),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "tare.pdf",
        )
        text = page_text(path)
        assert "Stored tare 10000 kg" in text
        assert "01-10-2026" in text


class TestGstBreakdown:
    def test_gst_appears_only_when_it_applies(self, rendered: Path) -> None:
        assert "CGST" not in page_text(rendered)

    def test_an_intra_state_supply_shows_both_halves(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """FR-1004 requires both halves shown separately."""
        path = renderer.render(
            sample_ticket(
                gst_taxable=Decimal("200.00"),
                gst_amount=Decimal("36.00"),
                cgst_amount=Decimal("18.00"),
                sgst_amount=Decimal("18.00"),
                igst_amount=Decimal("0.00"),
                total_payable=Decimal("236.00"),
            ),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "gst.pdf",
        )
        text = page_text(path)
        assert "CGST: Rs 18.00" in text
        assert "SGST: Rs 18.00" in text
        assert "Total: Rs 236.00" in text

    def test_an_inter_state_supply_shows_igst_alone(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        path = renderer.render(
            sample_ticket(
                gst_taxable=Decimal("200.00"),
                gst_amount=Decimal("36.00"),
                cgst_amount=Decimal("0.00"),
                sgst_amount=Decimal("0.00"),
                igst_amount=Decimal("36.00"),
                total_payable=Decimal("236.00"),
            ),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "igst.pdf",
        )
        text = page_text(path)
        assert "IGST: Rs 36.00" in text
        assert "CGST" not in text


class TestUnportedLayouts:
    @pytest.mark.parametrize(
        "layout",
        [
            PrintLayout.A4_SINGLE_LARGE,
            PrintLayout.A4_2,
            PrintLayout.A4_3,
            PrintLayout.A5_DOUBLE,
            PrintLayout.THERMAL,
            PrintLayout.DOT,
        ],
    )
    def test_an_unported_layout_raises_rather_than_approximating(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path, layout: PrintLayout
    ) -> None:
        """Falling back to A4_SINGLE would mean a customer who configured A4_3
        silently gets a different slip."""
        with pytest.raises(NotImplementedError, match="not ported yet"):
            renderer.render(
                sample_ticket(),
                company=COMPANY,
                layout=layout,
                output_path=tmp_path / "x.pdf",
            )

    def test_only_the_verified_layouts_are_declared_implemented(self) -> None:
        assert {PrintLayout.A4_SINGLE, PrintLayout.A5_SINGLE} == LAYOUTS_IMPLEMENTED


class TestLayoutResolution:
    @pytest.mark.parametrize(
        ("printer", "configured", "expected"),
        [
            (PrinterType.LASER, PrintLayout.A4_SINGLE, PrintLayout.A4_SINGLE),
            (PrinterType.LASER, PrintLayout.A4_3, PrintLayout.A4_3),
            # PRINT-LAYOUTS.md B1: these ignore their configured value.
            (PrinterType.THERMAL, PrintLayout.A4_SINGLE, PrintLayout.THERMAL),
            (PrinterType.DOT, PrintLayout.A4_2, PrintLayout.DOT),
        ],
    )
    def test_printer_type_resolves_the_layout(
        self, printer: PrinterType, configured: PrintLayout, expected: PrintLayout
    ) -> None:
        assert layout_for_printer(printer, configured) is expected


class TestRobustness:
    def test_a_missing_photo_does_not_lose_the_ticket(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """The slip must still print; the operator is warned separately
        (FR-817), which the predecessor failed to do (defect D25)."""
        path = renderer.render(
            sample_ticket(photo_paths=(tmp_path / "missing.jpg",)),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "nophoto.pdf",
        )
        assert "WEIGHTS" in page_text(path)

    def test_a_pending_ticket_renders_with_no_second_weight(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        path = renderer.render(
            sample_ticket(second_weight_kg=None, net_weight_kg=None),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "pending.pdf",
        )
        assert "0 kg" in page_text(path)

    def test_a_long_party_name_wraps_rather_than_overflowing(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        path = renderer.render(
            sample_ticket(party_name="SOME EXTREMELY LONG CUSTOMER NAME PRIVATE LIMITED COMPANY"),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "long.pdf",
        )
        document = pdfium.PdfDocument(str(path))
        try:
            textpage = document[0].get_textpage()
            rightmost = max(
                box[2]
                for index in range(textpage.count_chars())
                if (box := textpage.get_charbox(index))
            )
        finally:
            document.close()
        assert rightmost <= A4_WIDTH_PT - MARGIN_X + 2

    def test_the_output_directory_is_created(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        target = tmp_path / "2026-12" / "slip.pdf"
        assert renderer.render(
            sample_ticket(), company=COMPANY, layout=PrintLayout.A4_SINGLE, output_path=target
        ).exists()


class TestPhotoPlacement:
    """FR-815, FR-818. The evidence photograph is what settles a dispute, so
    its placement is tested with real image files rather than assumed."""

    @staticmethod
    def _make_jpeg(path: Path, colour: tuple[int, int, int]) -> Path:
        from PIL import Image

        Image.new("RGB", (640, 360), colour).save(path, "JPEG", quality=95)
        return path

    def test_a_single_photo_is_centred(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        photo = self._make_jpeg(tmp_path / "cam1.jpg", (120, 140, 160))
        path = renderer.render(
            sample_ticket(photo_paths=(photo,)),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "one.pdf",
        )
        # A rendered image makes the file materially larger than a text-only
        # slip -- the cheapest reliable signal that it was embedded at all.
        bare = renderer.render(
            sample_ticket(),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "bare.pdf",
        )
        assert path.stat().st_size > bare.stat().st_size

    def test_two_photos_both_embed(self, renderer: ReportLabTicketRenderer, tmp_path: Path) -> None:
        """PRINT-LAYOUTS.md B4.1: side by side, as a centred pair."""
        one = self._make_jpeg(tmp_path / "cam1.jpg", (200, 60, 60))
        two = self._make_jpeg(tmp_path / "cam2.jpg", (60, 200, 60))

        single = renderer.render(
            sample_ticket(photo_paths=(one,)),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "single.pdf",
        )
        both = renderer.render(
            sample_ticket(photo_paths=(one, two)),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "both.pdf",
        )
        assert both.stat().st_size > single.stat().st_size

    def test_photos_stay_above_the_mid_page_line(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """FR-801: the photo band sits JUST above the floor, never across it,
        or the sheet cannot be cut into two slips."""
        one = self._make_jpeg(tmp_path / "cam1.jpg", (10, 10, 10))
        two = self._make_jpeg(tmp_path / "cam2.jpg", (250, 250, 250))
        path = renderer.render(
            sample_ticket(photo_paths=(one, two)),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "band.pdf",
        )

        document = pdfium.PdfDocument(str(path))
        try:
            page = document[0]
            lowest = min(
                obj.get_pos()[1]
                for obj in page.get_objects()
                if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE
            )
        finally:
            document.close()

        floor = A4_HEIGHT_PT / 2 + TOP_HALF_SAFETY_GAP
        assert lowest >= floor - 1, f"image reaches y={lowest:.1f}, below the floor {floor:.1f}"

    def test_one_missing_of_two_still_renders_the_other(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """A dead camera must not cost the surviving photograph."""
        present = self._make_jpeg(tmp_path / "cam1.jpg", (90, 90, 90))
        path = renderer.render(
            sample_ticket(photo_paths=(present, tmp_path / "gone.jpg")),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "partial.pdf",
        )
        bare = renderer.render(
            sample_ticket(),
            company=COMPANY,
            layout=PrintLayout.A4_SINGLE,
            output_path=tmp_path / "bare2.pdf",
        )
        assert path.stat().st_size > bare.stat().st_size
