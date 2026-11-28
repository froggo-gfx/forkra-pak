import sys

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import QMainWindow

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="WebView2")

VK_TAB, VK_W, VK_Z = 0x09, 0x57, 0x5A
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


def window_with(qtbot, *shortcuts):
    window = QMainWindow()
    qtbot.addWidget(window)
    actions = {}
    for text in shortcuts:
        action = QAction(text, window)
        action.setShortcut(QKeySequence(text))
        window.addAction(action)
        actions[text] = action
    return window, actions


def test_matches_window_shortcuts(qtbot):
    from fontrapak.webview2 import find_shortcut_action

    window, actions = window_with(qtbot, "Ctrl+W", "Ctrl+Tab", "Ctrl+Shift+Tab")
    assert find_shortcut_action(window, VK_W, CTRL) is actions["Ctrl+W"]
    assert find_shortcut_action(window, VK_TAB, CTRL) is actions["Ctrl+Tab"]
    assert (
        find_shortcut_action(window, VK_TAB, CTRL | SHIFT) is actions["Ctrl+Shift+Tab"]
    )


def test_leaves_page_shortcuts_alone(qtbot):
    from fontrapak.webview2 import find_shortcut_action

    window, actions = window_with(qtbot, "Ctrl+W")
    assert find_shortcut_action(window, VK_Z, CTRL) is None
    assert find_shortcut_action(window, VK_W, Qt.KeyboardModifier.NoModifier) is None
    actions["Ctrl+W"].setEnabled(False)
    assert find_shortcut_action(window, VK_W, CTRL) is None


def test_reserved_shortcuts_in_fontra_format(qtbot):
    import json

    from fontrapak.window import DesktopWindow

    window = DesktopWindow("http://127.0.0.1:1")
    qtbot.addWidget(window)
    for text, name in [
        ("Ctrl+W", "&Close View"),
        ("Ctrl+Shift+Tab", "Previous View"),
        ("Ctrl+Shift+H", "&Home"),
    ]:
        action = QAction(name, window)
        action.setShortcut(QKeySequence(text))
        window.addAction(action)
    reserved = window.reserved_shortcuts()
    assert {"baseKey": "w", "commandKey": True, "title": "Close View"} in reserved
    assert {
        "baseKey": "Tab",
        "commandKey": True,
        "shiftKey": True,
        "title": "Previous View",
    } in reserved
    assert {
        "baseKey": "h",
        "commandKey": True,
        "shiftKey": True,
        "title": "Home",
    } in reserved

    from fontrapak.bridge import DesktopBridge

    bridge = DesktopBridge("p", 0, "o")
    bridge.reserved_shortcuts = window.reserved_shortcuts
    sent = []
    bridge.send.connect(lambda text: sent.append(json.loads(text)))
    bridge.receive(
        json.dumps(
            dict(
                version=1,
                pageId="p",
                generation=0,
                requestId="hello",
                type="clientHello",
                payload={},
            )
        )
    )
    assert sent[0]["payload"]["reservedShortcuts"] == reserved
