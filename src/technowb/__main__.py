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
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run the whole start-up sequence except the window -- data "
        "directories, database, schema migrations -- then exit",
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="run against a simulated weight indicator (FR-527) -- for demos and "
        "development with no hardware attached. Readings are flagged as simulated.",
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
        console=args.verbose or args.check or args.self_test,
    )
    log = logging.getLogger(__name__)
    log.info("technowb %s starting (data root: %s)", __version__, paths.data_root())

    if args.check:
        # From `technowb.diagnostics`, not from the window: a build whose
        # Qt is broken is exactly when this report is wanted, and
        # importing the window to produce it would crash instead.
        from technowb.diagnostics import check_dependencies

        report, missing_required = check_dependencies()
        origin = "packaged" if paths.is_frozen() else "source"
        print(f"technowb {__version__}  ({origin})")
        print(f"data root: {paths.data_root()}")
        print("\n".join(report))
        if missing_required:
            log.error("dependency check failed: %d required missing", missing_required)
            print(f"\nFAILED: {missing_required} required dependencies missing from this build.")
            return 1
        log.info("dependency check passed")
        print("\nok -- all required dependencies present")
        return 0

    if args.self_test:
        # Everything a real start does except showing a window: create the
        # data tree, open the database, run `alembic upgrade head`, close.
        #
        # `--check` cannot see this. It verifies that each dependency
        # *imports*, and returns before the database is touched -- so it
        # passed on a build whose migration scripts were not shipped at all,
        # and the application exited silently at every customer (defect D31).
        # Anything the window itself needs is still not covered; this is the
        # start-up sequence, not a substitute for opening the application.
        from technowb.app_context import open_context

        try:
            with open_context() as context:
                tables = len(context.engine.dialect.get_table_names(context.db.connection()))
        except Exception:
            log.exception("self-test failed")
            print(
                "\nFAILED: start-up failed before the window. "
                f"See {paths.logs_dir() / 'technowb.log'}",
                file=sys.stderr,
            )
            return 1
        print(f"\nok -- start-up completed: database opened, schema at head, {tables} tables")
        return 0

    try:
        from technowb.ui.main_window import run

        if args.simulate:
            log.warning("running with a SIMULATED indicator -- not for real weighments")
        return run(simulated=args.simulate)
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
