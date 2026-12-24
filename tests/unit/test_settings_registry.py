"""The settings registry -- docs/REQUIREMENTS.md §13, FR-1302.

The registry is the single statement of what a setting is and what it
defaults to. These tests hold it to that: every declared default must itself
be a legal value, every bounded setting must accept its own default, and
every secret must be marked so the redaction paths can find it.

A default that fails its own validation is the specific failure mode worth
guarding. It would pass every feature test -- the setting is never touched --
and then raise on the one site that pressed Reset.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from technowb.core.settings_registry import (
    SettingError,
    SettingGroup,
    SettingKind,
    SettingSpec,
    defaults,
    format_value,
    group_specs,
    parse_value,
    secret_keys,
    spec_for,
    specs,
)

ALL_SPECS = specs()


def test_the_registry_is_not_empty() -> None:
    assert len(ALL_SPECS) > 50


def test_keys_are_unique() -> None:
    keys = [spec.key for spec in ALL_SPECS]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.key)
def test_every_default_is_a_legal_value(spec: SettingSpec) -> None:
    """FR-1302. A default that cannot be parsed is a Reset button that fails."""
    parse_value(spec.key, spec.default)


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.key)
def test_every_key_is_dotted_and_lowercase(spec: SettingSpec) -> None:
    """``group.name``. Consistent keys keep the export readable (FR-1304)."""
    assert spec.key == spec.key.lower()
    assert spec.key.count(".") >= 1
    assert " " not in spec.key


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.key)
def test_every_setting_has_a_label(spec: SettingSpec) -> None:
    """The dialog is generated from the registry, so a blank label is a
    blank row in Settings."""
    assert spec.label.strip()


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.key)
def test_choices_are_declared_exactly_where_they_are_needed(spec: SettingSpec) -> None:
    if spec.kind is SettingKind.CHOICE:
        assert spec.choices, f"{spec.key} is a choice with no options"
        assert spec.default in spec.choices
    else:
        assert not spec.choices, f"{spec.key} declares choices but is not a choice"


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.key)
def test_bounds_are_declared_only_on_numbers(spec: SettingSpec) -> None:
    numeric = spec.kind in (SettingKind.INTEGER, SettingKind.DECIMAL)
    if not numeric:
        assert (
            spec.minimum is None and spec.maximum is None
        ), f"{spec.key} is bounded but not numeric"


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.key)
def test_bounds_are_the_right_way_round(spec: SettingSpec) -> None:
    if spec.minimum is not None and spec.maximum is not None:
        assert spec.minimum <= spec.maximum


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.key)
def test_secrets_default_to_empty(spec: SettingSpec) -> None:
    """A shipped default password is the defect, not the convenience.

    The predecessor's documented default credentials are precisely why D15
    mattered; a registry that shipped one would reintroduce the hazard from
    the other end.
    """
    if spec.secret:
        assert spec.default == ""


def test_every_group_has_settings() -> None:
    """A tab with nothing in it means a group was renamed and the specs
    were not moved with it."""
    for group in SettingGroup:
        assert group_specs(group), f"{group.value} has no settings"


def test_group_membership_is_a_partition() -> None:
    covered = [spec.key for group in SettingGroup for spec in group_specs(group)]
    assert sorted(covered) == sorted(spec.key for spec in ALL_SPECS)


def test_defaults_covers_every_key() -> None:
    assert set(defaults()) == {spec.key for spec in ALL_SPECS}


def test_the_known_secrets_are_marked() -> None:
    """FR-1301 names these explicitly: the SMTP password and the camera
    passwords are what D14 exposed."""
    assert secret_keys() >= {
        "email.password",
        "cameras.one.password",
        "cameras.two.password",
    }


def test_nothing_unexpected_is_marked_secret() -> None:
    """Marking an ordinary setting secret would hide it from the diagnostics
    bundle and from the export a support engineer relies on."""
    for key in secret_keys():
        assert key.endswith("password")


# ------------------------------------------------------------- lookups


def test_an_unknown_key_raises() -> None:
    """A typo must fail loudly rather than read as an empty string forever."""
    with pytest.raises(KeyError, match="Unknown setting key"):
        spec_for("company.nmae")


def test_parsing_an_unknown_key_raises() -> None:
    with pytest.raises(KeyError):
        parse_value("not.a.key", "1")


# ------------------------------------------------------------- parsing


@pytest.mark.parametrize("raw", ["true", "TRUE", "1", "yes", "on", "  true  "])
def test_truthy_spellings(raw: str) -> None:
    assert parse_value("cameras.enabled", raw) is True


@pytest.mark.parametrize("raw", ["false", "0", "no", "off", ""])
def test_falsy_spellings(raw: str) -> None:
    assert parse_value("cameras.enabled", raw) is False


def test_a_nonsense_boolean_is_refused() -> None:
    with pytest.raises(SettingError, match="yes/no"):
        parse_value("cameras.enabled", "maybe")


def test_integers_are_parsed_as_integers() -> None:
    value = parse_value("weighbridge.capacity_kg", "60000")
    assert value == 60000
    assert isinstance(value, int)


def test_a_non_numeric_integer_is_refused() -> None:
    with pytest.raises(SettingError, match="whole number"):
        parse_value("weighbridge.capacity_kg", "sixty thousand")


def test_a_decimal_setting_stays_decimal() -> None:
    """Never a float. FR-1603 applies to the charge bounds as much as to a
    ticket total."""
    value = parse_value("charges.gst_rate_percent", "18.00")
    assert isinstance(value, Decimal)
    assert value == Decimal("18.00")


def test_a_value_below_the_minimum_is_refused() -> None:
    with pytest.raises(SettingError, match="below the minimum"):
        parse_value("indicator.stability_tolerance_kg", "1")


def test_a_value_above_the_maximum_is_refused() -> None:
    with pytest.raises(SettingError, match="above the maximum"):
        parse_value("indicator.stability_tolerance_kg", "9999")


def test_a_value_outside_the_choices_is_refused() -> None:
    with pytest.raises(SettingError, match="is not one of"):
        parse_value("indicator.baud", "7200")


def test_stability_bounds_match_the_stability_engine() -> None:
    """The dialog must not accept a tolerance the gate will reject.

    ``core.stability.StabilityConfig`` validates 5-200 kg and 0.5-10 s; a
    registry that allowed more would let an Admin save a setting that raised
    at the next weighment.
    """
    tolerance = spec_for("indicator.stability_tolerance_kg")
    assert (tolerance.minimum, tolerance.maximum) == (Decimal(5), Decimal(200))
    hold = spec_for("indicator.stability_hold_seconds")
    assert (hold.minimum, hold.maximum) == (Decimal("0.5"), Decimal("10.0"))


# ----------------------------------------------------------- formatting


def test_booleans_are_written_as_words() -> None:
    """So the exported file is readable over the phone (FR-1304)."""
    assert format_value("cameras.enabled", True) == "true"
    assert format_value("cameras.enabled", False) == "false"


def test_a_boolean_setting_refuses_a_non_boolean() -> None:
    with pytest.raises(SettingError, match="yes/no"):
        format_value("cameras.enabled", "sometimes")


def test_a_numeric_setting_refuses_a_boolean() -> None:
    """``True`` is an ``int`` in Python; a capacity of 1 kg would be stored
    without complaint if that were not checked."""
    with pytest.raises(SettingError):
        format_value("weighbridge.capacity_kg", True)


def test_formatting_validates_bounds() -> None:
    """The dialog gets the error on the way in, not on the next read."""
    with pytest.raises(SettingError, match="above the maximum"):
        format_value("printing.copies", 99)


def test_decimals_are_written_in_plain_notation() -> None:
    """``1E+2`` is what ``str(Decimal)`` can produce, and it would not parse
    back as a charge anybody recognises."""
    assert format_value("charges.default_weighment_charge", Decimal("100")) == "100"
    assert format_value("charges.default_weighment_charge", Decimal("1E+2")) == "100"


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.key)
def test_every_default_round_trips(spec: SettingSpec) -> None:
    """parse(format(parse(default))) == parse(default).

    This is the path "reset to default" takes, so it has to be stable for
    every key, not merely for the ones a dialog happens to touch.
    """
    parsed = parse_value(spec.key, spec.default)
    assert parse_value(spec.key, format_value(spec.key, parsed)) == parsed
