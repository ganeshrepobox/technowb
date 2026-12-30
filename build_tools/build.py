"""Release build: PyInstaller package, size budget, third-party notices, installer.

Run from the project root::

    python build_tools/build.py               # package + checks
    python build_tools/build.py --installer   # also build the Inno Setup installer

Why PyInstaller and not Nuitka
------------------------------
Nuitka was the original choice, for tamper resistance: it compiles to machine
code, whereas a PyInstaller bundle can be unpacked and its bytecode
decompiled, which would make the RSA licence check a few bytes to patch out.

Two facts changed that (docs/TECH-STACK.md 6.1):

1. **Nuitka 4.x is AGPLv3 + paid-proprietary.** It was Apache-2.0
   historically and has since been relicensed. PyInstaller is GPL-2.0 *with
   an explicit written exception* for proprietary bundling -- unambiguous,
   free, and requiring no attribution.

2. **Standard Nuitka does not protect program constants anyway.** Nuitka's
   own documentation: "these constants are plain and readable in the
   compiled programs, just like in your Python source code or its bytecode."
   Strings and embedded keys stay exposed unless you buy Nuitka Commercial.
   Free Nuitka therefore bought less protection than it appeared to.

The tamper resistance is recovered differently and for free: the licence and
HWID module is compiled with **Cython** (Apache-2.0) to a native `.pyd`, so
the check that matters is machine code even though the rest of the
application is bytecode. See `cython_modules()` below.

PyInstaller also builds in minutes rather than the ~40 minutes Nuitka took.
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
# Measured at phase 0: 65.3 MB with Qt and the Python runtime only. Adding
# OpenCV in phase 9 takes it to roughly 195 MB -- cv2.pyd is 70.8 MB and
# opencv_videoio_ffmpeg 25.2 MB, monolithic native binaries that cannot be
# trimmed, retained deliberately for USB camera support.
WARN_INSTALL_SIZE_MB = 220
MAX_INSTALL_SIZE_MB = 300

# TECH-STACK.md 9: this software is SOLD. A copyleft licence in code we
# distribute is a commercial problem, not a style preference.
COPYLEFT_MARKERS = ("GPL", "AGPL", "SSPL", "CC-BY-SA")
# LGPL is permitted for dynamically linked Qt under the conditions in
# TECH-STACK.md 9, so it is not treated as a blocker.
COPYLEFT_ALLOWED = ("LGPL",)

# Modules PyInstaller's static analysis cannot see -- anything reached via
# importlib, a plugin lookup, or a string-named module.
#
# Keep this honest: REQUIRED_DEPENDENCIES in ui/main_window.py lists what the
# code actually needs, and `technowb.exe --check` on the packaged build is the
# gate. Defect D30 was exactly this -- the predecessor shipped a build whose
# Reports window failed because a dependency was missing from the bundle and
# nothing checked.
# Modules imported by the migration scripts in `migrations/`.
#
# PyInstaller's analysis follows imports from the entry point. The migration
# scripts ship as DATA (see DATA_FILES), and **PyInstaller does not read data
# files**, so nothing they import is discovered. `migrations/env.py` imports
# `logging.config`; the packaged build therefore got as far as loading
# `env.py` and died on `ModuleNotFoundError: No module named
# 'logging.config'` -- the second failure of this exact shape in one build,
# the first being the scripts not shipping at all (defect D31).
#
# Declaring one already collected elsewhere costs nothing, so the rule is
# absolute and needs no judgement: every import in `migrations/` appears
# here. `test_runtime_resources.py` reads the scripts and enforces it.
MIGRATION_IMPORTS: tuple[str, ...] = (
    "logging.config",
    "collections.abc",
    "sqlalchemy",
    "alembic",
    "technowb",
    "technowb.paths",
    "technowb.adapters.db.models",
    "technowb.adapters.db.types",
)

HIDDEN_IMPORTS: tuple[str, ...] = ("technowb.ui.main_window", *MIGRATION_IMPORTS)

# Qt modules and heavy packages we never reach. PySide6-Essentials already
# omits the largest offenders; this trims what remains.
EXCLUDED_MODULES = (
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.QtMultimedia",
    "PySide6.QtTest",
    "PySide6.Qt3DCore",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    # Interactive and build tooling with no place in a shipped cabin app
    "tkinter",
    "unittest",
    "doctest",
    "pydoc",
    "pdb",
    "setuptools",
    "pip",
    "pytest",
    "mypy",
    "ruff",
    # Banned outright (TECH-STACK.md 3.3, defects D5 and D7)
    "pandas",
    # Declared for the Tally export, which is out of v1.0 scope, and imported
    # by nothing. PyInstaller bundled it anyway -- 7 MB of a library the
    # application cannot reach. It comes out of this list the day an adapter
    # imports it for real, at which point it also moves into
    # REQUIRED_DEPENDENCIES.
    "lxml",
)


def cython_modules() -> tuple[Path, ...]:
    """Modules compiled to native code rather than shipped as bytecode.

    PyInstaller stores pure-Python modules as bytecode, which can be
    extracted and decompiled. That is acceptable for the business logic --
    weighbridge arithmetic is not the valuable IP -- but NOT for the licence
    gate, which is the entire anti-piracy model (FR-1501).

    Compiling just these with Cython puts the RSA verification and the
    hardware fingerprint in machine code, so defeating them requires binary
    patching rather than a decompiler and a text editor.

    Be clear-eyed: a determined attacker defeats any client-side check. The
    realistic threat here is a customer copying the install folder to a
    second weighbridge, and HWID binding plus a native check handles that.

    Populated in phase 10, when the licensing module lands.
    """
    candidates = (
        ROOT / "src" / "technowb" / "adapters" / "licence.py",
        ROOT / "src" / "technowb" / "adapters" / "hwid.py",
    )
    return tuple(p for p in candidates if p.exists())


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


def compile_native_modules() -> None:
    """Cython-compile the licence-critical modules in place."""
    modules = cython_modules()
    if not modules:
        print("\n--- Native modules\n  none yet (licence module arrives in phase 10)")
        return

    print(f"\n--- Native modules ({len(modules)})")
    for module in modules:
        _run(
            [sys.executable, "-m", "cython", "-3", str(module)],
            description=f"Cython {module.name}",
        )
    print("  ok")


# Read-only files the application loads at RUNTIME. PyInstaller follows
# imports; these are data, so it cannot discover them and will not ship them
# unless told.
#
# Defect D31, and the reason this table exists at all: `open_context` runs
# `alembic upgrade head` on every start. Without the migration scripts a
# packaged build starts, raises `CommandError: Path doesn't exist`, logs it
# and exits -- no window, no crash dialog, nothing in Event Viewer. `--check`
# passes throughout, because `import alembic` succeeds and `--check` returns
# before the database is opened. It shipped, was installed, and presented as
# "the exe does nothing".
#
# (source relative to the repository root, destination inside the bundle)
DATA_FILES: tuple[tuple[str, str], ...] = (
    ("alembic.ini", "."),
    ("migrations", "migrations"),
)

# Paths that must exist inside `_internal` once the above have been shipped.
# Asserted after packaging, because an `--add-data` typo is silent: the build
# succeeds and the application fails at the customer.
REQUIRED_BUNDLED_DATA: tuple[str, ...] = (
    "alembic.ini",
    "migrations/env.py",
    "migrations/versions",
)


def _verify_bundled_data(output_dir: Path) -> None:
    """Fail the build if a runtime data file did not make it into the bundle."""
    internal = output_dir / "_internal"
    missing = [relative for relative in REQUIRED_BUNDLED_DATA if not (internal / relative).exists()]
    if missing:
        sys.exit(
            "FAILED: runtime data missing from the bundle: "
            + ", ".join(missing)
            + f"\n  expected under {internal}"
            + "\n  This is defect D31. The build would start and exit silently."
        )

    revisions = sorted((internal / "migrations" / "versions").glob("*.py"))
    if not revisions:
        sys.exit(
            f"FAILED: no migration scripts in {internal / 'migrations' / 'versions'}."
            "\n  `alembic upgrade head` would find an empty scripts folder."
        )
    print(f"  runtime data ok ({len(revisions)} migration script(s) bundled)")


def package(version: str) -> Path:
    output_dir = DIST / "technowb"
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",  # not --onefile: faster start, and the installer wants a tree
        "--windowed",
        "--name=technowb",
        f"--distpath={DIST}",
        f"--workpath={BUILD}",
        f"--specpath={BUILD}",
        "--paths=src",
    ]
    command += [f"--hidden-import={module}" for module in HIDDEN_IMPORTS]
    command += [f"--exclude-module={module}" for module in EXCLUDED_MODULES]
    command += [
        f"--add-data={ROOT / source}{os.pathsep}{destination}" for source, destination in DATA_FILES
    ]

    icon = ROOT / "src" / "technowb" / "resources" / "technowb.ico"
    if icon.exists():
        command.append(f"--icon={icon}")
    else:
        print(f"NOTE: no icon at {icon} -- shipping without one for now")

    command.append(str(ENTRY))
    _run(command, description=f"PyInstaller package (technowb {version})")

    if not (output_dir / "technowb.exe").exists():
        sys.exit(f"FAILED: no executable produced at {output_dir / 'technowb.exe'}")
    _verify_bundled_data(output_dir)
    return output_dir


# Files PyInstaller bundles that this application provably never loads.
#
# Each entry must be justified, and `verify_packaged_build` is the safety
# net: if a removal breaks the application, the packaged build fails its own
# dependency check and the build fails with it.
#
# Do NOT prune the two OpenSSL DLLs (libcrypto-3.dll and libcrypto-3-x64.dll,
# ~10 MB combined). They have different hashes, so they are genuinely
# different builds serving different consumers, and SSL is required for SMTP
# ticket delivery (FR-1017). Saving 5 MB is not worth breaking email.
PRUNE_PATHS: tuple[tuple[str, str], ...] = (
    (
        "_internal/PySide6/opengl32sw.dll",
        "Qt software OpenGL fallback, 19.7 MB / 21% of the bundle. Qt Widgets "
        "paints through the raster engine and never loads it; only QtQuick and "
        "QOpenGLWidget would. Nuitka excluded it automatically.",
    ),
    (
        "_internal/PIL/_avif.*.pyd",
        "Pillow's AVIF codec, 7.5 MB. This application writes JPEG and reads "
        "JPEG and PNG; no weighbridge camera produces AVIF and no printer "
        "takes it. Safe to remove because Pillow's `Image.init()` imports "
        "each format plugin inside its own try/except ImportError -- a "
        "missing codec disables that format and nothing else.",
    ),
)


def prune_bundle(bundle: Path) -> None:
    """Remove bundled files the application never loads."""
    print("\n--- Prune")
    reclaimed = 0.0
    for relative, reason in PRUNE_PATHS:
        # A glob, because extension filenames carry the interpreter version
        # (`_avif.cp313-win_amd64.pyd`). A literal path would silently stop
        # matching on the next Python upgrade and quietly hand back the
        # megabytes it was removing.
        targets = sorted(bundle.glob(relative)) if "*" in relative else [bundle / relative]
        present = [path for path in targets if path.exists()]
        if not present:
            print(f"  skip  {relative} (not present)")
            continue
        for target in present:
            size_mb = target.stat().st_size / (1024 * 1024)
            target.unlink()
            reclaimed += size_mb
            print(f"  removed {size_mb:6.1f} MB  {target.relative_to(bundle)}")
        print(f"          {reason}")
    print(f"\n  reclaimed {reclaimed:.1f} MB")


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

    Licence texts contain characters the Windows console codec cannot encode,
    and pip-licenses dies with UnicodeEncodeError rather than degrading.
    Force UTF-8 explicitly rather than depending on the ambient environment.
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

    Only [project.dependencies] and what they pull in reach a customer's
    install. Dev and build tooling must not be judged by the same licence
    rule: PyInstaller itself is GPL-2.0, permitted for proprietary bundling
    by its own written exception, and judging it as shipped code would block
    every build.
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
            # Skip optional extras -- not installed unless asked for.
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
       separately -- a question about our toolchain, not about what we
       distribute. See docs/TECH-STACK.md section 9.
    """
    print("\n--- Third-party notices")

    manifest = json.loads(_pip_licenses("--format=json", "--with-urls"))
    shipped = _runtime_package_names()

    def is_copyleft(declared: str) -> bool:
        upper = declared.upper()
        if any(allowed in upper for allowed in COPYLEFT_ALLOWED):
            return False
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
        print("\n  copyleft in BUILD TOOLING (not distributed):")
        for line in tooling_notes:
            print(f"    {line}")
        print("    PyInstaller's GPL carries a written exception permitting")
        print("    proprietary bundling -- see docs/TECH-STACK.md section 9.")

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
            "Add them to HIDDEN_IMPORTS in this script. PyInstaller follows ordinary "
            "imports itself; anything reached dynamically must be declared."
        )
    _check_startup(executable, env)
    print("ok")


