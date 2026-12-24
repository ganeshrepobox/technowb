"""Turning a configured camera into something OpenCV can open -- FR-815, FR-820.

Two jobs, both pure.

The first is deciding what a source string *means*: `0` is a USB device
index, `rtsp://...` is a network stream, `192.168.1.108:554/cam` is a host
that wants a scheme put in front of it. The predecessor decided this in
three different places with three slightly different rules (AS-IS §A5).

The second is the one that matters on the owner's own site. Credentials go
into an RTSP URL as *userinfo*, before an `@`, and the predecessor composed
them with an f-string::

    return f"rtsp://{user}:{pwd}@{ip}"

The live camera password is `Techno@2025`, which produces::

    rtsp://admin:Techno@2025@192.168.1.108:554/cam/realmonitor?channel=1

FFmpeg splits userinfo at the *first* `@`, so it tries to reach a host
called `2025@192.168.1.108` with the password `Techno`, and the camera
simply never connects (defect D29). Every reserved character has the same
problem: `:` ends the username, `/` ends the authority, `#` starts a
fragment. They must be percent-encoded, and this module is where that
happens -- once, with tests, rather than at each call site.

Encoding here is deliberately idempotent: a `%` followed by two hex digits
is passed through as an existing escape rather than becoming `%25`. A
password pasted in already-encoded form survives, and so does one encoded
twice by a careless caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "NETWORK_SCHEMES",
    "CameraKind",
    "CameraSource",
    "build_stream_url",
    "encode_userinfo",
    "normalise_stream_url",
    "redact_url",
    "resolve_camera_source",
]

#: Schemes OpenCV should hand to the FFmpeg backend rather than treat as a
#: device path (AS-IS §A5, preserved as K14).
NETWORK_SCHEMES = ("rtsp://", "rtsps://", "http://", "https://")

#: RFC 3986 unreserved characters plus sub-delims: what may appear in
#: userinfo without an escape. Notably absent are `:` (which separates the
#: username from the password), `@` (which ends the userinfo) and `/`, `?`,
#: `#` (which end the authority).
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_SUB_DELIMS = frozenset("!$&()*+,;=") | {"'"}
_USERINFO_SAFE = _UNRESERVED | _SUB_DELIMS
_HEX = frozenset("0123456789abcdefABCDEF")

_AUTHORITY_END = "/?#"


class CameraKind(StrEnum):
    """How a resolved source should be opened."""

    #: A local USB camera, addressed by index.
    DEVICE_INDEX = "DEVICE_INDEX"
    #: An RTSP or HTTP stream, addressed by URL.
    NETWORK_URL = "NETWORK_URL"
    #: A file path or anything else OpenCV may understand. Preserved
    #: because the predecessor passed such sources through untouched, and a
    #: site may be pointing at a video file for a demonstration.
    OTHER = "OTHER"
    #: Nothing configured. Not an error -- most sites run one camera, or
    #: none at all.
    NONE = "NONE"


@dataclass(frozen=True, slots=True)
class CameraSource:
    """A camera's configuration, resolved to one openable thing."""

    kind: CameraKind
    #: Set for DEVICE_INDEX.
    device_index: int | None = None
    #: Set for NETWORK_URL and OTHER. Carries credentials, so it must never
    #: reach a log line or the screen -- use ``description`` for that.
    address: str = ""

    @property
    def is_configured(self) -> bool:
        return self.kind is not CameraKind.NONE

    @property
    def description(self) -> str:
        """Safe to log, show and audit: the password is removed.

        The predecessor wrote whole RTSP URLs into its log file, password
        and all, and that log travels to support (defect D14).
        """
        if self.kind is CameraKind.NONE:
            return "not configured"
        if self.kind is CameraKind.DEVICE_INDEX:
            return f"USB camera {self.device_index}"
        return redact_url(self.address)


def encode_userinfo(value: str) -> str:
    """Percent-encode one userinfo component -- FR-820.

    `Techno@2025` becomes `Techno%402025`. An existing `%40` is left alone,
    so encoding twice is harmless.
    """
    out: list[str] = []
    index = 0
    length = len(value)
    while index < length:
        character = value[index]
        if character in _USERINFO_SAFE:
            out.append(character)
            index += 1
            continue
        if (
            character == "%"
            and index + 2 < length
            and value[index + 1] in _HEX
            and value[index + 2] in _HEX
        ):
            # Already an escape. Passing it through is what makes this
            # idempotent; encoding it would give %2540 and a camera that
            # still refuses the password.
            out.append(value[index : index + 3])
            index += 3
            continue
        out.extend(f"%{byte:02X}" for byte in character.encode("utf-8"))
        index += 1
    return "".join(out)


