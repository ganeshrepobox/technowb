"""The seven layouts beyond A4_SINGLE -- docs/PRINT-LAYOUTS.md B5 to B11.

Parity is still unverified: FR-800 needs an overlay comparison against the
predecessor's output, which does not exist yet
(``tests/fixtures/reference_slips/PARITY.md``).

What these assert is what a baseline would also assert and more cheaply:
page size, copy labels, the exact strings, column arithmetic, and the three
deliberate inconsistencies between layouts that are easy to "tidy" away by
accident.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from technowb.adapters.reportlab_tickets.a4_multi import (
    THREE_COPY_LABELS,
    TWO_COPY_LABELS,
    resolve_four_slots,
)
from technowb.adapters.reportlab_tickets.a5_double import COPY_LABELS, wrap_to_width
from technowb.adapters.reportlab_tickets.renderer import (
    ReportLabTicketRenderer,
    page_size_for,
)
from technowb.adapters.reportlab_tickets.roll import (
    DOT_PAGE_SIZE,
    THERMAL_PAGE_SIZE,
    dot_centre,
    dot_left_right,
)
from technowb.ports.ticket_renderer import CompanyHeader, PrintLayout, TicketView

A4_WIDTH_PT = 595.276
A4_HEIGHT_PT = 841.890

COMPANY = CompanyHeader(
    name="Techno Scale Weighing Solutions",
    address="No 14 Jaya Nagar Annex, Korattur North, Chennai 600076",
    gstin="GSTIN : 12345678901029",
    phone="9176220471",
)


def ticket(**overrides: object) -> TicketView:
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
    }
    defaults.update(overrides)
    return TicketView(**defaults)  # type: ignore[arg-type]


def text_of(path: Path, page: int = 0) -> str:
    document = pdfium.PdfDocument(str(path))
    try:
        return document[page].get_textpage().get_text_bounded()
    finally:
        document.close()


def size_of(path: Path) -> tuple[float, float]:
    document = pdfium.PdfDocument(str(path))
    try:
        return document[0].get_size()
    finally:
        document.close()


@pytest.fixture
def renderer() -> ReportLabTicketRenderer:
    return ReportLabTicketRenderer()


def render(
    renderer: ReportLabTicketRenderer,
    tmp_path: Path,
    layout: PrintLayout,
    **overrides: object,
) -> Path:
    return renderer.render(
        ticket(**overrides),
        company=COMPANY,
        layout=layout,
        output_path=tmp_path / f"{layout.value}.pdf",
    )


class TestEveryLayoutRenders:
    @pytest.mark.parametrize("layout", list(PrintLayout))
    def test_a_slip_is_produced(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path, layout: PrintLayout
    ) -> None:
        """All eight are ported. None is verified -- see PARITY.md."""
        path = render(renderer, tmp_path, layout)
        assert path.exists()
        assert "TSW/26-27/000147" in text_of(path)

    @pytest.mark.parametrize("layout", list(PrintLayout))
    def test_exactly_one_page(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path, layout: PrintLayout
    ) -> None:
        """Multi-copy layouts stack copies on ONE sheet, not across pages."""
        document = pdfium.PdfDocument(str(render(renderer, tmp_path, layout)))
        try:
            assert len(document) == 1
        finally:
            document.close()


class TestPageSizes:
    @pytest.mark.parametrize(
        "layout",
        [
            PrintLayout.A4_SINGLE,
            PrintLayout.A4_SINGLE_LARGE,
            PrintLayout.A4_2,
            PrintLayout.A4_3,
            PrintLayout.A5_SINGLE,
            PrintLayout.A5_DOUBLE,
        ],
    )
    def test_every_laser_layout_uses_a4(self, layout: PrintLayout) -> None:
        """PRINT-LAYOUTS.md B1: including the misleadingly named A5_* ones,
        which arrange content differently on an A4 sheet (FR-802)."""
        width, height = page_size_for(layout)
        assert (width, height) == pytest.approx((A4_WIDTH_PT, A4_HEIGHT_PT), abs=1)

    def test_thermal_is_78_by_210_mm(self) -> None:
        """Sized to the driver so the printer does not re-centre (B10)."""
        width, height = page_size_for(PrintLayout.THERMAL)
        assert (width, height) == THERMAL_PAGE_SIZE
        assert width == pytest.approx(78 * 2.8346, abs=1)

    def test_dot_matrix_is_210_by_95_mm(self) -> None:
        width, height = page_size_for(PrintLayout.DOT)
        assert (width, height) == DOT_PAGE_SIZE


class TestCopyLabels:
    def test_a4_3_labels_all_three(self, renderer: ReportLabTicketRenderer, tmp_path: Path) -> None:
        """The only place the predecessor marked copies at all (B7)."""
        content = text_of(render(renderer, tmp_path, PrintLayout.A4_3))
        for label in THREE_COPY_LABELS:
            assert label in content

    def test_a4_2_now_labels_both_halves(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """FR-808: the predecessor printed two UNLABELLED copies, so neither
        half said which it was."""
        content = text_of(render(renderer, tmp_path, PrintLayout.A4_2))
        for label in TWO_COPY_LABELS:
            assert label in content

    def test_a5_double_no_longer_calls_both_slips_the_original(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """FR-809. Two slips both claiming to be the original defeats the
        point of printing two."""
        content = text_of(render(renderer, tmp_path, PrintLayout.A5_DOUBLE))
        assert "ORIGINAL COPY" in content
        assert "DUPLICATE COPY" in content
        assert COPY_LABELS == ("ORIGINAL COPY", "DUPLICATE COPY")


class TestDeliberateInconsistencies:
    """Three differences between layouts that look like bugs and are not.

    Each is what the predecessor does, and PRINT-LAYOUTS.md records it as a
    parity requirement. They are tested so nobody "fixes" them.
    """

    def test_the_a4_slip_converts_the_month_to_digits(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        content = text_of(render(renderer, tmp_path, PrintLayout.A4_SINGLE))
        assert "24-12-2026" in content
        assert "24-Dec-2026" not in content

    def test_the_thermal_slip_keeps_the_alphabetic_month(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """B10: the inconsistency is in the baseline and is reproduced."""
        content = text_of(render(renderer, tmp_path, PrintLayout.THERMAL))
        assert "24-Dec-2026" in content

    def test_the_dot_form_says_amount_not_weighment_charges(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """B11."""
        content = text_of(render(renderer, tmp_path, PrintLayout.DOT))
        assert "AMOUNT" in content
        assert "Weighment Charges" not in content

    def test_the_dot_form_uses_uppercase_kg(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """B11: lowercase kg everywhere else."""
        content = text_of(render(renderer, tmp_path, PrintLayout.DOT))
        assert "15400 KG" in content

    def test_the_a4_slip_uses_lowercase_kg(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        content = text_of(render(renderer, tmp_path, PrintLayout.A4_SINGLE))
        assert "15400 kg" in content


class TestThermalStrings:
    def test_the_expected_labels_are_present(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        content = text_of(render(renderer, tmp_path, PrintLayout.THERMAL))
        for expected in (
            "Bill No:",
            "Date:",
            "Customer:",
            "Vehicle:",
            "First Weight:",
            "Second Weight:",
            "Net Weight:",
            "Weighment Charges: Rs 200.00",
            "Authorised Signature",
        ):
            assert expected in content

    def test_optional_fields_are_omitted_when_blank(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """The predecessor skipped blank lines rather than printing an empty
        label -- on a 78 mm roll every line costs paper."""
        content = text_of(
            render(
                renderer,
                tmp_path,
                PrintLayout.THERMAL,
                product="",
                material="",
                container_no="",
                load_location="",
                unload_location="",
            )
        )
        assert "Product:" not in content
        assert "Container:" not in content


class TestDotColumnArithmetic:
    """B11: the whole form is column arithmetic over a monospace font, so the
    padding helpers are tested directly rather than only through the PDF."""

    def test_centre_pads_to_eighty_columns(self) -> None:
        assert len(dot_centre("HELLO")) == 80
        assert dot_centre("HELLO").strip() == "HELLO"

    def test_centre_truncates_an_overlong_string(self) -> None:
        assert len(dot_centre("X" * 200)) == 80

    def test_left_right_spans_eighty_columns(self) -> None:
        assert len(dot_left_right("LEFT", "RIGHT")) == 80

    def test_left_right_truncates_each_side_to_38(self) -> None:
        line = dot_left_right("L" * 60, "R" * 60)
        assert line.startswith("L" * 38)
        assert line.endswith("R" * 38)

    def test_left_right_keeps_a_minimum_gap(self) -> None:
        """Even at full length on both sides the columns stay separated."""
        line = dot_left_right("L" * 38, "R" * 38)
        assert "  " in line
        assert len(line) == 78 + 2

    def test_the_form_draws_its_rules(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        content = text_of(render(renderer, tmp_path, PrintLayout.DOT))
        assert "=" * 80 in content
        assert "-" * 80 in content

    def test_the_footer_strings(self, renderer: ReportLabTicketRenderer, tmp_path: Path) -> None:
        content = text_of(render(renderer, tmp_path, PrintLayout.DOT))
        assert "AUTHORISED SIGNATURE" in content
        assert "THANK YOU VISIT AGAIN" in content


class TestA5DoubleStructure:
    def test_the_weight_table_headers(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """B9: a three-column table, not the three-panel body."""
        content = text_of(render(renderer, tmp_path, PrintLayout.A5_DOUBLE))
        assert content.count("FIRST WT") == 2
        assert content.count("SECOND WT") == 2
        assert content.count("NET WT") == 2

    def test_the_footer_strings_appear_on_both_slips(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        content = text_of(render(renderer, tmp_path, PrintLayout.A5_DOUBLE))
        assert content.count("Driver Signature") == 2
        assert content.count("Thank You Visit Again") == 2

    def test_width_based_wrapping_respects_the_measured_limit(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path
    ) -> None:
        """The A4 header wraps at a character count; these narrow boxes wrap
        on measured width, or a wide-glyph name overflows the box."""
        from reportlab.pdfgen.canvas import Canvas

        canvas = Canvas(str(tmp_path / "probe.pdf"))
        lines = wrap_to_width(canvas, "WWWWW WWWWW WWWWW WWWWW WWWWW", 60.0, "Helvetica-Bold", 10)
        assert len(lines) > 1
        for line in lines:
            assert canvas.stringWidth(line, "Helvetica-Bold", 10) <= 60.0 or " " not in line


class TestA4TwoPhotoSlots:
    """B6: the predecessor accepted 1, 2, 3 or 4 paths and filled the halves
    by specific rules. A site with two cameras must get the same pair on both
    copies, not one camera on each."""

    def test_no_photos(self) -> None:
        assert resolve_four_slots(()) == (None, None, None, None)

    def test_one_photo_fills_every_slot(self) -> None:
        one = Path("a.jpg")
        assert resolve_four_slots((one,)) == (one, one, one, one)

    def test_two_photos_repeat_as_a_pair(self) -> None:
        one, two = Path("a.jpg"), Path("b.jpg")
        assert resolve_four_slots((one, two)) == (one, two, one, two)

    def test_three_photos_reuse_the_second_for_the_fourth_slot(self) -> None:
        """The predecessor's rule, reproduced rather than rationalised."""
        one, two, three = Path("a.jpg"), Path("b.jpg"), Path("c.jpg")
        assert resolve_four_slots((one, two, three)) == (one, two, three, two)

    def test_four_photos_map_directly(self) -> None:
        paths = (Path("a.jpg"), Path("b.jpg"), Path("c.jpg"), Path("d.jpg"))
        assert resolve_four_slots(paths) == paths


