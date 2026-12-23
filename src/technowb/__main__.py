"""Application entry point.

Order matters: paths before logging (the log file lives under the data root),
logging before anything that can fail (so the failure is recorded), and both
before Qt (so a Qt startup failure is diagnosable).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from technowb import __version__, paths


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="technowb", description="Weighbridge management software")
    parser.add_argument("--version", action="version", version=f"technowb {__version__}")
    parser.add_argument(
        "--data-root",
        type=Path,
        metavar="DIR",
        help="override the data directory (support and testing only)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify the environment and dependencies, print a report, and exit",
    )
    parser.add_argument("--verbose", action="store_true", help="debug logging to the console")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    if args.data_root is not None:
        paths.set_data_root(args.data_root)

    try:
        paths.ensure_data_tree()
    except OSError as exc:
        # Nothing is logged yet -- the log lives in the tree we just failed to
        # create -- so this must go to stderr.
        print(
            f"technowb: cannot create the data directory {paths.data_root()}: {exc}",
            file=sys.stderr,
        )
        return 2

    from technowb.logging_setup import setup_logging

    setup_logging(
        level=logging.DEBUG if args.verbose else logging.INFO,
        console=args.verbose or args.check,
    )
    log = logging.getLogger(__name__)
    log.info("technowb %s starting (data root: %s)", __version__, paths.data_root())

    if args.check:
        from technowb.ui.main_window import check_dependencies

        report = check_dependencies()
        print(f"technowb {__version__}")
        print(f"data root: {paths.data_root()}")
        print("\n".join(report))
        failed = [line for line in report if "FAIL" in line]
        if failed:
            log.error("dependency check failed: %d missing", len(failed))
            return 1
        log.info("dependency check passed")
        return 0

    try:
        from technowb.ui.main_window import run

        return run()
    except Exception:
        # NFR-203: no unhandled exception reaches the user as a stack trace.
        # The real UI gets a dialog with a support reference; at phase 0,
        # record it properly and fail cleanly.
        log.exception("unhandled exception during startup")
        print(
            f"technowb failed to start. See the log at {paths.logs_dir() / 'technowb.log'}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
