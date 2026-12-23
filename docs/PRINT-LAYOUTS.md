# Appendix B — Ticket Print Layout Specification

**Status:** Binding specification. Exact print parity with the current software is a **hard business requirement** (see REQUIREMENTS.md §8, FR-800).
**Why it matters:** Weighbridge customers, transporters and auditors recognise these slips. A layout change looks like a different company's ticket and invites disputes. The rebuild must reproduce these outputs closely enough that a side-by-side comparison shows no visible difference.

**All output is generated as a PDF and then handed to the Windows printer.** The current implementation uses ReportLab's canvas API with an origin at the bottom-left and all coordinates in **points** (1 pt = 1/72 in; 1 mm = 2.8346 pt; 1 cm = 28.3465 pt).

---

## B1. Layout selection

Three settings drive layout selection:

| Setting | Values | Behaviour |
|---|---|---|
| `printer_type` | `LASER` (default), `THERMAL`, `DOT` | Chooses the renderer. Anything other than `THERMAL`/`DOT` falls through to `LASER`. |
| `laser_layout` | `A4_SINGLE` (default), `A4_SINGLE_LARGE`, `A4_2`, `A4_3`, `A5_SINGLE`, `A5_DOUBLE` | Chooses the laser variant. An unrecognised value falls back to `A4_SINGLE`. |
| `thermal_layout` | `THERMAL_A`, `THERMAL_B` | **Currently ignored** — both render identically. |
| `dot_layout` | `DOT_B` | **Currently ignored** — only one renderer exists. |

> **Note on the `A5_*` names.** They are misnomers. `A5_SINGLE` calls the A4-single renderer verbatim, and both `A5_*` layouts use **`pagesize=A4`**. The difference is the *content arrangement* on an A4 sheet, not the paper size. REQUIREMENTS.md FR-802 asks for these to be renamed, with the old setting values still accepted on migration.

> **`font_size` (default 18) is read from settings but never used.** Every font size below is hard-coded. REQUIREMENTS.md FR-806 makes the body font size genuinely configurable.

---

## B2. The common A4 company header

Used by every A4 laser layout. Drawn centred between a given left and right x-bound, descending from a given y.

| Element | Font | Size | Transform |
|---|---|---|---|
| Company name | Helvetica-Bold | 20 | `.upper()`. Word-wrapped to **22 characters** when the box is narrow, **28** otherwise |
| Company address | Helvetica | 11 | Word-wrapped at **80** characters (or **40** in narrow boxes) |
| GST line | Helvetica | 11 | Rendered as `GST: <company_gst>` |
| Phone line | Helvetica | 11 | Rendered as `Phone: <company_phone>` |

Each element is skipped entirely when its setting is blank. `company_owner` is **never printed** anywhere.

---

## B3. The common A4 three-panel body

This is the recognisable shape of the ticket. Three vertical panels inside a rounded rectangle, with the available width divided:

| Panel | Width | Content |
|---|---|---|
| Left | **38%** | Bill No, Date, Customer, Vehicle, Product, Material, Load Location, Unload Location, Container No |
| Middle | **30%** | `WEIGHTS` |
| Right | **32%** | `CHARGES` |

### B3.1 Left panel

| Line | Font | Size |
|---|---|---|
| `Bill No` value | Helvetica-Bold | **13** |
| All remaining field lines | Helvetica-Bold | **11** |

**Date transformation — important.** The stored date is `"%d-%b-%Y %I:%M:%S %p"` (e.g. `16-Dec-2026 08:39:35 AM`). On the printed slip it is reformatted to **`"%d-%m-%Y %I:%M:%S %p"`** — a *numeric* month (`16-12-2026 08:39:35 AM`) — and word-wrapped at **28 characters**. The grid and exports keep the alphabetic month; only the slip converts. Reproduce this exactly.

Blank fields are omitted rather than printed as empty labels.

### B3.2 Middle panel — `WEIGHTS`

| Line | Font | Size |
|---|---|---|
| Panel heading `WEIGHTS` | Helvetica-Bold | **13** |
| Label `First Weight:` | Helvetica-Bold | **11** |
| First weight value | Helvetica-Bold | **16** |
| Label `Second Weight:` | Helvetica-Bold | **11** |
| Second weight value | Helvetica-Bold | **16** |
| Label `Net Weight:` | Helvetica-Bold | **11** |
| Net weight value | Helvetica-Bold | **18** |

