"""Builds the Windows desktop app from pinned inputs.

python scripts/build_desktop.py --fontra <fontra fork> --output dist
python scripts/build_desktop.py --fontra <fontra fork> --type browser
python scripts/build_desktop.py --fontra <fontra fork> --check

Run with a fresh virtual environment's Python. Order: locked dependencies, client bundle (npm
ci, npm run bundle), asset manifest,
the Fontra checkout (without npm, verified by its build hook), pip check, PyInstaller.
"""

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fontrapak import __version__  # noqa: E402

LOCK = ROOT / "requirements-desktop.lock"
CLIENT = Path("src/fontra/client")
ASSET_MANIFEST = CLIENT / "desktop-build-manifest.json"
BUNDLE_INPUTS = ["src-js", "package.json", "package-lock.json", "webpack.config.cjs"]
NOT_INPUTS = {"src/fontra/_version.py", ASSET_MANIFEST.as_posix()}
APP_NAMES = {"standalone": "Forkra", "browser": "Forkra Browser"}
CREDITS = Path("src/fontra/licenses")
NOTICE_FILE = re.compile(r"(LICEN[CS]E|COPYING|NOTICE|AUTHORS)", re.IGNORECASE)


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(cwd, *args):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True)


def write_asset_manifest(fontra_path: Path) -> None:
    """Hashes the bundle inputs and built assets; Fontra's build hook checks them with
    FONTRA_USE_PREBUILT_CLIENT=1."""
    tracked = _git(fontra_path, "ls-files", "-z", "--", *BUNDLE_INPUTS).split("\0")
    inputs = {
        name: _sha256(fontra_path / name)
        for name in sorted(tracked)
        if name and name not in NOT_INPUTS and (fontra_path / name).is_file()
    }
    assets = {
        path.relative_to(fontra_path).as_posix(): _sha256(path)
        for path in sorted((fontra_path / CLIENT).rglob("*"))
        if path.is_file() and path.relative_to(fontra_path).as_posix() not in NOT_INPUTS
    }
    (fontra_path / ASSET_MANIFEST).write_text(
        json.dumps({"inputs": inputs, "assets": assets}, indent=1, sort_keys=True),
        encoding="utf-8",
    )


def source_state(path, allow_dirty):
    """A checkout's commit and cleanliness; dirty checkouts are refused unless allowed (and then
    not reproducible)."""
    commit = _git(path, "rev-parse", "HEAD").strip()
    dirty = bool(_git(path, "status", "--porcelain", "--untracked-files=no").strip())
    if dirty and not allow_dirty:
        sys.exit(
            f"{path.name} has uncommitted changes. Commit them, or pass "
            "--allow-dirty for a non-reproducible development build."
        )
    return {"commit": commit, "dirty": dirty}


def find_npm(npm_cli):
    """node.exe and npm's JS CLI, avoiding `.cmd` shell dispatch."""
    node = shutil.which("node")
    if node is None:
        sys.exit("node was not found on PATH")
    if npm_cli is None:
        npm = shutil.which("npm")
        if npm is None:
            sys.exit("npm was not found on PATH")
        npm_cli = Path(npm).parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
    npm_cli = Path(npm_cli)
    if not npm_cli.is_file() or npm_cli.name != "npm-cli.js":
        sys.exit(f"npm's CLI script was not found: {npm_cli}")
    return node, npm_cli


def lock_lines():
    return [
        line
        for line in LOCK.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]


def check_inputs(fontra_path, allow_dirty, require_bundle):
    problems = []
    for line in lock_lines():
        if "git+" in line and not re.search(r"@[0-9a-f]{40}(?:#|$)", line):
            problems.append(f"Git dependency not pinned to a commit: {line}")
        elif "git+" not in line and "==" not in line:
            problems.append(f"requirement not pinned: {line}")
        if re.match(r"fontra\s*(==|@)", line, re.IGNORECASE):
            problems.append("the lock must not contain fontra itself")
    if sys.platform != "win32" or platform.machine() != "AMD64":
        problems.append("the desktop build needs 64-bit x64 Windows")
    if sys.maxsize <= 2**32:
        problems.append("a 64-bit Python is required")
    if require_bundle:
        for view in ["editor", "fontoverview", "fontinfo", "applicationsettings"]:
            if not (fontra_path / CLIENT / f"{view}.html").is_file():
                problems.append(f"client bundle missing: {view}.html")
    if not (fontra_path / CREDITS / "THIRD-PARTY-NOTICES.md").is_file():
        problems.append(f"credits missing: {CREDITS}")
    source_state(ROOT, allow_dirty)
    source_state(fontra_path, allow_dirty)
    return problems


