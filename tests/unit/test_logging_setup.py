"""Rate-limited diagnostics logging -- NFR-702.

The predecessor's log was 98.5% one repeated error, which buried every other
event and made the log useless for support (defect D1). A persistent fault
must be visible once, then periodically with a suppression count -- not 1,533
times.
"""

from __future__ import annotations

import logging

from technowb.logging_setup import RateLimitFilter


def _record(message: str = "indicator offline", lineno: int = 10) -> logging.LogRecord:
    return logging.LogRecord(
        name="technowb.test",
        level=logging.ERROR,
        pathname="adapters/serial_indicator.py",
        lineno=lineno,
        msg=message,
        args=(),
        exc_info=None,
        func="read",
    )


def test_first_occurrence_always_passes() -> None:
    """A fault must be reported immediately, not held back."""
    assert RateLimitFilter(interval=60.0).filter(_record()) is True


def test_repeat_within_the_interval_is_suppressed() -> None:
    """NFR-702: this is what stops the 1,533-line log."""
    rate_limit = RateLimitFilter(interval=60.0)

    assert rate_limit.filter(_record()) is True
    for _ in range(100):
        assert rate_limit.filter(_record()) is False


def test_suppression_count_is_reported_on_the_next_emission() -> None:
    """Support must be able to see how often a fault actually fired.

    Uses an injected clock so the suppression window is exercised
    deterministically rather than by sleeping.
    """
    now = 0.0
    rate_limit = RateLimitFilter(interval=60.0, clock=lambda: now)

    assert rate_limit.filter(_record()) is True
    for _ in range(5):
        assert rate_limit.filter(_record()) is False

    now = 61.0
    later = _record()
    assert rate_limit.filter(later) is True
    assert "+5 suppressed" in str(later.msg)


def test_the_window_reopens_after_the_interval() -> None:
    """A fault that is still occurring must be reported again, periodically."""
    now = 0.0
    rate_limit = RateLimitFilter(interval=10.0, clock=lambda: now)

    assert rate_limit.filter(_record()) is True
    now = 5.0
    assert rate_limit.filter(_record()) is False
    now = 10.0
    assert rate_limit.filter(_record()) is True


def test_distinct_call_sites_are_limited_independently() -> None:
    """Rate limiting one fault must not hide a different one."""
    rate_limit = RateLimitFilter(interval=60.0)

    assert rate_limit.filter(_record("indicator offline", lineno=10)) is True
    assert rate_limit.filter(_record("camera offline", lineno=99)) is True


def test_setup_logging_is_idempotent(tmp_path: object) -> None:
    """Called from the entry point; a second call must not double every line."""
    from technowb import paths
    from technowb.logging_setup import setup_logging

    original = paths._data_root_override
    try:
        paths.set_data_root(tmp_path)  # type: ignore[arg-type]
        root = logging.getLogger()
        existing = list(root.handlers)
        try:
            setup_logging()
            after_first = len(root.handlers)
            setup_logging()
            assert len(root.handlers) == after_first
        finally:
            for handler in list(root.handlers):
                if handler not in existing:
                    handler.close()
                    root.removeHandler(handler)
    finally:
        paths._data_root_override = original
