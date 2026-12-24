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
and the same page displaced by two pixels reports 16.45% - so a zero here is a
real zero, not a checker that always agrees.

| Layout | Reference slip | Differing ink | Overlay verified | Printed on hardware |
|---|:---:|---:|:---:|:---:|
| `A4_SINGLE` | yes | **0.00%** | **yes** | no |
| `A5_SINGLE` (alias of A4_SINGLE) | yes | **0.00%** | **yes** | no |
| `A4_SINGLE_LARGE` | yes | **0.00%** | **yes** | no |
| `A4_3` | yes | **0.00%** | **yes** | no |
| `THERMAL` | yes | **0.00%** | **yes** | no |
| `DOT` | yes | **0.00%** | **yes** | no |
| `A4_2` | yes | 0.32% | **yes**, by design | no |
| `A5_DOUBLE` | yes | 1.39% | **yes**, by design | no |

**Six layouts are pixel-identical to the predecessor.** The other two differ
only by an addition the requirements asked for, and by nothing else:

- **`A4_2` - 0.32%, FR-808.** The predecessor printed two *unlabelled* copies,
  so neither half said which it was. The two added captions are the only ink
  that differs; a direct check confirms there is no ink the predecessor draws
  that we do not, so the slip is a strict superset of theirs.
- **`A5_DOUBLE` - 1.39%, FR-809.** The predecessor labels **both** slips
  `ORIGINAL COPY`; the second is corrected to `DUPLICATE COPY`. This layout
  must **not** reach 0% while that correction stands. It needs the owner's
  sign-off before release (OQ-6).

For `A4_SINGLE` the ink pixel counts match exactly - 323,841 on both sides -
which is what porting from the predecessor's own drawing code, rather than
from a description of it, was supposed to buy.

### Three defects the overlay found, which the whole suite had missed

All three passed every assertion in `test_ticket_rendering.py` and
`test_layouts_all.py`. Each was a tidy-up of something the predecessor does
untidily, and each is now reproduced deliberately.

1. **`THERMAL`, 15.43% -> 0.00%.** The predecessor sets `Helvetica-Bold 12`
   for the Net Weight / Weighment Charges pair and never resets it, so
   `Load:`, `Unload:` and `Container:` inherit 12 pt and are visibly larger
   than `Customer:` and `Vehicle:` above them. We had reset to 11 pt. Set
   explicitly now rather than left to inherit, because our GST block - which
   the predecessor has no equivalent of - drops the size to 11 pt when it
   renders.
2. **`A4_3`, 0.49% -> 0.00%.** There is exactly one `setLineWidth` in the
   predecessor's entire file: 1.3, inside the body panel. So the *first*
   copy's outer border is drawn at the canvas default of 1.0 and each later
   copy inherits 1.3 from the panel drawn above it - the three borders are
   not the same weight. We reset to 1.0 for every copy.
3. **`A4_2`, 36.41% -> 0.32%.** Adding FR-808's caption reflowed the slip by
   10 pt, pushing the panels and both photo blocks down by that much on each
   half. FR-800 asks for parity with what the predecessor prints; FR-808 asks
   only for the label, not for the rest of the slip to move. The caption now
   goes into the existing gap between the header and the panel, and nothing
   else shifts.

### The overlay is now a test, not a ritual

`tests/integration/test_print_parity.py` runs the comparison on every test
run, with a declared tolerance per layout and the reason for it. It imports
the comparison from `build_tools/check_print_parity.py` rather than copying
it, so the gate measures with exactly the code the release process uses.

It was verified to fail: reintroducing the thermal font reset makes it report
`THERMAL: 15.43% of the predecessor's ink differs, above the 0.00% allowed`.
It also guards the opposite failure - a test asserts FR-808 and FR-809's
labels are still present, so "restoring parity" by dropping the agreed
corrections would improve every percentage and still fail.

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
- two of the five deliberate inconsistencies between layouts (see below);
  the other two are font size and line width, which only the overlay catches
- the top-half constraint, including that the photo band stays above it
- watermark legibility, markings and the GST breakdown on every layout

They cannot catch a coordinate that is 6 pt out. Only the overlay can — which
is now available.

### The five deliberate inconsistencies

These look like bugs, are reproduced on purpose, and are pinned by tests so
nobody "fixes" them:

1. The A4 slip converts the date to a **numeric** month; the thermal slip
   keeps the **alphabetic** one (B3.1, B10).
2. The dot-matrix form says **`AMOUNT`**, not `Weighment Charges` (B11).
3. The dot-matrix form uses **uppercase `KG`**; everything else uses
   lowercase `kg` (B11).
4. The thermal slip's **`Load:` / `Unload:` / `Container:` lines are 12 pt**,
   larger than the 11 pt fields above them, because the predecessor never
   resets the size it set for Net Weight and Weighment Charges.
5. **`A4_3`'s three copy borders are not the same weight** - 1.0 pt for the
   first, 1.3 pt for the second and third - because the predecessor sets a
   line width exactly once, inside the body panel, and each later border
   inherits it.

Numbers 4 and 5 were found by the overlay on 2026-12-24, having passed the
entire test suite. They are pinned by `test_print_parity.py` rather than by a
direct assertion, because what makes them right is the pixels, not the
constant.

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