def build_stream_url(
    host: str, *, username: str = "", password: str = "", scheme: str = "rtsp"
) -> str:
    """Compose a stream URL from a host and credentials -- FR-820.

    ``host`` may carry a port and a path (`192.168.1.108:554/cam/realmonitor`),
    which is how these cameras are written down on an installation sheet. If
    it already has a scheme it is normalised instead, so pasting a complete
    URL into the host field does the right thing.
    """
    host = host.strip()
    if not host:
        return ""
    if host.lower().startswith(NETWORK_SCHEMES):
        return normalise_stream_url(host, username=username, password=password)

    userinfo = _userinfo(username, password)
    return f"{scheme}://{userinfo}{host}"


def normalise_stream_url(url: str, *, username: str = "", password: str = "") -> str:
    """Re-encode the credentials in a URL that already has a scheme.

    This repairs a URL the predecessor composed, which is how an existing
    site's settings will arrive: `rtsp://admin:Techno@2025@host/path` is
    parsed from the *right* -- the host is what follows the last `@` -- and
    rewritten as `rtsp://admin:Techno%402025@host/path`.

    Explicit ``username``/``password`` arguments replace whatever the URL
    carries, so a site can keep the password in the settings field (where it
    is stored as a secret) rather than in the source field.
    """
    url = url.strip()
    scheme, separator, remainder = url.partition("://")
    if not separator:
        return url

    authority, tail = _split_authority(remainder)

    existing, had_userinfo, host = authority.rpartition("@")
    if not had_userinfo:
        host = authority
        existing = ""
    existing_user, _, existing_password = existing.partition(":")

    user = username.strip() or existing_user
    secret = password or existing_password
    return f"{scheme}://{_userinfo(user, secret)}{host}{tail}"


def redact_url(url: str) -> str:
    """The same URL with the password replaced, for logs and the screen."""
    scheme, separator, remainder = url.partition("://")
    if not separator:
        return url
    authority, tail = _split_authority(remainder)
    userinfo, had_userinfo, host = authority.rpartition("@")
    if not had_userinfo or ":" not in userinfo:
        return url
    user, _, _secret = userinfo.partition(":")
    return f"{scheme}://{user}:***@{host}{tail}"


def resolve_camera_source(raw: str, *, username: str = "", password: str = "") -> CameraSource:
    """Decide what a configured source string means -- FR-815.

    Order matters and follows the predecessor's (K14): an all-digit string
    is a USB device index, a known scheme is a network stream, a blank is
    nothing, and anything else is handed to OpenCV as written -- unless it
    reads as a host, in which case a URL is built from it.
    """
    raw = (raw or "").strip()
    if not raw:
        return CameraSource(kind=CameraKind.NONE)

    if raw.isdigit():
        return CameraSource(kind=CameraKind.DEVICE_INDEX, device_index=int(raw))

    if raw.lower().startswith(NETWORK_SCHEMES):
        return CameraSource(
            kind=CameraKind.NETWORK_URL,
            address=normalise_stream_url(raw, username=username, password=password),
        )

    if _looks_like_a_host(raw):
        return CameraSource(
            kind=CameraKind.NETWORK_URL,
            address=build_stream_url(raw, username=username, password=password),
        )

    return CameraSource(kind=CameraKind.OTHER, address=raw)


def _split_authority(remainder: str) -> tuple[str, str]:
    """Split `host/path?query` into its authority and everything after it."""
    cut = len(remainder)
    for position, character in enumerate(remainder):
        if character in _AUTHORITY_END:
            cut = position
            break
    return remainder[:cut], remainder[cut:]


def _userinfo(username: str, password: str) -> str:
    """The `user:pass@` prefix, encoded, or empty when there is no user."""
    user = encode_userinfo(username.strip())
    if not user:
        return ""
    if not password:
        return f"{user}@"
    return f"{user}:{encode_userinfo(password)}@"


def _looks_like_a_host(raw: str) -> bool:
    """A dotted address or a host:port, as written on an installation sheet.

    A deliberately narrow test: only a dotted-quad address qualifies. A
    Windows path, a video file and a bare hostname are all left for OpenCV
    to interpret as the predecessor did, because guessing wrong turns a
    working demonstration source into a camera that cannot be reached.
    """
    head = raw.split("/", 1)[0]
    if "\\" in raw or (len(head) > 1 and head[1] == ":" and head[0].isalpha()):
        return False
    host = head.rsplit(":", 1)[0] if head.count(":") == 1 else head
    labels = host.split(".")
    return len(labels) == 4 and all(label.isdigit() and label != "" for label in labels)
