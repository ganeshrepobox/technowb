# Technology Stack Recommendation

| | |
|---|---|
| **Version** | 1.1 |
| **Date** | 23 December 2026 |
| **Status** | **Agreed** — Python, settled (§8) |
| **Governs** | The build of [REQUIREMENTS.md](REQUIREMENTS.md) v1.0 |

> **Version numbers drift.** Where this document names a version, treat it as "this line or the current stable successor". The developer must verify current releases at project start. Where a choice depends on a *licence*, that is stated explicitly and must not be substituted without checking.

---

## 1. The recommendation

| Layer | Choice | Licence |
|---|---|---|
| **Language / runtime** | **Python 3.12 or 3.13** (not the newest release) | PSF |
| **UI framework** | **PySide6** (Qt 6, current LTS line) | LGPLv3 — see §9 |
| **Database** | **SQLite** in WAL mode | Public domain |
| **Data access** | **SQLAlchemy 2.x** ORM + **Alembic** migrations | MIT |
| **PDF / ticket rendering** | **ReportLab** | BSD |
| **Printing to a named printer** | **pypdfium2** + **pywin32** | Apache-2.0 / BSD, PSF |
| **Serial weight indicator** | **pyserial** | BSD |
| **Cameras** | **opencv-python-headless** | Apache-2.0 |
| **Excel export** | **openpyxl** | MIT |
| **Tally XML export** | **lxml** | BSD |
| **Cryptography (licensing, secrets)** | **cryptography** | Apache-2.0 / BSD |
| **Hardware fingerprint, DPAPI, printers** | **pywin32** | PSF |
| **Packaging (release)** | **PyInstaller** | GPL-2.0 **with a written proprietary-bundling exception** — see §9 |
| **Licence-check hardening** | **Cython** (licence/HWID modules only) | Apache-2.0 |
| **Installer** | **Inno Setup** | Free, permissive |
| **Code signing** | **Azure Trusted Signing** | Service |
| **Tests** | **pytest** + **pytest-qt** | MIT |
| **Lint / format / types** | **ruff** + **mypy** | MIT |
| **Source control / CI** | **git** + **GitHub Actions** (windows runner) | — |

**Deliberately dropped from today's stack:** Tkinter, tkcalendar, pandas, numpy-for-dataframes, `opencv-contrib-python`, and `os.startfile` printing. Reasons in §7.

---

## 2. Why Python, honestly

This is not the fashionable answer. For a commercial Windows desktop product in 2026, .NET is the conventionally "better" platform — faster startup, smaller deployment, a first-class printing API, single-file publish. I considered it seriously (§8) and I am recommending against it. Three reasons, in order of weight.

### 2.1 Print parity is the single biggest delivery risk, and Python eliminates most of it

[PRINT-LAYOUTS.md](PRINT-LAYOUTS.md) specifies eight layouts down to individual point coordinates, font sizes and character wrap positions — because FR-800 makes exact parity a hard business requirement. Your existing layouts are **ReportLab canvas-drawing code**: roughly a thousand lines of `drawString`, `setFont`, `drawImage` with precise coordinates, which demonstrably produce the slips your customers already accept.

Staying on ReportLab means that code **ports almost unchanged** — swap the data source, keep the drawing. The hardest requirement in the document becomes one of the easiest.

Moving to .NET means re-deriving all eight layouts in a different PDF library and verifying each by overlay comparison. That is weeks of fiddly coordinate work with genuine parity risk, on the one requirement where "close enough" is not acceptable. It is the wrong place to spend your risk budget.

### 2.2 The maintenance model favours Python

You are the product owner, not a developer, and the owner has confirmed that **this codebase will be built and maintained by directing a coding agent**, supplemented by contract developers as needed. That is a decided fact, not a guess, and it carries real weight.

Python has substantially more training-data density and more worked examples for every single thing this application does — serial protocols, OpenCV, ReportLab, SQLite. An agent will be meaningfully more reliable in Python than in WPF. For a product that must stay alive for years under agent-assisted maintenance, that is an operational consideration, not a rounding error.

