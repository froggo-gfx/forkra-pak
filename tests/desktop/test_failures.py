import pytest

pytestmark = pytest.mark.desktop_gui

ORIGIN = "http://127.0.0.1:1"


@pytest.fixture
def window(qtbot):
    from PyQt6.QtCore import QUrl

    from fontrapak.window import DesktopWindow

    window = DesktopWindow(ORIGIN)
    qtbot.addWidget(window)
    window.add_page("a", QUrl(ORIGIN + "/applicationsettings.html"))
    return window


def test_renderer_failure_does_not_reload(window, monkeypatch):
    from PyQt6.QtWidgets import QPushButton

    view = window.views["a"]
    reloaded = []
    monkeypatch.setattr(view, "reload", lambda: reloaded.append(True))
    window.show_page_error("a", "Renderer stopped", can_reload=True)
    assert reloaded == []
    assert window.views["a"] is view
    assert window.stack.currentWidget() is not view
    button = window.findChild(QPushButton, "reload-a")
    assert button is not None
    button.click()
    assert reloaded == [True]
    assert window.stack.currentWidget() is view


def test_error_panel_close_removes_the_tab(window):
    from PyQt6.QtWidgets import QPushButton

    window.show_page_error("a", "Server stopped", can_reload=False)
    assert window.findChild(QPushButton, "reload-a") is None
    window.findChild(QPushButton, "close-a").click()
    assert "a" not in window.views


def test_backend_lost_marks_every_page(window):
    from PyQt6.QtCore import QUrl

    window.add_page("b", QUrl(ORIGIN + "/applicationsettings.html"))
    failed = []
    for tab_id, bridge in window.bridges.items():
        bridge.request("x", {}, lambda ok, value: failed.append(value["code"]))
    window.backend_lost("The Fontra server stopped.")
    assert sorted(failed) == ["backend-lost", "backend-lost"]
    assert set(window._errorPanels) == {"a", "b"}
    window.bridges["a"].new_document()
    window.close_all("quit")
    assert window.views == {}
