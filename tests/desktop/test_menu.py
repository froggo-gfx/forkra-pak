from PyQt6.QtWidgets import QMenuBar


def command(id, label, **extra):
    return (
        dict(
            id=id,
            kind="command",
            label=label,
            enabled=True,
            checked=None,
            shortcut="",
            children=[],
        )
        | extra
    )


def menu(id, label, children, **extra):
    return command(id, label, kind="menu", children=children) | extra


def make_adapter():
    from fontrapak.menu import MenuAdapter

    bar = QMenuBar()
    file_menu = bar.addMenu("&File")
    anchor = file_menu.addSeparator()
    file_menu.addAction("&Quit")
    window_menu = bar.addMenu("&Window")
    sent = []
    adapter = MenuAdapter(
        bar,
        lambda *args: sent.append(args),
        before=window_menu.menuAction(),
        file_anchor=anchor,
    )
    return bar, adapter, sent


EDIT = menu(
    "1",
    "Edit",
    [
        command("1/0", "Undo", shortcut="Ctrl+Z"),
        command("1/1", "", kind="separator"),
        command("1/2", "Cut & Paste", enabled=False),
        menu("1/3", "Layers", [command("1/3/0", "Grid", checked=True)]),
    ],
    menuKey="Edit",
)
FILE = menu(
    "0", "File", [menu("0/0", "Export As", [command("0/0/0", "TTF")])], menuKey="File"
)


def titles(bar):
    return [action.text() for action in bar.actions()]


def test_background_snapshot_cannot_replace_active_menu(qapp):
    _, adapter, sent = make_adapter()
    adapter.set_active("a")
    adapter.accept_snapshot("b", 2, [command("undo", "Undo", shortcut="Ctrl+Z")])
    assert adapter.action("undo") is None
    assert sent == []


def test_renders_and_dispatches_active_menu(qapp):
    bar, adapter, sent = make_adapter()
    adapter.set_active("a")
    adapter.accept_snapshot("a", 3, [FILE, EDIT])
    assert titles(bar) == ["&File", "Edit", "&Window"]
    assert adapter.action("1/0").text() == "Undo\tCtrl+Z"
    assert adapter.action("1/2").text() == "Cut && Paste"
    assert not adapter.action("1/2").isEnabled()
    assert adapter.action("1/3/0").isChecked()
    file_texts = [a.text() for a in bar.actions()[0].menu().actions()]
    assert file_texts[0] == "Export As" and file_texts[-1] == "&Quit"

    adapter.action("1/0").trigger()
    assert sent == [("a", 3, "1/0", adapter.current_modifiers())]


def test_switching_pages_removes_old_commands(qapp):
    bar, adapter, sent = make_adapter()
    adapter.set_active("a")
    adapter.accept_snapshot("a", 1, [FILE, EDIT])
    old = adapter.action("1/0")
    adapter.set_active(None)
    assert titles(bar) == ["&File", "&Window"]
    assert adapter.action("1/0") is None
    assert len(bar.actions()[0].menu().actions()) == 2
    old.trigger()
    assert sent == []
    adapter.set_active("a")
    assert adapter.action("1/0") is not None


def test_same_structure_updates_in_place(qapp):
    _, adapter, sent = make_adapter()
    adapter.set_active("a")
    adapter.accept_snapshot("a", 1, [EDIT])
    undo = adapter.action("1/0")
    disabled = EDIT | {
        "children": [EDIT["children"][0] | {"enabled": False}] + EDIT["children"][1:]
    }
    adapter.accept_snapshot("a", 2, [disabled])
    assert adapter.action("1/0") is undo and not undo.isEnabled()
    adapter.accept_snapshot("a", 3, [EDIT])
    undo.trigger()
    assert sent[-1][:3] == ("a", 3, "1/0")


