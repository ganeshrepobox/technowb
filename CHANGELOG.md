# Changelog

All notable changes to technowb. Requirement IDs refer to `docs/REQUIREMENTS.md`.

## [0.1.1] - 2026-12-30

Released only because three different installers must not all be called
`technowb-setup-0.1.0.exe`. v0.1.0 shipped twice already -- once unable to
start (D31) and once fixed -- and this build changes what the product can
*do*, so it gets a number of its own. There is no migration and no setting
to change; it replaces v0.1.0 in place.

### Fixed — master data could be listed but not added (D32)

Found by the owner on the installed copy: the Masters screen had no way to
add anything. `MastersService` had no `create` at all, and the dialog had
Rename, Deactivate, Delete, Default rate and the tare actions — everything
except a way in. **FR-901 (MUST)** says masters support "create, edit and
deactivate"; two of the three existed, and `docs/V1-SCOPE.md` recorded the
item as done.

Auto-creation from the weighment screen (FR-902) hid it for vehicles,
containers and locations, which are created by being typed. It does not
apply to parties, products or materials — deliberately off by default, so a
mistyped party name cannot become a permanent row — so for those three
there was no route into the database from anywhere in the application. A
site could not take on a new customer: the weighment screen refused the
name with "not in the party list" and no screen could add it.

- `MastersService.create()` + `NewMaster`, with the capability check,
  the audit entry (`MASTER_CREATED`, which existed and was never written)
  and duplicate detection through the repository's **own** normalisation —
  so a party added here is the same row the cabin screen will match, rather
  than a second one that splits the customer's ledger.
- `MastersRepository.derive_code()` made public, so a deliberately added
  master gets its code the same way an auto-created one does. Two
  derivations would eventually disagree, and the column is unique.
- `NewMasterDialog` — one form, showing only the fields that master has:
  a vehicle's type, a party's GSTIN and payment terms, a product's
  empty-movement flag (FR-909). Credit terms without a limit are refused
  here rather than by the CHECK constraint at flush time (FR-1009).

### Fixed — the manual weight override was unreachable (D33)

Six MUST requirements (FR-514 to FR-519) described entering a weight by
hand. All of it was built: the capability, the ticket column, the CHECK
constraint requiring a reason, the mark on the printed slip, the count in
the reports, `Session.with_approval` for FR-303, and the weight boxes
created read-only with a comment saying they were "unlocked only by that
flow".

There was no flow. `set_manual_entry_allowed(True)` was called from
nowhere, `manual_weights()` was read by nobody, and
`manual_weight_authorised_by` was only ever assigned `None`. The weight
boxes were read-only for the life of the window, for every role, so a site
whose indicator failed could not raise a ticket at all.

- `WeighmentService.authorise_manual_weight()` — records who and why, and
  refuses either one blank (FR-514, FR-515).
