import json

import pytest
from PyQt6.QtCore import QMimeData, QPointF, Qt
from PyQt6.QtGui import QDropEvent

from fontrapak.grouped_tabs import MIME_TYPE, GroupedTabStrip
from fontrapak.tabs import HOME, TabsModel, TabState

pytestmark = pytest.mark.desktop_gui


def test_collapse_retains_page(qtbot, server):
    from PyQt6.QtCore import QUrl

    from fontrapak.window import DesktopWindow

    window = DesktopWindow()
    window.origin = server.origin
    qtbot.addWidget(window)
    window.model.add_project("a", "Family")
    window.model.add_tab(TabState("a1", "a", "editor", "Editor"))
    page = window.add_page("a1", QUrl(server.origin + "/applicationsettings.html"))
    window.activate_tab("a1")
    window.model.collapse("a", True)
    window.apply_model()
    assert window.stack.currentWidget() is page
    assert window.views["a1"] is page

    window.activate_tab(HOME)
    assert window.stack.currentWidget() is window.home
    assert window.views["a1"] is page

    with qtbot.waitSignal(window.activeChanged) as changed:
        window.cycle(1)
    assert changed.args == ["a1"]
    assert window.stack.currentWidget() is page
    assert not window.model.groups["a"].collapsed

    window.remove_page("a1")
    assert window.model.groups == {}
    assert window.stack.currentWidget() is window.home


def make_strip(qtbot):
    model = TabsModel()
    for key, count in (("a", 3), ("b", 1)):
        model.add_project(key, key.upper())
        for i in range(1, count + 1):
            model.add_tab(TabState(f"{key}{i}", key, "editor", f"{key}{i}"))
    model.add_tab(TabState("settings", None, "settings", "Settings"))
    strip = GroupedTabStrip(model)
    qtbot.addWidget(strip)
    strip.resize(1200, strip.height())
    strip.show()
    qtbot.waitExposed(strip)
    return model, strip


def test_strip_buttons_follow_model(qtbot):
    model, strip = make_strip(qtbot)
    assert set(strip.tabButtons) == {"settings", "a1", "a2", "a3", "b1"}
    model.activate("a2")
    model.collapse("a", True)
    strip.render()
    assert set(strip.tabButtons) == {"settings", "b1"}
    assert strip.groupButtons["a"].text() == "a2 (3)"

    with qtbot.waitSignal(strip.collapseRequested) as collapse:
        strip.groupButtons["a"].click()
    assert collapse.args == ["a", False]
    with qtbot.waitSignal(strip.activateRequested) as activate:
        strip.tabButtons["b1"].click()
    assert activate.args == ["b1"]


def drop(strip, payload, target_button, right_side):
    mime = QMimeData()
    mime.setData(MIME_TYPE, json.dumps(payload).encode())
    x = target_button.width() - 2 if right_side else 2
    point = target_button.mapTo(strip, target_button.rect().topLeft())
    event = QDropEvent(
        QPointF(point.x() + x, point.y() + 4),
        Qt.DropAction.MoveAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    return strip._dropTarget(event)


def test_drop_reorders_within_group_only(qtbot):
    model, strip = make_strip(qtbot)
    signal, item, index = drop(
        strip, {"kind": "tab", "id": "a1"}, strip.tabButtons["a3"], True
    )
    assert (signal, item, index) == (strip.moveTabRequested, "a1", 2)
    signal, item, index = drop(
        strip, {"kind": "tab", "id": "a3"}, strip.tabButtons["a1"], False
    )
    assert index == 0
    assert (
        drop(strip, {"kind": "tab", "id": "a1"}, strip.tabButtons["b1"], True) is None
    )
    assert (
        drop(strip, {"kind": "tab", "id": HOME}, strip.tabButtons["settings"], True)
        is None
    )
    _, _, index = drop(
        strip, {"kind": "tab", "id": "settings"}, strip.tabButtons["settings"], False
    )
    assert index == 1


def test_drop_moves_groups(qtbot):
    model, strip = make_strip(qtbot)
    signal, item, index = drop(
        strip, {"kind": "group", "id": "a"}, strip.groupButtons["b"], True
    )
    assert (signal, item, index) == (strip.moveGroupRequested, "a", 1)
    assert (
        drop(strip, {"kind": "group", "id": "zzz"}, strip.groupButtons["b"], True)
        is None
    )
    assert (
        drop(strip, {"kind": "bogus", "id": "a"}, strip.groupButtons["b"], True) is None
    )


@pytest.mark.parametrize(
    "project_key,kind,title,label",
    [
        (
            "a",
            "fontoverview",
            r"Font Overview — C:\Users\me\Fonts\Family.fontra",
            "Family",
        ),
        ("a", "fontoverview", "Font Overview — Family.ufo", "Family"),
        ("a", "page", r"Font Overview — C:\Users\me\Family.fontra", "Font Overview"),
        ("a", "editor", "Glyph Editor — Family.fontra", "Glyph Editor"),
        ("a", "fontoverview", "Untitled — ", "Untitled"),
        ("a", "page", "No separator", "No separator"),
        ("a", "page", "", "Loading…"),
        (None, "page", "Application Settings — x", "Application Settings — x"),
    ],
)
def test_tab_label(project_key, kind, title, label):
    from fontrapak.grouped_tabs import tab_label

    assert tab_label(TabState("t", project_key, kind, title)) == label
