# technowb — Weighbridge Management Software

Windows desktop application for a weighbridge (truck scale) cabin. A vehicle is weighed, the load is calculated, and a slip is printed for the driver. Sold as a licensed product to many weighbridge operators. Runs **fully offline** on a single PC and talks to a serial weight indicator, two cameras and a printer.

This is a **rewrite** of a working-but-fragile predecessor. Read `docs/` before writing code.

## The specification lives in docs/ — it is not optional reading

| Document | When you need it |
|---|---|
| `docs/REQUIREMENTS.md` | **The specification.** 285 numbered requirements. The only document binding on *what to build*. |
| `docs/TECH-STACK.md` | Library choices and why, architecture layering, packaging, **licence compliance**. |
| `docs/AS-IS-BEHAVIOUR.md` | What the old app did: data schemas for migration, serial framing rules, and the **30-defect register**. |
| `docs/PRINT-LAYOUTS.md` | Ticket geometry. Binding for print parity. |
| `docs/V1-SCOPE.md` | **What is in v1.0 and what is deferred.** Binding on *what to build next*. |

Before implementing anything, read the relevant `REQUIREMENTS.md` section in full. Do not infer requirements from the code — the code is derived from the document, never the reverse.

## v1.0 scope is fixed

`docs/V1-SCOPE.md` is binding. v1.0 is a **cabin-ready pilot** that runs
alongside the predecessor at the owner's own site, with cameras.

**Deferred, deliberately:** licensing (§15), migration from the predecessor
(§18), the credit ledger and party statements, Tally export, the email
queue. Do not build these without the owner reopening the boundary. The
schema already carries their tables, so none needs a migration later.

**In, and not done until all of it is:** the save wiring and pending-ticket
resume, the printing path, masters UI, cancel/void UI, reports with Excel /
PDF / CSV export, backup and restore, cameras, and a rebuilt signed
installer whose `--check` passes.

## Non-negotiable rules

### 1. Traceability
Every behaviour traces to a requirement ID. Reference the ID in the test name, the commit message, and a comment where the rule is non-obvious:

```python
def test_net_weight_is_rounded_not_truncated() -> None:
    """BR-415: 1234.9 kg rounds to 1235, not 1234."""
```

IDs are `FR-nnn` (functional), `NFR-nnn` (non-functional), `BR-nnn` (business rule). `Dnn` refers to the defect register in `AS-IS-BEHAVIOUR.md` §A9; `Knn` to the keep-list in §A10.

### 2. Layering — `core/` is sacred
```
core/      pure Python. NO Qt, NO I/O, NO database, NO network. Business rules only.
ports/     abstract interfaces core depends on.
adapters/  concrete implementations of ports (serial, camera, printer, db, pdf).
services/  orchestration across ports.
ui/        PySide6 only.
```

**`core/` must not import from `adapters/`, `services/` or `ui/`.** This is enforced by a test. It is the reason every calculation rule is testable without hardware, which is what NFR-602 demands. The predecessor mixed UI, logic and hardware I/O in one 125 KB file, which is why nothing in it could be tested.

### 3. Never reproduce these
The predecessor's defect register has 30 entries. These are the ones a new implementation is most likely to recreate:

- **Never name a thread's stop flag `_stop`** on a class deriving from `threading.Thread` or `QThread`. It shadows `Thread._stop()` and every `join()` raises `TypeError: 'Event' object is not callable`. This single bug produced **98.5% of the old app's log volume** (D1, FR-525).
- **Never use `pandas`.** Aggregate in SQL. Pulling rows into Python to sum them is what made the old reports unusable (D5, D7). Banned in `pyproject.toml`.
- **Never use `opencv-python`** — only `opencv-python-headless`. The normal wheel bundles its own Qt and conflicts with PySide6 in ways that are miserable to diagnose (TECH-STACK.md §3.5).
- **Never write mutable data into the install directory.** All of it goes under `%PROGRAMDATA%\technowb\` via `technowb.paths` (D13, FR-1300).
- **Never handle corruption silently.** The old app renamed a corrupt file `.corrupt` and carried on with defaults — silent data loss (D11, FR-1606).
- **Never store a secret in plain text.** DPAPI via `pywin32` (D14, FR-1301).
- **Never print with `os.startfile(pdf, "print")`.** It cannot select a printer or set a copy count (FR-803/804).
- **Never truncate a weight with `int()`.** Round it. The old app truncated at four places, biasing every weight down by up to 1 kg (BR-415).

### 4. Licence compliance — this software is sold
Before adding **any** dependency, read `docs/TECH-STACK.md` §9. A GPL or AGPL dependency is a commercial problem, not a style preference. Specifically banned: **PyQt6** (use PySide6), **SumatraPDF**, **Emgu.CV**, **iText**.

## Commands

```bash
# See it working, with no hardware attached
.venv/Scripts/python -m technowb --simulate

# Setup (once)
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"

# Day to day
.venv/Scripts/python -m technowb          # run the app
.venv/Scripts/python -m pytest            # all tests
.venv/Scripts/python -m pytest -m "not hardware"   # CI subset
.venv/Scripts/python -m ruff check . --fix
.venv/Scripts/python -m ruff format .
.venv/Scripts/python -m mypy

