"""The secret-protection port -- FR-1301.

The predecessor kept the SMTP password, both camera passwords and its licence
material in cleartext in a world-readable JSON file next to the executable
(defect D14). Anyone with file access to the cabin PC -- which, on a
weighbridge, is anyone who can reach the keyboard -- could read them, and a
support engineer taking a diagnostics copy carried them out of the building.

The port exists so the settings service never sees a plaintext secret on its
way to the database, and so the tests can use a reversible stand-in without
the production path ever having a "no encryption" mode to fall into.
"""

from __future__ import annotations

from typing import Protocol

__all__ = ["SecretProtectionUnavailable", "SecretProtector"]


class SecretProtectionUnavailable(RuntimeError):
    """Encryption could not be performed.

    Raised rather than falling back to storing the value in the clear. A
    fallback is how D14 would come back: silently, on one unlucky machine,
    discovered by whoever reads the settings table next.
    """


class SecretProtector(Protocol):
    """Encrypts and decrypts a single secret value.

    Both directions work in ``str`` so the result can go straight into the
    settings table's text column; the implementation is responsible for its
    own encoding.
    """

    def protect(self, plaintext: str) -> str:
        """Encrypt ``plaintext`` into storable text."""
        ...

    def unprotect(self, ciphertext: str) -> str:
        """Recover the plaintext written by ``protect``."""
        ...
