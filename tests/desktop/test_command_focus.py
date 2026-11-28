import ctypes
import json
import shutil
import sys
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.desktop_gui,
    pytest.mark.skipif(sys.platform != "win32", reason="WebView2"),
]

FONT = Path(__file__).resolve().parents[1] / "data/MutatorSansLightCondensed.ufo"

SETUP = """
(() => {
  const input = document.createElement("input");
  input.id = "probe";
  input.value = "abc";
  document.body.appendChild(input);
  input.focus();
  input.setSelectionRange(1, 2);
  window.__blurred = 0;
  input.addEventListener("blur", () => window.__blurred++);
  return 1;
})()
"""

STATE = """
({
  active: document.activeElement?.id,
  start: document.getElementById("probe").selectionStart,
  end: document.getElementById("probe").selectionEnd,
  focused: document.hasFocus(),
})
"""


def js(qtbot, view, script):
    out = {}
    view.runJavaScript(script, lambda text: out.update(v=text))
    qtbot.waitUntil(lambda: "v" in out, timeout=5000)
    return json.loads(out["v"]) if out["v"] else None


def test_menu_command_returns_focus_to_page(qtbot, server, tmp_path):
    from PyQt6.QtCore import QUrl
    from PyQt6.QtWidgets import QLineEdit

    from fontrapak.menu import MenuAdapter
    from fontrapak.projects import project_url
    from fontrapak.tabs import TabState
    from fontrapak.window import DesktopWindow

    font = tmp_path / "Light.ufo"
    shutil.copytree(FONT, font)
    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    bar = window.appMenu
    window.attach_menus(MenuAdapter(bar, None))
    other = QLineEdit(window)
    window.show()
    window.model.add_project("p", font.name)
    with qtbot.waitSignal(window.viewReady, timeout=30000):
        view = window.open_tab(
            TabState("p1", "p", "fontoverview", ""),
            QUrl(project_url(server.origin, font, False, "")),
        )
    adapter = window.menus
    qtbot.waitUntil(lambda: adapter.active_page in adapter.snapshots, timeout=10000)
    # A console-started test cannot take the foreground by activateWindow.
    ctypes.windll.user32.SwitchToThisWindow(int(window.winId()), True)
    qtbot.waitUntil(window.isActiveWindow, timeout=5000)
    window.focus_page("p1")
    js(qtbot, view, SETUP)
    qtbot.waitUntil(lambda: js(qtbot, view, STATE)["focused"], timeout=5000)

    other.setFocus()
    qtbot.waitUntil(lambda: not js(qtbot, view, STATE)["focused"], timeout=5000)

    zoom = next(
        item
        for menu in adapter.snapshots[adapter.active_page][1]
        if menu["menuKey"] == "View"
        for item in menu["children"]
        if item["enabled"]
    )
    adapter.action(zoom["id"]).trigger()
    qtbot.waitUntil(lambda: js(qtbot, view, STATE)["focused"], timeout=5000)
    assert js(qtbot, view, STATE) == {
        "active": "probe",
        "start": 1,
        "end": 2,
        "focused": True,
    }


def test_page_reads_clipboard_without_prompt(qtbot, server):
    from PyQt6.QtCore import QUrl
    from PyQt6.QtWidgets import QApplication

    from fontrapak.window import DesktopWindow

    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    window.show()
    with qtbot.waitSignal(window.viewReady, timeout=30000):
        view = window.add_page("s", QUrl(server.origin + "/applicationsettings.html"))
    ctypes.windll.user32.SwitchToThisWindow(int(window.winId()), True)
    qtbot.waitUntil(window.isActiveWindow, timeout=5000)
    window.focus_page("s")
    QApplication.clipboard().setText("from Qt")
    js(
        qtbot,
        view,
        "navigator.clipboard.readText().then("
        "(t) => { window.__clip = t; }, (e) => { window.__clip = 'error ' + e; }); 1",
    )
    qtbot.waitUntil(
        lambda: js(qtbot, view, "window.__clip ?? null") is not None, timeout=5000
    )
    assert js(qtbot, view, "window.__clip") == "from Qt"


