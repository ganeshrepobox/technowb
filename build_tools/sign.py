"""Code-sign a built artifact -- NFR-505.

    python build_tools/sign.py dist/technowb-setup-0.1.0.exe

Without a signature, every new customer gets a Windows SmartScreen warning on
first install. For a paid product that is a poor first impression, and
support will field the calls.

Azure Trusted Signing rather than a traditional OV certificate: since 2023 OV
certificates require a hardware token, which cannot be used from CI and is
awkward for a small vendor. Trusted Signing works from a pipeline.

Configuration comes from the environment so no secret is ever committed:

    AZURE_TENANT_ID
    AZURE_CLIENT_ID
    AZURE_CLIENT_SECRET
    TRUSTED_SIGNING_ENDPOINT      e.g. https://eus.codesigning.azure.net
    TRUSTED_SIGNING_ACCOUNT
    TRUSTED_SIGNING_PROFILE
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

REQUIRED_ENV = (
    "AZURE_TENANT_ID",
    "AZURE_CLIENT_ID",
    "AZURE_CLIENT_SECRET",
    "TRUSTED_SIGNING_ENDPOINT",
    "TRUSTED_SIGNING_ACCOUNT",
    "TRUSTED_SIGNING_PROFILE",
)


def _find_signtool() -> str | None:
    found = shutil.which("signtool")
    if found:
        return found
    # The Windows SDK does not add signtool to PATH. Search the usual place,
    # newest SDK first.
    sdk_root = Path(r"C:\Program Files (x86)\Windows Kits\10\bin")
    if sdk_root.exists():
        candidates = sorted(sdk_root.glob("*/x64/signtool.exe"), reverse=True)
        if candidates:
            return str(candidates[0])
    return None


def verify(artifact: Path, signtool: str) -> int:
    print(f"\n--- Verifying {artifact.name}")
    result = subprocess.run([signtool, "verify", "/pa", "/v", str(artifact)], check=False)
    return result.returncode


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2

    artifact = Path(sys.argv[1]).resolve()
    if not artifact.exists():
        return int(bool(print(f"ERROR: {artifact} does not exist. Build it first.")))

    signtool = _find_signtool()
    if not signtool:
        print(
            "ERROR: signtool.exe not found.\n"
            "  Install the Windows SDK (Signing Tools component), or add signtool to PATH."
        )
        return 1

    missing = [name for name in REQUIRED_ENV if not os.environ.get(name)]
    if missing:
        print(
            "ERROR: Trusted Signing is not configured. Missing environment variables:\n"
            + "\n".join(f"  {name}" for name in missing)
            + "\n\nSee the module docstring. Never commit these values."
        )
        return 1

    metadata = Path(__file__).parent / "trusted-signing.json"
    metadata.write_text(
        "{\n"
        f'  "Endpoint": "{os.environ["TRUSTED_SIGNING_ENDPOINT"]}",\n'
        f'  "CodeSigningAccountName": "{os.environ["TRUSTED_SIGNING_ACCOUNT"]}",\n'
        f'  "CertificateProfileName": "{os.environ["TRUSTED_SIGNING_PROFILE"]}"\n'
        "}\n",
        encoding="utf-8",
    )

    try:
        print(f"--- Signing {artifact.name}")
        result = subprocess.run(
            [
                signtool,
                "sign",
                "/v",
                "/fd",
                "SHA256",
                "/tr",
                "http://timestamp.acs.microsoft.com",
                "/td",
                "SHA256",
                "/dlib",
                "Azure.CodeSigning.Dlib.dll",
                "/dmdf",
                str(metadata),
                str(artifact),
            ],
            check=False,
        )
        if result.returncode != 0:
            print(f"\nFAILED: signing returned {result.returncode}")
            return result.returncode
    finally:
        # Contains the account and profile name; do not leave it on disk.
        metadata.unlink(missing_ok=True)

    return verify(artifact, signtool)


if __name__ == "__main__":
    sys.exit(main())
