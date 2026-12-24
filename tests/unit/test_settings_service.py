"""The settings service -- FR-1300 to FR-1305.

Two assertions here are the reason the module exists:

- a **partial** store must not degrade the keys it does not contain (D12);
- a secret must never reach storage, the audit log, an export or a snapshot
  in the clear (D14, FR-1301).

Everything else is the scaffolding that keeps those two true.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from technowb.core.permissions import Role
from technowb.core.settings_registry import defaults, secret_keys
from technowb.ports.secrets import SecretProtectionUnavailable
from technowb.services.audit import AuditEntry, AuditEvent, AuditTrail
from technowb.services.auth import Session
from technowb.services.settings_service import REDACTED, SettingsService

NOW = datetime(2026, 6, 1, 11, 0, tzinfo=UTC)
SECRET_KEY = "email.password"


class FakeStore:
    """An in-memory settings table."""

    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self.values: dict[str, str] = dict(initial or {})
        self.secret_flags: dict[str, bool] = {}
        self.load_count = 0

    def load(self) -> dict[str, str]:
        self.load_count += 1
        return dict(self.values)

    def save(
        self,
        key: str,
        value: str,
        *,
        is_secret: bool,
        updated_at: datetime,
        updated_by_id: int | None,
    ) -> None:
        self.values[key] = value
        self.secret_flags[key] = is_secret

    def delete(self, key: str) -> None:
        self.values.pop(key, None)


class ReversibleProtector:
    """A stand-in for DPAPI that is reversible but obviously not plaintext.

    The prefix is what the tests assert on: it makes "was this stored
    encrypted?" a question with a definite answer, which a protector that
    returned the input unchanged could not give.
    """

    prefix = "enc:"

    def protect(self, plaintext: str) -> str:
        return f"{self.prefix}{plaintext[::-1]}"

    def unprotect(self, ciphertext: str) -> str:
        if not ciphertext.startswith(self.prefix):
            raise SecretProtectionUnavailable("not protected by this protector")
        return ciphertext[len(self.prefix) :][::-1]


class RefusingProtector:
    """Decryption always fails -- a settings table restored from another PC."""

    def protect(self, plaintext: str) -> str:
        return "enc:unreadable"

    def unprotect(self, ciphertext: str) -> str:
        raise SecretProtectionUnavailable("wrong machine")


class CollectingSink:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def append(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


@pytest.fixture
def sink() -> CollectingSink:
    return CollectingSink()


@pytest.fixture
def store() -> FakeStore:
    return FakeStore()


@pytest.fixture
def service(store: FakeStore, sink: CollectingSink) -> SettingsService:
    return SettingsService(
        store=store,
        protector=ReversibleProtector(),
        audit=AuditTrail(sink=sink, clock=lambda: NOW),
        clock=lambda: NOW,
    )


def _session(role: Role = Role.ADMIN) -> Session:
    return Session(
        username="owner",
        full_name="Site Owner",
        role=role,
        signed_in_at=NOW,
        user_id=1,
    )


# -------------------------------------------------------- FR-1302, D12


def test_an_absent_key_returns_its_documented_default(service: SettingsService) -> None:
    assert service.integer("weighbridge.capacity_kg") == 60000


def test_a_partial_store_does_not_degrade_the_rest(
    service: SettingsService, store: FakeStore
) -> None:
    """D12, exactly.

    The predecessor used its defaults only when the file was *entirely*
    absent, so one changed key meant every other key fell to whatever the
    reading call site guessed -- usually zero or empty.
    """
    store.values["company.name"] = "Techno Scale"
    assert service.text("company.name") == "Techno Scale"
    assert service.integer("weighbridge.capacity_kg") == 60000
    assert service.flag("backup.enabled") is True
    assert service.decimal("charges.gst_rate_percent") == Decimal("18.00")


def test_an_empty_store_answers_every_key(service: SettingsService) -> None:
    """A factory reset writes nothing at all; that must be a working state."""
    for key in defaults():
        if key in secret_keys():
            continue
        service.get(key)


def test_is_set_distinguishes_changed_from_default(
    service: SettingsService, store: FakeStore
) -> None:
    assert not service.is_set("printing.copies")
    store.values["printing.copies"] = "3"
    service.reload()
    assert service.is_set("printing.copies")


def test_an_unusable_stored_value_falls_back_and_says_so(
    service: SettingsService, store: FakeStore, caplog: pytest.LogCaptureFixture
) -> None:
    """A bound tightened in a later version must not stop the site working.

    Refusing to start would strand a site that cannot reach support; reading
    it as zero is how a capacity of 0 kg gets past the range check.
    """
    store.values["weighbridge.capacity_kg"] = "999999999"
    service.reload()
    with caplog.at_level(logging.WARNING, logger="technowb.services.settings_service"):
        assert service.integer("weighbridge.capacity_kg") == 60000
    assert "weighbridge.capacity_kg" in caplog.text


def test_the_store_is_read_once(service: SettingsService, store: FakeStore) -> None:
    """Settings are read on the hot path of every weighment."""
    service.get("company.name")
    service.get("printing.copies")
    service.get("backup.enabled")
    assert store.load_count == 1


def test_reload_rereads_the_store(service: SettingsService, store: FakeStore) -> None:
    """Needed after a restore (FR-1703), which replaces the table underneath us."""
    service.get("company.name")
    store.values["company.name"] = "After Restore"
    assert service.text("company.name") == ""
    service.reload()
    assert service.text("company.name") == "After Restore"


# ------------------------------------------------------------- writing


def test_an_operator_cannot_change_settings(service: SettingsService) -> None:
    """FR-302, enforced at the point of action rather than in the dialog."""
    with pytest.raises(PermissionError):
        service.set(_session(Role.OPERATOR), "printing.copies", 3)


def test_a_viewer_cannot_change_settings(service: SettingsService) -> None:
    with pytest.raises(PermissionError):
        service.set(_session(Role.VIEWER), "company.name", "Hello")


def test_a_change_is_stored_and_audited(
    service: SettingsService, store: FakeStore, sink: CollectingSink
) -> None:
    """FR-1303."""
    service.set(_session(), "printing.copies", 3)
    assert store.values["printing.copies"] == "3"
    (entry,) = sink.entries
    assert entry.event_type is AuditEvent.SETTINGS_CHANGED
    assert entry.entity_id == "printing.copies"
    assert entry.user_name == "Site Owner"
    assert "2" in (entry.old_value or "")
    assert "3" in (entry.new_value or "")


def test_an_unchanged_value_is_not_rewritten(
    service: SettingsService, store: FakeStore, sink: CollectingSink
) -> None:
    """Otherwise the audit log fills with entries recording nothing."""
    service.set(_session(), "printing.copies", 3)
    service.set(_session(), "printing.copies", 3)
    assert len(sink.entries) == 1


def test_an_invalid_value_is_refused_before_it_is_stored(
    service: SettingsService, store: FakeStore
) -> None:
    with pytest.raises(ValueError, match="above the maximum"):
        service.set(_session(), "printing.copies", 99)
    assert "printing.copies" not in store.values


def test_the_audit_entry_records_the_label_not_the_key(
    service: SettingsService, sink: CollectingSink
) -> None:
    """The person reading the audit report did not write the key names."""
    service.set(_session(), "weighbridge.capacity_kg", 50000)
    assert "Rated capacity" in sink.entries[0].description


# ------------------------------------------------------ FR-1301, D14


def test_a_secret_is_not_stored_in_the_clear(service: SettingsService, store: FakeStore) -> None:
    """D14. The single most important assertion in this file."""
    service.set(_session(), SECRET_KEY, "hunter2")
    stored = store.values[SECRET_KEY]
    assert "hunter2" not in stored
    assert stored.startswith("enc:")


def test_a_secret_round_trips(service: SettingsService) -> None:
    service.set(_session(), SECRET_KEY, "hunter2")
    assert service.secret(SECRET_KEY) == "hunter2"


def test_a_secret_is_flagged_in_the_store(service: SettingsService, store: FakeStore) -> None:
    """So the diagnostics bundle can redact it from the raw table too."""
    service.set(_session(), SECRET_KEY, "hunter2")
    assert store.secret_flags[SECRET_KEY] is True


def test_the_audit_entry_for_a_secret_carries_no_plaintext(
    service: SettingsService, sink: CollectingSink
) -> None:
    """FR-1303 and FR-1301 together.

    The audit log is retained seven years and copied into every backup, so
    recording the password there would satisfy the audit requirement by
    defeating the encryption one.
    """
    service.set(_session(), SECRET_KEY, "hunter2")
    (entry,) = sink.entries
    rendered = f"{entry.description}{entry.old_value}{entry.new_value}"
    assert "hunter2" not in rendered
    assert REDACTED in rendered


def test_changing_a_secret_shows_it_was_previously_set(
    service: SettingsService, sink: CollectingSink
) -> None:
    service.set(_session(), SECRET_KEY, "hunter2")
    service.set(_session(), SECRET_KEY, "correct-horse")
    assert sink.entries[1].old_value is not None
    assert REDACTED in sink.entries[1].old_value


def test_clearing_a_secret_is_recorded_as_cleared(
    service: SettingsService, store: FakeStore, sink: CollectingSink
) -> None:
    service.set(_session(), SECRET_KEY, "hunter2")
    service.set(_session(), SECRET_KEY, "")
    assert store.values[SECRET_KEY] == ""
    assert "cleared" in (sink.entries[1].new_value or "")


def test_an_unset_secret_reads_as_empty(service: SettingsService) -> None:
    assert service.secret(SECRET_KEY) == ""
    assert not service.has_secret(SECRET_KEY)


def test_has_secret_does_not_decrypt(store: FakeStore, sink: CollectingSink) -> None:
    """The dialog shows "set" or "not set" without touching DPAPI."""
    service = SettingsService(
        store=store,
        protector=RefusingProtector(),
        audit=AuditTrail(sink=sink, clock=lambda: NOW),
        clock=lambda: NOW,
    )
    store.values[SECRET_KEY] = "enc:whatever"
    assert service.has_secret(SECRET_KEY) is True


def test_reading_a_secret_with_get_is_a_programming_error(service: SettingsService) -> None:
    """``get`` would hand back ciphertext, which would then be printed or
    emailed as though it were a password."""
    with pytest.raises(TypeError):
        service.secret("company.name")


def test_check_secrets_reports_what_cannot_be_decrypted(
    store: FakeStore, sink: CollectingSink
) -> None:
    """A settings table restored from another PC. The site is told which
    values to re-enter rather than discovering it when email fails."""
    service = SettingsService(
        store=store,
        protector=RefusingProtector(),
        audit=AuditTrail(sink=sink, clock=lambda: NOW),
        clock=lambda: NOW,
    )
    store.values[SECRET_KEY] = "enc:from-another-machine"
    assert service.check_secrets() == [SECRET_KEY]


def test_check_secrets_is_quiet_when_all_is_well(service: SettingsService) -> None:
    service.set(_session(), SECRET_KEY, "hunter2")
    assert service.check_secrets() == []


# --------------------------------------------------------------- reset


def test_reset_returns_a_setting_to_its_default(service: SettingsService, store: FakeStore) -> None:
    service.set(_session(), "printing.copies", 4)
    service.reset(_session(), "printing.copies")
    assert "printing.copies" not in store.values
    assert service.integer("printing.copies") == 2


def test_reset_deletes_rather_than_writing_the_default_back(
    service: SettingsService, store: FakeStore
) -> None:
    """Otherwise a later change to the shipped default would silently fail to
    reach the sites that had pressed Reset."""
    service.set(_session(), "printing.copies", 4)
    service.reset(_session(), "printing.copies")
    assert not service.is_set("printing.copies")


def test_reset_is_audited(service: SettingsService, sink: CollectingSink) -> None:
    service.set(_session(), "printing.copies", 4)
    service.reset(_session(), "printing.copies")
    assert len(sink.entries) == 2
    assert "default" in (sink.entries[1].new_value or "")


def test_resetting_an_unchanged_setting_does_nothing(
    service: SettingsService, sink: CollectingSink
) -> None:
    service.reset(_session(), "printing.copies")
    assert sink.entries == []


def test_resetting_a_secret_does_not_log_it(service: SettingsService, sink: CollectingSink) -> None:
    service.set(_session(), SECRET_KEY, "hunter2")
    service.reset(_session(), SECRET_KEY)
    assert "hunter2" not in str(sink.entries[1])


def test_an_operator_cannot_reset(service: SettingsService) -> None:
    with pytest.raises(PermissionError):
        service.reset(_session(Role.OPERATOR), "printing.copies")


# ------------------------------------------------- export and import


def test_export_contains_only_changed_keys(service: SettingsService) -> None:
    """FR-1304. A support engineer wants the differences, not 90 defaults."""
    service.set(_session(), "company.name", "Techno Scale")
    exported = service.export()
    assert exported == {"company.name": "Techno Scale"}


def test_export_redacts_secrets(service: SettingsService) -> None:
    """An exported file routinely ends up in an email thread."""
    service.set(_session(), SECRET_KEY, "hunter2")
    exported = service.export()
    assert exported[SECRET_KEY] == REDACTED


def test_import_applies_ordinary_values(service: SettingsService, store: FakeStore) -> None:
    skipped = service.import_values(
        _session(), {"company.name": "Techno Scale", "printing.copies": "3"}
    )
    assert skipped == []
    assert store.values["company.name"] == "Techno Scale"
    assert service.integer("printing.copies") == 3


def test_import_skips_what_it_cannot_apply(service: SettingsService) -> None:
    """Reported, never silently dropped -- a partial import that succeeds in
    silence is D12 arriving by another road."""
    skipped = service.import_values(
        _session(),
        {
            "company.name": "Techno Scale",
            "not.a.key": "x",
            "printing.copies": "ninety",
            SECRET_KEY: REDACTED,
        },
    )
    assert sorted(skipped) == sorted(["not.a.key", "printing.copies", SECRET_KEY])
    assert service.text("company.name") == "Techno Scale"


def test_import_never_writes_a_redacted_secret(service: SettingsService, store: FakeStore) -> None:
    """Importing the asterisks as the password is the obvious way to get this
    wrong, and it would lock the site out of its own SMTP account."""
    service.import_values(_session(), {SECRET_KEY: REDACTED})
    assert SECRET_KEY not in store.values


def test_an_operator_cannot_import(service: SettingsService) -> None:
    with pytest.raises(PermissionError):
        service.import_values(_session(Role.OPERATOR), {"company.name": "x"})


# ------------------------------------------------------------ snapshot


def test_the_snapshot_covers_every_key(service: SettingsService) -> None:
    assert set(service.snapshot()) == set(defaults())


def test_the_snapshot_redacts_every_secret(service: SettingsService) -> None:
    """NFR-700. Driven by the registry, so a secret added later cannot be
    forgotten here."""
    service.set(_session(), SECRET_KEY, "hunter2")
    snapshot = service.snapshot()
    for key in secret_keys():
        assert snapshot[key] == REDACTED
    assert "hunter2" not in str(snapshot)


# ------------------------------------------------- typed accessors


def test_the_typed_accessors_refuse_the_wrong_kind(service: SettingsService) -> None:
    """A text read of a number would format "60000" onto the slip and a
    numeric read of text would raise three layers away from the cause."""
    with pytest.raises(TypeError):
        service.text("weighbridge.capacity_kg")
    with pytest.raises(TypeError):
        service.integer("company.name")
    with pytest.raises(TypeError):
        service.flag("printing.copies")
    with pytest.raises(TypeError):
        service.decimal("printing.copies")


def test_a_flag_is_not_read_as_an_integer(service: SettingsService) -> None:
    """``True`` is an ``int`` in Python, so this needs asserting."""
    with pytest.raises(TypeError):
        service.integer("backup.enabled")