def _check_startup(executable: Path, env: dict[str, str]) -> None:
    """Run the packaged build's whole start-up sequence, short of the window.

    `--check` proves each dependency imports. It returns before the database
    is opened, so it passed on a build that could not start at all: the
    migration scripts were not bundled, `alembic upgrade head` raised, and
    the application exited in 1.5 seconds with no window, no crash dialog and
    nothing in Event Viewer (defect D31). It was installed on a second
    machine before anyone found out.

    Fixing that revealed the same shape one line deeper -- `env.py` imports
    `logging.config`, which PyInstaller never collected because the scripts
    ship as data and data is not analysed. Two failures, one build, both
    invisible to every gate that existed.

    This closes the class: the build now performs the start-up the customer
    performs. Against a throwaway data root, so it neither reads nor touches
    anything real on the build machine.
    """
    print("\n--- Start-up (database and schema migrations)")
    with tempfile.TemporaryDirectory(prefix="technowb-startup-") as scratch:
        result = subprocess.run(
            [str(executable), "--self-test", "--data-root", scratch],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
            timeout=180,
        )
    if result.stdout.strip():
        print("  " + result.stdout.strip().replace("\n", "\n  "))
    if result.returncode != 0:
        sys.exit(
            "\nFAILED: the packaged build cannot start (defect D31).\n"
            f"{result.stderr.strip()}\n\n"
            "Usually a file the application reads at runtime that the build does "
            "not ship (DATA_FILES), or a module imported by one of those files "
            "that PyInstaller could not see (MIGRATION_IMPORTS). Do not ship this "
            "build: it installs cleanly and then does nothing."
        )


