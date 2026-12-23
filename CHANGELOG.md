# Changelog

All notable changes to technowb. Requirement IDs refer to `docs/REQUIREMENTS.md`.

## [Unreleased]

### Added — phase 2: the database

- 15-table schema from section 16.2, with the constraints the requirements
  put on the database rather than on application code: `ticket_number`
  UNIQUE (FR-704), `audit_log` append-only by trigger (FR-1209), referential
  integrity via a per-connection `PRAGMA foreign_keys=ON` (FR-1601 — SQLite
  parses REFERENCES and then ignores it without that).
- `Money` column type storing rupees as integer paise. SQLite has no DECIMAL;
  SQLAlchemy's Numeric stores a float and converts back, which does round-trip
  correctly in testing but is still float storage. Integer paise is exact by
  construction, sums natively in SQL, and refuses a float outright so an
  FR-1603 violation surfaces where it happened.
- CHECK constraints for the rules that must never be bypassed: cancellation
  requires a reason, who and when (FR-1201); a manual weight requires a reason
  (FR-515); a stored tare requires its provenance dates (FR-903); photo paths
  must be relative (FR-1607, defect D10).
- Alembic baseline with `render_as_batch` for SQLite, and migration tests that
  round-trip upgrade/downgrade/upgrade **with rows in the tables**, plus a
  no-drift check between the models and the migrations.

### Added — phase 1: business rules

- `core/calculations.py` — net weight, goods value and GST (sections 4.9,
  10.3). **Rounding is half-up, never banker's**: Python's `round()` rounds
  half to even, so `round(1236.5)` is 1236. For weights and money that is
  wrong and wrong asymmetrically (BR-415). Money is Decimal throughout
  (FR-1603).
- `core/weighment.py` — the lifecycle state machine (section 4.1), all four
  ticket modes, and pending-ticket ageing (section 4.7). SINGLE_VISIT now
  works; the predecessor blocked it outright (D3).
- `core/validation.py` — the ten-rule save chain (section 4.8). Every rule is
  evaluated rather than stopping at the first failure, so the operator sees
  everything wrong at once. Nothing mutates the draft (FR-410).
- `core/numbering.py` — ticket number format and financial-year derivation
  (section 7). Replaces the bare integer counter (D26, D27).
- `core/stability.py` — the capture gate (section 5.4). The predecessor had
  none, so a weight could be captured while the truck was rolling (D4).
- `core/types.py` — statuses, modes, movement, payment and GST treatment.
- Entry-point tests covering the startup order and the `--check` report.

Coverage 96% overall, 98% across `core/`; the floor in pyproject.toml is
raised from 0 to 90. No Qt, I/O or database anywhere in `core/`, enforced by
tests/unit/test_architecture.py.

### Added
- Phase 0 scaffold: project structure, pinned dependencies, CI, PyInstaller
  packaging, Inno Setup installer, and a smoke-test window proving the stack
  end to end (`docs/TECH-STACK.md` section 11). Packaged build measures
  73.1 MB and takes ~100 seconds.
- Licence-critical modules are Cython-compiled to native .pyd so the RSA
  licence check is not trivially patchable, while the rest ships as bytecode
  (FR-1501, `docs/TECH-STACK.md` section 6.1).
- `technowb.paths` -- single authoritative path resolution, with all mutable
  state under `%PROGRAMDATA%` rather than the install directory (FR-1300,
  fixes defect D13).
- `technowb.logging_setup` -- rate-limited diagnostics logging (NFR-702,
  addresses defect D1's log flooding).
- Architecture tests enforcing the `core/` purity rule, banning `pandas`, and
  failing any assignment to a thread's `_stop` attribute (defects D1, D5, D7).
- `--check` switch that imports every pinned dependency and exits non-zero on
  a missing one, run by both CI and the installer (addresses defect D30).

### Notes
- Nothing in `core/` is implemented. Next is phase 1: pure business logic
  from `docs/REQUIREMENTS.md` section 4 and 10.3, with full unit tests.
