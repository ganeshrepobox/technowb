# Predecessor source, kept for parity

`bill_manager.py` is a verbatim copy of the predecessor's slip-drawing module
from `<project>/WB/utils/bill_manager.py`, taken 2026-12-24.

## Why it is here

FR-800 is parity with what the predecessor prints. Two things depend on this
file, and both outlive the predecessor:

1. **`build_tools/capture_reference_slips.py` imports it** to regenerate the
   reference PDFs. The committed PDFs make that unnecessary day to day, but
   if a reference is ever disputed or a layout's input needs changing, this
   is what rebuilds it.
2. **It is the ground truth when the overlay disagrees with us.** Every
   parity defect found on 2026-12-24 was diagnosed by reading this file --
   a `setFont` that is never reset, a `setLineWidth` that appears exactly
   once. `docs/PRINT-LAYOUTS.md` records the structure; only the code holds
   the accidents, and the accidents are what parity consists of.

The original lives in a OneDrive folder that is being retired. A copy costs
60 KB and removes a single point of failure from something that is now part
of the release gate.

## Rules

- **Never import this from `src/`.** It is a reference, not a dependency.
  Only `build_tools/capture_reference_slips.py` loads it, by file path, and
  it prefers `--source` pointing at the live project when that still exists.
- **Never edit it.** It is a record of what the predecessor does. Changing it
  to "fix" something changes what parity means.
- It is excluded from linting, typing and coverage: it is not our code and
  holds bare `except Exception: pass` blocks, mutable default arguments and
  a 350-line method. That is the point -- `CLAUDE.md`'s "never reproduce
  these" list was written from it.
