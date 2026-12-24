"""Generate the predecessor's reference slips directly from its own code.

FR-800 requires exact parity with the slips the predecessor prints, and parity
cannot be claimed without a baseline to compare against. The obvious way to
get one -- run the old application and print eight slips -- was blocked on its
licence, which expires **2026-12-31**, after which it will not launch.

It turns out not to be needed. ``utils/bill_manager.py`` builds every slip
with ReportLab, and ``BillManager.__init__`` takes only a data directory and a
settings dict: no licence check, no Tkinter, no indicator, no printer. The
drawing methods can therefore be called directly, which produces the
predecessor's authentic output from the predecessor's own drawing code --
byte for byte what it would have printed -- with no dependence on the licence
or on hardware.

This is the user's own product and their own source. Nothing here bypasses a
third party's protection; the licence gate is simply not on this path.

**Read-only against the predecessor.** ``BillManager`` also carries
``factory_reset`` and ``delete_bill_by_number``. Only the three PDF drawing
methods are called, each writes to a path we hand it, and the data directory
it is given is a throwaway temporary one -- so the client's live records
cannot be touched even if a drawing method tried.

Usage::

    python build_tools/capture_reference_slips.py \
        --source "C:/.../project/WB" \
        --out tests/fixtures/reference_slips

Run once. Commit the PDFs; they are the baseline the `print-parity` skill
compares against, and they do not need regenerating unless the predecessor's
drawing code changes -- which, it being replaced, it will not.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import sys
import tempfile
from pathlib import Path
from typing import Any

log = logging.getLogger("capture_reference_slips")

# (filename stem, drawing method, layout argument). The names are the
# predecessor's own, taken from the dispatch in `_save_pdf`.
LAYOUTS: tuple[tuple[str, str, str], ...] = (
    ("A4_SINGLE", "_create_pdf_laser", "A4_SINGLE"),
    ("A5_SINGLE", "_create_pdf_laser", "A5_SINGLE"),
    ("A4_SINGLE_LARGE", "_create_pdf_laser", "A4_SINGLE_LARGE"),
    ("A4_2", "_create_pdf_laser", "A4_2"),
    ("A4_3", "_create_pdf_laser", "A4_3"),
    ("A5_DOUBLE", "_create_pdf_laser", "A5_DOUBLE"),
    ("THERMAL", "_create_pdf_thermal", "THERMAL_A"),
    ("DOT", "_create_pdf_dot", "DOT_B"),
)

# One weighment with every field populated, so a layout that omits a field
# does so because the layout omits it -- not because the fixture left it
# blank. The values are deliberately distinctive: "88,888" and "1,234.50"
# are easy to find in an overlay, and a wrong field mapping shows up as a
# recognisable number in the wrong box rather than as a plausible one.
REFERENCE_BILL: dict[str, Any] = {
    "bill_no": "1041",
    "date": "16-Dec-2026 08:39:35 AM",
    "vehicle": "TN38AB1234",
    "customer": "SRI VENKATESWARA TRADERS",
    "product": "M SAND",
    "material": "RIVER SAND",
    "container_no": "CNT-7781",
    "load_unload": "LOAD",
    "movement": "IN",
    "load_location": "KORATTUR YARD",
    "unload_location": "AMBATTUR SITE 3",
    "first_weight": "32500",
    "second_weight": "12000",
    "net_weight": "20500",
    "weight": "32500",
    "rate_per_ton": "1234.50",
    "amount": "25307.25",
    "fare": "150.00",
    "payment_mode": "CASH",
    "status": "COMPLETE",
}

# Only the fields the slips actually read. The predecessor's settings file
# also holds the SMTP and camera passwords in the clear (defect D14), and
# none of them belong in a fixture that gets committed.
SETTINGS_KEYS = (
    "company_name",
    "company_address",
    "company_phone",
    "company_gst",
)


def _camera_images(scratch: Path) -> list[str]:
    """Two stand-in camera frames, one per camera.

    Photographs are not decoration here. ``_draw_a4_single_large`` differs
    from ``_draw_a4_single`` **only** in its photo area, so a baseline
    captured without images renders the two layouts identically and verifies
    none of what distinguishes them. The same is true of A4_2's four slots.

    The two frames have deliberately different aspect ratios -- 4:3 and 16:9,
    which is what a mixed pair of site cameras actually produces -- because
    the predecessor's docstring promises that images "retain their original
    aspect ratio", and a pair of squares would not test that claim.
    """
    from PIL import Image, ImageDraw

    paths: list[str] = []
    for index, (width, height, shade) in enumerate(
        ((640, 480, (70, 90, 120)), (800, 450, (120, 90, 70))), start=1
    ):
        image = Image.new("RGB", (width, height), shade)
        draw = ImageDraw.Draw(image)
        # A border and diagonals, so the drawn extent is unmistakable in an
        # overlay: a photo scaled wrongly shows as a border that does not
        # meet its own corners.
        draw.rectangle((0, 0, width - 1, height - 1), outline=(255, 255, 255), width=6)
        draw.line((0, 0, width, height), fill=(255, 255, 255), width=3)
        draw.line((0, height, width, 0), fill=(255, 255, 255), width=3)
        draw.text((20, 20), f"CAMERA {index}  {width}x{height}", fill=(255, 255, 255))
        target = scratch / f"camera{index}.jpg"
        image.save(target, "JPEG", quality=90)
        paths.append(str(target))
    return paths


#: Verbatim copy of the predecessor's drawing module, kept in this repository
#: so the baseline survives the original installation being retired.
ARCHIVED_MODULE = (
    Path(__file__).resolve().parent.parent / "reference" / "predecessor" / "bill_manager.py"
)


def _module_path(source: Path | None) -> Path:
    """The predecessor's drawing module: the live project, or our archive.

    The live project is preferred while it is still on disk, so a capture
    reflects whatever the site is actually running. The archived copy is the
    fallback, and becomes the only option once the old installation is gone.
    """
    if source is not None:
        candidate = source / "utils" / "bill_manager.py"
        if not candidate.is_file():
            raise SystemExit(f"Not found: {candidate}\nIs --source the predecessor's project root?")
        return candidate
    if ARCHIVED_MODULE.is_file():
        log.info("using the archived copy at %s", ARCHIVED_MODULE)
        return ARCHIVED_MODULE
    raise SystemExit(
        "No predecessor source available. Pass --source pointing at the old "
        f"project, or restore {ARCHIVED_MODULE}."
    )


def _load_bill_manager(module_path: Path) -> Any:
    """Import the predecessor's ``bill_manager`` without importing its app.

    Loaded by file path rather than by adding the project to ``sys.path``:
    the predecessor's package layout has a module called ``settings`` and
    another called ``logger``, either of which could shadow something on a
    normal import.
    """
    spec = importlib.util.spec_from_file_location("legacy_bill_manager", module_path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise SystemExit(f"Could not load {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["legacy_bill_manager"] = module
    spec.loader.exec_module(module)
    return module.BillManager


def _settings(source: Path | None, out: Path) -> dict[str, str]:
    """The site's real header values, so the baseline is the real thing.

    A slip rendered with placeholder company details would verify the
    geometry and miss exactly the wrapping bugs that long real addresses
    cause -- and this site's address is long.

    Falls back to the header recorded in the previous capture's manifest, so
    a rebuild stays comparable with the references already committed even
    after the predecessor's settings file is gone.
    """
    if source is not None:
        path = source / "data" / "settings.json"
        if path.is_file():
            stored = json.loads(path.read_text(encoding="utf-8"))
            return {key: str(stored.get(key, "") or "") for key in SETTINGS_KEYS}
        log.warning("no settings at %s; falling back to the recorded header", path)

    manifest = out / "REFERENCE-BILL.json"
    if manifest.is_file():
        recorded = json.loads(manifest.read_text(encoding="utf-8")).get("settings", {})
        if all(key in recorded for key in SETTINGS_KEYS):
            log.info("using the company header recorded in %s", manifest.name)
            return {key: str(recorded[key] or "") for key in SETTINGS_KEYS}

    raise SystemExit(
        "No company header available: pass --source pointing at the old "
        f"project, or keep {manifest} from the previous capture."
    )


def capture(source: Path | None, out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    bill_manager_class = _load_bill_manager(_module_path(source))
    settings = _settings(source, out)
    log.info("company header: %s", settings["company_name"])

    failures = 0
    with tempfile.TemporaryDirectory(prefix="technowb-parity-") as scratch:
        # A throwaway data directory: the predecessor's own records are never
        # given to the object that could delete them.
        manager = bill_manager_class(scratch, settings)
        photos = _camera_images(Path(scratch))

        for stem, method_name, layout in LAYOUTS:
            target = out / f"{stem}-reference.pdf"
            method = getattr(manager, method_name, None)
            if method is None:
                log.error("%s: %s is missing from bill_manager", stem, method_name)
                failures += 1
                continue
            try:
                if method_name == "_create_pdf_laser":
                    method(dict(REFERENCE_BILL), str(target), layout, list(photos))
                else:
                    # Thermal and dot-matrix slips carry no photographs.
                    method(dict(REFERENCE_BILL), str(target), layout)
            except Exception:
                log.exception("%s: generation failed", stem)
                failures += 1
                continue
            size = target.stat().st_size if target.is_file() else 0
            if not size:
                log.error("%s: produced no output", stem)
                failures += 1
                continue
            log.info("%-16s %6d bytes  %s", stem, size, target.name)

    (out / "REFERENCE-BILL.json").write_text(
        json.dumps({"bill": REFERENCE_BILL, "settings": settings}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        help="the predecessor's project root (the folder holding utils/bill_manager.py). "
        "Omit to use the archived copy in reference/predecessor/.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("tests/fixtures/reference_slips"),
        help="where to write the reference PDFs",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    failures = capture(
        args.source.resolve() if args.source is not None else None, args.out.resolve()
    )
    if failures:
        print(f"\nFAILED: {failures} layout(s) did not produce a reference slip.")
        return 1
    print(f"\nok -- {len(LAYOUTS)} reference slips written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
