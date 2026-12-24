"""Every setting the product has, declared as data -- docs/REQUIREMENTS.md §13.

FR-1302 requires missing keys to fall back to **documented** defaults. A
default scattered through the code as ``config.get("baud", 9600)`` is not
documented and cannot be listed, exported or reset; the predecessor used its
default set only when the settings file was entirely absent, so a partial file
degraded invisibly and a factory reset -- which wrote ``{}`` -- left the
product running on whatever each call site happened to guess (defect D12).

Declaring the settings instead means:

- the stored table holds only keys that were **changed**, so an absent key is
  a non-event rather than a silent degradation;
- the Settings dialog is generated from the registry, so FR-1305's missing
  fields cannot drift back out of the UI;
- the diagnostics bundle knows which keys are secret and must be redacted
  (NFR-700), rather than relying on a hand-maintained deny-list;
- the bounds are enforced once, here, instead of in each dialog.

Values are held as **text** in one column and parsed on read. The alternative
-- a column per type, or JSON -- buys nothing for a few hundred keys and
makes export, import and diffing (FR-1304) harder than they need to be.

This module is pure: no database, no Qt, no file access.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum

__all__ = [
    "SettingGroup",
    "SettingKind",
    "SettingSpec",
    "defaults",
    "format_value",
    "group_specs",
    "parse_value",
    "secret_keys",
    "spec_for",
    "specs",
]


class SettingGroup(StrEnum):
    """§13.2. The dialog's tab order is this order."""

    COMPANY = "Company"
    WEIGHBRIDGE = "Weighbridge"
    INDICATOR = "Indicator"
    CAMERAS = "Cameras"
    PRINTING = "Printing"
    NUMBERING = "Ticket numbering"
    CHARGES = "Charges and tax"
    MANDATORY = "Mandatory fields"
    MASTERS = "Masters policy"
    PENDING = "Pending tickets"
    REPORTS = "Reports"
    EMAIL = "Email"
    BACKUP = "Backup"
    USERS = "Users"


class SettingKind(StrEnum):
    """How the stored text is interpreted, and which editor the dialog uses."""

    TEXT = "TEXT"
    MULTILINE = "MULTILINE"
    INTEGER = "INTEGER"
    DECIMAL = "DECIMAL"
    BOOLEAN = "BOOLEAN"
    CHOICE = "CHOICE"


class SettingError(ValueError):
    """A value is not acceptable for its key."""


@dataclass(frozen=True, slots=True)
class SettingSpec:
    """One setting, fully described.

    ``default`` is held in the same text form as a stored value so that
    "reset to default" and "read an absent key" take the identical path --
    the predecessor had two code paths for this and they disagreed.
    """

    key: str
    group: SettingGroup
    kind: SettingKind
    default: str
    label: str
    secret: bool = False
    choices: tuple[str, ...] = ()
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    requires_restart: bool = False
    note: str = ""


def _spec(
    key: str,
    group: SettingGroup,
    kind: SettingKind,
    default: str,
    label: str,
    *,
    secret: bool = False,
    choices: tuple[str, ...] = (),
    minimum: str | None = None,
    maximum: str | None = None,
    requires_restart: bool = False,
    note: str = "",
) -> SettingSpec:
    return SettingSpec(
        key=key,
        group=group,
        kind=kind,
        default=default,
        label=label,
        secret=secret,
        choices=choices,
        minimum=Decimal(minimum) if minimum is not None else None,
        maximum=Decimal(maximum) if maximum is not None else None,
        requires_restart=requires_restart,
        note=note,
    )


_G = SettingGroup
_K = SettingKind

