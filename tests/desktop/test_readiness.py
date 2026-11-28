import json

import pytest

pytestmark = pytest.mark.desktop_gui

ORIGIN = "http://127.0.0.1:1"


def say(bridge, kind, payload, generation=None, request_id="r1"):
    bridge.receive(
        json.dumps(
            dict(
                version=1,
                pageId=bridge.page_id,
                generation=bridge.generation if generation is None else generation,
                requestId=request_id,
                type=kind,
                payload=payload,
            )
        )
    )


def ready(ok=True, project="C:/a b/Family.fontra", error=None):
    return dict(ok=ok, kind="editor", projectIdentifier=project, error=error)


@pytest.fixture
def window(qtbot):
    from PyQt6.QtCore import QUrl

    from fontrapak.window import DesktopWindow

    window = DesktopWindow(ORIGIN)
    qtbot.addWidget(window)
    url = QUrl(ORIGIN + "/editor.html")
    url.setQuery("project=C:/a%20b/Family.fontra")
    window.add_page("a1", url)
    events = []
    window.viewReady.connect(lambda *args: events.append(args))
    bridge = window.bridges["a1"]
    replies = []
    bridge.send.connect(lambda text: replies.append(json.loads(text)))
    say(bridge, "clientHello", {}, generation=0, request_id="hello")
    return window, bridge, events, replies


def test_ready_once_per_document(window):
    _, bridge, events, replies = window
    say(bridge, "pageReady", ready())
    say(bridge, "pageReady", ready(), request_id="r2")
    assert events == [("a1", True, "")]
    assert replies[-1]["payload"]["ok"] is False
    say(bridge, "clientHello", {}, generation=0, request_id="hello")
    say(bridge, "pageReady", ready(ok=False, error="bad font"))
    assert events[-1] == ("a1", False, "bad font")


def test_ready_focuses_the_active_page(window, monkeypatch):
    window_, bridge, _, _ = window
    focused = []
    monkeypatch.setattr(window_, "focus_page", focused.append)
    monkeypatch.setattr(window_.model, "active_id", "a1", raising=False)
    say(bridge, "pageReady", ready())
    assert focused == ["a1"]


def test_ready_rejects_other_project(window):
    _, bridge, events, replies = window
    say(bridge, "pageReady", ready(project="C:/other.fontra"))
    assert events == []
    assert replies[-1]["payload"]["error"]["code"] == "operation-failed"


def test_settings_page_has_no_project(qtbot):
    from PyQt6.QtCore import QUrl

    from fontrapak.window import DesktopWindow

    window = DesktopWindow(ORIGIN)
    qtbot.addWidget(window)
    window.add_page("settings", QUrl(ORIGIN + "/applicationsettings.html"))
    events = []
    window.viewReady.connect(lambda *args: events.append(args))
    bridge = window.bridges["settings"]
    say(bridge, "clientHello", {}, generation=0, request_id="hello")
    say(bridge, "pageReady", ready(project=None) | {"kind": "applicationsettings"})
    assert events == [("settings", True, "")]


FONT = (
    __import__("pathlib").Path(__file__).resolve().parents[1]
    / "data/MutatorSansLightCondensed.ufo"
)


def test_real_pages_report_readiness(qtbot, server, tmp_path):
    import shutil
    import sys

    from PyQt6.QtCore import QUrl

    from fontrapak.projects import project_url
    from fontrapak.window import DesktopWindow

    if sys.platform != "win32":
        pytest.skip("WebView2")
    good = tmp_path / "a b#+é" / "Light.ufo"
    shutil.copytree(FONT, good)
    bad = tmp_path / "Broken.ufo"
    bad.mkdir()

    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    window.show()
    events = []
    window.viewReady.connect(lambda *args: events.append(args))
    for tab_id, path in [("good", good), ("bad", bad)]:
        window.add_page(tab_id, QUrl(project_url(server.origin, path, False, "")))
    window.add_page("settings", QUrl(server.origin + "/applicationsettings.html"))

    qtbot.waitUntil(lambda: len(events) == 3, timeout=30000)
    results = {tab_id: (ok, error) for tab_id, ok, error in events}
    assert results["good"] == (True, "")
    assert results["settings"] == (True, "")
    assert results["bad"][0] is False and results["bad"][1]