def test_page_full_screen_fills_the_window(qtbot, server):
    from PyQt6.QtCore import QUrl

    from fontrapak.window import DesktopWindow

    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    window.show()
    with qtbot.waitSignal(window.viewReady, timeout=30000):
        view = window.add_page("s", QUrl(server.origin + "/applicationsettings.html"))
    js(qtbot, view, "document.documentElement.requestFullscreen(); 1")
    qtbot.waitUntil(window.isFullScreen, timeout=5000)
    assert not window.titleBar.isVisible()
    js(qtbot, view, "document.exitFullscreen(); 1")
    qtbot.waitUntil(lambda: not window.isFullScreen(), timeout=5000)
    assert window.titleBar.isVisible()


def test_app_menu_takes_keys_from_page_and_returns_focus(qtbot, server, tmp_path):
    from PyQt6.QtCore import QUrl
    from pytestqt.exceptions import TimeoutError as WaitTimeout

    from fontrapak.projects import project_url
    from fontrapak.tabs import TabState
    from fontrapak.window import DesktopWindow

    VK_RETURN, VK_ESCAPE, VK_DOWN = 0x0D, 0x1B, 0x28

    def in_front():
        return ctypes.windll.user32.GetForegroundWindow() == int(window.winId())

    def press(key):
        # keybd_event types into whatever is in front, even another app.
        if not in_front():
            pytest.skip("lost the foreground to another app")
        ctypes.windll.user32.keybd_event(key, 0, 0, 0)
        ctypes.windll.user32.keybd_event(key, 0, 2, 0)

    font = tmp_path / "Light.ufo"
    shutil.copytree(FONT, font)
    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    menu = window.appMenu
    first = menu.addAction("First")
    second = menu.addAction("Second")
    triggered = []
    second.triggered.connect(lambda: triggered.append(True))
    window.show()
    window.model.add_project("p", font.name)
    with qtbot.waitSignal(window.viewReady, timeout=30000):
        view = window.open_tab(
            TabState("p1", "p", "fontoverview", ""),
            QUrl(project_url(server.origin, font, False, "")),
        )
    ctypes.windll.user32.SwitchToThisWindow(int(window.winId()), True)
    # isActiveWindow alone can be true while another app has the foreground.
    try:
        qtbot.waitUntil(in_front, timeout=5000)
    except WaitTimeout:
        pytest.skip("Windows kept this window out of the foreground")
    qtbot.waitUntil(window.isActiveWindow, timeout=5000)
    window.focus_page("p1")
    js(qtbot, view, SETUP)
    qtbot.waitUntil(lambda: js(qtbot, view, STATE)["focused"], timeout=5000)
    expected = {"active": "probe", "start": 1, "end": 2, "focused": True}

    menu.popup(
        window.titleBar.logo.mapToGlobal(window.titleBar.logo.rect().bottomLeft())
    )
    qtbot.waitUntil(menu.isVisible, timeout=5000)
    press(VK_DOWN)
    qtbot.waitUntil(lambda: menu.activeAction() is first, timeout=5000)
    press(VK_ESCAPE)
    qtbot.waitUntil(lambda: not menu.isVisible(), timeout=5000)
    qtbot.waitUntil(lambda: js(qtbot, view, STATE) == expected, timeout=5000)

    menu.popup(
        window.titleBar.logo.mapToGlobal(window.titleBar.logo.rect().bottomLeft())
    )
    qtbot.waitUntil(menu.isVisible, timeout=5000)
    press(VK_DOWN)
    qtbot.waitUntil(lambda: menu.activeAction() is first, timeout=5000)
    press(VK_DOWN)
    qtbot.waitUntil(lambda: menu.activeAction() is second, timeout=5000)
    press(VK_RETURN)
    qtbot.waitUntil(lambda: triggered == [True], timeout=5000)
    qtbot.waitUntil(lambda: js(qtbot, view, STATE) == expected, timeout=5000)
