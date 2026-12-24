# Changelog

All notable changes to technowb. Requirement IDs refer to `docs/REQUIREMENTS.md`.

## [Unreleased]

### Added — phase 5: the weighment screen

- `services/weighment_service.py` — the state the cabin screen binds to,
  deliberately Qt-free so every interaction rule is tested without a UI.
- `CaptureRefusal` says *why* capture is blocked rather than just disabling
  the button: offline, in motion, out of range, already captured, no pending
  ticket. A greyed-out button with no explanation is how an operator ends up
  power-cycling the indicator.
- The indicator's own ST/US flag overrides our inference (FR-506): a single
  `ST` permits capture immediately, and a `US` blocks it even when our own
  tracker sees a rock-steady number.
- Supervisor override of the stability gate (FR-510), recorded on the ticket.
  It deliberately does NOT bypass the offline block — an override is for a
  moving truck, not a dead indicator.
- Resuming a pending ticket restores the WHOLE ticket (FR-400). The
  predecessor restored three fields and silently discarded the material,
  product, container and locations entered on the first visit.
- Live net weight and GST breakdown, derived and read-only (FR-411).
- `ui/live_weight.py` — the 60 pt weight panel (NFR-300) with the OFFLINE
  alarm and the SIMULATED badge, in a tabular font so settling digits do
  not shift sideways.
- `ui/weighment_form.py` — every field of section 6.1, including the seven
  the predecessor saved and printed with no input control at all (D2).
  Enter advances (NFR-302), text is forced uppercase on paste as well as
  typing (K11), and the selectors start with no selection (FR-608).
- `ui/weighment_screen.py` — F1/F2/F4/F5 shortcuts with the key printed on
  each button (NFR-303). The predecessor's Capture and Save were
  mouse-only.
- `--simulate` runs the whole application against the simulated indicator
  with no hardware attached (FR-527).

### Added — phase 4: the weight indicator

- `core/weight_frames.py` — the four framing modes (STX/ETX, CR, LF, CRLF and
  the unframed 25 ms burst), ported from the predecessor because they are on
  the keep-list (K1, K2). Pure: bytes and a timestamp in, frames out, so every
  rule is tested without hardware — which the predecessor's version was not.
- Interpretation of the indicator's own ST/US status word (FR-506), which the
  predecessor's regex discarded. Matched on word boundaries so a material code
  like `DUST` is not read as a stability flag.
- `adapters/serial_indicator.py` — the connection state machine
  (DISCONNECTED/CONNECTING/CONNECTED/STALE/RECONNECTING) with exponential
  backoff (FR-524) and the STALE state that drives the OFFLINE alarm and
  disables capture (FR-522, FR-523).
- `adapters/fake_indicator.py` — the simulator (FR-527), with realistic
  settling curves. Every reading is flagged simulated (FR-528). `arrival_`,
  `departure_` and `weighment_cycle` produce a whole two-visit weighment.
- Full serial configuration: data bits, parity, stop bits and flow control
  (FR-500). The predecessor hard-coded 8-N-1.
- Port discovery with descriptions (FR-501).

### Added — phase 3: ticket rendering (all 8 layouts ported, 0 verified)

- `ports/ticket_renderer.py` — the rendering port and a flat `TicketView`, so
  a slip is regenerated from stored data rather than fetched from disk
  (FR-814). The predecessor could not reprint a ticket whose PDF generation
  had failed (defect D6).
- `A4_SINGLE` ported coordinate-for-coordinate from the predecessor's
  `_draw_a4_single`, with `A5_SINGLE` as the alias it has always been
  (PRINT-LAYOUTS.md B8). The top-half constraint is preserved (FR-801).
- The markings the predecessor had no concept of: `REPRINT n`, `CANCELLED`,
  `SIMULATED`, `TRIAL VERSION` (FR-811, FR-812, FR-528), plus the GST
  breakdown (FR-1002) and a stored-tare provenance line (BR-403).
- The remaining seven layouts: `A4_SINGLE_LARGE`, `A4_2`, `A4_3`,
  `A5_DOUBLE`, `THERMAL` (78 x 210 mm) and `DOT` (210 x 95 mm, 80-column
  Courier). A4_2 and A5_DOUBLE gain the copy labels the predecessor
  omitted or duplicated (FR-808, FR-809).
- Three deliberate inconsistencies between layouts are pinned by tests so
  nobody tidies them away: the A4 slip converts the date to a numeric
  month while the thermal slip keeps the alphabetic one; the dot-matrix
  form says AMOUNT rather than Weighment Charges, and uses uppercase KG.
- `tests/fixtures/reference_slips/PARITY.md` tracks which layouts have passed
  overlay verification. None have: the reference slips do not exist, and the
  predecessor's licence expires 2026-12-31.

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