Every weight value is suffixed with **`kg`** (lowercase).

### B3.3 Right panel — `CHARGES`

| Line | Font | Size |
|---|---|---|
| Panel heading `CHARGES` | Helvetica-Bold | **13** |
| Label `Weighment Charges:` | Helvetica-Bold | **11** |
| Value `Rs <fare>` | Helvetica-Bold | **20** |
| `Authorised Signature` | Helvetica | **10** |

The currency is rendered as the literal ASCII **`Rs `** prefix, not `₹`. (The email body does use `₹` — an inconsistency; REQUIREMENTS.md FR-807 standardises on one.)

---

## B4. `A4_SINGLE` — the default layout

Page: **A4 portrait**, 595.28 × 841.89 pt.

**Defining constraint:** all content is confined to the **top half of the sheet**. The bottom half is left deliberately blank so one sheet can be cut into two slips, or reused. This is a deliberate paper-cost decision by the business — **keep it**.

```
TOP_HALF_BOTTOM = (page_height / 2) + 15     # 15 pt safety gap ≈ 436 pt
photo_height    = 5 cm = 141.73 pt
body_bottom     = TOP_HALF_BOTTOM + photo_height + photo_margin
                  (clamped so body_bottom is never < TOP_HALF_BOTTOM)
photo_bottom    = TOP_HALF_BOTTOM
photo_top       = photo_bottom + photo_height
```

Vertical order, top to bottom:

1. Company header (§B2)
2. Three-panel body (§B3), bottom-limited to `body_bottom`
3. Camera photographs, sitting immediately above the mid-page line
4. **No footer** — explicitly omitted

### B4.1 Photo slots

| Case | Arrangement |
|---|---|
| Two photos | **Side by side**, nominal **9 cm × 5 cm** each (255.12 × 141.73 pt), `preserveAspectRatio=True`, anchored south-west |
| One photo | Single image, **centred** |
| No photos | Space is simply left blank; the ticket still prints |

Copies printed: **1**.

---

## B5. `A4_SINGLE_LARGE`

Page: **A4 portrait**.

Same company header and three-panel body as `A4_SINGLE`, but the top-half restriction is lifted and the photographs fill the remainder of the sheet:

- **Camera 1 above Camera 2**, stacked vertically
- `photo_height = 5.0 × 72 / 2.54 = 141.73 pt` as the base unit, then expanded to the available page height
- Aspect ratio preserved

Copies printed: **1**. Use case: a customer who wants large, clearly legible evidence photographs on the slip.

---

## B6. `A4_2` — two bills per sheet

Page: **A4 portrait**, divided into a top half and a bottom half.

**The same bill is printed twice**, once in each half. Each half carries:

- Its own complete company header
- Its own three-panel body
- Its own pair of photographs (`photo_height = 5 cm`, side by side)

The photo-path argument accepts **1, 2, 3 or 4 paths** so each half can carry a different pair.

**No copy labels.** Neither half is marked Original or Duplicate — a known gap; REQUIREMENTS.md FR-803 requires labelling.

Copies printed: **2 on one sheet**.

---

## B7. `A4_3` — three copies per sheet

Page: **A4 portrait**, divided into thirds.

The same bill is printed three times with a centred copy label above each:

| Position | Label | Font | Size |
|---|---|---|---|
| Top third | `ORIGINAL COPY` | Helvetica-Bold | **9** |
| Middle third | `DUPLICATE COPY` | Helvetica-Bold | **9** |
| Bottom third | `TRIPLICATE COPY` | Helvetica-Bold | **9** |

**No photographs** in this layout — there is not enough vertical room.

This is the **only** place in the entire product where original/duplicate/triplicate marking exists today.

Copies printed: **3 on one sheet**.

---

## B8. `A5_SINGLE`

Identical to `A4_SINGLE` — it calls the same renderer with the same A4 page size. It exists only as a separate menu choice. Reproduce it as an alias.

---

## B9. `A5_DOUBLE` — two slips side by side

Page: **A4** (despite the name), with two slips arranged **left and right**.

A different, more compact boxed design from the three-panel body:

| Element | Font | Size | Notes |
|---|---|---|---|
| Company name | Helvetica-Bold | **10** | Word-wrapped, centred |
| Address / secondary lines | Helvetica-Bold | **8** | Word-wrapped, centred |
| Copy label | Helvetica-Bold | — | **Both slips are labelled `ORIGINAL COPY`** — a defect; see below |

