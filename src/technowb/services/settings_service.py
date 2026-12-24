"""Reading and changing settings -- FR-1300 to FR-1305.

Three defects of the predecessor meet in this module:

**D12** -- the shipped defaults were used only when the settings file was
entirely absent. A partial file, which is what a factory reset produced (it
wrote ``{}``), left every call site guessing its own default. Here an absent
key is simply absent: the registry answers for it, always, by the same path.

**D13** -- settings lived inside the installation directory, so a reinstall
discarded the customer's configuration and the product needed write access
under ``Program Files``. The store now lives under the data root.

**D14** -- secrets were cleartext. A secret never passes through this module
unencrypted on its way to storage, and never appears in an audit entry, an
export or a log line.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from technowb.core.permissions import Capability
from technowb.core.settings_registry import (
    SettingError,
    SettingGroup,
    SettingSpec,
    defaults,
    format_value,
    group_specs,
    parse_value,
    spec_for,
    specs,
)
from technowb.ports.secrets import SecretProtectionUnavailable, SecretProtector
from technowb.services.audit import AuditEvent, AuditTrail
from technowb.services.auth import Session

__all__ = ["REDACTED", "SettingsService", "SettingsStore"]

log = logging.getLogger(__name__)

#: What an audit entry, an export or a log line shows in place of a secret.
REDACTED = "********"


class _Clock(Protocol):
    def __call__(self) -> datetime: ...


class SettingsStore(Protocol):
    """Where settings are persisted. The repository implements this."""

    def load(self) -> dict[str, str]:
        """Every stored key, as text. Secrets are still encrypted."""
        ...

    def save(
        self,
        key: str,
        value: str,
        *,
        is_secret: bool,
        updated_at: datetime,
        updated_by_id: int | None,
    ) -> None: ...

    def delete(self, key: str) -> None:
        """Remove a key so it reverts to its registry default."""
        ...


@dataclass
class SettingsService:
    """Typed access to the settings, with defaults, secrets and auditing.

    The stored values are cached. This is a single-PC product with one
    process writing them (FR-100), so the cache cannot go stale behind our
    back, and settings are read on the hot path of every weighment.
    """

    store: SettingsStore
    protector: SecretProtector
    audit: AuditTrail
    clock: _Clock
    _stored: dict[str, str] = field(default_factory=dict, init=False, repr=False)
    _loaded: bool = field(default=False, init=False, repr=False)

    # ------------------------------------------------------------- reading

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self._stored = dict(self.store.load())
            self._loaded = True

    def reload(self) -> None:
        """Drop the cache -- used after a restore (FR-1703) or an import."""
        self._loaded = False
        self._stored = {}

    def raw(self, key: str) -> str:
        """The stored text, or the registry default when absent -- FR-1302.

        For a secret this is the ciphertext; use :meth:`secret` to read it.
        """
        spec = spec_for(key)
        self._ensure_loaded()
        return self._stored.get(key, spec.default)

    def is_set(self, key: str) -> bool:
        """Whether the key has been changed from its default.

        Only changed keys are stored, so this also tells the Settings dialog
        which fields to show as customised.
        """
        spec_for(key)
        self._ensure_loaded()
        return key in self._stored

    def get(self, key: str) -> object:
        """The typed value, falling back to the documented default.

        A stored value that no longer parses -- an out-of-range number after
        the registry's bounds were tightened, say -- falls back to the default
        **and says so**. Refusing to start because one setting is stale would
        strand a site that cannot reach support; silently reading it as zero
        is how the predecessor ended up weighing against a capacity of 0 kg.
        """
        spec = spec_for(key)
        self._ensure_loaded()
        if key not in self._stored:
            return parse_value(key, spec.default)
        try:
            return parse_value(key, self._stored[key])
        except SettingError:
            log.warning(
                "setting %s holds an unusable value; falling back to the default %r. "
                "Re-enter it in Settings to stop this message.",
                key,
                spec.default,
            )
            return parse_value(key, spec.default)

    def text(self, key: str) -> str:
        value = self.get(key)
        if isinstance(value, str):
            return value
        raise TypeError(f"{key} is not a text setting")

    def integer(self, key: str) -> int:
        value = self.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{key} is not a whole-number setting")
        return value

    def decimal(self, key: str) -> Decimal:
        value = self.get(key)
        if isinstance(value, Decimal):
            return value
        raise TypeError(f"{key} is not a decimal setting")

    def flag(self, key: str) -> bool:
        value = self.get(key)
        if isinstance(value, bool):
            return value
        raise TypeError(f"{key} is not a yes/no setting")

    def secret(self, key: str) -> str:
        """Decrypt and return a secret -- FR-1301.

        Call this as late as possible and do not hold the result: the point of
        encrypting at rest is lost if the SMTP password sits in a long-lived
        attribute that ends up in a crash dump.
        """
        spec = self._require_secret(key)
        self._ensure_loaded()
        if key not in self._stored:
            return spec.default
        stored = self._stored[key]
        if not stored:
            return ""
        return self.protector.unprotect(stored)

    def has_secret(self, key: str) -> bool:
        """Whether a secret has been set, without decrypting it.

        Lets the dialog show "set" or "not set" without touching DPAPI, and
        without the usual trick of displaying asterisks sized to the password.
        """
        self._require_secret(key)
        self._ensure_loaded()
        return bool(self._stored.get(key))

    # ------------------------------------------------------------- writing

    def set(self, session: Session, key: str, value: object) -> None:
        """Change a setting, with the permission check and the audit entry.

        FR-302: enforced here, at the point of action. The predecessor checked
        permission in the Settings dialog only, so anything that wrote a
        setting by another route wrote it unchecked.
        """
        session.require(Capability.CHANGE_SETTINGS)
        spec = spec_for(key)
        text = format_value(key, value)

        before = self.raw(key)
        if spec.secret:
            self._set_secret(session, spec, text, already_set=bool(before))
            return

        if text == before and self.is_set(key):
            return

        self._write(spec, text, session)
        self.audit.record_change(
            session,
            AuditEvent.SETTINGS_CHANGED,
            entity_type="setting",
            entity_id=key,
            field=spec.label,
            before=before,
            after=text,
        )

    def _set_secret(
        self, session: Session, spec: SettingSpec, plaintext: str, *, already_set: bool
    ) -> None:
        """Encrypt, store, and audit **that** it changed -- never to what.

        FR-1303 requires the change to be audited and FR-1301 requires the
        value to be protected. Writing the password into the audit log would
        satisfy the first by defeating the second, and the audit log is
        retained seven years and included in every backup.
        """
        stored = self.protector.protect(plaintext) if plaintext else ""
        self._write(spec, stored, session)
        self.audit.record_change(
            session,
            AuditEvent.SETTINGS_CHANGED,
            entity_type="setting",
            entity_id=spec.key,
            field=spec.label,
            before=REDACTED if already_set else "(not set)",
            after=REDACTED if plaintext else "(cleared)",
        )

    def _write(self, spec: SettingSpec, text: str, session: Session) -> None:
        self._ensure_loaded()
        self.store.save(
            spec.key,
            text,
            is_secret=spec.secret,
            updated_at=self.clock(),
            updated_by_id=session.user_id,
        )
        self._stored[spec.key] = text
        if spec.requires_restart:
            log.info("setting %s takes effect after a restart", spec.key)

    def reset(self, session: Session, key: str) -> None:
        """Return a setting to its documented default -- FR-1302.

        Implemented as a delete, so "reset" and "never changed" are the same
        state. The alternative -- writing the default back as a stored value --
        would mean a later change to the default silently failed to reach the
        sites that had pressed Reset.
        """
        session.require(Capability.CHANGE_SETTINGS)
        spec = spec_for(key)
        if not self.is_set(key):
            return
        before = REDACTED if spec.secret else self._stored[key]
        self.store.delete(key)
        self._stored.pop(key, None)
        self.audit.record_change(
            session,
            AuditEvent.SETTINGS_CHANGED,
            entity_type="setting",
            entity_id=key,
            field=spec.label,
            before=before,
            after=f"(default: {spec.default})" if not spec.secret else "(default)",
        )

    # ------------------------------------------------- export and import

    def export(self) -> dict[str, str]:
        """Every changed setting, for FR-1304 -- **secrets excluded**.

        A support engineer replicating a working configuration must not
        receive the customer's SMTP password, and an exported file routinely
        ends up in an email thread. Secrets are listed as redacted so the
        recipient knows they must be re-entered rather than wondering why
        email stopped working.
        """
        self._ensure_loaded()
        exported: dict[str, str] = {}
        for spec in specs():
            if spec.key not in self._stored:
                continue
            exported[spec.key] = REDACTED if spec.secret else self._stored[spec.key]
        return exported

    def import_values(self, session: Session, values: dict[str, str]) -> list[str]:
        """Apply an exported configuration -- FR-1304.

        Returns the keys that were skipped. Unknown keys, redacted secrets
        and unparseable values are reported rather than applied: an import
        that partially succeeds in silence is D12 arriving by another road.
        """
        session.require(Capability.CHANGE_SETTINGS)
        skipped: list[str] = []
        for key, text in values.items():
            try:
                spec = spec_for(key)
            except KeyError:
                skipped.append(key)
                continue
            if spec.secret:
                # A redacted export carries no secret, and an import file that
                # did carry one could not be decrypted on this machine anyway.
                skipped.append(key)
                continue
            try:
                parse_value(key, text)
            except SettingError:
                skipped.append(key)
                continue
            self.set(session, key, parse_value(key, text))
        if skipped:
            log.warning("settings import skipped %d key(s): %s", len(skipped), ", ".join(skipped))
        return skipped

    # ------------------------------------------------------- introspection

    def snapshot(self) -> dict[str, object]:
        """Every setting with its effective value, secrets redacted.

        This is what the diagnostics bundle writes (NFR-700). Redaction is
        driven by the registry rather than a hand-maintained list, so a secret
        added later cannot be forgotten here.
        """
        values: dict[str, object] = {}
        for spec in specs():
            values[spec.key] = REDACTED if spec.secret else self.get(spec.key)
        return values

    def describe_group(self, group: SettingGroup) -> Iterator[tuple[SettingSpec, object]]:
        """The specs and effective values for one dialog tab."""
        for spec in group_specs(group):
            value = REDACTED if spec.secret else self.get(spec.key)
            yield spec, value

    def check_secrets(self) -> list[str]:
        """Keys whose stored secret cannot be decrypted on this machine.

        Run at start-up and shown on the diagnostics screen. A settings table
        restored from another PC decrypts nothing, and the site should be told
        which values to re-enter rather than discovering it when the day-end
        email fails to send.
        """
        unreadable: list[str] = []
        for spec in specs():
            if not spec.secret or not self.has_secret(spec.key):
                continue
            try:
                self.secret(spec.key)
            except SecretProtectionUnavailable:
                unreadable.append(spec.key)
        return unreadable

    def _require_secret(self, key: str) -> SettingSpec:
        spec = spec_for(key)
        if not spec.secret:
            raise TypeError(f"{key} is not a secret; read it with get()")
        return spec

    @staticmethod
    def registry_defaults() -> dict[str, str]:
        """FR-1302's documented defaults, for the installer and the manual."""
        return defaults()
