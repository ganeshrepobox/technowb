"""Serial frame extraction and weight parsing.

Ported from the predecessor's ``weight_reader.py``, which is on the keep-list
(AS-IS §A10, K1 and K2). It is genuinely good engineering: four framing modes
tried in order, so the product works across indicator brands without per-brand
configuration. Do not replace it with a brand-specific parser.

This module is **pure** -- it takes bytes and a timestamp and returns frames.
No serial port, no thread, no clock of its own. That is what makes every
framing rule testable without hardware, which the predecessor's version was
not.

Framing modes, in the order they are tried:

1. **STX/ETX** -- ``\\x02 ... \\x03``. If STX has arrived but ETX has not,
   leading junk is discarded and it waits for the rest.
2. **CR / LF / CRLF** -- the frame ends at the first terminator.
3. **Unframed burst** -- indicators that send bare ASCII with no terminator
   at all. The buffer is treated as one message once the line has been quiet
   for 25 ms. This exists specifically so ``1234`` is not read as four
   separate weights of 1, 2, 3 and 4. It is NOT stability detection; that is
   ``core.stability``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "BUFFER_LIMIT",
    "BUFFER_RETAIN",
    "BURST_QUIET_SECONDS",
    "FrameExtractor",
    "IndicatorStability",
    "ParsedWeight",
    "parse_frame",
]

# A weight may be spread across several reads; this is how long the line must
# be quiet before an unterminated buffer is treated as a complete message.
BURST_QUIET_SECONDS = 0.025

# Overflow guard. A misconfigured baud rate produces endless garbage, and an
# unbounded buffer would grow until the process died.
BUFFER_LIMIT = 500
BUFFER_RETAIN = 200

_NUMERIC = re.compile(rb"[-+]?\d+(?:\.\d+)?")
_STX = 0x02
_ETX = 0x03


class IndicatorStability(StrEnum):
    """The indicator's own stable/unstable flag -- FR-506.

    Many indicators prefix each reading with ``ST`` (stable) or ``US``
    (unstable). The predecessor's regex skipped the letters and threw this
    away. Where present it is authoritative: the indicator knows whether its
    own load cells have settled better than we can infer from the numbers.
    """

    STABLE = "STABLE"
    UNSTABLE = "UNSTABLE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class ParsedWeight:
    """One reading extracted from a frame."""

    kilograms: float
    stability: IndicatorStability
    raw: str


def _stability_of(text: str) -> IndicatorStability:
    """Read the status word, if the indicator sends one.

    Matched on word boundaries so a material code containing those letters --
    ``DUST`` ends in ST -- is not mistaken for a status flag.
    """
    upper = text.upper()
    if re.search(r"\bST\b", upper):
        return IndicatorStability.STABLE
    if re.search(r"\bUS\b", upper):
        return IndicatorStability.UNSTABLE
    return IndicatorStability.UNKNOWN


def parse_frame(
    frame: bytes,
    *,
    minimum_kg: float = 0.0,
    maximum_kg: float = 200_000.0,
) -> ParsedWeight | None:
    """Extract a weight from one complete frame, or ``None``.

    **The last numeric token in the frame wins** (K2). That one rule handles
    ``1234``, ``1234 kg``, ``ST,GS,1234KG``, ``+1234``, ``-20`` and
    ``1234.5`` without knowing anything about the indicator's protocol.

    Out-of-range readings return ``None`` rather than raising: a garbled frame
    at the wrong baud rate is expected noise, not an error. The UI shows the
    last good value and the offline alarm (FR-522) covers a line that has gone
    quiet, so a dropped frame is never mistaken for a fresh reading.
    """
    if not frame:
        return None

    text = frame.decode("ascii", errors="ignore").strip()
    if not text:
        return None

    matches = _NUMERIC.findall(text.encode("ascii", errors="ignore"))
    if not matches:
        return None

    try:
        kilograms = float(matches[-1])
    except (TypeError, ValueError):  # pragma: no cover -- the regex forbids it
        return None

    if kilograms < minimum_kg or kilograms > maximum_kg:
        return None

    return ParsedWeight(kilograms=kilograms, stability=_stability_of(text), raw=text)


class FrameExtractor:
    """Accumulates bytes and hands back complete frames.

    Stateful but clock-free: the caller supplies the timestamp with each feed,
    which is what lets the 25 ms burst rule be tested deterministically.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._last_byte_at: float | None = None

    @property
    def buffered(self) -> bytes:
        """What is waiting for a terminator. For the diagnostics view."""
        return bytes(self._buffer)

    def reset(self) -> None:
        """Discard partial data.

        Called on disconnect and reconnect: half a frame from before a gap
        says nothing about the reading after it.
        """
        self._buffer.clear()
        self._last_byte_at = None

    def feed(self, data: bytes, *, at_seconds: float) -> list[bytes]:
        """Add received bytes and return any complete frames."""
        if data:
            self._buffer.extend(data)
            self._last_byte_at = at_seconds
            self._guard_overflow()
        return self._extract_framed()

    def flush_if_quiet(self, *, now: float) -> list[bytes]:
        """Return the buffer as one frame if the line has gone quiet.

        The unframed-burst fallback. Only applies when nothing in the buffer
        looks like a framed message -- an unterminated STX frame is still
        waiting for its ETX and must not be flushed as a burst.
        """
        if not self._buffer or self._last_byte_at is None:
            return []
        if (now - self._last_byte_at) < BURST_QUIET_SECONDS:
            return []
        if _STX in self._buffer:
            return []

        frame = bytes(self._buffer)
        self._buffer.clear()
        self._last_byte_at = None
        return [frame]

    def _guard_overflow(self) -> None:
        """FR-504: keep only the most recent bytes once the buffer is absurd."""
        if len(self._buffer) > BUFFER_LIMIT:
            del self._buffer[:-BUFFER_RETAIN]

    def _extract_framed(self) -> list[bytes]:
        frames: list[bytes] = []
        while self._buffer:
            stx_pos = self._buffer.find(_STX)
            if stx_pos >= 0:
                etx_pos = self._buffer.find(_ETX, stx_pos + 1)
                if etx_pos >= 0:
                    frames.append(bytes(self._buffer[stx_pos + 1 : etx_pos]))
                    del self._buffer[: etx_pos + 1]
                    continue
                # STX seen, ETX not yet. Drop anything before the STX and wait.
                if stx_pos > 0:
                    del self._buffer[:stx_pos]
                return frames

            cr_pos = self._buffer.find(b"\r")
            lf_pos = self._buffer.find(b"\n")
            positions = [p for p in (cr_pos, lf_pos) if p >= 0]
            if not positions:
                return frames

            end_pos = min(positions)
            frames.append(bytes(self._buffer[:end_pos]))
            del self._buffer[: end_pos + 1]
            # Consume any further terminators, which also skips the blank
            # frames a CRLF-plus-blank-line indicator produces.
            while self._buffer[:1] in (b"\r", b"\n"):
                del self._buffer[0]

        return frames
