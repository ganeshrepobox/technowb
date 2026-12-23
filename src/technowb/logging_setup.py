"""Diagnostics logging.

NFR-702 requires rate-limited logging. The predecessor's log was **98.5%
one repeated error** -- a watchdog restarting a serial reader every six
seconds, 1,533 times in a single file -- which buried every other event and
made the log useless for diagnosis (defect D1).

This is the *diagnostics* log: rotating, disposable, for support. It is not
the audit log. FR-1209's audit log is a database table and a permanent
business record; conflating the two loses one or the other.
"""

from __future__ import annotations

import logging
import logging.handlers
import time
from collections.abc import Callable
from typing import Final

from technowb import paths

_LOG_FORMAT: Final = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_MAX_BYTES: Final = 2 * 1024 * 1024
_BACKUP_COUNT: Final = 5


class RateLimitFilter(logging.Filter):
    """Collapse a message repeating faster than ``interval`` seconds.

    Keyed on module + line + level, so a genuine fault is still reported --
    once, then periodically with a count of what was suppressed. A persistent
    hardware fault should be visible in the log without drowning it.
    """

    def __init__(
        self,
        interval: float = 60.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``clock`` is injectable so the suppression window can be tested
        deterministically, without sleeping and without patching globals."""
        super().__init__()
        self._interval = interval
        self._clock = clock
        self._last_emitted: dict[tuple[str, int, int], float] = {}
        self._suppressed: dict[tuple[str, int, int], int] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        key = (record.module, record.lineno, record.levelno)
        now = self._clock()
        last = self._last_emitted.get(key)

        if last is None or (now - last) >= self._interval:
            suppressed = self._suppressed.pop(key, 0)
            if suppressed:
                record.msg = (
                    f"{record.msg} [+{suppressed} suppressed in the last {self._interval:.0f}s]"
                )
                record.args = ()
            self._last_emitted[key] = now
            return True

        self._suppressed[key] = self._suppressed.get(key, 0) + 1
        return False


def setup_logging(*, level: int = logging.INFO, console: bool = False) -> None:
    """Configure the root logger. Idempotent.

    Configured on the ROOT logger so every library's output is captured.
    The predecessor gave one module its own unconfigured logger, so every
    exception it raised -- including failed index writes -- went nowhere
    (defect D21, NFR-605).
    """
    root = logging.getLogger()
    if any(getattr(h, "_technowb", False) for h in root.handlers):
        return

    root.setLevel(level)
    formatter = logging.Formatter(_LOG_FORMAT)
    rate_limit = RateLimitFilter()

    paths.logs_dir().mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        paths.logs_dir() / "technowb.log",
        maxBytes=_MAX_BYTES,
        backupCount=_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(rate_limit)
    file_handler._technowb = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)

    if console:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(rate_limit)
        stream_handler._technowb = True  # type: ignore[attr-defined]
        root.addHandler(stream_handler)