_SPECS: tuple[SettingSpec, ...] = (
    # ---------------------------------------------------------- Company
    _spec("company.name", _G.COMPANY, _K.TEXT, "", "Company name"),
    _spec("company.address", _G.COMPANY, _K.MULTILINE, "", "Address"),
    _spec("company.phone", _G.COMPANY, _K.TEXT, "", "Phone"),
    _spec("company.email", _G.COMPANY, _K.TEXT, "", "Email"),
    _spec("company.gstin", _G.COMPANY, _K.TEXT, "", "GSTIN"),
    _spec("company.owner", _G.COMPANY, _K.TEXT, "", "Owner"),
    _spec(
        "company.logo_path",
        _G.COMPANY,
        _K.TEXT,
        "",
        "Logo file",
        note="Relative to the data root -- FR-1607 forbids an absolute path (D10).",
    ),
    _spec("company.site_prefix", _G.COMPANY, _K.TEXT, "", "Site prefix"),
    # ------------------------------------------------------ Weighbridge
    _spec(
        "weighbridge.capacity_kg",
        _G.WEIGHBRIDGE,
        _K.INTEGER,
        "60000",
        "Rated capacity (kg)",
        minimum="1000",
        maximum="300000",
    ),
    _spec(
        "weighbridge.minimum_ticketable_kg",
        _G.WEIGHBRIDGE,
        _K.INTEGER,
        "500",
        "Minimum ticketable weight (kg)",
        minimum="0",
        maximum="100000",
        note="BR-416: below this, a reading is a stray object on the deck.",
    ),
    _spec(
        "weighbridge.range_min_kg",
        _G.WEIGHBRIDGE,
        _K.INTEGER,
        "0",
        "Weight range minimum (kg)",
        minimum="-10000",
        maximum="100000",
    ),
    _spec(
        "weighbridge.range_max_kg",
        _G.WEIGHBRIDGE,
        _K.INTEGER,
        "60000",
        "Weight range maximum (kg)",
        minimum="1000",
        maximum="300000",
    ),
    # -------------------------------------------------------- Indicator
    _spec(
        "indicator.port",
        _G.INDICATOR,
        _K.TEXT,
        "COM1",
        "COM port",
        requires_restart=True,
    ),
    _spec(
        "indicator.baud",
        _G.INDICATOR,
        _K.CHOICE,
        "9600",
        "Baud rate",
        choices=("1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200"),
        requires_restart=True,
    ),
    _spec(
        "indicator.data_bits",
        _G.INDICATOR,
        _K.CHOICE,
        "8",
        "Data bits",
        choices=("5", "6", "7", "8"),
        requires_restart=True,
    ),
    _spec(
        "indicator.parity",
        _G.INDICATOR,
        _K.CHOICE,
        "N",
        "Parity",
        choices=("N", "E", "O", "M", "S"),
        requires_restart=True,
    ),
    _spec(
        "indicator.stop_bits",
        _G.INDICATOR,
        _K.CHOICE,
        "1",
        "Stop bits",
        choices=("1", "1.5", "2"),
        requires_restart=True,
    ),
    _spec(
        "indicator.flow_control",
        _G.INDICATOR,
        _K.CHOICE,
        "NONE",
        "Flow control",
        choices=("NONE", "XONXOFF", "RTSCTS", "DSRDTR"),
        requires_restart=True,
    ),
    _spec(
        "indicator.stability_tolerance_kg",
        _G.INDICATOR,
        _K.INTEGER,
        "20",
        "Stability tolerance (kg)",
        minimum="5",
        maximum="200",
        note="FR-506. Must match core.stability.StabilityConfig bounds.",
    ),
    _spec(
        "indicator.stability_hold_seconds",
        _G.INDICATOR,
        _K.DECIMAL,
        "2.0",
        "Stability hold (s)",
        minimum="0.5",
        maximum="10.0",
    ),
    _spec(
        "indicator.offline_after_seconds",
        _G.INDICATOR,
        _K.DECIMAL,
        "5.0",
        "Declare offline after (s)",
        minimum="1.0",
        maximum="60.0",
        note="FR-522: the visible OFFLINE alarm, which the predecessor lacked.",
    ),
    _spec(
        "indicator.simulator",
        _G.INDICATOR,
        _K.BOOLEAN,
        "false",
        "Simulator mode",
        note="FR-527. Every simulated reading is watermarked on the slip.",
    ),
    # ---------------------------------------------------------- Cameras
    _spec(
        "cameras.enabled",
        _G.CAMERAS,
        _K.BOOLEAN,
        "false",
        "Enable cameras",
        note="Cameras are opened when technowb starts. A change here, or to "
        "any source or password below, takes effect the next time it is started.",
    ),
    _spec("cameras.one.source", _G.CAMERAS, _K.TEXT, "0", "Camera 1 source"),
    _spec("cameras.one.username", _G.CAMERAS, _K.TEXT, "", "Camera 1 user"),
    _spec("cameras.one.password", _G.CAMERAS, _K.TEXT, "", "Camera 1 password", secret=True),
    _spec("cameras.two.source", _G.CAMERAS, _K.TEXT, "", "Camera 2 source"),
    _spec("cameras.two.username", _G.CAMERAS, _K.TEXT, "", "Camera 2 user"),
    _spec("cameras.two.password", _G.CAMERAS, _K.TEXT, "", "Camera 2 password", secret=True),
    _spec("cameras.capture_on_save", _G.CAMERAS, _K.BOOLEAN, "true", "Capture on save"),
    _spec(
        "cameras.image_quality",
        _G.CAMERAS,
        _K.INTEGER,
        "80",
        "JPEG quality",
        minimum="40",
        maximum="100",
    ),
    _spec(
        "cameras.preview_width_px",
        _G.CAMERAS,
        _K.INTEGER,
        "320",
        "Preview width (px)",
        minimum="160",
        maximum="1280",
        note="FR-1305: needed in the field, absent from the predecessor's dialog.",
    ),
    _spec(
        "cameras.retention_days",
        _G.CAMERAS,
        _K.INTEGER,
        "365",
        "Photo retention (days)",
        minimum="30",
        maximum="3650",
    ),
    # --------------------------------------------------------- Printing
    _spec(
        "printing.printer_type",
        _G.PRINTING,
        _K.CHOICE,
        "A4",
        "Printer type",
        choices=("A4", "A5", "ROLL", "DOT_MATRIX"),
    ),
    _spec(
        "printing.layout",
        _G.PRINTING,
        _K.CHOICE,
        "A4_SINGLE",
        "Slip layout",
        choices=("A4_SINGLE", "A4_MULTI", "A5_DOUBLE", "ROLL"),
    ),
    _spec(
        "printing.target_printer",
        _G.PRINTING,
        _K.TEXT,
        "",
        "Target printer",
        note="Blank uses the Windows default. A site with one printer sets "
        "only this; the two overrides below are for a cabin that also has a "
        "thermal or dot-matrix printer (FR-803).",
    ),
    _spec(
        "printing.printer_thermal",
        _G.PRINTING,
        _K.TEXT,
        "",
        "Thermal printer (override)",
        note="Used for the THERMAL layout. Blank falls back to the target " "printer above.",
    ),
    _spec(
        "printing.printer_dot",
        _G.PRINTING,
        _K.TEXT,
        "",
        "Dot-matrix printer (override)",
        note="Used for the DOT layout. Blank falls back to the target " "printer above.",
    ),
    _spec(
        "printing.print_on_save",
        _G.PRINTING,
        _K.BOOLEAN,
        "true",
        "Print the slip when a ticket is saved",
        note="Off produces the PDF without sending it to a printer -- for a "
        "site running in parallel with the old software, or a cabin whose "
        "printer is out of paper mid-shift.",
    ),
    _spec(
        "printing.copies",
        _G.PRINTING,
        _K.INTEGER,
        "2",
        "Copies",
        minimum="1",
        maximum="5",
    ),
    _spec(
        "printing.font_size_pt",
        _G.PRINTING,
        _K.DECIMAL,
        "9.0",
        "Body font size (pt)",
        minimum="6.0",
        maximum="14.0",
    ),
    _spec(
        "printing.reprint_limit",
        _G.PRINTING,
        _K.INTEGER,
        "3",
        "Reprints before approval",
        minimum="0",
        maximum="20",
        note="FR-813. 0 means every reprint needs a Supervisor.",
    ),
    # -------------------------------------------------- Ticket numbering
    _spec("numbering.prefix", _G.NUMBERING, _K.TEXT, "", "Prefix"),
    _spec(
        "numbering.include_financial_year",
        _G.NUMBERING,
        _K.BOOLEAN,
        "true",
        "Include financial year",
    ),
    _spec(
        "numbering.financial_year_start_month",
        _G.NUMBERING,
        _K.INTEGER,
        "4",
        "Financial year starts in month",
        minimum="1",
        maximum="12",
        note="April in India; configurable because the product is sold elsewhere.",
    ),
    _spec(
        "numbering.padding_width",
        _G.NUMBERING,
        _K.INTEGER,
        # 6, as §7 specifies and its worked example shows (TSW/26-27/000147).
        # This read 5, which disagreed with both the document and
        # core.numbering's own default -- so the format a fresh site got
        # depended on which of the two happened to supply the value.
        "6",
        "Zero padding width",
        minimum="1",
        maximum="12",
    ),
    _spec("numbering.separator", _G.NUMBERING, _K.TEXT, "/", "Separator"),
    # --------------------------------------------------- Charges and tax
    _spec(
        "charges.goods_trading",
        _G.CHARGES,
        _K.BOOLEAN,
        "false",
        "Goods trading mode",
        note="Off: the site sells weighing. On: it buys and sells the material.",
    ),
    _spec(
        "charges.default_weighment_charge",
        _G.CHARGES,
        _K.DECIMAL,
        "0.00",
        "Default weighment charge",
        minimum="0",
        maximum="100000",
    ),
    _spec(
        "charges.minimum_charge",
        _G.CHARGES,
        _K.DECIMAL,
        "0.00",
        "Minimum charge",
        minimum="0",
        maximum="100000",
    ),
    _spec(
        "charges.maximum_charge",
        _G.CHARGES,
        _K.DECIMAL,
        "10000.00",
        "Maximum charge",
        minimum="0",
        maximum="1000000",
        note="FR-1004: a bound, so a mistyped charge is caught before the slip.",
    ),
    _spec("charges.gst_enabled", _G.CHARGES, _K.BOOLEAN, "false", "Charge GST"),
    _spec(
        "charges.gst_rate_percent",
        _G.CHARGES,
        _K.DECIMAL,
        "18.00",
        "GST rate (%)",
        minimum="0",
        maximum="100",
    ),
    _spec(
        "charges.gst_treatment",
        _G.CHARGES,
        _K.CHOICE,
        "EXCLUSIVE",
        "GST treatment",
        choices=("EXCLUSIVE", "INCLUSIVE"),
    ),
    _spec(
        "charges.gst_split",
        _G.CHARGES,
        _K.CHOICE,
        "CGST_SGST",
        "GST split",
        choices=("CGST_SGST", "IGST"),
        note="FR-1104: intra-state splits into CGST+SGST, inter-state is IGST.",
    ),
    # -------------------------------------------------- Mandatory fields
    # FR-600: which fields block a save. Declared per field so a site can
    # require what it actually needs instead of the predecessor's fixed three.
    _spec("mandatory.vehicle_number", _G.MANDATORY, _K.BOOLEAN, "true", "Vehicle number"),
    _spec("mandatory.party", _G.MANDATORY, _K.BOOLEAN, "true", "Party"),
    _spec("mandatory.material", _G.MANDATORY, _K.BOOLEAN, "true", "Material"),
    _spec("mandatory.product", _G.MANDATORY, _K.BOOLEAN, "false", "Product"),
    _spec("mandatory.transporter", _G.MANDATORY, _K.BOOLEAN, "false", "Transporter"),
    _spec("mandatory.driver_name", _G.MANDATORY, _K.BOOLEAN, "false", "Driver name"),
    _spec("mandatory.container", _G.MANDATORY, _K.BOOLEAN, "false", "Container"),
    _spec("mandatory.load_location", _G.MANDATORY, _K.BOOLEAN, "false", "Loading location"),
    _spec("mandatory.unload_location", _G.MANDATORY, _K.BOOLEAN, "false", "Unloading location"),
    _spec("mandatory.dc_number", _G.MANDATORY, _K.BOOLEAN, "false", "DC number"),
    _spec("mandatory.remarks", _G.MANDATORY, _K.BOOLEAN, "false", "Remarks"),
    # ---------------------------------------------------- Masters policy
    _spec(
        "masters.auto_create_vehicle",
        _G.MASTERS,
        _K.BOOLEAN,
        "true",
        "Auto-create vehicles",
        note="FR-907. A cabin cannot stop to fill in a master with a truck waiting.",
    ),
    _spec("masters.auto_create_party", _G.MASTERS, _K.BOOLEAN, "false", "Auto-create parties"),
    _spec("masters.auto_create_material", _G.MASTERS, _K.BOOLEAN, "false", "Auto-create materials"),
    _spec(
        "masters.auto_create_minimum_role",
        _G.MASTERS,
        _K.CHOICE,
        "OPERATOR",
        "Minimum role to auto-create",
        choices=("OPERATOR", "SUPERVISOR", "ADMIN"),
    ),
    _spec(
        "masters.stored_tare_validity_days",
        _G.MASTERS,
        _K.INTEGER,
        "30",
        "Stored tare valid for (days)",
        minimum="1",
        maximum="3650",
        note="FR-905 refuses to offer a tare older than this.",
    ),
    # --------------------------------------------------- Pending tickets
    _spec(
        "pending.stale_after_hours",
        _G.PENDING,
        _K.INTEGER,
        "24",
        "Stale after (hours)",
        minimum="1",
        maximum="8760",
    ),
    _spec(
        "pending.notify_on_start",
        _G.PENDING,
        _K.BOOLEAN,
        "true",
        "Notify at start-up",
        note="FR-1208: open tickets are revenue the site has not billed.",
    ),
    # ----------------------------------------------------------- Reports
    _spec(
        "reports.export_folder",
        _G.REPORTS,
        _K.TEXT,
        "",
        "Remembered export folder",
        note="FR-1124. Set by the Reports screen when an export is saved; "
        "blank uses a folder under the data root.",
    ),
    # ------------------------------------------------------------- Email
    _spec("email.enabled", _G.EMAIL, _K.BOOLEAN, "false", "Enable email"),
    _spec("email.smtp_host", _G.EMAIL, _K.TEXT, "", "SMTP host"),
    _spec(
        "email.smtp_port",
        _G.EMAIL,
        _K.INTEGER,
        "587",
        "SMTP port",
        minimum="1",
        maximum="65535",
    ),
    _spec(
        "email.tls_mode",
        _G.EMAIL,
        _K.CHOICE,
        "STARTTLS",
        "TLS mode",
        choices=("NONE", "STARTTLS", "SSL"),
    ),
    _spec("email.sender", _G.EMAIL, _K.TEXT, "", "Sender address"),
    _spec(
        "email.password",
        _G.EMAIL,
        _K.TEXT,
        "",
        "SMTP password",
        secret=True,
        note="FR-1301/D14: DPAPI-encrypted at rest, never cleartext.",
    ),
    _spec("email.site_copy_address", _G.EMAIL, _K.TEXT, "", "Site copy address"),
    _spec(
        "email.max_retries",
        _G.EMAIL,
        _K.INTEGER,
        "5",
        "Maximum retries",
        minimum="0",
        maximum="50",
    ),
    _spec(
        "email.retry_backoff_seconds",
        _G.EMAIL,
        _K.INTEGER,
        "60",
        "Retry backoff (s)",
        minimum="5",
        maximum="3600",
    ),
    # ------------------------------------------------------------ Backup
    _spec("backup.enabled", _G.BACKUP, _K.BOOLEAN, "true", "Enable scheduled backup"),
    _spec(
        "backup.schedule",
        _G.BACKUP,
        _K.CHOICE,
        "DAILY",
        "Schedule",
        choices=("HOURLY", "DAILY", "WEEKLY"),
    ),
    _spec("backup.local_path", _G.BACKUP, _K.TEXT, "", "Local backup folder"),
    _spec(
        "backup.hour",
        _G.BACKUP,
        _K.INTEGER,
        "23",
        "Scheduled hour",
        minimum="0",
        maximum="23",
        note="FR-1700. Checked when the application is running rather than "
        "fired by a timer: a cabin PC is switched off at night, and a backup "
        "that only happens when the machine is awake at the right minute "
        "never happens.",
    ),
    _spec(
        "backup.minute",
        _G.BACKUP,
        _K.INTEGER,
        "30",
        "Scheduled minute",
        minimum="0",
        maximum="59",
    ),
    _spec(
        "backup.stale_after_hours",
        _G.BACKUP,
        _K.INTEGER,
        "48",
        "Warn when the last backup is older than (hours)",
        minimum="1",
        maximum="720",
        note="FR-1706.",
    ),
    _spec("backup.secondary_path", _G.BACKUP, _K.TEXT, "", "Secondary backup folder"),
    _spec(
        "backup.retention_count",
        _G.BACKUP,
        _K.INTEGER,
        "30",
        "Backups retained",
        minimum="1",
        maximum="365",
    ),
    _spec(
        "backup.verify_on_write",
        _G.BACKUP,
        _K.BOOLEAN,
        "true",
        "Verify after writing",
        note="FR-1701. An unverified backup is a hope, not a backup.",
    ),
    # ------------------------------------------------------------- Users
    _spec(
        "users.password_minimum_length",
        _G.USERS,
        _K.INTEGER,
        "8",
        "Minimum password length",
        minimum="6",
        maximum="64",
    ),
    _spec(
        "users.lockout_threshold",
        _G.USERS,
        _K.INTEGER,
        "5",
        "Failed attempts before lockout",
        minimum="3",
        maximum="20",
    ),
    _spec(
        "users.lockout_minutes",
        _G.USERS,
        _K.INTEGER,
        "15",
        "Lockout duration (minutes)",
        minimum="1",
        maximum="1440",
    ),
    _spec(
        "users.session_timeout_minutes",
        _G.USERS,
        _K.INTEGER,
        "0",
        "Session timeout (minutes)",
        minimum="0",
        maximum="480",
        note="0 disables it. A cabin PC signed in all shift is normal.",
    ),
)