Body: a boxed layout with a **three-column weight table** headed `FIRST WT` / `SECOND WT` / `NET WT`, then a charges box reading `Rs <fare>`.

Footer lines: `Driver Signature`, `Authorised Signature`, `Thank You Visit Again`.

**No camera photographs.**

Copies printed: **2 on one sheet**.

> **Defect to fix:** both slips carry `ORIGINAL COPY`. The intent was clearly Original + Duplicate. REQUIREMENTS.md FR-803 requires the second slip to read `DUPLICATE COPY`. Confirm with the business before changing, since this is a visible change to a slip customers already receive.

---

## B10. `THERMAL` — 80 mm roll

Page: **78 mm × 210 mm** (221.10 × 595.28 pt). Sized to match a driver configured for 80 (76) × 210 mm, so the printer does not re-centre the content.

| Parameter | Value |
|---|---|
| Top margin | **8 mm** (the printer adds its own) |
| Left margin for all left-aligned text | **2 mm** |
| Standard line advance | **5 mm** |
| Emphasised line advance | **6 mm** |
| Divider rule | `"-" × 42`, Helvetica-Bold **10**, drawn from the left margin |

### B10.1 Vertical sequence

| # | Content | Font | Size | Alignment | Wrap |
|---|---|---|---|---|---|
| 1 | Company name, `.upper()` | Helvetica-Bold | 16 | Centred | **20 chars** |
| 2 | Company address | Helvetica | 11 | Centred | **26 chars** |
| 3 | `GST: <company_gst>` | Helvetica | 11 | Centred | — |
| 4 | Divider | Helvetica-Bold | 10 | Left | — |
| 5 | `Bill No: <bill_no>` | Helvetica-Bold | 12 | Left | — |
| 6 | `Date: <date>` | Helvetica-Bold | 11 | Left | — |
| 7 | `Customer: <customer>` | Helvetica-Bold | 11 | Left | — |
| 8 | `Vehicle: <vehicle>` | Helvetica-Bold | 11 | Left | — |
| 9 | `Product: <product>` | Helvetica-Bold | 11 | Left | omitted if blank |
| 10 | `Material: <material>` | Helvetica-Bold | 11 | Left | omitted if blank |
| 11 | First weight line | Helvetica-Bold | 11 | Left | — |
| 12 | Second weight line | Helvetica-Bold | 11 | Left | — |
| 13 | Net weight line | Helvetica-Bold | **12** | Left | advance 6 mm |
| 14 | `Weighment Charges: Rs <fare>` | Helvetica-Bold | **12** | Left | advance 6 mm |
| 15 | `Load: <load_location>` | Helvetica-Bold | 11 | Left | omitted if blank |
| 16 | `Unload: <unload_location>` | Helvetica-Bold | 11 | Left | omitted if blank |
| 17 | `Container: <container_no>` | Helvetica-Bold | 11 | Left | omitted if blank |
| 18 | Divider | Helvetica-Bold | 10 | Left | — |
| 19 | `Authorised Signature` | Helvetica | 10 | Right-aligned at `width − 8 mm` | — |

**No camera photographs.** Copies printed: **1**.

Note the thermal slip prints the date **unchanged** from storage (`%d-%b-%Y %I:%M:%S %p`, alphabetic month) — unlike the A4 slip, which converts it to a numeric month. This inconsistency is in the current software; REQUIREMENTS.md FR-807 standardises it.

---

## B11. `DOT` — dot-matrix continuous stationery

Page: **210 mm × 95 mm** (595.28 × 269.29 pt) — full width, approximately 5.5 inches tall.

| Parameter | Value |
|---|---|
| Font | **Courier-Bold 10** — monospace is critical; the whole layout is column-arithmetic |
| Column width | **80 characters** |
| Starting y | `page_height − 15` pt |
| Line height | **11 pt** |

### B11.1 Text composition rules

Two helpers define the geometry, and the rebuild must reproduce them:

```
center(text)      -> str(text)[:80].center(80)
                     # truncate to 80 chars, then pad to centre within 80

lr(left, right)   -> left truncated to 38 chars
                     right truncated to 38 chars
                     gap = max(2, 80 - len(left) - len(right))
                     left + (" " * gap) + right
```

Rule lines are drawn as repeated `=` and `-` characters across the 80 columns.

### B11.2 Structure

