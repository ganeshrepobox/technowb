**Cabin-ready pilot build.** Runs alongside the existing system; licensing and data migration are deliberately out of scope.

## This build replaces the first one, which could not start

The installer first committed here installed cleanly and then did nothing — the process appeared in Task Manager for about a second and left no window, no error dialog and nothing in Event Viewer. `open_context` runs `alembic upgrade head` on every launch, and the build shipped no data files at all, so alembic raised `CommandError: Path doesn't exist` and the application exited. Defect **D31**; see `CHANGELOG.md`.

If a copy of the earlier installer is on a machine or a USB stick, delete it. The two files have the same name and only this one works.

## Download

`technowb-setup-0.1.0.exe` — 68.8 MB
SHA-256 `daedf9da6fe4e64af3efb11e98bf6ff484c48b15f88d22e344f43485e47d115d`

Verify on the target machine before running it:

```
certutil -hashfile technowb-setup-0.1.0.exe SHA256
```

The broken build hashed `89bfb8af…`. If you see that, you have the wrong file.

## What it needs on the target PC

**Nothing installed beforehand.** The bundle carries its own Python 3.13 runtime, Qt 6, OpenCV and the Visual C++ runtime. No Python, no pip and no internet access are required, at install or at run time.

- **64-bit Windows 10 1809 or later**, and **administrator rights to install**. The install is deliberately per-machine, into `Program Files`, because a per-user install would give each operator login its own database and split the ticket series. A weighbridge ticket series with a hole in it is a defective legal record.
- **This build is not code-signed**, so Windows SmartScreen will warn on first run: choose *More info*, then *Run anyway*. Signing needs an Azure Trusted Signing account, which does not exist yet — see item 2.6 in `docs/V1-SCOPE.md`.
- Application data goes to `%PROGRAMDATA%\technowb\`, never inside `Program Files`, and **an uninstall leaves it in place**: weighment history is a legal record and removing the software must never remove it.

## Check that it can start, before looking for a window

```
start /wait "" "C:\Program Files\technowb\technowb.exe" --self-test --data-root "%TEMP%\wb-selftest"
echo exit code: %ERRORLEVEL%
```

Exit 0 and `ok -- start-up completed` means the data tree, the database and the schema are all reachable. Anything else: read `%TEMP%\wb-selftest\logs\technowb.log` rather than hunting for a window. The throwaway `--data-root` keeps the check away from live data.

This is new in this build, and the build itself now runs the same check as a gate, so a bundle that cannot start no longer gets as far as an installer.

## What the installer checks for you

After copying files, setup runs the packaged build's own dependency check and reads its exit code. If a required library is missing from the bundle, you get a blocking error telling you not to use that build for live weighments. That check is necessary and was never sufficient — it verifies that dependencies *import*, and returns before the database is opened, which is exactly how D31 passed every gate.

All 11 required dependencies are present in this build.

## What is still unproven

Start-up is verified. **The application is not.** Nothing past the first-run dialog has ever run from a packaged build on any machine:

- the **camera tiles** actually painting — the PySide6/OpenCV conflict surfaces only in a frozen build
- the **Reports window** opening — the specific thing defect D30 broke
- **printing** to real hardware, and all eight slip layouts
- the **serial indicator** against the real weighbridge

Walk `.claude/skills/release/SKILL.md` feature by feature on the installed copy. Also confirm it runs as a **standard user**, not only as Administrator: that has never been tested on a real install.

## Still outstanding for v1.0

Hardware sign-off on the eight print layouts, `DUPLICATE COPY` sign-off (FR-809), a week of parallel running with the figures reconciled, and code signing.