### 2.3 Continuity

Everything that currently works — the four-way serial framing, the ReportLab layouts, the licence verification, the camera handling — is Python that has been proven on real hardware at a real site. A rewrite in another language throws that away and re-earns it.

### 2.4 What this costs you

Be clear-eyed about the trade-off:

| Cost | Reality | Mitigation |
|---|---|---|
| Install size | **Measured at phase 0: 73.1 MB** (Qt + Python runtime), built in ~100 seconds. Adding OpenCV in phase 9 takes it to roughly 195 MB. | Headless OpenCV, no pandas, `PySide6-Essentials`, bundling only what the code imports, and pruning Qt's 19.7 MB software-OpenGL fallback that a Widgets app never loads. The build prints a size breakdown every run. |
| Startup time | 2–4 s against NFR-104's 5 s | Lazy imports of OpenCV and ReportLab |
| Reverse engineering | A PyInstaller bundle can be unpacked and its bytecode decompiled | **The licence and HWID modules are Cython-compiled to native `.pyd`** (§6.1). The business logic stays bytecode — weighbridge arithmetic is not the valuable IP; the licence gate is. |

None of these is fatal. All need deliberate management.

---

## 3. Component choices and why

### 3.1 PySide6 over Tkinter — not optional

Tkinter is not merely unattractive here; it **cannot meet the requirements**:

- **NFR-103** demands any report over 100,000 tickets return within 5 seconds. Tkinter's `Treeview` holds every row in memory and has no virtualisation — it becomes unusable in the low tens of thousands. Qt's `QTableView` with a model backed by SQL pagination handles millions of rows at constant memory.
- **NFR-304** demands correct behaviour at 125% and 150% Windows scaling. The current app computes one UI scale factor at startup and never recomputes it — a workaround for Tkinter's weak DPI story. Qt handles high-DPI natively.
- **NFR-306** (touch targets) and **NFR-307** (high-contrast cabin display) are styling work in Qt and fights in Tkinter.
- The report grid needs column sorting, row selection and double-click-to-open (FR-1106, FR-1107). All standard in Qt's model/view; all hand-rolled in Tkinter.

**PySide6, not PyQt6.** PyQt6 is GPL-or-paid-commercial from Riverbank; shipping it in a proprietary product requires a per-developer commercial licence. PySide6 is Qt's own binding under LGPLv3, usable in proprietary software under the conditions in §9.

### 3.2 SQLite + SQLAlchemy + Alembic

SQLite satisfies FR-1600 directly and is already present in the current build — unused. A single-PC, single-process application has none of SQLite's concurrency limitations. With WAL mode and the indices named in FR-1602, 100,000 tickets is a small database.

**Alembic matters more than it looks.** NFR-502 requires that upgrading an installation preserves all data. You are shipping to many sites running different versions; schema migration must be a solved, scripted, tested process, not something a support engineer improvises. This is exactly what Alembic is for.

Use the ORM for writes and anything involving business objects. Use **plain SQL for report aggregation** — grouped totals, day-end summaries, party statements. Do not pull rows into Python and sum them; that is how the current reports became unusable.

### 3.3 ReportLab, and no pandas

ReportLab stays for the reasons in §2.1, and is also what generates report PDFs (FR-1122).

**Drop pandas entirely.** Today it is used to re-read every ticket's spreadsheet and sum columns in memory — the direct cause of defects D5 and D7. With a real database, aggregation belongs in SQL. Removing pandas also removes roughly 80 MB from the bundle, which matters against NFR-504.

`numpy` stays, because OpenCV requires it.

### 3.4 Printing — the part that needs real engineering

FR-803 (printer selection per layout) and FR-804 (configurable copy count) cannot be met with `os.startfile(pdf, "print")`, which simply hands the file to whatever application is registered for PDFs and whatever printer happens to be the default. In a cabin with both a thermal printer and an office laser, that is a coin flip.

**Recommended approach:** render the ticket to PDF with ReportLab (the PDF remains the archive artifact and the email attachment), then print it by rasterising with **pypdfium2** and sending the result to a **named printer** via **pywin32**'s GDI printing, with an explicit copy count. Both libraries are permissively licensed and give full control.