_BY_KEY: dict[str, SettingSpec] = {spec.key: spec for spec in _SPECS}

if len(_BY_KEY) != len(_SPECS):  # pragma: no cover - a coding error, caught at import
    raise AssertionError("duplicate setting key in the registry")


def specs() -> tuple[SettingSpec, ...]:
    """Every setting, in dialog order."""
    return _SPECS


def spec_for(key: str) -> SettingSpec:
    """The declaration for ``key``.

    An unknown key raises rather than returning a permissive default: a typo
    in a key name must fail loudly, not read as an empty string forever.
    """
    try:
        return _BY_KEY[key]
    except KeyError:
        raise KeyError(f"Unknown setting key: {key!r}") from None


def group_specs(group: SettingGroup) -> tuple[SettingSpec, ...]:
    """The settings in one dialog tab."""
    return tuple(spec for spec in _SPECS if spec.group is group)


def defaults() -> dict[str, str]:
    """FR-1302: the documented default for every key, in stored text form."""
    return {spec.key: spec.default for spec in _SPECS}


def secret_keys() -> frozenset[str]:
    """Keys whose stored value is encrypted and must never be logged.

    Used by the diagnostics bundle (NFR-700) and the settings export
    (FR-1304), both of which would otherwise carry the SMTP password out of
    the building in a support email.
    """
    return frozenset(spec.key for spec in _SPECS if spec.secret)


