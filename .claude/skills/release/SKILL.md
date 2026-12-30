---
name: release
description: Cut a release build of technowb - PyInstaller package, prune, size budget, third-party notices, Inno Setup installer, code signing and verification. Use when building a release, packaging for a customer, or investigating a packaging failure that only appears in the frozen build.
---

# Cutting a release

The predecessor shipped a build in which the Reports window failed while everything else worked, because a dependency was missing from the bundle (defect D30). **A packaged build is a different program from a development run.** Every release gets smoke-tested feature by feature.

## Pre-flight

```bash
.venv/Scripts/python -m ruff check .
.venv/Scripts/python -m ruff format --check .
.venv/Scripts/python -m mypy
.venv/Scripts/python -m pytest -m "not hardware"
```

All four must be clean. Then confirm:

- [ ] Version bumped in `pyproject.toml` — and nowhere else. `build.py` passes
      it to Inno Setup as `/DMyAppVersion`, so the installer cannot claim a
      version the bundle does not have. Editing the `.iss` default would
      create exactly the drift it is there to prevent.
- [ ] `CHANGELOG.md` updated
- [ ] Any schema change has an Alembic migration, tested **both** directions (see the `add-migration` skill)
- [ ] Working tree clean and committed

## Build

```bash
python build_tools/build.py --installer
```

This runs, in order: Cython native modules → PyInstaller package → prune → size budget → third-party notices → packaged-build verification → Inno Setup. Takes roughly 100 seconds.

### Why PyInstaller, and how the licence check is still protected
Nuitka was the original choice for tamper resistance, and was dropped for two reasons (`docs/TECH-STACK.md` §6.1):

1. **Nuitka 4.x is AGPLv3 + paid-proprietary.** PyInstaller is GPL-2.0 *with an explicit written exception* permitting proprietary bundling — free and unambiguous.
2. **Free Nuitka does not protect program constants anyway.** Per Nuitka's own docs, constants stay "plain and readable in the compiled programs". Embedded keys and strings were exposed regardless.

A PyInstaller bundle *can* be unpacked and its bytecode decompiled. That is accepted for the business logic — weighbridge arithmetic is not the valuable IP — but **not** for the licence gate. The licence and HWID modules are compiled with **Cython** (Apache-2.0) to native `.pyd`, so defeating the RSA check needs binary patching rather than a decompiler. See `cython_modules()` in `build_tools/build.py`.

### Size budget — NFR-504
The ceiling is **300 MB** and `build.py` fails the build above it. If you breach it, in order of yield:

1. Confirm `opencv-python-headless` is installed, not `opencv-python` (~40 MB and a Qt conflict)
2. Confirm `PySide6-Essentials`, not full `PySide6` (~80 MB of WebEngine/Charts/3D)
3. Confirm `pandas` is absent — it is banned, but check (~80 MB with its numpy pull)
4. Check `PRUNE_PATHS` in `build.py` — Qt bundles a 19.7 MB software OpenGL fallback that a Widgets app never loads

Do not raise the ceiling to make a build pass. It exists because customers install this over remote links.

## Sign — NFR-505

```bash
python build_tools/sign.py dist/technowb-setup-<version>.exe
```

Azure Trusted Signing. Without a signature every new customer gets a SmartScreen warning on first install, which for a paid product is a poor first impression.

**Not yet possible.** No Trusted Signing account exists and the Windows SDK signing tools are not installed on the build machine; `sign.py` reports both and exits non-zero. v1.0 ships unsigned by decision — see `docs/V1-SCOPE.md` item 2.6. Do not mark a release as signed without running the verify step below and reading its output.

Verify: `signtool verify /pa /v dist/technowb-setup-<version>.exe`

## Verify the packaged build — not the dev run

Install to a **clean VM**, or at minimum uninstall first. Then walk through:

Start with **`--self-test`** on the installed build, before `--check` and
before looking for a window. It performs the real start-up — data tree,
database, `alembic upgrade head` — and stops short of the window, so one
line tells you whether the application can start at all:

```
start /wait "" "C:\Program Files\technowb\technowb.exe" --self-test --data-root "%TEMP%\wb-selftest"
echo exit code: %ERRORLEVEL%
```

Use a throwaway `--data-root` so the check cannot disturb live data. Exit 0
and `ok -- start-up completed` means the database and schema are reachable;
anything else means **do not go looking for a window**, read
`%TEMP%\wb-selftest\logs\technowb.log` instead.

This exists because v0.1.0 installed perfectly and then did nothing: the
migration scripts were not in the bundle, and `--check` passed throughout
(defect D31). The build now runs this as a gate, but run it on the installed
copy too — the build gate tests the bundle, not the installation.

Then `--check`. It writes to whatever standard
handles it inherits, so a console gets the report — but the binary is
**windowed**, so the shell does not wait for it. Type it plainly at a prompt
and the prompt returns first, with the report arriving a second later on top
of it, which reads like a crash. It is not. Make the shell wait:

```
cmd         start /wait "" "C:\Program Files\technowb\technowb.exe" --check
PowerShell  Start-Process "C:\Program Files\technowb\technowb.exe" -ArgumentList "--check" -NoNewWindow -Wait
```

The installer's own gate does not depend on any of this — `CurStepChanged`
runs the same check through `Exec(..., ewWaitUntilTerminated, ResultCode)`
and reads the exit code, which is why that gate is trustworthy and reading
the console by eye is not.

- [ ] Launches; version shown in the UI matches the release
- [ ] Data directory created under `%PROGRAMDATA%\technowb\` — **not** inside Program Files (D13, FR-1300)
- [ ] Installs and runs as a **standard user**, not only as Administrator
- [ ] **Reports window opens** — the specific thing D30 broke
- [ ] Settings dialog opens; every tab renders
- [ ] Serial indicator connects, or the simulator runs and the OFFLINE alarm appears when it should
- [ ] Camera preview renders (the PySide6/OpenCV Qt conflict surfaces *here*, not in dev).
      `--check` imports PySide6 and cv2 in one process, which is the conflict's
      shape, so a passing `--check` is real evidence — but only the GUI proves the tiles paint.
- [ ] Help → Create a diagnostics bundle writes a zip under
      `%PROGRAMDATA%\technowb\exports\` and names the path (NFR-700)
- [ ] A ticket saves, and a slip prints on real hardware
- [ ] All eight print layouts generate (see the `print-parity` skill)
- [ ] Licence verification works: valid, expired-in-grace, and HWID-mismatch paths
- [ ] Backup runs and the archive verifies
- [ ] Upgrade over the previous version **preserves data, settings and licence** (NFR-502)

Items 4, 7 and 13 are the ones that have historically failed only in the packaged build.

## Ship

- [ ] `THIRD-PARTY-NOTICES.txt` is in the installer (NFR-503). `build.py` generates it and **fails on any copyleft licence** — if it trips, read `docs/TECH-STACK.md` §9 before overriding anything.
- [ ] Tag the commit: `git tag -a v<version> -m "..."`
- [ ] Archive the installer and its build log alongside the tag
- [ ] Record the dependency manifest with the release, so a customer's build is reproducible months later

## If the frozen build misbehaves and the dev run does not

That is the D30 class of failure. Check in this order:

1. **Missing dynamic import.** Anything reached via `importlib`, a plugin lookup or a string-named module is invisible to static analysis. Add it explicitly in `build.py`.
2. **Missing data file.** Icons, templates and fonts need declaring; they are not picked up automatically.
3. **Qt plugin conflict.** Almost always `opencv-python` instead of the headless wheel.
   Also check `PRUNE_PATHS` — a pruned file the app actually needed fails here.
4. **Path assumption.** Code assuming `__file__` or the current directory. All paths go through `technowb.paths`.
5. **Qt platform plugin.** `QT_QPA_PLATFORM_PLUGIN_PATH` not resolving inside the bundle.
