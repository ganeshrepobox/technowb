"""Ticket numbering -- docs/REQUIREMENTS.md section 7."""

from __future__ import annotations

from datetime import date

import pytest

from technowb.core.numbering import (
    NumberingError,
    TicketNumberFormat,
    financial_year,
    financial_year_label,
)


class TestFinancialYear:
    """FR-701: configurable start month, April by default (OQ-4)."""

    @pytest.mark.parametrize(
        ("on", "expected"),
        [
            (date(2026, 4, 1), 2026),  # first day of the year
            (date(2026, 12, 23), 2026),
            (date(2027, 3, 31), 2026),  # last day still belongs to 2026-27
            (date(2027, 4, 1), 2027),  # next year begins
            (date(2026, 1, 15), 2025),  # January belongs to the prior year
        ],
    )
    def test_april_start(self, on: date, expected: int) -> None:
        assert financial_year(on) == expected

    def test_january_start_matches_the_calendar_year(self) -> None:
        assert financial_year(date(2026, 1, 15), start_month=1) == 2026
        assert financial_year(date(2026, 12, 23), start_month=1) == 2026

    def test_label_spans_two_years(self) -> None:
        assert financial_year_label(date(2026, 12, 23)) == "26-27"
        assert financial_year_label(date(2027, 3, 31)) == "26-27"
        assert financial_year_label(date(2027, 4, 1)) == "27-28"

    def test_january_start_label_does_not_pretend_to_span(self) -> None:
        assert financial_year_label(date(2026, 6, 1), start_month=1) == "26-26"

    def test_century_rollover(self) -> None:
        """2099-2100 must not produce a three-digit component."""
        assert financial_year_label(date(2099, 6, 1)) == "99-00"

    def test_invalid_start_month_is_rejected(self) -> None:
        with pytest.raises(NumberingError, match="must be 1-12"):
            financial_year(date(2026, 6, 1), start_month=13)


class TestFormatting:
    """FR-700."""

    def test_default_format(self) -> None:
        fmt = TicketNumberFormat(site_prefix="TSW")
        assert fmt.format(147, on=date(2026, 12, 23)) == "TSW/26-27/000147"

    def test_without_the_financial_year(self) -> None:
        """FR-701: a site wanting plain sequential numbers can have them."""
        fmt = TicketNumberFormat(site_prefix="TSW", include_financial_year=False)
        assert fmt.format(147, on=date(2026, 12, 23)) == "TSW/000147"

    def test_configurable_separator_and_width(self) -> None:
        fmt = TicketNumberFormat(site_prefix="WB01", separator="-", sequence_width=4)
        assert fmt.format(7, on=date(2026, 12, 23)) == "WB01-26-27-0007"

    def test_sequence_beyond_the_width_widens_rather_than_wrapping(self) -> None:
        """FR-704 makes uniqueness a hard constraint; wrapping would break it."""
        fmt = TicketNumberFormat(site_prefix="TSW", sequence_width=3)
        assert fmt.format(1234, on=date(2026, 12, 23)) == "TSW/26-27/1234"

    def test_sequence_below_one_is_rejected(self) -> None:
        fmt = TicketNumberFormat(site_prefix="TSW")
        with pytest.raises(NumberingError, match="1 or greater"):
            fmt.format(0, on=date(2026, 12, 23))


class TestConfigValidation:
    @pytest.mark.parametrize("prefix", ["T", "TOOLONGX", "tsw", "TS-W", ""])
    def test_bad_prefix_is_rejected(self, prefix: str) -> None:
        with pytest.raises(NumberingError, match="Site prefix"):
            TicketNumberFormat(site_prefix=prefix)

    def test_alphanumeric_separator_is_rejected(self) -> None:
        """It would make the number ambiguous to parse and to read aloud."""
        with pytest.raises(NumberingError, match="alphanumeric"):
            TicketNumberFormat(site_prefix="TSW", separator="X")

    def test_empty_separator_is_rejected(self) -> None:
        with pytest.raises(NumberingError, match="cannot be empty"):
            TicketNumberFormat(site_prefix="TSW", separator="")

    @pytest.mark.parametrize("width", [0, 13])
    def test_bad_width_is_rejected(self, width: int) -> None:
        with pytest.raises(NumberingError, match="Sequence width"):
            TicketNumberFormat(site_prefix="TSW", sequence_width=width)


class TestSeriesKey:
    """FR-700: the sequence resets at the start of each financial year."""

    def test_same_financial_year_shares_a_series(self) -> None:
        fmt = TicketNumberFormat(site_prefix="TSW")
        assert fmt.series_key(date(2026, 4, 1)) == fmt.series_key(date(2027, 3, 31))

    def test_next_financial_year_is_a_new_series(self) -> None:
        fmt = TicketNumberFormat(site_prefix="TSW")
        assert fmt.series_key(date(2027, 3, 31)) != fmt.series_key(date(2027, 4, 1))

    def test_without_the_year_component_there_is_one_perpetual_series(self) -> None:
        fmt = TicketNumberFormat(site_prefix="TSW", include_financial_year=False)
        assert fmt.series_key(date(2026, 4, 1)) == fmt.series_key(date(2030, 9, 9))


class TestParsing:
    """FR-707: the number-audit view needs to recover the sequence."""

    def test_round_trips(self) -> None:
        fmt = TicketNumberFormat(site_prefix="TSW")
        number = fmt.format(147, on=date(2026, 12, 23))
        assert fmt.parse_sequence(number) == 147

    def test_round_trips_without_the_year(self) -> None:
        fmt = TicketNumberFormat(site_prefix="TSW", include_financial_year=False)
        number = fmt.format(147, on=date(2026, 12, 23))
        assert fmt.parse_sequence(number) == 147

    def test_another_sites_number_is_rejected(self) -> None:
        fmt = TicketNumberFormat(site_prefix="TSW")
        with pytest.raises(NumberingError, match="not a ticket number for site"):
            fmt.parse_sequence("OTHER/26-27/000147")

    def test_legacy_bare_integer_is_rejected(self) -> None:
        """FR-708 keeps those as legacy_ticket_number, not in this format."""
        fmt = TicketNumberFormat(site_prefix="TSW")
        with pytest.raises(NumberingError):
            fmt.parse_sequence("147")