For the dot-matrix layout, additionally support **RAW passthrough** via `win32print` — sending 80-column text directly to the printer is far faster than rasterising, and dot-matrix printers are built for it.

> **Avoid bundling SumatraPDF or similar.** It is the common shortcut for silent PDF printing, and it is GPLv3. Shipping it inside a proprietary commercial product is at best a legal grey area. Do not take that risk for a convenience that pypdfium2 provides cleanly.

### 3.5 Cameras — one specific trap

Use **`opencv-python-headless`**, not `opencv-python`.

The standard `opencv-python` wheel bundles its own copy of Qt for its `imshow` windows. Loaded alongside PySide6, this produces plugin conflicts and crashes that are notoriously hard to diagnose. The headless wheel omits the GUI layer entirely, which is correct here — all display goes through Qt. It is also considerably smaller.

Also drop **`opencv-contrib-python`**. The current build ships both variants (defect D22): about 150 MB of redundancy and a known conflict risk, for contrib features the app does not use.

Keep the camera architecture that already works (AS-IS K14): a background thread holding only the latest frame, bounded FFmpeg open and read timeouts, preview decoupled from capture, reconnect with backoff.

### 3.6 Serial

**pyserial**, as today. Qt offers `QSerialPort`, but pyserial has broader proven behaviour across the cheap USB-to-RS232 adapters that are ubiquitous in weighbridge cabins, and the existing four-way framing logic (AS-IS K1) is written against it.

Run the reader on a `QThread` and deliver readings to the UI via Qt signals. **Do not name the stop flag `_stop`** — that is defect D1, which produces 98.5% of your current log volume (FR-525).

### 3.7 Licensing and secrets

- **`cryptography`** for RSA-2048 PKCS#1 v1.5 / SHA-256 licence verification — already in use, keep it (FR-1501).
- **`pywin32`** for the composite hardware fingerprint of FR-1504: motherboard serial and disk serial via WMI, MAC address, and the machine GUID from the registry. Accept the licence when a configurable majority still match, so a Windows reinstall no longer bricks a paying customer's install.
- **`pywin32`** again for **DPAPI** (`CryptProtectData`) to encrypt the SMTP and camera passwords at rest (FR-1301), bound to the machine.

### 3.8 Database encryption

NFR-404 offers two routes. **Take the simpler one:** ACL-restrict the ProgramData directory to the application and Administrators. SQLCipher via `pysqlcipher3` works but adds a native build dependency and packaging complexity for a threat model — someone with physical access to the cabin PC — that an ACL already addresses adequately. Revisit only if a customer contractually requires encryption at rest.

---

## 4. Architecture

NFR-601 requires business logic separated from UI and from hardware I/O, so each is testable alone. The current 125 KB `gui.py` mixes all three, which is why nothing in it can be tested.

```
weighbridge/
  core/                 pure Python — no Qt, no I/O, no database
    weighment.py          the §4 state machine, the four modes
    calculations.py       net weight, goods value, GST  (§4.9, §10.3)
    numbering.py          ticket number allocation      (§7)
    validation.py         the save-time validation chain (§4.8)
    stability.py          the stability gate            (§5.4)
  ports/                abstract interfaces the core depends on
    indicator.py          read a weight
    camera.py             capture a frame
    printer.py            print a document
    repository.py         persist and query
  adapters/             concrete implementations
    serial_indicator.py   pyserial
    fake_indicator.py     the simulator               (FR-527)
    opencv_camera.py      opencv-python-headless
    win_printer.py        pypdfium2 + pywin32
    reportlab_tickets.py  the eight layouts           (FR-800)
    sqlite_repository.py  SQLAlchemy
  services/             orchestration
    weighment_service.py, licensing.py, backup.py, email_queue.py, audit.py
  ui/                   PySide6 only
    main_window.py, weighment_form.py, reports/, masters/, settings/
  migrations/           Alembic
tests/
  unit/                 core — no hardware, no database, no Qt
  integration/          adapters against real SQLite and recorded serial captures
  ui/                   pytest-qt
```

