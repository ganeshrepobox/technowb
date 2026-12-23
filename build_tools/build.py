"""Release build: Nuitka compile, size budget, third-party notices, installer.

Run from the project root::

    python build_tools/build.py               # compile + checks
    python build_tools/build.py --installer   # also build the Inno Setup installer

Nuitka rather than PyInstaller, for two reasons (TECH-STACK.md 6.1). It
compiles to machine code, which improves cold start against NFR-104 -- and,
more importantly, a PyInstaller bundle can be unpacked and decompiled in
minutes, which makes the RSA licence check a few bytes to patch out. The
entire anti-piracy model rests on that check.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
ENTRY = ROOT / "src" / "technowb" / "__main__.py"

# NFR-504. Customers install this over remote links; the ceiling is not
# decoration. Do not raise it to make a build pass -- see the `release` skill
# for what to trim, in order of yield.
MAX_INSTALL_SIZE_MB = 300

# TECH-STACK.md 9: this software is SOLD. A copyleft dependency is a
# commercial problem, not a style preference.
COPYLEFT_MARKERS = ("GPL", "AGPL", "SSPL", "CC-BY-SA")
# LGPL is permitted for dynamically linked Qt under the conditions in
# TECH-STACK.md 9, so it is not treated as a blocker here.
COPYLEFT_ALLOWED = ("LGPL",)

# Every runtime dependency, declared explicitly.
#
# Nuitka's static analysis only follows module-level imports. Anything reached
# dynamically -- `import_module(name)`, a plugin lookup, a string-named module
# -- is invisible to it and silently omitted from the bundle.
#
# This list is not belt-and-braces. On the first packaged build of this project
# it was missing, and 11 of these 12 dependencies were absent from the bundle:
# the application launched, the window rendered, and every feature would have
# failed at runtime. That is defect D30 exactly -- the predecessor shipped a
# build in which the Reports window failed while everything else worked.
#
# Keep this in step with [project.dependencies] in pyproject.toml. CI runs
# `technowb.exe --check` against the packaged build to enforce it.
INCLUDED_PACKAGES = (
    "technowb",
    "sqlalchemy",
    "alembic",
    "reportlab",
    "pypdfium2",
    "serial",
    "cv2",
    "numpy",  # required by cv2
    "openpyxl",
    "lxml",
    "cryptography",
    "argon2",
)

# pywin32 exposes extension modules rather than a package (FR-1301 DPAPI,
# FR-1504 HWID, FR-803 printer selection).
INCLUDED_MODULES = (
    "technowb.ui.main_window",
    "win32print",
    "win32api",
    "win32crypt",
    "win32com",
    "pythoncom",
)

# Qt modules we do not use. PySide6-Essentials already omits the largest
# offenders; this trims what remains.
EXCLUDED_QT = (
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.Qt3DCore",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.QtMultimedia",
    "PySide6.QtTest",
)


def _version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def _run(command: list[str], *, description: str) -> None:
    print(f"\n--- {description}\n$ {' '.join(command)}\n", flush=True)
    result = subprocess.run(command, cwd=ROOT, check=False)
    if result.returncode != 0:
        sys.exit(f"\nFAILED: {description} (exit {result.returncode})")


def clean() -> None:
    for directory in (DIST, BUILD):
        if directory.exists():
            shutil.rmtree(directory)
    DIST.mkdir(parents=True, exist_ok=True)


def compile_with_nuitka(version: str) -> Path:
    output_dir = DIST / "technowb"
    command = [
        sys.executable,
        "-m",
        "nuitka",
        "--standalone",
        "--assume-yes-for-downloads",
        "--enable-plugin=pyside6",
        "--windows-console-mode=disable",
        f"--output-dir={BUILD}",
        "--output-filename=technowb.exe",
        "--product-name=technowb",
        f"--product-version={version}",
        "--company-name=Techno Scale Weighing Solutions",
        "--file-description=Weighbridge Management Software",
        "--include-package-data=technowb",
    ]
    command += [f"--include-package={package}" for package in INCLUDED_PACKAGES]
    command += [f"--include-module={module}" for module in INCLUDED_MODULES]
    command += [f"--nofollow-import-to={module}" for module in EXCLUDED_QT]

    icon = ROOT / "src" / "technowb" / "resources" / "technowb.ico"
    if icon.exists():
        command.append(f"--windows-icon-from-ico={icon}")
    else:
        print(f"NOTE: no icon at {icon} -- shipping without one for now")

    command.append(str(ENTRY))
    _run(command, description=f"Nuitka compile (technowb {version})")

    produced = BUILD / "__main__.dist"
    if not produced.exists():
        sys.exit(f"FAILED: Nuitka produced no output at {produced}")
    if output_dir.exists():
        shutil.rmtree(output_dir)
    shutil.move(str(produced), str(output_dir))
    return output_dir


def check_size(bundle: Path) -> None:
    total_bytes = sum(p.stat().st_size for p in bundle.rglob("*") if p.is_file())
    total_mb = total_bytes / (1024 * 1024)
    print(f"\n--- Size budget\nbundle: {total_mb:.1f} MB (ceiling {MAX_INSTALL_SIZE_MB} MB)")

    if total_mb > MAX_INSTALL_SIZE_MB:
        largest = sorted(
            (p for p in bundle.rglob("*") if p.is_file()),
            key=lambda p: p.stat().st_size,
            reverse=True,
        )[:15]
        print("\nLargest files:")
        for path in largest:
            print(f"  {path.stat().st_size / (1024 * 1024):7.1f} MB  {path.relative_to(bundle)}")
        sys.exit(
            f"\nFAILED: bundle is {total_mb:.1f} MB, over the {MAX_INSTALL_SIZE_MB} MB ceiling "
            "(NFR-504). See the `release` skill for what to trim. Do not raise the ceiling."
        )
    print("ok")


def write_third_party_notices(bundle: Path) -> None:
    """NFR-503: ship a dependency manifest, and fail on copyleft."""
    print("\n--- Third-party notices")
    # Licence texts contain non-cp1252 characters (a Polish surname in one of
    # them, for instance). On Windows the default console codec cannot encode
    # them and pip-licenses dies with UnicodeEncodeError, so force UTF-8
    # explicitly rather than depending on the ambient environment.
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [
            sys.executable,
            "-W",
            "ignore",  # prettytable deprecation noise from pip-licenses itself
            "-m",
            "piplicenses",
            "--format=plain",
            "--with-urls",
            "--with-license-file",
            "--no-license-path",
            "--ignore-packages",
            "technowb",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    if result.returncode != 0:
        sys.exit(
            "FAILED: could not generate third-party notices (NFR-503).\n"
            f"{result.stderr.strip()[-800:]}"
        )

    notices = result.stdout
    (bundle / "THIRD-PARTY-NOTICES.txt").write_text(notices, encoding="utf-8")

    blocking = [
        line
        for line in notices.splitlines()
        if any(marker in line.upper() for marker in COPYLEFT_MARKERS)
        and not any(allowed in line.upper() for allowed in COPYLEFT_ALLOWED)
    ]
    if blocking:
        print("\nCopyleft licences detected:")
        for line in blocking:
            print(f"  {line}")
        sys.exit(
            "\nFAILED: a copyleft dependency is present. This software is SOLD -- "
            "read docs/TECH-STACK.md section 9 before overriding this."
        )
    print(f"ok -- written to {bundle / 'THIRD-PARTY-NOTICES.txt'}")


def verify_packaged_build(bundle: Path) -> None:
    """Run the packaged executable's own dependency check.

    This is the gate that catches defect D30 -- a dependency missing from the
    bundle, so the application launches and the window renders while every
    feature that needs it fails at runtime. It is not theoretical: the first
    packaged build of this project shipped 11 of 12 dependencies missing, and
    this check is what found it.
    """
    print("\n--- Verifying the packaged build")
    executable = bundle / "technowb.exe"
    if not executable.exists():
        sys.exit(f"FAILED: no executable at {executable}")

    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    with tempfile.TemporaryDirectory(prefix="technowb-buildcheck-") as scratch:
        result = subprocess.run(
            [str(executable), "--check", "--data-root", scratch],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
            timeout=180,
        )
    print(result.stdout.strip())
    if result.returncode != 0:
        sys.exit(
            "\nFAILED: the packaged build is missing dependencies (defect D30).\n"
            "Add them to INCLUDED_PACKAGES / INCLUDED_MODULES in this script.\n"
            "Nuitka only follows module-level imports; anything reached dynamically "
            "must be declared explicitly."
        )
    print("ok")


def build_installer(version: str) -> None:
    iscc = shutil.which("iscc") or shutil.which("ISCC")
    if not iscc:
        print(
            "\nSKIPPED: Inno Setup (ISCC.exe) not on PATH.\n"
            "  Install from https://jrsoftware.org/isdl.php and add it to PATH."
        )
        return
    _run(
        [iscc, f"/DMyAppVersion={version}", str(ROOT / "build_tools" / "installer.iss")],
        description=f"Inno Setup installer (technowb {version})",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a technowb release")
    parser.add_argument("--installer", action="store_true", help="also build the installer")
    parser.add_argument("--skip-clean", action="store_true", help="reuse the previous build tree")
    args = parser.parse_args()

    version = _version()
    print(f"Building technowb {version}")

    if not args.skip_clean:
        clean()

    bundle = compile_with_nuitka(version)
    check_size(bundle)
    write_third_party_notices(bundle)
    verify_packaged_build(bundle)

    if args.installer:
        build_installer(version)

    print(f"\nDone. Bundle: {bundle}")
    print("\nA packaged build is a different program from a development run.")
    print("Smoke-test it with the `release` skill checklist before shipping.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
