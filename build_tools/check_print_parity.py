"""Compare our slips against the predecessor's reference slips -- FR-800.

The references are produced by ``capture_reference_slips.py`` from the
predecessor's own drawing code. This renders the same weighment through our
renderer and measures the difference, page by page, as pixels.

**Pixels, not PDF structure.** Two PDFs that print identically can differ
completely as files -- different object order, different font subsets, an
embedded creation timestamp -- so a byte or content-stream comparison answers
the wrong question. What FR-800 cares about is what comes out of the printer,
which is what a render at print resolution shows.

For each layout it writes three images beside the references:

- ``<LAYOUT>-ours.png``     what we render
- ``<LAYOUT>-theirs.png``   what the predecessor rendered
- ``<LAYOUT>-diff.png``     red where only theirs has ink, blue where only
                            ours does, black where both agree

The diff image is the artefact to look at. A number alone does not say
whether 2% of pixels is a shifted column (serious) or antialiasing along
every rule (irrelevant), and the eye settles that in a second.

Usage::

    python build_tools/check_print_parity.py
    python build_tools/check_print_parity.py --layout A4_SINGLE --dpi 300
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageChops

from technowb.adapters.reportlab_tickets.renderer import ReportLabTicketRenderer
from technowb.ports.ticket_renderer import CompanyHeader, PrintLayout, TicketView

REFERENCE_DIR = Path("tests/fixtures/reference_slips")

# Our PrintLayout member for each reference file.
LAYOUTS: dict[str, PrintLayout] = {
    "A4_SINGLE": PrintLayout.A4_SINGLE,
    "A5_SINGLE": PrintLayout.A5_SINGLE,
    "A4_SINGLE_LARGE": PrintLayout.A4_SINGLE_LARGE,
    "A4_2": PrintLayout.A4_2,
    "A4_3": PrintLayout.A4_3,
    "A5_DOUBLE": PrintLayout.A5_DOUBLE,
    "THERMAL": PrintLayout.THERMAL,
    "DOT": PrintLayout.DOT,
}

# Anything at or below this is ink, anything above is paper. Generous, so
# antialiasing on a rule does not read as a difference while a shifted glyph
# still does.
_INK_THRESHOLD = 160


def _ticket_from_reference(bill: dict[str, str], photos: tuple[Path, ...]) -> TicketView:
    """Map the predecessor's bill dict onto our view model.

    The mapping is the interesting part of this comparison: where a field
    lands differently, the diff shows it. ``bill_no`` goes across verbatim
    rather than being reformatted into our new numbering scheme, because the
    comparison is of layout, not of numbering (FR-700 redesigned that
    deliberately).
    """
    return TicketView(
        ticket_number=bill["bill_no"],
        issued_at=datetime.strptime(bill["date"], "%d-%b-%Y %I:%M:%S %p"),
        vehicle_number=bill["vehicle"],
        party_name=bill["customer"],
        product=bill["product"],
        material=bill["material"],
        container_no=bill["container_no"],
        load_location=bill["load_location"],
        unload_location=bill["unload_location"],
        first_weight_kg=int(bill["first_weight"]),
        second_weight_kg=int(bill["second_weight"]),
        net_weight_kg=int(bill["net_weight"]),
        rate_per_tonne=Decimal(bill["rate_per_ton"]),
        goods_value=Decimal(bill["amount"]),
        weighment_charge=Decimal(bill["fare"]),
        total_payable=Decimal(bill["fare"]),
        photo_paths=photos,
    )


def _render_pages(path: Path, dpi: int) -> list[Image.Image]:
    doc = pdfium.PdfDocument(str(path))
    try:
        return [page.render(scale=dpi / 72).to_pil().convert("L") for page in doc]
    finally:
        doc.close()


def _compare(ours: Image.Image, theirs: Image.Image) -> tuple[float, Image.Image]:
    """Return the percentage of differing pixels and a colour-coded overlay."""
    if ours.size != theirs.size:
        # A page-size mismatch is a parity failure in itself; pad rather than
        # resize, because scaling one to fit the other would hide it.
        width = max(ours.width, theirs.width)
        height = max(ours.height, theirs.height)
        padded_ours = Image.new("L", (width, height), 255)
        padded_ours.paste(ours, (0, 0))
        padded_theirs = Image.new("L", (width, height), 255)
        padded_theirs.paste(theirs, (0, 0))
        ours, theirs = padded_ours, padded_theirs

    ours_ink = ours.point(lambda value: 255 if value <= _INK_THRESHOLD else 0, mode="1")
    theirs_ink = theirs.point(lambda value: 255 if value <= _INK_THRESHOLD else 0, mode="1")

    only_theirs = ImageChops.subtract(theirs_ink.convert("L"), ours_ink.convert("L"))
    only_ours = ImageChops.subtract(ours_ink.convert("L"), theirs_ink.convert("L"))
    both = ImageChops.multiply(ours_ink.convert("L"), theirs_ink.convert("L"))

    # `get_flattened_data` rather than the deprecated `getdata`, which Pillow
    # removes in 14 (October 2027) -- inside the product's support window.
    differing = sum(1 for v in only_theirs.get_flattened_data() if v) + sum(
        1 for v in only_ours.get_flattened_data() if v
    )
    total_ink = sum(1 for v in theirs_ink.convert("L").get_flattened_data() if v) or 1

    overlay = Image.merge("RGB", (only_theirs, only_ours, both))
    return 100.0 * differing / total_ink, overlay


def check(reference_dir: Path, *, only: str | None, dpi: int) -> int:
    manifest_path = reference_dir / "REFERENCE-BILL.json"
    if not manifest_path.is_file():
        raise SystemExit(
            f"No reference manifest at {manifest_path}.\n"
            "Run build_tools/capture_reference_slips.py first."
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    settings = manifest["settings"]
    company = CompanyHeader(
        name=settings["company_name"],
        address=settings["company_address"],
        gstin=settings["company_gst"],
        phone=settings["company_phone"],
    )

    renderer = ReportLabTicketRenderer()
    worst = 0.0
    missing = 0
    print(f"{'layout':<18} {'pages':>5}  {'differing ink':>13}   diff image")
    print("-" * 72)

    with tempfile.TemporaryDirectory(prefix="technowb-parity-") as scratch:
        photos = _reference_photos(Path(scratch))
        ticket = _ticket_from_reference(manifest["bill"], photos)

        for name, layout in LAYOUTS.items():
            if only and name != only:
                continue
            theirs_path = reference_dir / f"{name}-reference.pdf"
            if not theirs_path.is_file():
                print(f"{name:<18} {'-':>5}  {'NO REFERENCE':>13}")
                missing += 1
                continue

            ours_path = Path(scratch) / f"{name}-ours.pdf"
            renderer.render(ticket, company=company, layout=layout, output_path=ours_path)

            ours_pages = _render_pages(ours_path, dpi)
            theirs_pages = _render_pages(theirs_path, dpi)
            if len(ours_pages) != len(theirs_pages):
                print(
                    f"{name:<18} {len(ours_pages)}/{len(theirs_pages):<3}  "
                    f"{'PAGE COUNT':>13}   (ours/theirs)"
                )
                missing += 1
                continue

            percent, overlay = _compare(ours_pages[0], theirs_pages[0])
            worst = max(worst, percent)
            ours_pages[0].save(reference_dir / f"{name}-ours.png")
            theirs_pages[0].save(reference_dir / f"{name}-theirs.png")
            overlay.save(reference_dir / f"{name}-diff.png")
            print(f"{name:<18} {len(ours_pages):>5}  {percent:>12.2f}%   {name}-diff.png")

    print("-" * 72)
    print(f"worst layout: {worst:.2f}% of the predecessor's ink differs")
    if missing:
        print(f"{missing} layout(s) could not be compared")
    print("\nRed = only the predecessor draws it.  Blue = only we do.  Black = agreed.")
    return 1 if missing else 0


def _reference_photos(scratch: Path) -> tuple[Path, ...]:
    """The same two camera frames the reference capture used.

    Regenerated rather than committed: they are deterministic, and a pair of
    JPEGs in the fixtures would invite somebody to edit one and silently
    change what the comparison means.
    """
    from PIL import ImageDraw

    paths: list[Path] = []
    for index, (width, height, shade) in enumerate(
        ((640, 480, (70, 90, 120)), (800, 450, (120, 90, 70))), start=1
    ):
        image = Image.new("RGB", (width, height), shade)
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, width - 1, height - 1), outline=(255, 255, 255), width=6)
        draw.line((0, 0, width, height), fill=(255, 255, 255), width=3)
        draw.line((0, height, width, 0), fill=(255, 255, 255), width=3)
        draw.text((20, 20), f"CAMERA {index}  {width}x{height}", fill=(255, 255, 255))
        target = scratch / f"camera{index}.jpg"
        image.save(target, "JPEG", quality=90)
        paths.append(target)
    return tuple(paths)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-dir", type=Path, default=REFERENCE_DIR)
    parser.add_argument("--layout", choices=sorted(LAYOUTS), help="compare only this layout")
    parser.add_argument(
        "--dpi",
        type=int,
        default=150,
        help="render resolution; 300 for a close look at glyph placement",
    )
    args = parser.parse_args(argv)
    return check(args.reference_dir.resolve(), only=args.layout, dpi=args.dpi)


if __name__ == "__main__":
    sys.exit(main())
