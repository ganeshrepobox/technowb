"""The diagnostics bundle -- NFR-700.

One file the customer can email to support, containing what is needed to
diagnose a fault remotely and nothing that should not leave the site.

The shape of this is decided by how support actually happens: a cabin PC in
an industrial yard, an operator on the phone, and a fault that only appears
under load. Asking that operator to find a log file, decide which of five
rotations matters, and describe their printer settings does not work. Asking
them to click one menu item does.

**What it deliberately does not contain.** Not the database -- that is a
backup, it is large, and it carries every customer's trading history. Not
the photographs, for the same reasons. Not any secret: the settings come
from ``SettingsService.export``, which replaces secrets with a marker
(defect D14 was cleartext passwords, and an archive that carries the camera
password out of the building is that defect by another route).

What it does contain is stated in the bundle itself, in plain English, so
the customer can see what they are sending before they send it.
"""

from __future__ import annotations

import logging
import platform
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from technowb.diagnostics import environment_report
from technowb.services.audit import AuditEvent, AuditTrail
from technowb.services.auth import Session
from technowb.services.settings_service import SettingsService

__all__ = ["DiagnosticsBundle", "DiagnosticsError", "DiagnosticsService"]

log = logging.getLogger(__name__)

#: Per log file. The current log is what matters; a 200 MB rotation from a
#: fault three months ago makes the bundle un-emailable, which defeats it.
#: The *tail* is kept, not the head -- the fault is at the end.
MAX_LOG_BYTES = 2 * 1024 * 1024

#: Enough audit history to see what was changed before a fault appeared,
#: without turning the bundle into an export of the business.
AUDIT_TAIL_ROWS = 200

_README = """technowb diagnostics bundle
===========================

Taken {taken:%d-%m-%Y %H:%M} on {machine}, by {user}.

Send this file to support. It describes the installation and what it has
been doing; support cannot fix a fault they cannot see.

WHAT IS IN HERE
  report.txt        the version, the paths, the dependency check, the
                    hardware settings, and the state of the database,
                    backups, cameras and printers
  settings.txt      every setting that has been changed from its default
  audit-tail.txt    the last {audit_rows} entries of the audit trail
  logs/             the application logs (the most recent {log_mb:.0f} MB of each)

WHAT IS DELIBERATELY NOT IN HERE
  - The database. It holds every ticket and every party you have traded
    with. If support needs it they will ask, and the Backups screen is how
    you would send it.
  - The weighment photographs, for the same reason.
  - Your passwords. Every stored password and camera credential is replaced
    with a marker in settings.txt, not included.

You can open this file with Windows Explorer and read any of it before you
send it.
"""


class DiagnosticsError(Exception):
    """The bundle could not be written."""


@dataclass(frozen=True, slots=True)
class DiagnosticsBundle:
    """A written bundle, and enough about it to tell the operator."""

    path: Path
    size_kb: float
    contents: tuple[str, ...]

    @property
    def description(self) -> str:
        return f"{self.path.name} ({self.size_kb:.0f} KB, {len(self.contents)} files)"