- An **Enter Weight by Hand [F6]** button, and the authorisation flow
  behind it: the reason list of FR-515, and for an Operator a Supervisor
  sign-in at the keyboard (FR-303) whose name goes on the audit entry
  rather than a shared override password (the predecessor's D24).
- The audit entry records **the last live indicator reading at the moment
  of authorisation** (FR-516). It is the question a disputed ticket turns
  on a year later — was the indicator dead, or working and disagreed with?
  — and neither the ticket nor the typed value can answer it afterwards.
- The typed weights are pushed onto the same draft a capture writes to, so
  FR-518's range and capacity checks apply to them without knowing the
  difference, and BR-415's half-up rounding too.
- FR-519 is kept: the authority lasts one ticket and the boxes re-lock on
  reset.

### Fixed — the diagnostics bundle could not be found (NFR-700)

Reported as "diagnostics has a hardcoded path that doesn't exist". The path
was neither hardcoded nor wrong: the bundle was written to
`%PROGRAMDATA%\technowb\exports`, which **Windows Explorer hides by
default**, so an owner who went looking found no such folder and reasonably
concluded nothing had been written. The dialog now says the folder is
hidden and offers a button that opens Explorer with the file selected.

### Known — two more capabilities of the same shape as D33

Found by generalising D33's test over FR-303's approvable capabilities
rather than fixing only the one that was reported. Both are recorded, not
fixed, and both are marked `xfail(strict=True)` in
`tests/ui/test_manual_weight.py`, so whoever fixes one is told to remove
the mark.

- **D34 — `CHANGE_RATE` is granted and checked nowhere.** The rate-per-tonne
  box on the weighment form is an ordinary editable field for every role,
  so an Operator can set what the customer is charged. The capability
  appears in the matrix and in no other file.
- **D35 — `OVERRIDE_CREDIT_LIMIT` can never fire.** The rule is implemented
  in `core/validation.py`, down to the message "Supervisor authorisation
  required", but both callers of `WeighmentService.validate()` pass no
  party ledger, so `party_outstanding` and `party_credit_limit` are always
  `None` and the check is skipped. FR-1009 credit limits are not enforced:
  a party on CREDIT terms can run up any balance.

### Fixed — the packaged build could not start at all (D31)

Numbered on from the predecessor's register in `docs/AS-IS-BEHAVIOUR.md`,
but this one is **ours**, found by installing v0.1.0 on a second machine.
The application installed cleanly and then did nothing: the process appeared
in Task Manager, vanished in about a second, left no window, no crash dialog
and no Event Viewer entry.

`open_context` runs `alembic upgrade head` on every start, and the build
shipped **no data files at all** — no `alembic.ini`, no `migrations/`. Every
gate passed: the installer compiled, the size budget held, the dependency
check reported all 11 required dependencies present. `--check` verifies that
each dependency *imports* and returns before the database is opened, so it
certified a build that could not start.

Fixing that revealed the same shape one line deeper. With the scripts
present, alembic loaded `env.py`, which imports `logging.config` — and
PyInstaller does not read data files, so nothing they import is collected.

- `paths.resource_root()` — one rule for where shipped read-only files live:
  `sys._MEIPASS` when frozen, the repository root from source. The old code
  resolved two directories above the package, which is the *install*
  directory when frozen, where the build had never put anything.
- `DATA_FILES` in `build_tools/build.py`, with `_verify_bundled_data()`
  failing the build if a migration script is missing. An `--add-data` typo
  is otherwise silent.
- `MIGRATION_IMPORTS` — every module imported anywhere in `migrations/`,
  declared. The rule is absolute rather than a judgement call, because
  declaring one already collected elsewhere costs nothing. The test that
  enforces it caught an entry the first list missed.
- **`--self-test`** — runs the real start-up sequence (data tree, database,
  migrations) and stops short of the window. The build runs it against a
  throwaway data root as a gate, so "installs cleanly, then does nothing"
  now fails on the build machine. It does not cover the window; the camera
  tiles and the Reports window still need a human on the installed copy.

The lesson is the one this project keeps relearning, now seven times over:
every layer was correct alone, and nothing joined the runtime's idea of
where its data lives to the build's idea of what to ship.

### Added — v1.0 Gate 1 and Gate 2: everything between the screen and a record

Phase 6 and the two gates that made the product usable rather than
demonstrable. Summarised rather than enumerated; the commits carry the
detail.

- **Phase 6** — `core/permissions.py` (four roles, eighteen capabilities, as
  data), `core/settings_registry.py` (~95 settings declared with kinds,
  bounds and a secret flag), and the services behind them: authentication
  with Argon2id, the audit trail, settings, users. Secrets are protected
  with machine-scoped DPAPI, never stored in cleartext (defect D14).
  `app_context.py` is the composition root.
- **Gate 1.1 — the Save button writes a ticket.** Until this landed nothing
  in the application had ever inserted a `Ticket` row: the services, the
  repository and the screen were each correct and nothing joined them.
- **Gate 1.2** — pending-ticket resume, with the two-pending chooser
  (BR-410) and ages rendered as "1d 3h".
- **Gate 1.3** — the printing path. `adapters/win32_printing.py` renders the
  slip at the printer's own DPI and compensates for the hardware margin;
  `os.startfile` could not report a failure at all, because it returns as
  soon as the shell accepts the request.
- **Gate 1.4 and 1.5** — the masters UI (vehicles, parties, products,
  materials, containers, locations, stored tares) and cancel/void.
- **Gate 2.1 and 2.2** — five reports and three export formats, with totals
  in every format. CSV carries a UTF-8 BOM so Excel opens it correctly.
- **Gate 2.3** — backup, verification, retention and restore. The database
  is copied through SQLite's own backup API rather than by copying the file
  (a WAL database is a file plus a log, and a backup that restores to a
  corrupt database is worse than none because it is believed), every archive
  is verified after writing, secrets are excluded, and restore writes a
  safety copy first. The predecessor's backup module was dead code that
  raised `NameError` if invoked (defect D17).

### Fixed — v1.0 Gate 1 and Gate 2

Five requirements were found inert or inverted rather than merely
unfinished. Each shares a shape worth naming: every layer correct in
isolation, the join never exercised.

- Alembic's `fileConfig` ran with `disable_existing_loggers=True`, silently
  disabling every `technowb.*` logger the moment migrations ran — defect D21
  reintroduced.
- Two-visit weighments could not be saved: `validate_for_save` demanded a
  second weight for every draft, and the existing unit test encoded the bug
  as correct.
- `WeighmentService` ran on constructor defaults. The settings existed, the
  dialog wrote them, and nothing read them — so a site could configure a
  40-tonne capacity and still be warned at 60.
- `load_pending`'s docstring claimed a full restore while restoring five
  fields: the predecessor's defect, with a comment denying it.
- Three print-parity defects, all of them tidying of the predecessor's
  untidiness, all now pinned by the overlay gate.

### Added — v1.0 Gate 2: cameras, and the release build

- `core/camera_source.py` — camera sources resolved, and RTSP credentials
  **percent-encoded** (FR-820). The predecessor composed
  `f"rtsp://{user}:{pwd}@{ip}"`, and the live password is `Techno@2025`;
  FFmpeg splits userinfo at the first `@`, so it has been trying to reach a
  host called `2025@192.168.1.108` (defect D29). Encoding is idempotent, and
  a URL the old software composed is repaired by reading the authority from
  the right.
- `adapters/opencv_camera.py` — the camera, keeping what the predecessor got
  right (K14): FFmpeg with bounded open and read timeouts, `BUFFERSIZE 1`, a
  preview thread holding only the latest frame, and reconnect with backoff.
  `open()` requires one real frame, because an RTSP URL with a wrong password
  reports itself open and then sends nothing.
- `services/photo_service.py` — photo paths **recorded against the ticket**
  (FR-816), relative to the data root (FR-1607), under the predecessor's
  filename convention so FR-1805 can still re-link an existing site's
  photographs. A capture failure is returned and shown (FR-817, defect D25),
  phrased as its consequence: "No photograph was taken of this weighment".
- The photograph is a fresh read from the stream rather than the cached
  preview frame (FR-818), and a fallback to the cache says so.
- `ui/camera_panel.py` — live tiles and a manual capture button (FR-819). A
  stream with nothing recent shows a message rather than the last frame it
  decoded; a frozen picture of the previous lorry is defect D1 with a
  different device.
- `adapters/fake_camera.py` and `--simulate` cameras, so the cabin screen can
  be demonstrated with no hardware. Every frame is stamped SIMULATED.
- `services/diagnostics_service.py` — the diagnostics bundle (NFR-700): one
  file carrying the logs, the settings with secrets redacted, an audit tail
  and a summary of the installation. Not the database, not the photographs,
  not any password — and the bundle says so in plain English, because the
  customer is emailing it to a third party.
- `technowb/diagnostics.py` — the dependency check moved out of
  `ui/main_window`, so `technowb.exe --check` can report a broken Qt instead
  of dying of one.

### Fixed — v1.0 Gate 2

- **The installer shipped `docs/` to every customer**, which is the
  engineering specification — and `AS-IS-BEHAVIOUR.md` quotes the
  predecessor's live configuration verbatim, camera password included. Every
  install carried another site's RTSP credentials in a text file under
  Program Files. The installer compiled perfectly throughout.
- **The installer's `--check` verification was not a gate.** It ran from
  `[Run]`, which waits for the process and discards its exit code, so a
  bundle missing a dependency installed silently. It now runs from `[Code]`
  at `ssPostInstall`, reads the code, and tells whoever is standing at the
  machine.
- **Slips were written to an undeclared folder.** `main_window` passed
  `data_root() / "slips"` while `paths` declared `tickets/` and the installer
  granted write access to `tickets/`. Under a per-machine install a standard
  operator would have saved a ticket and never received a slip.
- **`openpyxl` was still listed as a *planned* dependency** although the
  Excel export shipped in Gate 2 and imports it inside a function. A packaged
  build without it would have failed at the Export button while `--check`
  passed — defect D30 by the route that produced it the first time.
- `TicketView.photo_paths` had been drawn by the A4 layouts since the
  renderer was written and was never filled, so `A4_SINGLE_LARGE` printed two
  empty boxes.
- `build.py` could not find Inno Setup, which does not add itself to PATH, and
  skipped the installer silently. It now searches the install directories and
  fails loudly instead.

### Changed — v1.0 Gate 2

- Bundle is 225.8 MB, installer 68.7 MB. `lxml` (declared for the
  out-of-scope Tally export and imported by nothing) is excluded, and
  Pillow's 7.5 MB AVIF codec is pruned — 27.2 MB reclaimed in total with the
  Qt OpenGL fallback. OpenCV accounts for 96 MB of what remains and is the
  price of camera support; the build is past its own 220 MB advisory
  threshold and well inside the 300 MB ceiling (NFR-504).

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
  overlay verification. Six of eight are pixel-identical to the predecessor;
  A4_2 and A5_DOUBLE differ only by the additions FR-808 and FR-809 require.
  The baseline is captured from a committed copy of the predecessor's
  `bill_manager.py`, which needs no licence to run — so the 2026-12-31
  expiry never applied.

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
