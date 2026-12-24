"""Windows DPAPI secret protection -- FR-1301.

DPAPI is the right tool here because the product is a single offline Windows
PC with no key-management story of its own: Windows holds the master key, and
a secret encrypted on one machine is useless if the settings table is copied
to another. That last property is the one that matters -- a backup or a
support copy no longer carries working credentials.

**Machine scope, not user scope.** A weighbridge cabin PC is frequently used
by whichever Windows account happens to be logged in, and the product may
later run under a service account for scheduled backups. User-scoped
protection would encrypt the SMTP password for one Windows profile and leave
every other one unable to send email, with no symptom beyond "it worked
yesterday".

Machine scope means any local process can ask DPAPI to decrypt the blob, so
an application-specific entropy value is mixed in. That is not a secret -- it
is in this source file -- but it stops an unrelated tool that stumbles across
the settings table from reading the password with a two-line script, and it
is the most the platform offers without a password the operator would have to
type at every start-up.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass

from technowb.ports.secrets import SecretProtectionUnavailable

__all__ = ["DpapiSecretProtector", "dpapi_available"]

# CRYPTPROTECT_LOCAL_MACHINE. Defined here rather than imported from
# win32cryptcon so that importing this module does not require pywin32 --
# `dpapi_available()` has to be answerable on a machine without it.
_LOCAL_MACHINE = 0x4

# Mixed into every blob. Versioned so the scheme can be changed later without
# a value encrypted under the old entropy silently failing to decrypt: a
# future v2 reads v1 blobs by trying the old entropy on failure.
_ENTROPY = b"technowb/settings/v1"

_DESCRIPTION = "technowb setting"


def dpapi_available() -> bool:
    """Whether DPAPI can be used on this machine.

    Checked at start-up so a misconfigured install reports it on the
    diagnostics screen, rather than at the moment the operator first saves an
    SMTP password.
    """
    try:
        import win32crypt  # noqa: F401
    except ImportError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class DpapiSecretProtector:
    """FR-1301. Implements ``ports.secrets.SecretProtector``."""

    def protect(self, plaintext: str) -> str:
        """Encrypt, and return URL-safe base64 text for the settings column."""
        try:
            import win32crypt
        except ImportError as exc:  # pragma: no cover - Windows-only product
            raise SecretProtectionUnavailable(
                "pywin32 is not available, so secrets cannot be encrypted. "
                "The value has NOT been stored in the clear (FR-1301)."
            ) from exc

        try:
            blob = win32crypt.CryptProtectData(
                plaintext.encode("utf-8"),
                _DESCRIPTION,
                _ENTROPY,
                None,
                None,
                _LOCAL_MACHINE,
            )
        except Exception as exc:
            raise SecretProtectionUnavailable(f"DPAPI encryption failed: {exc}") from exc
        return base64.b64encode(bytes(blob)).decode("ascii")

    def unprotect(self, ciphertext: str) -> str:
        """Recover a protected value.

        A blob that will not decrypt is reported, never guessed at. The usual
        cause is a settings table restored from a different machine, which is
        exactly the case where returning something plausible would be worse
        than failing: the site would send email with stale credentials and
        wonder why nothing arrived.
        """
        try:
            import win32crypt
        except ImportError as exc:  # pragma: no cover - Windows-only product
            raise SecretProtectionUnavailable(
                "pywin32 is not available, so stored secrets cannot be read."
            ) from exc

        try:
            blob = base64.b64decode(ciphertext.encode("ascii"), validate=True)
        except (ValueError, UnicodeEncodeError) as exc:
            raise SecretProtectionUnavailable(
                "The stored secret is not valid base64 -- it was not written by "
                "this product, or the settings table has been edited by hand."
            ) from exc

        try:
            _description, plaintext = win32crypt.CryptUnprotectData(blob, _ENTROPY, None, None, 0)
        except Exception as exc:
            raise SecretProtectionUnavailable(
                "The stored secret could not be decrypted on this machine. "
                "If the database was restored from another PC, re-enter the "
                "value; it cannot be recovered."
            ) from exc
        return bytes(plaintext).decode("utf-8")
