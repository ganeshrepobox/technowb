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
import json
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

# NFR-504. The product is installed on every customer's cabin PC, often over
# a remote link, so size is a deployment cost -- not decoration.
#
# Two thresholds rather than one: WARN gives early signal that something has
# started to balloon, while FAIL is the hard tripwire. A build drifting past
# WARN should be investigated, not ignored until it breaks.
#
# For reference, measured at phase 0: ~65 MB without OpenCV, ~195 MB with it.
# cv2.pyd alone is 70.8 MB and opencv_videoio_ffmpeg is 25.2 MB -- monolithic
# native binaries Nuitka cannot trim, retained deliberately for USB camera
# support. See the `release` skill for what to trim, in order of yield.
WARN_INSTALL_SIZE_MB = 220
MAX_INSTALL_SIZE_MB = 300

# TECH-STACK.md 9: this software is SOLD. A copyleft dependency is a
# commercial problem, not a style preference.
COPYLEFT_MARKERS = ("GPL", "AGPL", "SSPL", "CC-BY-SA")
# LGPL is permitted for dynamically linked Qt under the conditions in
# TECH-STACK.md 9, so it is not treated as a blocker here.
COPYLEFT_ALLOWED = ("LGPL",)

# Packages bundled into the build.
#
# IMPORTANT -- keep this in step with what the code ACTUALLY imports, not with
# pyproject.toml. Nuitka follows module-level imports on its own, so a package
# imported normally by an adapter needs no entry here. List a package only
# when it is reached dynamically and Nuitka therefore cannot see it.
#
# Why this matters, measured: an earlier revision force-included all twelve
# runtime dependencies wholesale, to make `--check` pass on the packaged
# build. Nuitka then compiled the entire source of SQLAlchemy, NumPy,
# ReportLab and the rest into the executable -- 123.9 MB of compiled Python
# for libraries no code had imported yet, taking the bundle to 356.8 MB. The
# same build with only what is genuinely used was 65.3 MB.
#
# So the rule is: as each adapter lands and imports its library for real,
# Nuitka picks it up and REQUIRED_DEPENDENCIES in ui/main_window.py gains the
# matching entry. The two grow together, and `technowb.exe --check` on the
# packaged build stays an honest gate against defect D30 rather than a
# self-fulfilling one.
INCLUDED_PACKAGES = ("technowb",)

# pywin32 exposes extension modules rather than importable packages, so these
# must be named explicitly once the code that needs them exists
# (FR-1301 DPAPI, FR-1504 HWID, FR-803 printer selection).
INCLUDED_MODULES = ("technowb.ui.main_window",)

