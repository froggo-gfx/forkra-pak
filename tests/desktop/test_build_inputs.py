import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "requirements-desktop.lock"


@pytest.fixture
def build():
    spec = importlib.util.spec_from_file_location(
        "build_desktop", ROOT / "scripts/build_desktop.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_git_dependencies_are_commit_pinned():
    for line in LOCK.read_text().splitlines():
        if "git+https://" in line:
            assert re.search(r"@[0-9a-f]{40}(?:#|$)", line), line


def test_lock_pins_every_line_and_build_tools():
    names = set()
    for line in LOCK.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        assert "==" in line or re.search(r"@[0-9a-f]{40}", line), line
        names.add(re.split(r"[=@ ;]", line, maxsplit=1)[0].lower())
    assert {"hatchling", "hatch-vcs", "pyinstaller", "pytest", "pytest-qt"} <= names
    assert "fontra" not in names


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def fontra(tmp_path):
    root = tmp_path / "fontra"
    (root / "src-js").mkdir(parents=True)
    (root / "src-js/a.js").write_text("a")
    (root / "package-lock.json").write_text("{}")
    (root / "src/fontra").mkdir(parents=True)
    (root / "src/fontra/_version.py").write_text("v")
    (root / "src/fontra/licenses").mkdir()
    (root / "src/fontra/licenses/THIRD-PARTY-NOTICES.md").write_text("credits")
    (root / "src/fontra/licenses/Donor-MIT.txt").write_text("mit")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
    client = root / "src/fontra/client"
    (client / "js").mkdir(parents=True)
    (client / "js/app.js").write_text("app")
    return root


def test_asset_manifest_hashes_inputs_and_assets(build, fontra):
    build.write_asset_manifest(fontra)
    path = fontra / "src/fontra/client/desktop-build-manifest.json"
    manifest = json.loads(path.read_text())
    assert manifest["inputs"]["src-js/a.js"] == hashlib.sha256(b"a").hexdigest()
    assert "package-lock.json" in manifest["inputs"]
    assert "src/fontra/_version.py" not in manifest["inputs"]
    assert manifest["assets"] == {
        "src/fontra/client/js/app.js": hashlib.sha256(b"app").hexdigest()
    }
    assert str(fontra) not in path.read_text()


def test_dirty_checkout_is_rejected_unless_allowed(build, fontra):
    assert build.source_state(fontra, allow_dirty=False)["dirty"] is False
    (fontra / "src-js/a.js").write_text("edited")
    with pytest.raises(SystemExit):
        build.source_state(fontra, allow_dirty=False)
    state = build.source_state(fontra, allow_dirty=True)
    assert state["dirty"] is True and len(state["commit"]) == 40


def test_npm_cli_is_found_beside_npm(build, tmp_path, monkeypatch):
    cli = tmp_path / "node_modules/npm/bin/npm-cli.js"
    cli.parent.mkdir(parents=True)
    cli.write_text("")
    tools = {"node": str(tmp_path / "node.exe"), "npm": str(tmp_path / "npm.cmd")}
    monkeypatch.setattr(build.shutil, "which", tools.get)
    assert build.find_npm(None) == (tools["node"], cli)
    cli.unlink()
    with pytest.raises(SystemExit):
        build.find_npm(None)


def test_fontra_commit_from_a_git_install(build, monkeypatch):
    import importlib.metadata

    class Dist:
        def read_text(self, name):
            assert name == "direct_url.json"
            return json.dumps(
                {"url": "https://x", "vcs_info": {"vcs": "git", "commit_id": "abc"}}
            )

    monkeypatch.setattr(importlib.metadata, "distribution", lambda name: Dist())
    assert build.fontra_commit(Path("unused")) == {"commit": "abc", "dirty": False}


def test_fontra_commit_from_a_local_folder(build, monkeypatch, tmp_path):
    import importlib.metadata

    class Dist:
        def read_text(self, name):
            return json.dumps({"url": tmp_path.as_uri(), "dir_info": {}})

    monkeypatch.setattr(importlib.metadata, "distribution", lambda name: Dist())
    monkeypatch.setattr(build, "source_state", lambda path, dirty: path)
    assert build.fontra_commit(Path("unused")) == tmp_path


def test_missing_runtime_is_installed_once(qapp, monkeypatch, tmp_path):
    from fontrapak import webview2

    versions = [None, "156.0"]
    ran = tmp_path / "ran"
    monkeypatch.setattr(webview2, "runtime_version", lambda: versions.pop(0))
    monkeypatch.setattr(webview2, "sdk_dir", lambda: Path(sys.executable).parent)
    monkeypatch.setattr(webview2, "BOOTSTRAPPER", Path(sys.executable).name)
    monkeypatch.setattr(
        webview2, "BOOTSTRAPPER_ARGS", ["-c", f"open({str(ran)!r}, 'w').close()"]
    )
    assert webview2.ensure_runtime() is True
    assert ran.exists() and versions == []


def test_failed_install_explains_and_refuses(qapp, monkeypatch, tmp_path):
    from fontrapak import webview2

    shown = []
    monkeypatch.setattr(webview2, "runtime_version", lambda: None)
    monkeypatch.setattr(webview2, "sdk_dir", lambda: tmp_path)
    monkeypatch.setattr(
        webview2.QMessageBox, "critical", lambda *args: shown.append(args[2])
    )
    assert webview2.ensure_runtime() is False
    assert "WebView2" in shown[0] and webview2.RUNTIME_PAGE in shown[0]


def test_other_systems_are_refused(monkeypatch):
    import FontraPakMain

    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(SystemExit, match="only on Windows"):
        FontraPakMain.requireWindows()


def test_copy_credits(build, fontra, tmp_path):
    target = tmp_path / "licenses"
    build.copy_credits(fontra / build.CREDITS, target)
    assert {path.name for path in target.iterdir()} == {
        "LICENSE-Forkra.txt",
        "THIRD-PARTY-NOTICES.md",
        "Donor-MIT.txt",
    }


def test_build_runs_steps_in_order(build, fontra, tmp_path, monkeypatch):
    calls = []
    real = subprocess.run

    def run(cmd, **kw):
        if cmd[0] == "git":
            return real(cmd, **kw)
        calls.append((cmd, kw))

    monkeypatch.setattr(build.subprocess, "run", run)
    build.build_steps(fontra, tmp_path / "dist", "node.exe", Path("npm-cli.js"))
    commands = [" ".join(map(str, cmd[1:4])) for cmd, _ in calls]
    assert commands == [
        "-m pip install",
        "npm-cli.js ci",
        "npm-cli.js run bundle",
        "-m pip install",
        "-m pip check",
        "-m PyInstaller FontraPak.spec",
    ]
    assert calls[5][0][-2:] == ["--type", "standalone"]
    assert "--no-deps" in calls[0][0]
    assert calls[1][1]["cwd"] == fontra
    install = calls[3]
    assert install[1]["env"]["FONTRA_USE_PREBUILT_CLIENT"] == "1"
    assert {"--no-deps", "--no-build-isolation"} <= set(install[0])
    assert all(kw.get("check") for _, kw in calls)
    assert (fontra / "src/fontra/client/desktop-build-manifest.json").exists()


def test_build_manifest_has_no_personal_paths(build, fontra):
    manifest = build.build_manifest(fontra, allow_dirty=True)
    text = json.dumps(manifest)
    for key in ["python", "node", "qt", "pyinstaller"]:
        assert key in manifest["versions"]
    assert len(manifest["commits"]["fontra"]["commit"]) == 40
    assert any("fontra-compile" in name for name in manifest["commits"])
    assert str(Path.home()) not in text and str(fontra) not in text
    assert manifest["command"].startswith("python scripts/build_desktop.py")
