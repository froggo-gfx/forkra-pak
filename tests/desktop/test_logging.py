import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_scrub_hides_the_home_folder_with_either_slash():
    from fontrapak.smoke import scrub

    home = str(Path.home())
    assert home not in scrub(f"open {home}{os.sep}Font.ufo")
    assert scrub(f"{home.replace(os.sep, '/').upper()}/Font.ufo") == "~/Font.ufo"
    assert scrub("no path") == "no path"
    drive, rest = home.split(os.sep, 1)
    posix = rest.replace(os.sep, "/")
    assert scrub(f"{drive}\\/{posix}/F.ufo") == "~/F.ufo"
    assert home.replace("\\", "\\\\") not in scrub(repr(home))  # a repr doubles "\"


def test_session_marker_reports_only_an_unclean_end(tmp_path, monkeypatch):
    from fontrapak import smoke

    monkeypatch.setenv("FONTRA_PAK_LOG_DIR", str(tmp_path))
    assert smoke.begin_session() is False
    assert smoke.begin_session() is True
    smoke.end_session()
    assert smoke.begin_session() is False


def test_uncaught_exception_reaches_the_log_and_the_report(tmp_path):
    script = """
import sys
sys.path.insert(0, sys.argv[1])
from fontrapak.smoke import setup_logging
setup_logging("server")
raise ValueError("boom")
"""
    env = {**os.environ, "FONTRA_PAK_LOG_DIR": str(tmp_path)}
    subprocess.run([sys.executable, "-c", script, str(ROOT)], env=env, check=False)
    assert "ValueError: boom" in (tmp_path / "server.log").read_text(encoding="utf-8")
    assert (tmp_path / "server-fault.log").exists()

    report = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]);"
            "from fontrapak.smoke import crash_report; print(crash_report())",
            str(ROOT),
        ],
        env=env,
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout
    assert "Forkra 0.1.0" in report and "ValueError: boom" in report


def test_page_errors_are_logged_up_to_a_limit(qapp, caplog):
    from fontrapak.bridge import MAX_PAGE_ERRORS, DesktopBridge

    bridge = DesktopBridge("page", 3, "http://localhost:1")
    envelope = dict(
        version=1,
        pageId="page",
        generation=0,
        requestId="page-error",
        type="pageError",
        payload={"message": "boom", "source": "editor.js", "line": 7, "stack": "at x"},
    )
    with caplog.at_level(logging.ERROR, logger="fontrapak.bridge"):
        for _ in range(MAX_PAGE_ERRORS + 5):
            bridge.receive(json.dumps(envelope))
    messages = [record.getMessage() for record in caplog.records]
    assert "page error: boom (editor.js:7)\nat x" in messages
    assert len(messages) == MAX_PAGE_ERRORS + 1


@pytest.mark.desktop_gui
@pytest.mark.skipif(sys.platform != "win32", reason="WebView2")
def test_real_page_errors_reach_the_log(qtbot, server, tmp_path, caplog):
    from PyQt6.QtCore import QUrl

    from fontrapak.projects import project_url
    from fontrapak.tabs import TabState
    from fontrapak.window import DesktopWindow

    font = tmp_path / "Light.ufo"
    shutil.copytree(ROOT / "tests/data/MutatorSansLightCondensed.ufo", font)
    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    window.show()
    window.model.add_project("p", font.name)
    with qtbot.waitSignal(window.viewReady, timeout=30000):
        view = window.open_tab(
            TabState("p1", "p", "fontoverview", ""),
            QUrl(project_url(server.origin, font, False, "")),
        )
    with caplog.at_level(logging.ERROR, logger="fontrapak.bridge"):
        view.runJavaScript(
            'setTimeout(() => { throw new Error("thrown-probe"); });'
            'Promise.reject(new Error("rejected-probe")); 1'
        )
        qtbot.waitUntil(
            lambda: "thrown-probe" in caplog.text and "rejected-probe" in caplog.text,
            timeout=5000,
        )
