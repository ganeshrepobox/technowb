---
name: print-parity
description: Port or modify one of the eight weighbridge ticket layouts and verify it matches the predecessor's output exactly. Use whenever touching ticket PDF rendering, adding a field to a slip, or working on FR-800 through FR-809. Exact print parity is a hard business requirement.
---

# Porting a ticket layout with verified parity

Customers, transporters and auditors recognise these slips. A layout that is *nearly* right looks like a different company's ticket and invites disputes. **FR-800 makes exact parity a hard business requirement** — "close enough" is not acceptance.

## Before you start: do you have a baseline?

Parity is only meaningful against a reference. Check `tests/fixtures/reference_slips/` for a PDF of the layout you are porting.

**If it is missing, stop and tell the user.** The baseline comes from the predecessor application, whose licence expires **2026-12-31**. After that it will not launch and the baseline becomes unobtainable. The user must generate the reference slips themselves — it needs the old app, a real ticket and the actual printers.

Do not port a layout "provisionally" and plan to verify later. Unverifiable work on the project's highest-risk requirement is how parity quietly fails.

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
```
1. Generate your slip for the same ticket data as the reference.
2. Overlay both PDFs at 100% scale.
3. Field positions must align within 2 pt.
4. Font families, sizes and weights must match exactly.
5. Word-wrap must break at the same character positions.
```

A visual "looks the same" is not this test. Check coordinates.

### 6. Print physically
A PDF match is **not sufficient**. Thermal (78 × 210 mm) and dot-matrix (210 × 95 mm) output depends on driver page setup, and both will surprise you. Print on the real hardware before calling it done.

### 7. Record the result
Add the comparison to `tests/fixtures/reference_slips/PARITY.md`: layout, date checked, result, and any deviation with its justification.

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
