"""Overlay parity against the predecessor's slips -- FR-800, as a gate.

The other rendering tests assert page sizes, label strings and column
arithmetic. None of them can catch a coordinate that is 6 pt out, and all
three parity defects found on 2026-12-24 passed the entire suite:

- the thermal slip's Load/Unload/Container lines were 11 pt where the
  predecessor leaves 12 pt inherited;
- A4_3's second and third copy borders were 1.0 pt where the predecessor
  inherits 1.3 pt from the body panel above;
- A4_2's new copy label reflowed the slip by 10 pt, displacing both photo
  blocks on each half -- 36% of the slip's ink.

Each was invisible to every assertion in the suite and obvious in an overlay.
So the overlay runs here, every time, rather than being a step somebody
remembers to perform before a release.

The references are committed, so this needs no access to the predecessor.
``build_tools/capture_reference_slips.py`` regenerates them while it still
exists; ``build_tools/check_print_parity.py`` writes the diff images to look
at when one of these fails.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
REFERENCE_DIR = PROJECT_ROOT / "tests" / "fixtures" / "reference_slips"


def _parity_module() -> Any:
    """Load the comparison tool as a module.

    By path rather than by importing ``build_tools.check_print_parity``:
    ``build_tools`` is not a package and is not installed, and the test must
    measure with exactly the code the release process measures with -- a
    second copy of the comparison here would be free to drift from it.
    """
    path = PROJECT_ROOT / "build_tools" / "check_print_parity.py"
    spec = importlib.util.spec_from_file_location("technowb_check_print_parity", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


parity = _parity_module()

# The share of the predecessor's ink each layout may differ by, and why.
#
# Six are exact. The two that are not differ **only** by an addition the
# requirements asked for, and each is capped just above its measured value so
# that the deviation cannot quietly grow -- a later change that shifts a panel
# would push it past the cap and fail here.
TOLERANCES: dict[str, tuple[float, str]] = {
    "A4_SINGLE": (0.0, "exact"),
    "A5_SINGLE": (0.0, "exact -- an alias of A4_SINGLE in both implementations"),
    "A4_SINGLE_LARGE": (0.0, "exact"),
    "A4_3": (0.0, "exact"),
    "THERMAL": (0.0, "exact"),
    "DOT": (0.0, "exact"),
    "A4_2": (
        0.5,
        "FR-808: the predecessor printed two UNLABELLED copies. The two added "
        "captions are the only ink that differs, and they are placed in the "
        "existing gap so nothing else moves.",
    ),
    "A5_DOUBLE": (
        1.5,
        "FR-809: the predecessor labels BOTH slips ORIGINAL COPY. The second "
        "is corrected to DUPLICATE COPY, subject to the owner's sign-off "
        "(OQ-6). This layout must NOT reach 0% while that correction stands.",
    ),
}


@pytest.fixture(scope="module")
def measured() -> Iterator[dict[str, float]]:
    """Render every layout once and measure it against its reference."""
    import json
    import tempfile

    manifest = json.loads((REFERENCE_DIR / "REFERENCE-BILL.json").read_text(encoding="utf-8"))
    settings = manifest["settings"]
    from technowb.adapters.reportlab_tickets.renderer import ReportLabTicketRenderer
    from technowb.ports.ticket_renderer import CompanyHeader

    company = CompanyHeader(
        name=settings["company_name"],
        address=settings["company_address"],
        gstin=settings["company_gst"],
        phone=settings["company_phone"],
    )
    renderer = ReportLabTicketRenderer()
    results: dict[str, float] = {}

    with tempfile.TemporaryDirectory(prefix="technowb-parity-test-") as scratch:
        photos = parity._reference_photos(Path(scratch))
        ticket = parity._ticket_from_reference(manifest["bill"], photos)
        for name, layout in parity.LAYOUTS.items():
            ours = Path(scratch) / f"{name}.pdf"
            renderer.render(ticket, company=company, layout=layout, output_path=ours)
            ours_pages = parity._render_pages(ours, 150)
            theirs_pages = parity._render_pages(REFERENCE_DIR / f"{name}-reference.pdf", 150)
            assert len(ours_pages) == len(theirs_pages), f"{name}: page count differs"
            percent, _overlay = parity._compare(ours_pages[0], theirs_pages[0])
            results[name] = percent
    yield results


def test_every_layout_has_a_reference() -> None:
    """A layout with no baseline is a layout nobody has checked."""
    for name in parity.LAYOUTS:
        assert (REFERENCE_DIR / f"{name}-reference.pdf").is_file(), (
            f"{name} has no reference slip. Regenerate with "
            "build_tools/capture_reference_slips.py while the predecessor exists."
        )


def test_every_layout_has_a_declared_tolerance() -> None:
    """Adding a layout without deciding its parity target is the gap this
    whole file exists to close."""
    assert set(TOLERANCES) == set(parity.LAYOUTS)


@pytest.mark.parametrize("name", sorted(TOLERANCES))
def test_layout_matches_the_predecessor(name: str, measured: dict[str, float]) -> None:
    tolerance, reason = TOLERANCES[name]
    percent = measured[name]
    assert percent <= tolerance, (
        f"{name}: {percent:.2f}% of the predecessor's ink differs, "
        f"above the {tolerance:.2f}% allowed ({reason}).\n"
        "Run `python build_tools/check_print_parity.py --layout "
        f"{name} --dpi 300` and read {name}-diff.png: red is ink only the "
        "predecessor draws, blue is ink only we draw."
    )


def test_the_deliberate_deviations_are_still_present() -> None:
    """The opposite failure: a deviation silently reverted.

    FR-808 and FR-809 are corrections the owner asked for. If a later change
    'restored parity' by dropping them, every percentage above would improve
    and nothing else would complain.
    """
    from technowb.adapters.reportlab_tickets.a4_multi import TWO_COPY_LABELS
    from technowb.adapters.reportlab_tickets.a5_double import COPY_LABELS

    assert TWO_COPY_LABELS == ("ORIGINAL COPY", "DUPLICATE COPY")
    assert COPY_LABELS == ("ORIGINAL COPY", "DUPLICATE COPY")


def test_a4_2_adds_ink_and_removes_none(measured: dict[str, float]) -> None:
    """A4_2 must be a strict superset of the predecessor's slip.

    The captions are an addition; nothing of the predecessor's may be lost to
    make room for them. Measured directly, because a percentage alone cannot
    distinguish "we added two captions" from "we added three and dropped one".
    """
    import json
    import tempfile

    from PIL import ImageChops

    from technowb.adapters.reportlab_tickets.renderer import ReportLabTicketRenderer
    from technowb.ports.ticket_renderer import CompanyHeader, PrintLayout

    manifest = json.loads((REFERENCE_DIR / "REFERENCE-BILL.json").read_text(encoding="utf-8"))
    settings = manifest["settings"]
    company = CompanyHeader(
        name=settings["company_name"],
        address=settings["company_address"],
        gstin=settings["company_gst"],
        phone=settings["company_phone"],
    )

    with tempfile.TemporaryDirectory(prefix="technowb-parity-superset-") as scratch:
        photos = parity._reference_photos(Path(scratch))
        ticket = parity._ticket_from_reference(manifest["bill"], photos)
        ours_path = Path(scratch) / "A4_2.pdf"
        ReportLabTicketRenderer().render(
            ticket, company=company, layout=PrintLayout.A4_2, output_path=ours_path
        )
        ours = parity._render_pages(ours_path, 150)[0]
        theirs = parity._render_pages(REFERENCE_DIR / "A4_2-reference.pdf", 150)[0]

    threshold = parity._INK_THRESHOLD
    ours_ink = ours.point(lambda v: 255 if v <= threshold else 0).convert("L")
    theirs_ink = theirs.point(lambda v: 255 if v <= threshold else 0).convert("L")
    only_theirs = ImageChops.subtract(theirs_ink, ours_ink)

    assert only_theirs.getbbox() is None, (
        "A4_2 drops ink the predecessor draws, at "
        f"{only_theirs.getbbox()}. The copy labels must be added without "
        "displacing anything."
    )
