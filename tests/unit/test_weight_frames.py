"""Serial framing and weight parsing -- docs/REQUIREMENTS.md §5.2, §5.3.

The predecessor's framing is on the keep-list (AS-IS K1, K2) because it works
across indicator brands without per-brand configuration. These tests pin that
behaviour so a later "simplification" cannot quietly break a customer's
indicator -- and they run without any hardware, which the predecessor's
equivalent could not.
"""

from __future__ import annotations

import pytest

from technowb.core.weight_frames import (
    BUFFER_LIMIT,
    BUFFER_RETAIN,
    BURST_QUIET_SECONDS,
    FrameExtractor,
    IndicatorStability,
    parse_frame,
)


class TestParsing:
    """K2: the last numeric token in the frame wins."""

    @pytest.mark.parametrize(
        ("frame", "expected"),
        [
            (b"1234", 1234.0),
            (b"1234 kg", 1234.0),
            (b"1234KG", 1234.0),
            (b"ST,GS,1234KG", 1234.0),  # status word plus mode plus weight
            (b"+1234", 1234.0),
            (b"1234.5", 1234.5),
            (b"  1234  ", 1234.0),
            (b"GS 25400 kg", 25400.0),
        ],
    )
    def test_real_indicator_formats(self, frame: bytes, expected: float) -> None:
        parsed = parse_frame(frame)
        assert parsed is not None
        assert parsed.kilograms == expected

    def test_the_last_number_wins_not_the_first(self) -> None:
        """A protocol prefix often contains digits -- a channel number, a
        checksum. Taking the last token is what makes one rule cover every
        brand."""
        parsed = parse_frame(b"02,ST,GS,15400KG")
        assert parsed is not None
        assert parsed.kilograms == 15400.0

    @pytest.mark.parametrize("frame", [b"", b"   ", b"ST,GS,KG", b"no digits here"])
    def test_a_frame_with_no_weight_yields_nothing(self, frame: bytes) -> None:
        assert parse_frame(frame) is None

    def test_non_ascii_bytes_are_ignored_rather_than_raising(self) -> None:
        """A wrong baud rate produces high bytes; that is noise, not an error."""
        parsed = parse_frame(b"\xff\xfe1234\xff")
        assert parsed is not None
        assert parsed.kilograms == 1234.0


class TestRangeLimits:
    """FR-511. Out-of-range readings are discarded as noise, not raised."""

    def test_a_negative_weight_is_discarded(self) -> None:
        assert parse_frame(b"-20") is None

    def test_an_absurd_weight_is_discarded(self) -> None:
        assert parse_frame(b"250000") is None

    def test_the_bounds_are_inclusive(self) -> None:
        assert parse_frame(b"0") is not None
        assert parse_frame(b"200000") is not None

    def test_the_range_is_configurable(self) -> None:
        """A 60-tonne bridge should not accept a 150-tonne reading."""
        assert parse_frame(b"150000", maximum_kg=60_000) is None
        assert parse_frame(b"45000", maximum_kg=60_000) is not None


class TestStabilityStatusWord:
    """FR-506 -- which the predecessor threw away."""

    def test_st_means_stable(self) -> None:
        parsed = parse_frame(b"ST,GS,15400KG")
        assert parsed is not None
        assert parsed.stability is IndicatorStability.STABLE

    def test_us_means_unstable(self) -> None:
        parsed = parse_frame(b"US,GS,15400KG")
        assert parsed is not None
        assert parsed.stability is IndicatorStability.UNSTABLE

    def test_an_indicator_that_sends_no_status_is_unknown(self) -> None:
        parsed = parse_frame(b"15400")
        assert parsed is not None
        assert parsed.stability is IndicatorStability.UNKNOWN

    def test_a_word_merely_containing_st_is_not_a_status(self) -> None:
        """`DUST` ends in ST. Matching on word boundaries avoids reading a
        material code as a stability flag."""
        parsed = parse_frame(b"DUST 15400 KG")
        assert parsed is not None
        assert parsed.stability is IndicatorStability.UNKNOWN