@dataclass
class DiagnosticsService:
    """Collects the bundle. Knows nothing about Qt."""

    audit: AuditTrail
    settings: SettingsService
    logs_dir: Path
    output_dir: Path
    #: Supplied by the composition root, because each needs a database
    #: session or the live hardware and this service must hold neither.
    describe_system: Callable[[], Sequence[str]]
    describe_audit: Callable[[int], Sequence[str]]
    clock: Callable[[], datetime] = field(default=datetime.now)
    max_log_bytes: int = MAX_LOG_BYTES
    audit_tail_rows: int = AUDIT_TAIL_ROWS

    def create(self, session: Session | None = None) -> DiagnosticsBundle:
        """Write the bundle and return where it went.

        Raises ``DiagnosticsError`` if it cannot be written at all. Anything
        that merely could not be *collected* is recorded inside the bundle
        as a line saying so -- a missing log file must not cost support the
        rest of the report.
        """
        taken = self.clock()
        target = self.output_dir / f"technowb-diagnostics-{taken:%Y%m%d-%H%M%S}.zip"
        contents: list[str] = []

        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
                self._write(archive, "README.txt", self._readme(taken, session), contents)
                self._write(archive, "report.txt", self._report(taken), contents)
                self._write(archive, "settings.txt", self._settings(), contents)
                self._write(archive, "audit-tail.txt", self._audit_tail(), contents)
                self._add_logs(archive, contents)
        except OSError as exc:
            raise DiagnosticsError(
                f"The diagnostics bundle could not be written to {self.output_dir} "
                f"({exc.strerror or exc})."
            ) from exc

        bundle = DiagnosticsBundle(
            path=target,
            size_kb=target.stat().st_size / 1024,
            contents=tuple(contents),
        )
        if session is not None:
            try:
                self.audit.record(
                    session,
                    AuditEvent.DIAGNOSTICS_EXPORTED,
                    f"Diagnostics bundle written: {bundle.description}",
                    entity_type="diagnostics",
                    entity_id=target.name,
                )
            except Exception:
                # The bundle exists and is the point; an audit failure must
                # not make the operator think it does not.
                log.exception("could not audit the diagnostics bundle")
        log.info("diagnostics bundle written: %s", target)
        return bundle

    # -------------------------------------------------------- sections

    def _readme(self, taken: datetime, session: Session | None) -> str:
        return _README.format(
            taken=taken,
            machine=platform.node() or "this machine",
            user=session.full_name if session else "a support session",
            audit_rows=self.audit_tail_rows,
            log_mb=self.max_log_bytes / (1024 * 1024),
        )

    def _report(self, taken: datetime) -> str:
        lines = [
            f"Collected {taken:%d-%m-%Y %H:%M:%S}",
            "",
            environment_report(),
            "",
        ]
        lines.extend(self._safely("the system summary", self.describe_system))
        return "\n".join(lines)

    def _settings(self) -> str:
        """FR-1304's export, which already redacts every secret."""

        def collect() -> list[str]:
            exported = self.settings.export()
            if not exported:
                return ["Every setting is at its default."]
            return [f"{key} = {value}" for key, value in sorted(exported.items())]

        lines = [
            "Settings changed from their defaults.",
            "Passwords and other secrets are shown as a marker, never their value.",
            "",
        ]
        lines.extend(self._safely("the settings", collect))
        return "\n".join(lines)

    def _audit_tail(self) -> str:
        def collect() -> list[str]:
            return list(self.describe_audit(self.audit_tail_rows)) or ["No audit entries."]

        lines = [f"The last {self.audit_tail_rows} audit entries, oldest first.", ""]
        lines.extend(self._safely("the audit trail", collect))
        return "\n".join(lines)

    def _add_logs(self, archive: zipfile.ZipFile, contents: list[str]) -> None:
        """The tail of every log file.

        The tail, not the head: a fault is at the end of the file, and the
        predecessor's log was 98.5% one repeated error (NFR-702, defect D1)
        -- so the beginning of a large log is the least useful part of it.
        """
        if not self.logs_dir.exists():
            self._write(
                archive, "logs/MISSING.txt", f"No log directory at {self.logs_dir}", contents
            )
            return

        files = sorted(path for path in self.logs_dir.glob("*.log*") if path.is_file())
        if not files:
            self._write(archive, "logs/EMPTY.txt", f"No log files in {self.logs_dir}", contents)
            return

        for path in files:
            name = f"logs/{path.name}"
            try:
                data = _tail_bytes(path, self.max_log_bytes)
            except OSError as exc:
                self._write(archive, f"{name}.unreadable.txt", f"{path}: {exc}", contents)
                continue
            archive.writestr(name, data)
            contents.append(name)

    # --------------------------------------------------------- helpers

    def _write(self, archive: zipfile.ZipFile, name: str, text: str, contents: list[str]) -> None:
        archive.writestr(name, text.encode("utf-8"))
        contents.append(name)

    def _safely(self, what: str, collect: Callable[[], Sequence[str]]) -> list[str]:
        """Collect one section, or say why it is missing.

        A diagnostics bundle that fails to be produced because one query
        failed is worse than useless: the fault being diagnosed is often
        exactly the thing that breaks the query.
        """
        try:
            return list(collect())
        except Exception as exc:
            log.exception("could not collect %s for the diagnostics bundle", what)
            return [f"[{what} could not be collected: {exc!r}]"]


def _tail_bytes(path: Path, limit: int) -> bytes:
    size = path.stat().st_size
    with path.open("rb") as handle:
        if size <= limit:
            return handle.read()
        handle.seek(size - limit)
        trimmed = handle.read()
    # Drop the partial first line, and say what was removed so nobody reads
    # the file as complete.
    _, _, remainder = trimmed.partition(b"\n")
    header = (
        f"[... {(size - limit) / (1024 * 1024):.1f} MB of older entries omitted; "
        f"this is the last {limit / (1024 * 1024):.0f} MB of a "
        f"{size / (1024 * 1024):.1f} MB file ...]\n"
    ).encode()
    return header + remainder
