---
name: print-parity
description: Port or modify one of the eight weighbridge ticket layouts and verify it matches the predecessor's output exactly. Use whenever touching ticket PDF rendering, adding a field to a slip, or working on FR-800 through FR-809. Exact print parity is a hard business requirement.
---

# Porting a ticket layout with verified parity

Customers, transporters and auditors recognise these slips. A layout that is *nearly* right looks like a different company's ticket and invites disputes. **FR-800 makes exact parity a hard business requirement** — "close enough" is not acceptance.

## The baseline exists, and verification is automatic

`tests/fixtures/reference_slips/` holds a committed reference PDF for all
eight layouts, generated from the predecessor's own drawing code. You do not
need the old application, its licence, a real ticket or a printer to verify
parity.

```bash
python build_tools/check_print_parity.py                      # all eight
python build_tools/check_print_parity.py --layout A4_2 --dpi 300
```

It prints the share of the predecessor's ink that differs per layout and
writes `<LAYOUT>-diff.png` beside the references: **red** is ink only the
predecessor draws, **blue** is ink only we draw, **black** is agreement.
Always open the diff image. A percentage cannot tell a shifted column from
antialiasing along a rule; the overlay can at a glance.

`tests/integration/test_print_parity.py` runs the same comparison on every
test run with a declared tolerance per layout, so a regression fails the
build rather than waiting for a release check.

### Current state (2026-12-24)

Six layouts are pixel-identical. `A4_2` differs by 0.32% and `A5_DOUBLE` by
1.39%, each solely because of an addition the requirements asked for
(FR-808, FR-809). **If you change a layout and a percentage moves, you broke
something** — including if it moves *down* on those two, which would mean an
agreed correction was dropped.

### If you need to rebuild the references

```bash
python build_tools/capture_reference_slips.py     --source "<predecessor project root>" --out tests/fixtures/reference_slips
```

This works only while the predecessor's source is on disk. Its licence
expires 2026-12-31, but the licence is irrelevant to this path — the capture
imports `utils/bill_manager.py` directly and calls its drawing methods, which
need no licence, no Tkinter and no hardware. What matters is the *source*
surviving, so do not let it be deleted.

## Source of truth, in order

1. **`docs/PRINT-LAYOUTS.md`** — the binding specification: page sizes, panel widths, font sizes, wrap points, exact strings, and the summary matrix in §B12.
2. **The predecessor's `bill_manager.py`** (if the user supplied it in `reference/`) — 1,355 lines of ReportLab canvas drawing with the real coordinates. `PRINT-LAYOUTS.md` records the structure; this holds every individual `drawString` position. **Port from this where available** — that is the entire reason the stack stayed on ReportLab.
3. **The reference slip PDF** — the final arbiter. Where the code and the document disagree, the printed output wins.

## Procedure

### 1. Read the layout's section in PRINT-LAYOUTS.md in full
Each layout has its own section (§B4–§B11). Note especially:
- Page size — **all `LASER` layouts use A4**, including the misleadingly named `A5_SINGLE` and `A5_DOUBLE` (§B1)
- Copies per sheet, and whether photographs are included (§B12 matrix)
- Any defining constraint — e.g. `A4_SINGLE` confines everything to the **top half** of the sheet, `TOP_HALF_BOTTOM = page_height / 2 + 15` pt. That is a deliberate paper-cost decision by the business, not an oversight (FR-801).

### 2. Port the drawing code
Keep ReportLab's canvas API and the original coordinate arithmetic. Change only the data source — read from the ticket entity, not from the old dict.

Shared helpers go in `adapters/reportlab_tickets.py`:
- the A4 company header (§B2)
- the three-panel body at **38% / 30% / 32%** widths (§B3)

### 3. Reproduce the date transformation exactly
The stored date is `%d-%b-%Y %I:%M:%S %p` (`16-Dec-2026 08:39:35 AM`). The **A4 slip** reformats it to a *numeric* month, `%d-%m-%Y %I:%M:%S %p` (`16-12-2026 08:39:35 AM`), wrapped at 28 characters. The **thermal slip prints it unchanged**. This inconsistency is real and is in the baseline — reproduce it unless FR-807 has been actioned.

### 4. Reproduce the exact strings
`PRINT-LAYOUTS.md` §B13 lists every literal that appears on printed output. Character for character — including `Rs ` as an ASCII prefix rather than `₹`, and `kg` lowercase on the A4 body.

### 5. Verify by overlay — the actual acceptance test

```bash
python build_tools/check_print_parity.py --layout <LAYOUT>
```

Target 0.00%, and read the diff image rather than trusting the number.

**Resist the urge to tidy.** Every parity defect found so far was a
reasonable-looking improvement on something the predecessor does untidily,
and every one passed the whole test suite:

- the thermal slip's `Load:` / `Unload:` / `Container:` lines inherit 12 pt
  from a `setFont` the predecessor never resets, so they are larger than the
  fields above them. Setting them to 11 pt is the obvious fix and is wrong.
- `A4_3`'s three copy borders are 1.0, 1.3 and 1.3 pt, because the
  predecessor sets a line width exactly once — inside the body panel — and
  each later border inherits it. Making them consistent is wrong.
- adding a required caption to `A4_2` and reflowing by 10 pt to fit it moved
  both photo blocks on each half: 36% of the slip's ink, from one short
  line. Put a new element in existing whitespace; do not let it push the
  predecessor's geometry around.

If something looks like a bug in the predecessor, it probably is one — and
FR-800 is parity with what it prints, not with what it meant to print.

### 6. Print physically
A PDF match is **not sufficient**. Thermal (78 × 210 mm) and dot-matrix (210 × 95 mm) output depends on driver page setup, and both will surprise you. Print on the real hardware before calling it done.

### 7. Record the result
Update `tests/fixtures/reference_slips/PARITY.md` and, if the layout now has
a different acceptable delta, its entry in `TOLERANCES` in
`tests/integration/test_print_parity.py` — with the reason, not just the
number. A tolerance raised without a stated justification is a parity
failure that has been written down instead of fixed.

## Deliberate deviations

Three additions in `PRINT-LAYOUTS.md` §B14 are **required** and will differ from the baseline. Each needs the owner's individual sign-off:

| Ref | Change |
|---|---|
| FR-808 | Copy labels on `A4_2`, which currently prints two unlabelled copies |
| FR-809 | `A5_DOUBLE` currently labels **both** slips `ORIGINAL COPY`. The second must read `DUPLICATE COPY`. **This is a visible change to a slip customers already receive — confirm before shipping.** |
| FR-804/805 | `REPRINT` and `CANCELLED` markings |
| FR-1002 | GST breakdown in the `CHARGES` panel |

On the 78 mm thermal roll and the 95 mm dot-matrix form there is not room for everything. The rule is **drop the lowest-priority optional lines rather than overflow the form**, and make the omission list configurable per layout.

## Traps

- **`A5_SINGLE` is an alias for `A4_SINGLE`** — same renderer, same A4 page. Implement it as an alias, do not write it twice.
- **`THERMAL_A` and `THERMAL_B` render identically** in the baseline; the setting value is ignored. Same for `DOT_B`. Preserve the setting values for migration, but do not invent a second renderer.
- **`font_size` (default 18) is stored but never read** by the predecessor — every size is hard-coded. FR-806 makes it genuinely configurable; do not assume the baseline honoured it.
- **A photo capture failure must not block the slip.** It prints without the image — but the operator must be told (FR-817), which the old app did not do (D25).