class TestStxEtxFraming:
    """Mode 1."""

    def test_a_complete_frame_is_extracted(self) -> None:
        extractor = FrameExtractor()
        assert extractor.feed(b"\x0215400\x03", at_seconds=0.0) == [b"15400"]

    def test_several_frames_in_one_read(self) -> None:
        extractor = FrameExtractor()
        frames = extractor.feed(b"\x0210000\x03\x0215400\x03", at_seconds=0.0)
        assert frames == [b"10000", b"15400"]

    def test_a_frame_split_across_reads_is_assembled(self) -> None:
        extractor = FrameExtractor()
        assert extractor.feed(b"\x02154", at_seconds=0.0) == []
        assert extractor.feed(b"00\x03", at_seconds=0.1) == [b"15400"]

    def test_junk_before_the_stx_is_discarded(self) -> None:
        extractor = FrameExtractor()
        assert extractor.feed(b"garbage\x0215400\x03", at_seconds=0.0) == [b"15400"]

    def test_an_unterminated_frame_is_never_flushed_as_a_burst(self) -> None:
        """A half-received STX frame is waiting for its ETX. Flushing it as an
        unframed burst would report a truncated weight as a real one."""
        extractor = FrameExtractor()
        extractor.feed(b"\x02154", at_seconds=0.0)
        assert extractor.flush_if_quiet(now=10.0) == []


class TestTerminatorFraming:
    """Mode 2."""

    @pytest.mark.parametrize("terminator", [b"\r", b"\n", b"\r\n"])
    def test_each_terminator_style(self, terminator: bytes) -> None:
        extractor = FrameExtractor()
        assert extractor.feed(b"15400" + terminator, at_seconds=0.0) == [b"15400"]

    def test_crlf_does_not_produce_an_empty_second_frame(self) -> None:
        extractor = FrameExtractor()
        frames = extractor.feed(b"10000\r\n15400\r\n", at_seconds=0.0)
        assert frames == [b"10000", b"15400"]

    def test_a_continuous_stream(self) -> None:
        """What a continuous-transmit indicator actually sends."""
        extractor = FrameExtractor()
        stream = b"\r\n".join([b"ST,GS,10000KG"] * 3) + b"\r\n"
        assert len(extractor.feed(stream, at_seconds=0.0)) == 3


class TestUnframedBurst:
    """Mode 3 -- the fallback that stops 1234 becoming 1, 2, 3, 4."""

    def test_nothing_is_emitted_while_bytes_are_still_arriving(self) -> None:
        extractor = FrameExtractor()
        extractor.feed(b"15400", at_seconds=0.0)
        assert extractor.flush_if_quiet(now=0.0 + BURST_QUIET_SECONDS / 2) == []

    def test_the_buffer_becomes_a_frame_once_the_line_is_quiet(self) -> None:
        extractor = FrameExtractor()
        extractor.feed(b"15400", at_seconds=0.0)
        assert extractor.flush_if_quiet(now=0.0 + BURST_QUIET_SECONDS) == [b"15400"]

    def test_digits_arriving_byte_by_byte_form_one_weight(self) -> None:
        """The exact failure this mode exists to prevent."""
        extractor = FrameExtractor()
        for index, digit in enumerate(b"15400"):
            assert extractor.feed(bytes([digit]), at_seconds=index * 0.001) == []
        assert extractor.flush_if_quiet(now=0.1) == [b"15400"]

    def test_an_empty_buffer_flushes_nothing(self) -> None:
        assert FrameExtractor().flush_if_quiet(now=10.0) == []


class TestOverflowGuard:
    """FR-504: a misconfigured baud rate must not grow the buffer forever."""

    def test_the_buffer_is_trimmed_to_the_retain_size(self) -> None:
        extractor = FrameExtractor()
        extractor.feed(b"x" * (BUFFER_LIMIT * 2), at_seconds=0.0)
        assert len(extractor.buffered) == BUFFER_RETAIN

    def test_the_most_recent_bytes_are_the_ones_kept(self) -> None:
        """Keeping the oldest would mean never recovering once the line
        settles."""
        extractor = FrameExtractor()
        extractor.feed(b"a" * BUFFER_LIMIT + b"b" * 50, at_seconds=0.0)
        assert extractor.buffered.endswith(b"b" * 50)


class TestReset:
    def test_reset_discards_partial_data(self) -> None:
        """Half a frame from before a disconnect says nothing about the
        reading after it."""
        extractor = FrameExtractor()
        extractor.feed(b"\x02154", at_seconds=0.0)
        extractor.reset()
        assert extractor.buffered == b""
        assert extractor.feed(b"\x0215400\x03", at_seconds=1.0) == [b"15400"]
