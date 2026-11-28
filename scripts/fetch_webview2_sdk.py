"""Downloads the pinned WebView2 SDK files: WebView2.tlb, x64 WebView2Loader.dll and the runtime
setup program,
into fontrapak/webview2_sdk/ (not committed). Run once after checkout:

python scripts/fetch_webview2_sdk.py
"""

import hashlib
import io
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

VERSION = "1.0.4191.47"
SHA256 = "f492bbf547d0da329553b6727435b677579b1e9f91cc9e4a1ad029366d5f23d0"
URL = (
    "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/"
    f"{VERSION}/microsoft.web.webview2.{VERSION}.nupkg"
)
BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
FILES = {
    "WebView2.tlb": "WebView2.tlb",
    "build/native/x64/WebView2Loader.dll": "WebView2Loader.dll",
    "LICENSE.txt": "LICENSE.txt",
}

destination = Path(__file__).resolve().parent.parent / "fontrapak" / "webview2_sdk"


def main():
    print(f"downloading {URL}")
    data = urllib.request.urlopen(URL).read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        sys.exit(f"checksum mismatch: {digest}")
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        names = set(package.namelist())
        for source, target in FILES.items():
            if source not in names:
                if source == "LICENSE.txt":
                    continue
                sys.exit(f"{source} missing from package")
            (destination / target).write_bytes(package.read(source))
    (destination / "VERSION").write_text(VERSION + "\n")
    print(f"WebView2 SDK {VERSION} -> {destination}")


def fetch_bootstrapper():
    """Microsoft's runtime setup program; unversioned, so its signature is checked."""
    path = destination / "MicrosoftEdgeWebview2Setup.exe"
    print(f"downloading {BOOTSTRAPPER_URL}")
    path.write_bytes(urllib.request.urlopen(BOOTSTRAPPER_URL).read())
    signature = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"$s = Get-AuthenticodeSignature -LiteralPath '{path}'; "
            '"$($s.Status) $($s.SignerCertificate.Subject)"',
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    if not signature.startswith("Valid") or "Microsoft Corporation" not in signature:
        path.unlink()
        sys.exit(f"the setup program has a bad signature: {signature}")


if __name__ == "__main__":
    main()
    fetch_bootstrapper()