# Release
python build_tools/build.py               # PyInstaller package + prune + size + notices
python build_tools/build.py --installer   # also build the Inno Setup installer
```

Use the `release` skill for a real release — it has the full checklist.

## Available skills

| Skill | Use when |
|---|---|
| `print-parity` | Porting or changing any of the eight ticket layouts. Exacting, repeated eight times, easy to get wrong. |
| `release` | Cutting a release build. Multi-step, and skipping a step ships a broken installer. |
| `add-migration` | Any database schema change. NFR-502 (upgrades preserve customer data) depends on getting this right every time. |

## Current state — v1.0 code complete; Gate 3 is the owner's

**`docs/V1-SCOPE.md` is the authority on what is left.** This table is the
history; that file is the plan.

| Phase | State |
|---|---|
| 0 — scaffold, CI, packaging, installer | **done**. Packaged build 73.1 MB, ~100 s. |
| 1 — pure business logic in `core/` | **done**. 98% coverage, no Qt/IO/database. |
| 2 — database schema, models, Alembic baseline | **done**. 15 tables, migrations round-trip with data. |
| 3 — port the eight ReportLab layouts | **done**. 6 of 8 pixel-identical to the predecessor; A4_2 and A5_DOUBLE differ only by the additions FR-808/FR-809 require. Pinned by an overlay gate. |
| 4 — serial adapter, simulator, stability gate, offline alarm | **done**. Framing ported, D1 fixed and pinned by tests. |
| 5 — the weighment UI | **done**. Runs end to end with `--simulate`. |
| 6 — masters, settings, users, permissions, audit | **done**. |
| v1.0 Gate 1 — save wiring, pending resume, printing, masters UI, cancel/void | **done**. |
| v1.0 Gate 2 — reports, exports, backup/restore, cameras, installer | **done**. Bundle 225.8 MB, installer 68.7 MB, `--check` passing on the packaged build. |
| v1.0 item 2.6 — code signing | **blocked on the owner**: needs an Azure Trusted Signing account and the Windows SDK signing tools. `build_tools/sign.py` is written and reports both. v1.0 ships unsigned by decision. |
| v1.0 Gate 3 — the owner's: FR-809 sign-off, eight layouts on real hardware, a week of parallel running | **not startable by me.** |

`core/` now holds, all tested directly against the requirement IDs:

| Module | Covers |
|---|---|
| `types.py` | Statuses, the four ticket modes, movement, payment, GST treatment |
| `calculations.py` | Net weight, goods value, GST (§4.9, §10.3) |
| `numbering.py` | Ticket number format and financial year (§7) |
| `stability.py` | The capture gate (§5.4) |
| `validation.py` | The ten-rule save chain (§4.8) |
| `weighment.py` | The lifecycle state machine and pending ageing (§4.1, §4.7) |

`services/weighment_service.py` decides **what the operator may do right
now** — whether capture is permitted and why not, which mode applies, what
the weight panel shows. It is **Qt-free on purpose**: widgets render that
state and send it events, and contain no business logic. Put a rule in a
widget and it becomes untestable, which is how the predecessor ended up
unable to retrofit a stability gate.

`adapters/db/` holds the schema (§16.2). Three things there are enforced by
the **database**, not application code, because the requirements say so:
`tickets.ticket_number` UNIQUE (FR-704), `audit_log` append-only by trigger
(FR-1209), and foreign keys via a per-connection `PRAGMA foreign_keys=ON`
— SQLite parses `REFERENCES` and then ignores it without that (FR-1601).

**Money is stored as integer paise** via the `Money` column type, not as a
float. SQLite has no DECIMAL, and FR-1603 says exact. Passing a float to a
money column raises rather than converting, so the violation surfaces where
it happened.

`core/weight_frames.py` holds the serial framing, ported from the
predecessor because it is on the keep-list (K1, K2) — four framing modes
tried in order, so the product works across indicator brands without
per-brand configuration. **Do not replace it with a brand-specific
parser.** It is pure: bytes and a timestamp in, frames out, so every rule
is tested without hardware.

`adapters/fake_indicator.py` is the simulator. Run the app with it and the
whole weighment flow works with no hardware attached — that is a product
requirement (FR-527), not a convenience: without it the software cannot be
demonstrated to a prospect or tested in CI.

**Rounding is half-up, never banker's.** Python's `round()` rounds half to
even, so `round(1236.5)` is 1236. For weights and money that is wrong, and
wrong asymmetrically. Everything in `calculations.py` uses Decimal with
ROUND_HALF_UP; money is Decimal throughout (FR-1603).

Phase ordering is set out in `docs/TECH-STACK.md` §11. Two points in it are
load-bearing:
- **Phase 0 before features** — packaging failures found late are expensive,
  and are what produced defect D30.
- **Phase 3 (print layouts) while reference slips exist** — parity is only
  verifiable against output from the old app.

### Blocked work
Nothing is blocked on the predecessor any more. The parity baseline is
**captured and committed**: `reference/predecessor/bill_manager.py` is a
verbatim copy, and `build_tools/capture_reference_slips.py` regenerates the
reference PDFs from it without launching the old application — so the
2026-12-31 licence expiry never mattered, because `BillManager` needs no
licence. Status is in `tests/fixtures/reference_slips/PARITY.md`.

**Do not upgrade `reportlab`** before the owner has signed off the printed
slips on real hardware. It would invalidate the pixel baseline, and the
baseline is the only thing standing between a layout change and a customer
noticing it.

What remains is the owner's, not mine: FR-809 sign-off, printing all eight
layouts on the real printers (`TECHNOWB_PRINT_TEST=1`), and a week of
running in parallel with the old software.

## Conventions

- Python 3.12–3.13. Full type annotations; `mypy --strict` must pass.
- `ruff` for lint and format. Line length 100.
- Commit messages: `FR-407: void stale pending tickets with a reason`.
- Tests mirror the source tree. `tests/unit/` must not touch hardware, the database or Qt.
- Log with the stdlib `logging` module and **rate-limit repeated faults** (NFR-702). The audit log (FR-1209) is a database table, never a log file — they serve different purposes and must not be conflated.