1. Company name, address, GST and phone — each via `center()`
2. `=` rule
3. Bill and party fields as `lr()` pairs
4. `-` rule
5. Weights as `lr()` pairs
6. Charges
7. `-` rule
8. **Right-aligned `AUTHORISED SIGNATURE`**
9. Footer: **`THANK YOU VISIT AGAIN`**

**No camera photographs.** Copies printed: **1** (the printer's own continuous-stationery carbon copies provide duplicates).

---

## B12. Summary matrix

| Layout | Page size | Copies/sheet | Photos | Copy labels | Footer |
|---|---|---|---|---|---|
| `A4_SINGLE` | A4 portrait, top half only | 1 | 2 side by side, 9×5 cm | — | None |
| `A4_SINGLE_LARGE` | A4 portrait, full page | 1 | Cam 1 above Cam 2, full width | — | None |
| `A4_2` | A4 portrait | 2 | 2 per copy (1–4 paths accepted) | **Missing** | None |
| `A4_3` | A4 portrait | 3 | None | ORIGINAL / DUPLICATE / TRIPLICATE | None |
| `A5_SINGLE` | A4 portrait (alias of `A4_SINGLE`) | 1 | 2 side by side | — | None |
| `A5_DOUBLE` | A4, two slips side by side | 2 | None | **Both say ORIGINAL** (defect) | Driver Sig / Authorised Sig / Thank You Visit Again |
| `THERMAL_A` / `THERMAL_B` | 78 × 210 mm | 1 | None | — | Authorised Signature |
| `DOT_B` | 210 × 95 mm | 1 | None | — | AUTHORISED SIGNATURE / THANK YOU VISIT AGAIN |

---

## B13. Exact strings to preserve

These literals appear on printed output and must be reproduced character for character:

```
WEIGHTS
CHARGES
First Weight:
Second Weight:
Net Weight:
Weighment Charges:
Rs <value>
kg
GST: <value>
Phone: <value>
Bill No: <value>
Date: <value>
Customer: <value>
Vehicle: <value>
Product: <value>
Material: <value>
Load: <value>
Unload: <value>
Container: <value>
Authorised Signature
Driver Signature
Thank You Visit Again
AUTHORISED SIGNATURE
THANK YOU VISIT AGAIN
ORIGINAL COPY
DUPLICATE COPY
TRIPLICATE COPY
FIRST WT
SECOND WT
NET WT
```

---

## B14. Required additions to the printed output

The layouts above describe parity. REQUIREMENTS.md additionally requires these **new** elements, which must be added without disturbing the recognisable shape of the slip:

| Ref | Addition | Placement guidance |
|---|---|---|
| FR-803 | Copy labels on `A4_2` and a corrected `DUPLICATE COPY` on the second `A5_DOUBLE` slip | Same position and font as the `A4_3` labels |
| FR-804 | A **`REPRINT`** marking with the reprint sequence number and timestamp on every reprint after the first | Clearly visible but outside the data panels — a diagonal watermark or a line directly beneath the copy label |
| FR-805 | A **`CANCELLED`** marking on any reprint of a cancelled ticket, plus the cancellation reason | Prominent diagonal watermark; the ticket must be unmistakably void |
| FR-1002 | GST breakdown on the charges panel: taxable value, CGST/SGST or IGST, and total | Within the `CHARGES` panel, below the existing charge line |
| FR-600 | Operator name and, where applicable, the approving supervisor | A small footer line; must not displace existing fields |
| FR-702 | The new ticket number format (site prefix + financial-year series) | Same position as the current `Bill No` |
| FR-900 | Party GST number and address when the party master holds them | Within the left panel, beneath Customer |

Where an addition cannot fit — notably on the 78 mm thermal roll and the 95 mm dot-matrix form — the specification is to **drop the lowest-priority optional lines rather than overflow the form**, and to make the omission list configurable per layout.

---

## B15. Verification method

For each of the eight layouts:

1. Generate a slip from the current software for a representative completed ticket (with photographs, where the layout supports them).
2. Generate the same ticket from the rebuild.
3. Overlay the two PDFs at 100% scale. Field positions must align within **2 pt**; font sizes, weights and wrap points must match exactly.
4. Print both on the target hardware — laser, 80 mm thermal roll, and dot matrix — and compare physically. A PDF match is not sufficient; the thermal and dot-matrix forms depend on driver page setup.
5. Confirm with the business owner that no customer-visible change was introduced other than the additions in §B14, each of which must be signed off individually.
