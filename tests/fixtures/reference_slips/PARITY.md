# Print parity record

FR-800 makes exact parity with the predecessor's slips a hard business
requirement. A layout is **not done** until it has passed an overlay
comparison against a reference slip (see the `print-parity` skill).

## The baseline exists, and the licence deadline is gone

This file previously recorded parity as blocked: the references needed output
from the predecessor, whose licence expires **2026-12-31**, after which it
will not launch.

That was the wrong way in. The predecessor draws every slip with ReportLab in
`utils/bill_manager.py`, and `BillManager.__init__` takes only a data
directory and a settings dict — no licence check, no Tkinter, no indicator, no
printer. Its drawing methods can be called directly, which produces its
authentic output from its own code, with no dependence on the licence or on
hardware.

- `build_tools/capture_reference_slips.py` — writes the eight references.
- `build_tools/check_print_parity.py` — renders ours, compares pixels, writes
  a colour-coded overlay per layout.

Both are reproducible, so the baseline can be rebuilt at any time rather than
being a set of artefacts nobody can account for.

## Status, measured 2026-12-24

Percentages are the share of the predecessor's ink that differs, at 150 dpi.
The comparison was validated against controls: identical pages report 0.00%,
and the same page displaced by two pixels reports 16.45% — so a zero here is a
real zero, not a checker that always agrees.

| Layout | Reference slip | Differing ink | Overlay verified | Printed on hardware |
|---|:---:|---:|:---:|:---:|
| `A4_SINGLE` | yes | **0.00%** | **yes** | no |
| `A5_SINGLE` (alias of A4_SINGLE) | yes | **0.00%** | **yes** | no |
| `A4_SINGLE_LARGE` | yes | **0.00%** | **yes** | no |
| `DOT` | yes | **0.00%** | **yes** | no |
| `A4_3` | yes | 0.49% | no | no |
| `A5_DOUBLE` | yes | 1.39% | no | no |
| `THERMAL` | yes | 15.43% | no | no |
| `A4_2` | yes | 36.41% | no | no |

Four layouts are pixel-identical to the predecessor's output, the dot-matrix
slip included. For `A4_SINGLE` the ink pixel counts match exactly — 323,841
on both sides — which is what porting from the predecessor's own drawing code,
rather than from a description of it, was supposed to buy.

`A5_SINGLE` renders identically to `A4_SINGLE` in both implementations,
confirming it is an alias rather than a layout (PRINT-LAYOUTS.md B1).

## What remains, characterised

Band profiling locates each remaining difference, so none of these is an
open-ended search.

**`A4_2` — 36.41%, the photo blocks.** The header band is pixel-identical and
the text bands agree closely; the differences cluster in the four photo bands,
where our ink is lower exactly where theirs is higher and vice versa. Total
ink differs by 0.3% (647,716 vs 645,629), so nothing is missing — the
photographs are placed at different heights or scaled differently. Compare
`_draw_a4_two_bills` against `adapters/reportlab_tickets/a4_multi.py`.

**`THERMAL` — 15.43%, one band.** Every band is pixel-identical except
y 528–616, where the predecessor draws about 750 more ink pixels than we do.
On a slip this short, one band is a large percentage. Likely a line we omit or
format differently near the charge area; compare `_create_pdf_thermal`.

**`A5_DOUBLE` — 1.39%** and **`A4_3` — 0.49%.** Small enough to be a rule
width, a font metric or a one-point offset. Inspect the diff images at
`--dpi 300` before changing anything.

## Reproducing

```bash
# Once, to (re)build the baseline from the predecessor's code.
python build_tools/capture_reference_slips.py \
    --source "<predecessor project root>" --out tests/fixtures/reference_slips

# Any time, to measure.
python build_tools/check_print_parity.py
python build_tools/check_print_parity.py --layout A4_2 --dpi 300
```

Read `<LAYOUT>-diff.png`, not only the percentage: red is ink only the
predecessor draws, blue is ink only we draw, black is agreement. A number
cannot distinguish a shifted column from antialiasing along a rule; the
overlay can.

## Why the agreed deviations do not show up

The additions listed under "Deviations already agreed" below are absent from
these overlays, which is correct rather than suspicious: the reference
weighment has no reprint, cancellation or simulation flag, no GST and no
stored tare, so none of those elements renders on either side. They will
appear — and must be signed off — when the comparison is repeated with a
ticket that sets them.

## Still outstanding

Pixel parity is necessary, not sufficient. FR-800 is finished only once each
layout has also been **printed on the site's actual hardware** — the thermal
roll and the dot-matrix printer especially, where the driver, not the PDF,
decides the margins (PRINT-LAYOUTS.md B15). None has been printed yet.

The photographs in the baseline are generated placeholders with known
dimensions (640×480 and 800×450, deliberately different aspect ratios so the
"retain original aspect ratio" behaviour is exercised), not real camera
frames. Geometry is what is being compared, so that is correct — but one real
frame should go through `A4_2` before sign-off, in case anything depends on
the image's own characteristics.

## What the automated tests already cover

`test_ticket_rendering.py` and `test_layouts_all.py` assert everything
measurable without a baseline:

- page size per layout, including that every LASER layout uses A4
- the exact label strings, character for character
- copy labels on A4_2, A4_3 and A5_DOUBLE
- the dot-matrix column arithmetic, tested directly on the padding helpers
- the three deliberate inconsistencies between layouts (see below)
- the top-half constraint, including that the photo band stays above it
- watermark legibility, markings and the GST breakdown on every layout

They cannot catch a coordinate that is 6 pt out. Only the overlay can — which
is now available.

### The three deliberate inconsistencies

These look like bugs, are reproduced on purpose, and are pinned by tests so
nobody "fixes" them:

1. The A4 slip converts the date to a **numeric** month; the thermal slip
   keeps the **alphabetic** one (B3.1, B10).
2. The dot-matrix form says **`AMOUNT`**, not `Weighment Charges` (B11).
3. The dot-matrix form uses **uppercase `KG`**; everything else uses
   lowercase `kg` (B11).

All three are now confirmed by the overlay: `DOT` and the A4 family both
report 0.00%, which they could not do if any of these had been tidied away.

## Deviations already agreed

Additions required by PRINT-LAYOUTS.md B14, each needing the owner's sign-off
before release. They will show up in an overlay of a ticket that triggers
them, and are expected:

- `REPRINT n` and `CANCELLED` watermarks (FR-811, FR-812)
- `SIMULATED` watermark (FR-528)
- GST breakdown in the CHARGES panel (FR-1002)
- A stored-tare provenance line in the left panel (BR-403)
