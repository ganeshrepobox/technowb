**Cabin-ready pilot build.** Runs alongside the existing system; licensing and data migration are deliberately out of scope.

Built from commit `21583e7`, which this tag points at. The later commit on `main` only amends the release checklist and does not change the binary.

## Download

`technowb-setup-0.1.0.exe` — 68.7 MB
SHA-256 `89bfb8af7d4de622d70b98f6f4b04474f6af2d7491798fff4123656bccea6ab4`

Verify after downloading, on the target machine:

```
certutil -hashfile technowb-setup-0.1.0.exe SHA256
```

## Before you install

- **64-bit Windows, and administrator rights are required.** The install is deliberately per-machine, into `Program Files`, because a per-user install would give each operator login its own database and split the ticket series. A weighbridge ticket series with a hole in it is a defective legal record.
- **This build is not code-signed**, so Windows SmartScreen will warn on first run: choose *More info*, then *Run anyway*. Signing needs an Azure Trusted Signing account, which does not exist yet — see item 2.6 in `docs/V1-SCOPE.md`.
- Application data goes to `%PROGRAMDATA%\technowb\`, never inside `Program Files`, and **an uninstall leaves it in place**: weighment history is a legal record and removing the software must never remove it.

## What the installer checks for you

After copying files, setup runs the packaged build's own dependency check and reads its exit code. If a required library is missing from the bundle, you get a blocking error telling you not to use that build for live weighments. This is the specific failure that shipped in the predecessor — the Reports window broke in a packaged build while everything else worked, because a dependency was absent.

All 11 required dependencies are present in this build.

## Commissioning

Walk `.claude/skills/release/SKILL.md`. A packaged build is a different program from a development run, so each feature is tested again on the installed copy. The two that matter most:

- it **runs as a standard user**, not only as Administrator
- the **camera tiles actually paint** — the PySide6/OpenCV conflict surfaces in a frozen build and nowhere else

## Still outstanding for v1.0

Hardware sign-off on the eight print layouts, `DUPLICATE COPY` sign-off (FR-809), a week of parallel running with the figures reconciled, and code signing.
