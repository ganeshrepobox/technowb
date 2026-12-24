# Print parity record

FR-800 makes exact parity with the predecessor's slips a hard business
requirement. A layout is **not done** until it has passed an overlay
comparison against a reference slip (see the `print-parity` skill).

## Status

| Layout | Ported | Reference slip | Overlay verified | Printed on hardware |
|---|:---:|:---:|:---:|:---:|
| `A4_SINGLE` | yes | **missing** | no | no |
| `A5_SINGLE` (alias of A4_SINGLE) | yes | **missing** | no | no |
| `A4_SINGLE_LARGE` | no | missing | no | no |
| `A4_2` | no | missing | no | no |
| `A4_3` | no | missing | no | no |
| `A5_DOUBLE` | no | missing | no | no |
| `THERMAL` | no | missing | no | no |
| `DOT` | no | missing | no | no |

## Blocked: no reference slips exist

Parity cannot be verified without output from the predecessor, and **its
licence expires 2026-12-31**. After that it will not launch and the baseline
becomes unobtainable.

What is needed, once each, saved into this directory as
`<LAYOUT>-reference.pdf`:

1. Open the predecessor and complete one weighment with realistic data --
   party, vehicle, product, material, container, both locations, both weights
   and a charge. Photographs included where the layout supports them.
2. For each of the eight layouts: set `printer_type` and the matching layout
   setting, reprint the same ticket, and keep the generated PDF from
   `data/bills/`.
3. Record the ticket's field values in `reference-ticket.json` here, so the
   same data can be rendered through the new code for comparison.

Print on the real hardware too -- laser, 80 mm thermal roll, dot matrix. A PDF
match is not sufficient, because the thermal and dot-matrix forms depend on
driver page setup (PRINT-LAYOUTS.md B15).

## What the automated tests already cover

`tests/integration/test_ticket_rendering.py` asserts everything measurable
without a baseline: A4 page size, the exact label strings, the numeric-month
date conversion, the top-half constraint including the photo band, watermark
legibility, and the GST breakdown. Those catch regressions on every commit.

They cannot catch a coordinate that is 6 pt out. Only the overlay can.

## Deviations already agreed

Additions required by PRINT-LAYOUTS.md B14, each needing the owner's sign-off
before release. They will show up in an overlay and are expected:

- `REPRINT n` and `CANCELLED` watermarks (FR-811, FR-812)
- `SIMULATED` watermark (FR-528)
- GST breakdown in the CHARGES panel (FR-1002)
- A stored-tare provenance line in the left panel (BR-403)
