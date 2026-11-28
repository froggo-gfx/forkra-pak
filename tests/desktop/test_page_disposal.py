import pytest

pytestmark = pytest.mark.desktop_gui

ORIGIN = "http://127.0.0.1:1"


def _open(window, n):
    from PyQt6.QtCore import QUrl

    from fontrapak.tabs import TabState

    window.model.add_project("p", "p.fontra")
    tab_id = f"t{n}"
    window.open_tab(
        TabState(tab_id, "p", "fontoverview", ""),
        QUrl(f"{ORIGIN}/fontoverview.html?project=p"),
    )
    return tab_id


def test_closed_views_release_everything(qtbot):
    from fontrapak.window import DesktopWindow

    window = DesktopWindow(ORIGIN)
    qtbot.addWidget(window)
    forgotten = []
    window.menus = type(
        "Menus", (), {"forget": lambda self, page: forgotten.append(page)}
    )()
    baseline = window.stack.count()

    for cycle in range(5):
        tab_id = _open(window, cycle)
        view, bridge = window.views[tab_id], window.bridges[tab_id]
        failures = []
        bridge.request("x", {}, lambda ok, value: failures.append(value["code"]))
        window.show_page_error(tab_id, "stopped", can_reload=True)
        with qtbot.waitSignal(view.destroyed, timeout=5000):
            window.remove_page(tab_id)
        assert failures == ["page-disposed"]
        assert bridge.page_id in forgotten

    assert window.views == {} and window.bridges == {}
    assert window._projects == {} and window._readyGenerations == {}
    assert window._targets == {} and window._crashed == set()
    assert window._errorPanels == {}
    assert not [t for t in window.model.tabs if t.startswith("t")]
    qtbot.waitUntil(lambda: window.stack.count() == baseline, timeout=5000)
