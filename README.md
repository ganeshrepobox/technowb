# technowb

Weighbridge management software for Windows. A vehicle is weighed, the load is calculated, and a slip is printed for the driver.

Sold as a licensed product to weighbridge operators. Runs **fully offline** on a single cabin PC, driving a serial weight indicator, two cameras and a printer.

## Status

**Phase 0 — scaffold.** The build pipeline is proven end to end; no business logic is implemented yet. See `CHANGELOG.md` and `docs/TECH-STACK.md` §11 for the phase plan.

## Getting started

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"

.venv/Scripts/python -m technowb --check    # verify the environment
.venv/Scripts/python -m technowb            # run
```

Requires Python 3.12 or 3.13 on Windows.

## Documentation

Everything that governs this codebase is in `docs/`. **Read it before writing code** — the specification is the source of truth, and the code is derived from it, never the reverse.

| Document | Purpose |
|---|---|
| [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md) | The specification. 285 numbered requirements. |
| [`docs/TECH-STACK.md`](docs/TECH-STACK.md) | Library choices, architecture, packaging, **licence compliance**. |
| [`docs/AS-IS-BEHAVIOUR.md`](docs/AS-IS-BEHAVIOUR.md) | The predecessor's behaviour, data schemas, and 30-defect register. |
| [`docs/PRINT-LAYOUTS.md`](docs/PRINT-LAYOUTS.md) | Ticket geometry. Binding for print parity. |

`CLAUDE.md` holds the standing rules for anyone — human or agent — working in this repository.

## Development

```bash
.venv/Scripts/python -m pytest                      # tests
.venv/Scripts/python -m pytest -m "not hardware"    # without physical devices
.venv/Scripts/python -m ruff check . --fix
.venv/Scripts/python -m ruff format .
.venv/Scripts/python -m mypy
```

### Layering

```
core/      pure business rules. No Qt, no I/O, no database.
ports/     abstract interfaces core depends on.
adapters/  concrete implementations (serial, camera, printer, database, PDF).
services/  orchestration.
ui/        PySide6.
```

`core/` must not import from the outer layers. This is enforced by `tests/unit/test_architecture.py`, not by convention — the predecessor mixed all three concerns in one 125 KB module, which is why none of it could be tested.

### Where data lives

Never in the install directory. All mutable state is under `%PROGRAMDATA%\technowb\`, resolved exclusively through `technowb.paths`.

## Build

```bash
python build_tools/build.py --installer
python build_tools/sign.py dist/technowb-setup-<version>.exe
```

A packaged build is a different program from a development run. Use the `release` skill's checklist before shipping anything.

## Licence

Proprietary. Third-party dependencies and their licences are listed in `THIRD-PARTY-NOTICES.txt`, generated at build time. Before adding a dependency, read `docs/TECH-STACK.md` §9 — this software is sold, so a copyleft dependency is a commercial problem.