# Anything excluded below must be absent from the real call paths, not merely
# unused today. `technowb.exe --check` on the packaged build is the gate that
# proves it.
EXCLUDED_SUBPACKAGES = (
    # Subpackages pulled in by the dependencies above that this application
    # never reaches. Excluding them cuts both bundle size and compile time --
    # Nuitka compiles every module of an included package to machine code, and
    # NumPy and SQLAlchemy ship thousands.
    #
    # Nuitka accepts wildcards here (its own help gives "*.tests" as the
    # example), which is far more robust than enumerating. An earlier version
    # of this list named `numpy.testing` -- the public assertion helpers --
    # but not `numpy.tests`, the actual test suite, and silently compiled the
    # whole suite. Patterns avoid that class of mistake and cover packages
    # added later without anyone remembering to update this.
    "*.tests",
    "*.testing",
    "*.test",
    "*.conftest",
    # NumPy build tooling: a Fortran wrapper generator and setuptools
    # machinery, neither of which belongs in a shipped application.
    "numpy.f2py",
    "numpy.distutils",
    # lxml: Tally export (FR-1014) needs etree only, not the HTML or
    # Schematron parsers.
    "lxml.html",
    "lxml.isoschematron",
    # Interactive and documentation tooling with no place in a cabin
    # application.
    "unittest",
    "doctest",
    "pydoc",
    "pdb",
    "tkinter",
    "setuptools",
    "pip",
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
    command += [f"--nofollow-import-to={module}" for module in EXCLUDED_SUBPACKAGES]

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
    """Report the bundle size and what is driving it, on every build.

    The breakdown prints unconditionally, not only on failure. Size is a
    deployment cost paid by every customer on every install, and a figure
    nobody looks at until a gate trips is a figure that quietly drifts.
    """
    files = [p for p in bundle.rglob("*") if p.is_file()]
    total_mb = sum(p.stat().st_size for p in files) / (1024 * 1024)

    print(f"\n--- Size\nbundle: {total_mb:.1f} MB  ({len(files)} files)")

    print("\n  largest contributors:")
    for path in sorted(files, key=lambda p: p.stat().st_size, reverse=True)[:10]:
        size_mb = path.stat().st_size / (1024 * 1024)
        share = (size_mb / total_mb * 100) if total_mb else 0.0
        print(f"    {size_mb:7.1f} MB  {share:4.1f}%  {path.relative_to(bundle)}")

    if total_mb > MAX_INSTALL_SIZE_MB:
        sys.exit(
            f"\nFAILED: bundle is {total_mb:.1f} MB, over the {MAX_INSTALL_SIZE_MB} MB "
            "ceiling (NFR-504). See the `release` skill for what to trim, in order of "
            "yield. Do not raise the ceiling to make a build pass."
        )

    if total_mb > WARN_INSTALL_SIZE_MB:
        print(
            f"\n  WARNING: past the {WARN_INSTALL_SIZE_MB} MB advisory threshold "
            f"(ceiling {MAX_INSTALL_SIZE_MB} MB). Check what grew."
        )
    else:
        print(f"\n  ok -- within the {WARN_INSTALL_SIZE_MB} MB advisory threshold")


def _pip_licenses(*extra_args: str) -> str:
    """Run pip-licenses, forcing UTF-8.

    Licence texts contain characters the Windows console codec cannot encode
    (a Polish surname in one of them), and pip-licenses dies with
    UnicodeEncodeError rather than degrading. Force UTF-8 explicitly rather
    than depending on the ambient environment.
    """
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [
            sys.executable,
            "-W",
            "ignore",  # prettytable deprecation noise from pip-licenses itself
            "-m",
            "piplicenses",
            "--ignore-packages",
            "technowb",
            *extra_args,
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
    return result.stdout


def _runtime_package_names() -> set[str]:
    """Names of packages that actually ship, plus their transitive closure.

    Only [project.dependencies] and what they pull in end up in a customer's
    install. Dev and build tooling -- pytest, ruff, mypy, Nuitka -- does not,
    and must not be judged by the same licence rule. Nuitka in particular is
    AGPLv3: that governs Nuitka itself, not automatically the application it
    compiles, and conflating the two made this gate unusable.
    """
    import importlib.metadata as md

    from packaging.requirements import Requirement

    with (ROOT / "pyproject.toml").open("rb") as handle:
        declared = tomllib.load(handle)["project"]["dependencies"]

    def canon(name: str) -> str:
        return name.lower().replace("_", "-")

    pending = [canon(Requirement(spec).name) for spec in declared]
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        try:
            requires = md.metadata(name).get_all("Requires-Dist") or []
        except md.PackageNotFoundError:
            continue
        for spec in requires:
            requirement = Requirement(spec)
            # Skip optional extras -- they are not installed unless asked for.
            if requirement.marker and "extra" in str(requirement.marker):
                continue
            pending.append(canon(requirement.name))
    return seen


def write_third_party_notices(bundle: Path) -> None:
    """NFR-503: ship a dependency manifest, and fail on copyleft.

    Two corrections are baked in here, both found the hard way:

    1. The gate reads each package's declared License FIELD, never the
       licence text. Grepping the text for "GPL" failed every build -- the
       LGPL text references the GNU GPL on almost every line, and Python's
       own licence notes discuss GPL compatibility at length.

    2. It judges only packages that SHIP. Build tooling is reported
       separately, because Nuitka is AGPLv3 and would otherwise block every
       build -- a question about the build tool, not about what we
       distribute. See docs/TECH-STACK.md section 9.
    """
    print("\n--- Third-party notices")

    manifest = json.loads(_pip_licenses("--format=json", "--with-urls"))
    shipped = _runtime_package_names()

    def is_copyleft(declared: str) -> bool:
        upper = declared.upper()
        if any(allowed in upper for allowed in COPYLEFT_ALLOWED):
            return False  # LGPL: permitted for dynamically linked Qt
        return any(marker in upper for marker in COPYLEFT_MARKERS)

    offenders: list[str] = []
    tooling_notes: list[str] = []
    shipped_entries = []

    for entry in manifest:
        name = entry["Name"].lower().replace("_", "-")
        declared = entry.get("License") or "UNKNOWN"
        label = f"{entry['Name']} {entry['Version']} -- {declared}"
        if name in shipped:
            shipped_entries.append(entry)
            if is_copyleft(declared):
                offenders.append(label)
        elif is_copyleft(declared):
            tooling_notes.append(label)

    if offenders:
        print("\n  copyleft in SHIPPED dependencies:")
        for line in offenders:
            print(f"    {line}")
        sys.exit(
            "\nFAILED: a copyleft licence in code we distribute. This software is "
            "SOLD -- read docs/TECH-STACK.md section 9 before overriding this."
        )

    if tooling_notes:
        print("\n  copyleft in BUILD TOOLING (not distributed, but review):")
        for line in tooling_notes:
            print(f"    {line}")

    # NOTE: "--with-license-files" (plural). pip-licenses 6.x kept the
    # singular "--with-license-file" as a legacy path that raises
    # KeyError: 'license_text'. The plural form is the working one.
    notices = _pip_licenses(
        "--format=plain", "--with-urls", "--with-license-files", "--no-license-path"
    )
    (bundle / "THIRD-PARTY-NOTICES.txt").write_text(notices, encoding="utf-8")

    licences = sorted({(e.get("License") or "UNKNOWN") for e in shipped_entries})
    print(f"\n  {len(shipped_entries)} shipped packages")
    print(f"  licences: {', '.join(licences)}")
    print(f"  ok -- written to {bundle / 'THIRD-PARTY-NOTICES.txt'}")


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
