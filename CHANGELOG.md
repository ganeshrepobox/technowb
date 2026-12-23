# Changelog

All notable changes to technowb. Requirement IDs refer to `docs/REQUIREMENTS.md`.

## [Unreleased]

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