**The rule that makes this work:** `core/` imports nothing from `adapters/` or `ui/`. Every calculation rule in REQUIREMENTS.md §4.9 and §10.3 is then testable as a pure function, which is what NFR-602 demands.

**The simulator falls out of this for free.** `fake_indicator.py` implements the same `indicator.py` interface as the real serial reader, so FR-527 — a product requirement, since you currently cannot demonstrate the software to a prospect without hauling a weight indicator to the meeting — costs almost nothing.

---

## 5. Requirements coverage

| Requirement | Satisfied by |
|---|---|
| FR-800 exact print parity | ReportLab — the same library the current layouts are written in |
| FR-803/804 printer selection, copy count | pypdfium2 + pywin32 GDI printing |
| FR-1600 embedded relational store | SQLite |
| FR-1602 indexed queries | SQLite indices |
| FR-1605 transactional writes | SQLAlchemy transactions |
| FR-527 simulator | `fake_indicator.py` behind the port interface |
| FR-1301 encrypted secrets | DPAPI via pywin32 |
| FR-1401 salted KDF passwords | `argon2-cffi`, or `cryptography`'s scrypt |
| FR-1501 signed licence | `cryptography` |
| FR-1504 composite HWID | pywin32 / WMI |
| NFR-103 100k-ticket reports in 5 s | SQL aggregation + indices + virtual `QTableView` |
| NFR-104 5 s startup | Lazy imports; measured 73.1 MB bundle |
| NFR-200 30-day unattended | `QThread` lifecycle done correctly; D1 fixed |
| NFR-304 125%/150% scaling | Qt high-DPI |
| NFR-306/307 touch, high contrast | Qt styling |
| NFR-501 installer | Inno Setup |
| NFR-502 upgrade preserves data | ProgramData + Alembic migrations |
| NFR-504 under 300 MB | Headless OpenCV, no pandas, `PySide6-Essentials`, pruned Qt OpenGL fallback. **Measured: 73.1 MB** |
| NFR-505 signed binaries | Azure Trusted Signing |
| NFR-600 source control | git |
| NFR-602 automated tests | pytest, pytest-qt, recorded serial fixtures |
| NFR-700 diagnostics bundle | Application service collecting logs, redacted settings, hardware state |

---

## 6. Build, package, ship

### 6.1 PyInstaller, and how the licence check stays protected

Nuitka was the original choice here, on tamper-resistance grounds: it compiles to machine code, whereas a PyInstaller bundle can be unpacked with freely available tools and its bytecode decompiled — which would make the RSA licence check of §15 a few bytes to patch out.

**Two findings reversed that**, both surfaced by this project's own licence gate running against its own toolchain:

**1. Nuitka 4.x is AGPLv3 + paid-proprietary.** It was Apache-2.0 historically; its own NOTICE now reads *"relicensed under AGPLv3 and proprietary licenses"*. Whether AGPL reaches the compiled output is arguable — Nuitka is a build tool, and GCC is GPL while GCC-compiled programs are not — but Nuitka links its own runtime helpers into the binary and ships no runtime-library exception, and Kay Hayen sells Nuitka Commercial (€250/yr) precisely for proprietary use. That is an unresolved question and a recurring cost.

**PyInstaller has no such ambiguity.** Its GPL-2.0 licence carries an explicit written exception:

> *"You may use PyInstaller to bundle commercial applications out of your source code. The executable bundles generated by PyInstaller from your source code can be shipped with whatever license you want... You do not need to include PyInstaller's license file with your application, nor do you have to provide any form of acknowledgements or credits."*

Free, unambiguous, no attribution burden.

**2. Free Nuitka does not protect program constants anyway.** From Nuitka's own documentation:

> *"With Nuitka, these constants are plain and readable in the compiled programs, just like in your Python source code or its bytecode. Compiling with Nuitka protects the source code, but with the data still being easily readable, it will be less effective than Nuitka Commercial."*