def build_steps(fontra_path, output_path, node, npm_cli, build_type="standalone"):
    python = sys.executable
    run = subprocess.run
    run(
        [python, "-m", "pip", "install", "--no-deps", "-r", str(LOCK)],
        cwd=ROOT,
        check=True,
    )
    run([node, str(npm_cli), "ci"], cwd=fontra_path, check=True)
    run([node, str(npm_cli), "run", "bundle"], cwd=fontra_path, check=True)
    write_asset_manifest(fontra_path)
    run(
        [python, "-m", "pip", "install", "--no-deps", "--no-build-isolation"]
        + ["-e", str(fontra_path)],
        cwd=ROOT,
        env={**os.environ, "FONTRA_USE_PREBUILT_CLIENT": "1"},
        check=True,
    )
    run([python, "-m", "pip", "check"], cwd=ROOT, check=True)
    run(
        [python, "-m", "PyInstaller", "FontraPak.spec", "--noconfirm"]
        + ["--distpath", str(output_path), "--", "--type", build_type],
        cwd=ROOT,
        check=True,
    )


def _version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def build_manifest(fontra_path, allow_dirty):
    try:
        from PyQt6.QtCore import QT_VERSION_STR
    except ImportError:
        QT_VERSION_STR = None
    node = shutil.which("node")
    nodeVersion = (
        subprocess.run([node, "--version"], capture_output=True, text=True).stdout
        if node
        else ""
    ).strip()
    commits = {
        "forkra": source_state(ROOT, allow_dirty),
        "fontra": source_state(fontra_path, allow_dirty),
    }
    for line in lock_lines():
        match = re.match(r"([\w.-]+) @ git\+(\S+?)@([0-9a-f]{40})", line)
        if match:
            commits[match.group(1)] = {"url": match.group(2), "commit": match[3]}
    dirty = any(c.get("dirty") for c in commits.values())
    return {
        "reproducible": not dirty,
        "versions": {
            "python": platform.python_version(),
            "node": nodeVersion,
            "qt": QT_VERSION_STR,
            "pyqt6": _version("PyQt6"),
            "pyinstaller": _version("pyinstaller"),
        },
        "commits": commits,
        "version": __version__,
        "command": "python scripts/build_desktop.py --fontra <fontra checkout>"
        + (" --allow-dirty" if allow_dirty else ""),
    }


def copy_notices(destination):
    for dist in importlib.metadata.distributions():
        name = dist.metadata["Name"]
        for file in dist.files or []:
            if NOTICE_FILE.search(Path(file).name):
                source = Path(dist.locate_file(file))
                if source.is_file():
                    target = destination / name / Path(file).name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)


def copy_credits(credits_path, destination):
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "LICENSE", destination / "LICENSE-Forkra.txt")
    shutil.copytree(credits_path, destination, dirs_exist_ok=True)


def fontra_commit(fontra_package):
    try:
        info = json.loads(
            importlib.metadata.distribution("fontra").read_text("direct_url.json")
        )
    except (TypeError, ValueError):
        info = {}
    commit = info.get("vcs_info", {}).get("commit_id")
    if commit:
        return {"commit": commit, "dirty": False}
    # Folder installs record their source; there is no checkout around the package.
    url = info.get("url", "")
    if url.startswith("file:"):
        return source_state(Path(url2pathname(urlparse(url).path)), True)
    return source_state(fontra_package.parents[1], True)


def fetch_sdk_if_missing():
    sdk = ROOT / "fontrapak/webview2_sdk"
    if not (
        (sdk / "WebView2.tlb").exists()
        and (sdk / "MicrosoftEdgeWebview2Setup.exe").exists()
    ):
        subprocess.run(
            [sys.executable, "scripts/fetch_webview2_sdk.py"], cwd=ROOT, check=True
        )


def finish_app(app, fontra_package, command):
    """What PyInstaller misses: licenses and build info for Home."""
    copy_notices(app / "licenses")
    copy_credits(fontra_package / "licenses", app / "licenses")
    commits = {
        "forkra": source_state(ROOT, True),
        "fontra": fontra_commit(fontra_package),
    }
    manifest = {
        "reproducible": not any(c.get("dirty") for c in commits.values()),
        "commits": commits,
        "command": command,
    }
    (app / "build-manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fontra", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--type", choices=list(APP_NAMES), default="standalone")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--npm-cli", type=Path)
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args(argv)
    fontra_path = args.fontra.resolve()
    output_path = args.output.resolve()

    problems = check_inputs(fontra_path, args.allow_dirty, require_bundle=args.check)
    node, npm_cli = find_npm(args.npm_cli)
    if problems:
        sys.exit("\n".join(problems))
    if args.check:
        print("build inputs are valid")
        return

    build_steps(fontra_path, output_path, node, npm_cli, args.type)
    app = output_path / APP_NAMES[args.type]
    copy_notices(app / "licenses")
    copy_credits(fontra_path / CREDITS, app / "licenses")
    manifest = json.dumps(build_manifest(fontra_path, args.allow_dirty), indent=2)
    (app / "build-manifest.json").write_text(manifest, encoding="utf-8")
    (ROOT / "docs/desktop/build-manifest.json").write_text(manifest, encoding="utf-8")
    print(f"built {app / (APP_NAMES[args.type] + '.exe')}")


if __name__ == "__main__":
    main()
