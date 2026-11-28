import sys

import pytest

pytestmark = pytest.mark.desktop_gui

ORIGIN = "http://127.0.0.1:1"
FONT = ORIGIN + "/fontoverview.html?project=C:/a.fontra"


@pytest.fixture
def window(qtbot):
    from PyQt6.QtCore import QUrl

    from fontrapak.tabs import TabState
    from fontrapak.window import DesktopWindow

    window = DesktopWindow(ORIGIN)
    qtbot.addWidget(window)
    window.model.add_project("a", "a.fontra")
    window.open_tab(TabState("a1", "a", "fontoverview", ""), QUrl(FONT))
    return window


def urls(window):
    return {tab: view.url().toString() for tab, view in window.views.items()}


def test_named_target_reuses_its_view(window):
    info = ORIGIN + "/fontinfo.html?project=C:/a.fontra#axes-panel"
    first = window.open_view("a1", info, "fontra.fontinfo.C:/a.fontra")
    second = window.open_view(
        "a1", info.replace("axes", "sources"), "fontra.fontinfo.C:/a.fontra"
    )
    assert first == second
    assert window.model.tabs[first].project_key == "a"
    assert window.model.tabs[first].kind == "fontinfo"
    assert urls(window)[first].endswith("#sources-panel")
    assert window.model.active_id == first


def test_unnamed_targets_open_independent_views(window):
    editor = ORIGIN + "/editor.html?project=C:/a.fontra"
    assert window.open_view("a1", editor, "") != window.open_view("a1", editor, "")
    assert len(window.model.groups["a"].tab_ids) == 3


def test_settings_are_global(window):
    tab = window.open_view(
        "a1", ORIGIN + "/applicationsettings.html", "fontra.applicationsettings"
    )
    assert window.model.tabs[tab].project_key is None
    assert tab == window.open_view(
        "a1", ORIGIN + "/applicationsettings.html#x", "fontra.applicationsettings"
    )


@pytest.mark.parametrize(
    "url",
    [
        ORIGIN + "/fontinfo.html?project=C:/other.fontra",
        ORIGIN + "/api/secret",
        "http://127.0.0.1:1.evil.test/fontinfo.html?project=C:/a.fontra",
        "file:///C:/secret.txt",
    ],
)
def test_rejected_views(window, url):
    assert window.open_view("a1", url, "") is None
    assert list(window.views) == ["a1"]


def test_closed_named_view_is_recreated(window):
    info = ORIGIN + "/fontinfo.html?project=C:/a.fontra"
    first = window.open_view("a1", info, "fontra.fontinfo.x")
    window.remove_page(first)
    assert window.open_view("a1", info, "fontra.fontinfo.x") not in (None, first)


@pytest.mark.skipif(sys.platform != "win32", reason="WebView2")
def test_webview2_window_open_is_routed(qtbot, server):
    import json

    from PyQt6.QtCore import QUrl

    from fontrapak.window import DesktopWindow

    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    window.show()
    with qtbot.waitSignal(window.viewReady, timeout=30000):
        view = window.add_page(
            "settings", QUrl(server.origin + "/applicationsettings.html")
        )
    script = "window.open('/applicationsettings.html#a', 'fontra.named'); 1"
    for _ in range(2):
        with qtbot.waitSignal(window.pageAdded, timeout=2000, raising=False):
            view.runJavaScript(script, lambda _: None)
    qtbot.wait(500)
    assert len(window.views) == 2
    assert json.dumps(sorted(window.views)).count("settings") == 1