_TRUE = frozenset({"true", "1", "yes", "y", "on"})
_FALSE = frozenset({"false", "0", "no", "n", "off", ""})


def parse_value(key: str, raw: str) -> object:
    """Turn the stored text into the typed value its kind promises."""
    spec = spec_for(key)
    match spec.kind:
        case SettingKind.BOOLEAN:
            lowered = raw.strip().lower()
            if lowered in _TRUE:
                return True
            if lowered in _FALSE:
                return False
            raise SettingError(f"{key}: {raw!r} is not a yes/no value")
        case SettingKind.INTEGER:
            try:
                value = int(raw.strip())
            except ValueError:
                raise SettingError(f"{key}: {raw!r} is not a whole number") from None
            _check_bounds(spec, Decimal(value))
            return value
        case SettingKind.DECIMAL:
            try:
                number = Decimal(raw.strip())
            except InvalidOperation:
                raise SettingError(f"{key}: {raw!r} is not a number") from None
            _check_bounds(spec, number)
            return number
        case SettingKind.CHOICE:
            if raw not in spec.choices:
                allowed = ", ".join(spec.choices)
                raise SettingError(f"{key}: {raw!r} is not one of {allowed}")
            return raw
        case _:
            return raw


def format_value(key: str, value: object) -> str:
    """Turn a typed value into the text that is stored.

    Booleans are written as ``true``/``false`` rather than ``1``/``0`` so the
    settings export (FR-1304) is readable by the support engineer reading it
    over the phone.
    """
    spec = spec_for(key)
    if spec.kind is SettingKind.BOOLEAN:
        if not isinstance(value, bool):
            raise SettingError(f"{key}: expected yes/no, got {value!r}")
        return "true" if value else "false"
    if isinstance(value, bool):
        raise SettingError(f"{key}: expected {spec.kind.value.lower()}, got a yes/no value")
    text = format(value, "f") if isinstance(value, Decimal) else str(value)
    # Round-trip through the parser so an out-of-bounds or non-member value is
    # refused on the way in, not discovered on the way out.
    parse_value(key, text)
    return text


def _check_bounds(spec: SettingSpec, value: Decimal) -> None:
    if spec.minimum is not None and value < spec.minimum:
        raise SettingError(f"{spec.key}: {value} is below the minimum {spec.minimum}")
    if spec.maximum is not None and value > spec.maximum:
        raise SettingError(f"{spec.key}: {value} is above the maximum {spec.maximum}")