class TestMarkingsAcrossLayouts:
    @pytest.mark.parametrize("layout", list(PrintLayout))
    def test_a_cancelled_ticket_is_marked_on_every_layout(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path, layout: PrintLayout
    ) -> None:
        """FR-812. A cancelled slip that looks valid on one layout and not
        another is worse than no marking at all."""
        content = text_of(
            render(renderer, tmp_path, layout, is_cancelled=True, cancellation_reason="Wrong party")
        )
        assert "CANCELLED" in content

    @pytest.mark.parametrize("layout", list(PrintLayout))
    def test_a_reprint_is_marked_on_every_layout(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path, layout: PrintLayout
    ) -> None:
        """FR-811."""
        content = text_of(render(renderer, tmp_path, layout, reprint_number=3))
        assert "REPRINT 3" in content


class TestGstAcrossLayouts:
    @pytest.mark.parametrize("layout", list(PrintLayout))
    def test_gst_is_omitted_when_it_does_not_apply(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path, layout: PrintLayout
    ) -> None:
        """An unregistered site's slip must be unchanged from the baseline."""
        content = text_of(render(renderer, tmp_path, layout))
        assert "CGST" not in content
        assert "GST:" not in content.replace("GST: GSTIN", "")

    @pytest.mark.parametrize("layout", list(PrintLayout))
    def test_the_total_appears_when_gst_applies(
        self, renderer: ReportLabTicketRenderer, tmp_path: Path, layout: PrintLayout
    ) -> None:
        """FR-1002, across every layout -- including the cramped ones."""
        content = text_of(
            render(
                renderer,
                tmp_path,
                layout,
                gst_taxable=Decimal("200.00"),
                gst_amount=Decimal("36.00"),
                cgst_amount=Decimal("18.00"),
                sgst_amount=Decimal("18.00"),
                igst_amount=Decimal("0.00"),
                total_payable=Decimal("236.00"),
            )
        )
        assert "236.00" in content