def test_structural_change_rebuilds(qapp):
    _, adapter, _ = make_adapter()
    adapter.set_active("a")
    adapter.accept_snapshot("a", 1, [EDIT])
    adapter.accept_snapshot("a", 2, [menu("1", "Edit", [command("1/0", "Redo")])])
    assert adapter.action("1/0").text() == "Redo"
    assert adapter.action("1/2") is None


def test_opening_a_menu_requests_refresh(qapp):
    bar, adapter, _ = make_adapter()
    refreshed = []
    adapter.request_refresh = refreshed.append
    adapter.set_active("a")
    adapter.accept_snapshot("a", 1, [EDIT])
    bar.actions()[1].menu().aboutToShow.emit()
    assert refreshed == ["a"]


def test_menu_layout_is_prepared_before_first_hover(qtbot, monkeypatch):
    from PyQt6.QtWidgets import QMenu

    import fontrapak.menu as native_menu

    prepared = []

    class RecordingMenu(QMenu):
        def sizeHint(self):
            prepared.append(self)
            return super().sizeHint()

    monkeypatch.setattr(native_menu, "QMenu", RecordingMenu)
    bar, adapter, _ = make_adapter()
    qtbot.addWidget(bar)
    adapter.set_active("a")
    adapter.accept_snapshot("a", 1, [EDIT])
    for id in ("1", "1/3"):
        menu = adapter.action(id).menu()
        assert menu in prepared
        assert not menu.isVisible()


def test_submenus_have_no_hover_delay(qapp):
    from PyQt6.QtWidgets import QStyle

    from fontrapak.menu import MenuStyle

    style = MenuStyle()
    assert style.styleHint(QStyle.StyleHint.SH_Menu_SubMenuPopupDelay) == 0


def test_hover_refresh_updates_labels_without_closing_menu(qtbot):
    from PyQt6.QtCore import QPoint, QTimer

    bar, adapter, sent = make_adapter()
    qtbot.addWidget(bar)
    adapter.set_active("a")
    adapter.accept_snapshot("a", 1, [EDIT])
    edit = adapter.action("1").menu()
    undo = adapter.action("1/0")
    updated = EDIT | {
        "label": "Edit font",
        "children": [EDIT["children"][0] | {"label": "Undo Move", "shortcut": "Alt+Z"}]
        + EDIT["children"][1:],
    }
    adapter.request_refresh = lambda page: QTimer.singleShot(
        0, lambda: adapter.accept_snapshot(page, 2, [updated])
    )
    edit.popup(QPoint(50, 50))
    qtbot.waitUntil(lambda: adapter.active_revision == 2)
    assert adapter.action("1").menu() is edit
    assert edit.isVisible()
    assert edit.title() == "Edit font"
    assert adapter.action("1/0") is undo
    assert undo.text() == "Undo Move\tAlt+Z"
    undo.trigger()
    assert sent[-1][:3] == ("a", 2, "1/0")
    edit.close()


def test_removed_action_with_reused_id_is_rejected(qapp):
    _, adapter, sent = make_adapter()
    adapter.set_active("a")
    adapter.accept_snapshot("a", 1, [EDIT])
    old = adapter.action("1/0")
    adapter.accept_snapshot("a", 2, [menu("1", "Edit", [command("1/0", "Redo")])])
    old.trigger()
    assert sent == []