So the embedded public key, the licence-file paths and every message string stayed exposed regardless. The tamper-resistance advantage that justified Nuitka over PyInstaller was materially smaller than it appeared — most of it was only available behind the paid tier.

#### How the protection is recovered, for free

The licence and HWID modules are compiled with **Cython** (Apache-2.0) to native `.pyd` extensions, while the rest of the application ships as ordinary bytecode. See `cython_modules()` in `build_tools/build.py`.

That split is deliberate. The business logic is *not* the valuable IP — weighbridge arithmetic is in the requirements document and is reconstructible by anyone. **The licence gate is the thing worth protecting**, and putting just that in machine code means defeating it requires binary patching rather than `pyinstxtractor` and a decompiler.

Be clear-eyed about what this buys. A determined attacker defeats any client-side check, in any language, including Nuitka Commercial. The realistic threat for weighbridge software is a customer copying the install folder to a second bridge, or an ex-employee reselling it — and against that, HWID binding plus a native check is proportionate.

#### Side benefit: build time

PyInstaller packages in roughly **100 seconds**. Nuitka took about **40 minutes** cold, and still 2m40s with aggressive scoping, because it compiles every module of every dependency to machine code. For a product cut by one person, that difference is material.

### 6.2 Installer

**Inno Setup**, configured to:

- install the program under `Program Files`
- create and ACL the data directory under `%PROGRAMDATA%\<Product>\` (FR-1300) — this single change fixes defect D13, which currently requires the app to have write access inside `Program Files` and destroys the customer's configuration on every reinstall
- register a proper uninstaller, leaving customer data in place
- detect an existing install and run Alembic migrations on upgrade (NFR-502)
- create Start Menu and desktop shortcuts

### 6.3 Code signing

**Azure Trusted Signing** (around US$10/month) rather than a traditional OV certificate. Since 2023, OV code-signing certificates require a hardware token, which is awkward for a one-person vendor and impossible to use from CI. Trusted Signing works from a pipeline and satisfies NFR-505 — without it, every new customer sees a SmartScreen warning on first install, which for a paid product is a bad first impression.

### 6.4 CI

GitHub Actions on a Windows runner: lint, type-check, unit and integration tests, build the Nuitka binary, build the installer, sign it, publish the artifact. Every commit. This is what NFR-600 is actually asking for — the absence of source control is the root cause of most of the defect register.

---

## 7. What we drop, and why

| Dropped | Reason |
|---|---|
| **Tkinter / ttk** | Cannot meet NFR-103, NFR-304, NFR-306 (§3.1) |
| **tkcalendar** | Qt has native date widgets. Also defect D30 — it is missing from the current bundle's hidden imports, so Reports can fail in the packaged build while everything else works |
| **pandas** | Replaced by SQL aggregation. Root cause of D5 and D7; ~80 MB saved |
| **`opencv-contrib-python`** | Redundant with `opencv-python`; ~150 MB and a conflict risk (D22) |
| **`opencv-python`** (GUI variant) | Qt plugin conflict with PySide6 (§3.5) |
| **`os.startfile(pdf, "print")`** | Cannot select a printer or set copies (§3.4) |
| **JSON files as the primary store** | Replaced by SQLite (FR-1600) |
| **Per-ticket `.xlsx` as the system of record** | Replaced by the database. Excel becomes an export format only |
| **`utils/settings.py`, `login.py`, `customers.py`, `camera.py`, `backup.py`, `path_utils.py`** | Dead code; one contains a hard syntax error (D16) |

---

## 8. The alternative I considered, and the condition that would flip it

**.NET 10 (LTS) + WPF + EF Core + SQLite + QuestPDF or PDFsharp.**

On the merits of the platform alone, this is the stronger choice for a commercial Windows desktop product:

| | Python + PySide6 | .NET 10 + WPF |
|---|---|---|
| Print layout parity | **Near-free** — same library as today | Full re-derivation of 8 layouts; real parity risk |
| Printing API | Good, via pypdfium2 + pywin32 | **Excellent** — native, first-class |
| Deployment size | ~250–300 MB, needs management | **~80–120 MB** trimmed |
| Startup | 2–4 s | **Under 1 s** |
| Reverse-engineering resistance | Good with Nuitka | Moderate — IL is easily decompiled without obfuscation |
| Camera / RTSP | **Straightforward** (OpenCV) | Awkward: OpenCVSharp, or Emgu.CV which has its own commercial licensing |
| Typing and tooling | Good (mypy, ruff) | **Excellent** |
| Agent-assisted maintenance | **Strong** | Good |
| Continuity with proven code | **Direct** | None |

**I would switch to .NET if — and only if — you hire a competent .NET desktop developer who will own this codebase for years.** In that scenario the platform advantages compound and the print-parity work is simply a known, bounded, up-front cost they absorb.

**I would not switch** if the build is done by a coding agent, by a contractor, or by a Python developer. Under those conditions the parity risk and the loss of proven code outweigh every advantage in that table.

**This question has been settled.** The owner has confirmed the build will be driven by a coding agent (§2.2), which is squarely the second case. **The decision is Python, and it is not contingent.**

The comparison above is retained deliberately. A developer who inherits this project — or the owner revisiting the choice in three years — is entitled to see that .NET was assessed seriously, on what grounds it was declined, and under what condition that judgement would change. A recommendation whose reasoning has been deleted is just an assertion.

---

## 9. Licence compliance — the one thing to get right

You are **selling** this software. Dependency licences are a commercial matter, not a formality.

| Dependency | Licence | Obligation when shipping commercially |
|---|---|---|
| **PySide6 / Qt** | **LGPLv3** | **The one to attend to.** LGPL permits use in proprietary software provided Qt is **dynamically linked** and the user can replace the Qt libraries. PyInstaller ships Qt as separate replaceable DLLs, which is the standard and widely accepted arrangement. You must also include the LGPL text and an attribution notice, and state that Qt is used under LGPLv3. **Have this confirmed once by a lawyer** — it is routine, but it is the foundation of your right to sell the product, and worth an hour of professional time. The paid Qt commercial licence removes the question entirely if you would rather not reason about it. |
| ReportLab | BSD | Attribution |
| SQLAlchemy, Alembic, openpyxl, pytest, ruff, mypy | MIT | Attribution |
| pyserial, lxml, pypdfium2 | BSD / Apache-2.0 | Attribution |
| opencv-python-headless | Apache-2.0 | Attribution |
| cryptography | Apache-2.0 / BSD | Attribution |
| pywin32 | PSF | Attribution |
| **PyInstaller** | **GPL-2.0 with a written proprietary-bundling exception** | **No fee, no attribution.** Its licence states outright that you may bundle commercial applications and ship them under any licence. This replaced Nuitka, which is AGPLv3 + paid-proprietary -- see §6.1 and §9.1. |
| Inno Setup | Permissive | Attribution |
| **PyQt6** | GPL / paid commercial | **Do not use.** Use PySide6. |
| **SumatraPDF, Emgu.CV, iText** | GPL / commercial | **Do not bundle** (§3.4) |

**NFR-503 requires a recorded dependency list with licences.** Generate it automatically in CI (`pip-licenses` or equivalent), ship it as a `THIRD-PARTY-NOTICES.txt` in the installer, and fail the build if a new dependency arrives with a copyleft licence.

### 9.1 How the zero-fee requirement was met

The owner's constraint is **no licence fees of any kind**. That is satisfiable, and this section records how, because the obvious choice did not satisfy it.

| Component | Licence | Fee | Why it is acceptable |
|---|---|---|---|
| **PyInstaller** | GPL-2.0 **with written exception** | None | Its own licence text explicitly permits bundling commercial applications and shipping them under any licence, with no attribution required. Unambiguous — no legal opinion needed. |
| **Cython** | Apache-2.0 | None | Fully permissive. Used only on the licence and HWID modules. |
| **PySide6 / Qt** | LGPLv3 | None | Permitted in proprietary software when Qt is dynamically linked and replaceable, which PyInstaller's separate DLLs satisfy. Attribution notice required — generated into `THIRD-PARTY-NOTICES.txt` at build time. |
| ~~Nuitka~~ | ~~AGPLv3 + paid~~ | ~~€250/yr~~ | **Rejected.** See §6.1. |

**What was given up:** Nuitka compiled the whole application to machine code; PyInstaller ships bytecode for everything except the Cython-compiled licence modules. In practice the gap is narrow, because free Nuitka left all program constants readable anyway — the real protection sat behind the paid tier either way.

**If the business later decides protection matters more than the €250:** Nuitka Commercial adds constants obfuscation, data-file protection and traceback encryption, which genuinely strengthen the licensing model. That is a commercial decision to revisit when there is revenue to justify it, not a prerequisite for shipping. Nothing in the architecture prevents switching — `build_tools/build.py` is the only file that would change.

---

## 10. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Install size exceeds NFR-504's 300 MB | Medium | Measure in CI from week one and fail the build above the ceiling. Trim unused Qt modules explicitly. |
| Print parity fails on an edge layout | Low–Medium | Port the ReportLab drawing code before anything else and verify by overlay (PRINT-LAYOUTS.md §B15) while the old app is still available to compare against |
| Thermal or dot-matrix printing behaves differently through the new print path | Medium | Test on the actual hardware early. These depend on driver page setup, not just the PDF. |
| Packaging problems with Qt or OpenCV | Medium | Stand the packaging pipeline up in week one, not at the end. This is the classic "works on my machine, fails when frozen" trap — it is what produced D30. **Done:** phase 0 proved it, and `build.py` now runs `technowb.exe --check` against the packaged build on every release. |
| Serial behaviour differs on a customer's indicator | Low | Capture raw byte streams from several real indicators as test fixtures before rewriting the parser |
| Migration reconciliation does not balance | Medium | FR-1813's dry-run against a real customer extract, well before go-live. Open question OQ-13 — your sample data has two test tickets, so this is currently unvalidated. |
| LGPL compliance questioned by a customer's procurement | Low | §9, plus the notices file |

---

## 11. Rough sequencing

Indicative only — not a commitment, and dependent on who builds it.

| Phase | Work | Rough effort |
|---|---|---|
| 0 | Repo, CI, packaging pipeline, installer skeleton, signing. **Prove a signed installer end to end before writing features.** | 1 week |
| 1 | `core/` — state machine, calculations, numbering, validation, stability — with full unit tests. No UI. | 2 weeks |
| 2 | Database schema, SQLAlchemy models, Alembic baseline, repository | 1–2 weeks |
| 3 | **Port the eight ReportLab layouts and verify parity** while the old app is still available to compare | 2 weeks |
| 4 | Serial adapter + simulator + stability gate + offline alarm | 1–2 weeks |
| 5 | Main weighment UI, all four modes | 3 weeks |
| 6 | Masters, settings, users, permissions, audit | 2–3 weeks |
| 7 | Reports, grouped totals, Excel/PDF/CSV export | 2–3 weeks |
| 8 | Charges, GST, credit ledger, Tally export | 2 weeks |
| 9 | Cameras, printing paths, email queue | 1–2 weeks |
| 10 | Licensing, activation, trial, grace, renewal | 1–2 weeks |
| 11 | Backup, restore, diagnostics bundle | 1 week |
| 12 | Migration tool + reconciliation against real customer data | 1–2 weeks |
| 13 | Hardware acceptance testing, 30-day soak, parity sign-off | 2–3 weeks |

**Roughly 5–7 months** for one experienced developer, shorter with agent assistance on the mechanical layers, longer if hardware access is intermittent.

Two sequencing points matter more than the rest: **phase 0 before features** (packaging failures discovered late are expensive, and are what produced D30), and **phase 3 while the old system still runs** (parity is only verifiable against a working original).

---

## Document control

| Version | Date | Change |
|---|---|---|
| 1.0 | 23 Dec 2026 | First issue, following REQUIREMENTS.md v1.0. Recommendation contingent on who would build the product. |
| 1.1 | 23 Dec 2026 | Contingency resolved: owner confirmed the build is agent-directed, settling the choice on Python (§2.2, §8). No change to the recommended components. |
