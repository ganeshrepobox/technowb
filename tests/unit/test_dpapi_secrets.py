"""Windows DPAPI secret protection -- FR-1301.

These run against the real DPAPI rather than a stub, because the properties
being asserted are the platform's, not ours: that the ciphertext does not
contain the plaintext, that a tampered blob fails rather than decrypting to
something plausible, and that a value encrypted with different entropy cannot
be read back.
"""

from __future__ import annotations

import base64
import sys

import pytest

from technowb.adapters.dpapi_secrets import DpapiSecretProtector, dpapi_available
from technowb.ports.secrets import SecretProtectionUnavailable

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not dpapi_available(),
    reason="DPAPI is Windows-only; the product ships for Windows only",
)

PASSWORD = "smtp-p@ssw0rd-!"


@pytest.fixture
def protector() -> DpapiSecretProtector:
    return DpapiSecretProtector()


def test_a_secret_round_trips(protector: DpapiSecretProtector) -> None:
    assert protector.unprotect(protector.protect(PASSWORD)) == PASSWORD


def test_the_ciphertext_does_not_contain_the_plaintext(
    protector: DpapiSecretProtector,
) -> None:
    """D14 in one assertion."""
    ciphertext = protector.protect(PASSWORD)
    assert PASSWORD not in ciphertext
    assert PASSWORD.encode() not in base64.b64decode(ciphertext)


def test_the_stored_form_is_ascii_text(protector: DpapiSecretProtector) -> None:
    """It goes into a text column, so it must survive the trip unchanged."""
    ciphertext = protector.protect(PASSWORD)
    assert ciphertext.isascii()
    assert ciphertext == ciphertext.strip()


def test_encrypting_twice_gives_different_ciphertext(
    protector: DpapiSecretProtector,
) -> None:
    """Otherwise the settings table would reveal that two cameras share a
    password, which is exactly the sort of thing it should not say."""
    assert protector.protect(PASSWORD) != protector.protect(PASSWORD)


def test_an_empty_string_round_trips(protector: DpapiSecretProtector) -> None:
    """A cleared password is still a value the store has to hold."""
    assert protector.unprotect(protector.protect("")) == ""


def test_a_unicode_secret_survives(protector: DpapiSecretProtector) -> None:
    """Passwords are typed by people, including people using a rupee sign."""
    secret = "पासवर्ड-₹500"
    assert protector.unprotect(protector.protect(secret)) == secret


def test_a_long_secret_survives(protector: DpapiSecretProtector) -> None:
    secret = "x" * 2048
    assert protector.unprotect(protector.protect(secret)) == secret


# ------------------------------------------------------------- failures


def test_a_tampered_blob_is_refused(protector: DpapiSecretProtector) -> None:
    """DPAPI authenticates the blob, so an edited settings row fails loudly
    rather than decrypting to garbage that gets used as a password."""
    raw = bytearray(base64.b64decode(protector.protect(PASSWORD)))
    raw[len(raw) // 2] ^= 0xFF
    with pytest.raises(SecretProtectionUnavailable, match="could not be decrypted"):
        protector.unprotect(base64.b64encode(bytes(raw)).decode("ascii"))


@pytest.mark.parametrize("ciphertext", ["", "not base64 at all!", "zzzz", "hunter2"])
def test_a_value_that_is_not_a_blob_is_refused(
    protector: DpapiSecretProtector, ciphertext: str
) -> None:
    """Covers the case that matters most: a settings table edited by hand to
    put the password in as plain text. It must not be handed back as though
    it had been protected."""
    with pytest.raises(SecretProtectionUnavailable):
        protector.unprotect(ciphertext)


def test_the_failure_message_tells_the_site_what_to_do(
    protector: DpapiSecretProtector,
) -> None:
    """A restored-from-another-PC database is the common cause, and the value
    genuinely cannot be recovered -- so the message says to re-enter it."""
    raw = bytearray(base64.b64decode(protector.protect(PASSWORD)))
    raw[0] ^= 0xFF
    with pytest.raises(SecretProtectionUnavailable) as excinfo:
        protector.unprotect(base64.b64encode(bytes(raw)).decode("ascii"))
    message = str(excinfo.value)
    assert "re-enter" in message
    assert "another PC" in message


def test_entropy_is_required_to_decrypt() -> None:
    """The application-specific entropy is what stops an unrelated local
    process reading the settings table with a two-line script.

    Machine-scoped DPAPI lets any local process call CryptUnprotectData, so
    without entropy the encryption would protect the backup copy and nothing
    else.
    """
    import win32crypt

    protected = DpapiSecretProtector().protect(PASSWORD)
    blob = base64.b64decode(protected)
    with pytest.raises(Exception, match="(?i)invalid|error"):
        win32crypt.CryptUnprotectData(blob, None, None, None, 0)