def _find_iscc() -> str | None:
    """Locate the Inno Setup compiler.

    PATH first, then the usual install directories. Inno Setup does **not**
    add itself to PATH, so a machine with it correctly installed would
    otherwise report it missing -- `sign.py` already learned this for
    signtool, and the same fix belongs here.
    """
    found = shutil.which("iscc") or shutil.which("ISCC")
    if found:
        return found
    roots = [
        Path(r"C:\Program Files (x86)"),
        Path(r"C:\Program Files"),
    ]
    # A winget install lands here, per-user, not under Program Files -- which
    # is the configuration this project is actually built on.
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "Programs")
    for root in roots:
        for name in ("Inno Setup 6", "Inno Setup 5"):
            candidate = root / name / "ISCC.exe"
            if candidate.exists():
                return str(candidate)
    return None


def build_installer(version: str) -> None:
    iscc = _find_iscc()
    if not iscc:
        sys.exit(
            "\nFAILED: Inno Setup (ISCC.exe) was not found, so no installer was built.\n"
            "  Install it with:  winget install -e --id JRSoftware.InnoSetup\n"
            "  or from https://jrsoftware.org/isdl.php\n"
            "\n"
            "  A hard failure rather than a skip: --installer was asked for, and a "
            "bundle on its own is not a release. A silent skip is how a release goes "
            "out with last month's installer sitting beside this month's bundle."
        )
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

    compile_native_modules()
    bundle = package(version)
    prune_bundle(bundle)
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