def test_real_page_menu_command(qtbot, server, tmp_path):
    import shutil
    import sys

    import pytest
    from PyQt6.QtCore import QUrl

    from fontrapak.menu import MenuAdapter
    from fontrapak.projects import project_url
    from fontrapak.window import DesktopWindow

    if sys.platform != "win32":
        pytest.skip("WebView2")
    font = tmp_path / "Light.ufo"
    shutil.copytree(
        __import__("pathlib").Path(__file__).resolve().parents[1]
        / "data/MutatorSansLightCondensed.ufo",
        font,
    )
    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    bar = window.appMenu
    window.attach_menus(
        MenuAdapter(bar, None, before=bar.addMenu("&Window").menuAction())
    )
    window.show()
    from fontrapak.tabs import TabState

    window.model.add_project("p", font.name)
    with qtbot.waitSignal(window.viewReady, timeout=30000) as ready:
        window.open_tab(
            TabState("p1", "p", "fontoverview", ""),
            QUrl(project_url(server.origin, font, False, "")),
        )
    assert ready.args[1:] == [True, ""]
    adapter = window.menus
    qtbot.waitUntil(lambda: adapter.active_page in adapter.snapshots, timeout=10000)
    keys = [item.get("menuKey") for item in adapter.snapshots[adapter.active_page][1]]
    assert keys == ["Settings", None, None, None, None, "File", "Edit", "View"]
    assert not [w for w in window.findChildren(QMenuBar) if w is not bar]

    kerning = adapter.snapshots[adapter.active_page][1][3]
    assert kerning["label"] == "Kerning"
    adapter.action(kerning["id"]).trigger()
    qtbot.waitUntil(lambda: len(window.views) == 2, timeout=10000)
    assert window.model.tabs[window.model.active_id].kind == "kerning"


def test_page_menu_replaces_the_native_one(qapp):
    from PyQt6.QtGui import QAction

    from fontrapak.menu import MenuAdapter

    bar = QMenuBar()
    settings = QAction("Settings", bar)
    bar.addAction(settings)
    adapter = MenuAdapter(bar, None, page_replaces={"Settings": settings})
    adapter.set_active("a")
    adapter.accept_snapshot("a", 1, [menu("0", "Settings", [], menuKey="Settings")])
    assert not settings.isVisible()
    adapter.set_active(None)
    assert settings.isVisible()


def test_tokens_follow_aliases_and_the_contrast_block():
    from fontrapak.theme import parse_tokens

    css = """
    :root { --grey: #111; /* a note */ --dark: #000; --text: var(--grey); }
    :root.contrast-theme { --text: var(--dark); }
    :root { --later: #222; }
    :root.dark-theme { --text: #fff; }
    """
    assert parse_tokens(css, False)["--text"] == "#111"
    contrast = parse_tokens(css, True)
    assert contrast["--text"] == "#000" and contrast["--later"] == "#222"


def test_extras_join_the_page_menu_or_stand_alone(qapp):
    from PyQt6.QtGui import QAction
    from PyQt6.QtWidgets import QMenuBar

    from fontrapak.menu import MenuAdapter

    bar = QMenuBar()
    window_menu = bar.addMenu("&Window")
    zoom = QAction("Zoom App In", bar)
    adapter = MenuAdapter(
        bar, None, before=window_menu.menuAction(), extras={"View": ("&View", [zoom])}
    )
    view = menu("2", "View", [command("2/0", "Zoom In")], menuKey="View")
    adapter.set_active("a")
    adapter.accept_snapshot("a", 1, [EDIT, view])
    view_menu = adapter.action("2").menu()
    assert [a.text() for a in view_menu.actions() if not a.isSeparator()] == [
        "Zoom In",
        "Zoom App In",
    ]

    adapter.set_active(None)
    titles = [a.text() for a in bar.actions()]
    assert titles == ["&View", "&Window"]
    assert bar.actions()[0].menu().actions() == [zoom]


def test_symbol_keys_are_named(qapp):
    # The menu font lacks these symbols; drawing one searched every installed font.
    _, adapter, _ = make_adapter()
    adapter.set_active("a")
    edit = menu(
        "1",
        "Edit",
        [
            command("1/0", "Delete", shortcut="\u2326"),
            command("1/1", "Next", shortcut="Ctrl+\u2192"),
        ],
    )
    adapter.accept_snapshot("a", 1, [edit])
    assert adapter.action("1/0").text() == "Delete\tDel"
    assert adapter.action("1/1").text() == "Next\tCtrl+\u2192"
