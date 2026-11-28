import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_startup_args(tmp_path):
    from fontrapak.smoke import startup_args

    font = tmp_path / "A.fontra"
    font.mkdir()
    result = tmp_path / "r.json"
    argv = ["pak", "test-startup", "--probe-result", str(result), str(font)]
    assert startup_args(argv) == (True, result.resolve(), [str(font.resolve())])
    assert startup_args(["pak", str(font)]) == (False, None, [str(font.resolve())])
    assert startup_args(["pak", "--engine=webview2"]) == (False, None, [])


def test_probe_records_stages(qapp, tmp_path):
    from fontrapak.smoke import StartupProbe

    path = tmp_path / "r.json"
    probe = StartupProbe(path, expect_view=True)
    probe.stage("server")
    probe.fail("view", "broken font")
    data = json.loads(path.read_text())
    assert data["ok"] is False and data["stage"] == "view"
    assert data["error"] == "broken font"
    probe.succeed()
    assert json.loads(path.read_text())["ok"] is False


# Whole-app runs under pythonw.exe, which has no stdout/stderr.


def _pythonw():
    candidate = Path(sys.executable).with_name("pythonw.exe")
    return candidate if candidate.exists() else None


def _run(tmp_path, *paths):
    result = tmp_path / "result.json"
    env = {**os.environ, "FONTRA_PAK_LOG_DIR": str(tmp_path / "logs")}
    completed = subprocess.run(
        [_pythonw(), ROOT / "FontraPakMain.py", "test-startup"]
        + ["--probe-result", result, *paths],
        cwd=ROOT,
        env=env,
        timeout=120,
    )
    return completed.returncode, json.loads(result.read_text(encoding="utf-8"))


@pytest.mark.desktop_e2e
@pytest.mark.skipif(sys.platform != "win32", reason="pythonw.exe")
def test_pythonw_startup_opens_a_font(tmp_path):
    from fontra.backends.populate import createNewFontAndPopulate

    font = tmp_path / "Probe.fontra"
    asyncio.run(createNewFontAndPopulate(font))
    code, result = _run(tmp_path, font)
    assert result["ok"], result
    assert result["stage"] == "stopped" and code == 0
    assert list((tmp_path / "logs").glob("*.log"))


@pytest.mark.desktop_e2e
@pytest.mark.skipif(sys.platform != "win32", reason="pythonw.exe")
def test_pythonw_startup_reports_a_broken_font(tmp_path):
    broken = tmp_path / "Broken.ufo"
    broken.mkdir()
    code, result = _run(tmp_path, broken)
    assert not result["ok"] and result["stage"] == "view" and code != 0
