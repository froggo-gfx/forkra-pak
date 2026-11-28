"""Native Qt menus from the active page's Fontra menu snapshot. Shortcuts stay with Fontra (menus
only display them);
commands go to the publishing page while it is active.
"""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QApplication, QMenu, QProxyStyle, QStyle

KINDS = {"menu", "command", "separator"}
TOGGLE_ROOM = 26  # the toggle and its gap, see titlebar.menu_style


class MenuStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_Menu_SubMenuPopupDelay:
            return 0
        return super().styleHint(hint, option, widget, returnData)


def _clean(items, depth=0):
    if not isinstance(items, list) or depth > 8:
        return []
    return [
        dict(
            id=str(item.get("id", "")),
            kind=item.get("kind") if item.get("kind") in KINDS else "separator",
            label=str(item.get("label") or ""),
            enabled=item.get("enabled") is True,
            checked=None if item.get("checked") is None else bool(item["checked"]),
            shortcut=str(item.get("shortcut") or ""),
            children=_clean(item.get("children"), depth + 1),
            menuKey=item.get("menuKey"),
        )
        for item in items
        if isinstance(item, dict)
    ]


# Symbol keys are spelled out, as Windows does: the menu font lacks them, and Qt would search every
# installed font (over a second). Arrows exist and stay.
KEY_NAMES = str.maketrans(
    {
        "⌦": "Del",
        "⌫": "Backspace",
        "⇥": "Tab",
        "↵": "Enter",
        "␣": "Space",
        "⌂": "Home",
        "⌧": "Num Lock",
        "⇞": "PgUp",
        "⇟": "PgDn",
        "⇪": "Caps Lock",
    }
)


def _text(item):
    text = item["label"].replace("&", "&&")
    if not item["shortcut"]:
        return text
    return f"{text}\t{item['shortcut'].translate(KEY_NAMES)}"


def _shape(items):
    return [
        (item["id"], item["kind"], item.get("menuKey"), _shape(item["children"]))
        for item in items
    ]


class MenuAdapter:
    def __init__(
        self,
        menu_bar,
        send_command,
        before=None,
        file_anchor=None,
        extras=None,
        page_replaces=None,
    ):
        self.menu_bar = menu_bar
        self.send_command = send_command
        self.before = before
        self.file_anchor = file_anchor
        # menuKey -> (title, [QAction]): Pak items appended to that Fontra menu, or their own menu
        # if the page lacks it.
        self.extras = extras or {}
        # menuKey -> QAction: Pak menus for pages without that Fontra menu.
        self.page_replaces = page_replaces or {}
        self.request_refresh = lambda page_id: None
        self.snapshots = {}  # page_id → (revision, items)
        self.active_page = None
        self.active_revision = None
        self._shape = None
        self._actions = {}
        self._added = []  # (widget, action) pairs this adapter inserted

    def set_active(self, page_id):
        self.active_page = page_id
        self._render()

    def accept_snapshot(self, page_id, revision, items):
        self.snapshots[page_id] = (revision, _clean(items))
        if page_id == self.active_page:
            self._render()

    def forget(self, page_id):
        self.snapshots.pop(page_id, None)
        if page_id == self.active_page:
            self._render()

    def action(self, command_id):
        return self._actions.get(command_id)

    def current_modifiers(self):
        modifiers = QApplication.keyboardModifiers()
        M = Qt.KeyboardModifier
        return {
            "ctrlKey": bool(modifiers & M.ControlModifier),
            "shiftKey": bool(modifiers & M.ShiftModifier),
            "altKey": bool(modifiers & M.AltModifier),
            "metaKey": bool(modifiers & M.MetaModifier),
        }

    def _render(self):
        revision, items = self.snapshots.get(self.active_page, (None, []))
        shape = _shape(items)
        if shape == self._shape:
            self.active_revision = revision
            for item in _walk(items):
                action = self._actions.get(item["id"])
                if action is not None:
                    _apply(action, item)
            return
        for widget, action in self._added:
            widget.removeAction(action)
            if action.menu() is not None:
                action.menu().hide()  # never leave a stale popup open
                action.menu().deleteLater()
            else:
                action.deleteLater()
        self._added = []
        self._actions = {}
        self._shape = shape
        self.active_revision = revision
        # Page items before Fontra's File go above Pak's File menu, the rest below.
        file_menu = self.file_anchor.parent() if self.file_anchor is not None else None
        anchor = self.before
        if file_menu is not None and any(i.get("menuKey") == "File" for i in items):
            anchor = file_menu.menuAction()
        for item in items:
            if item.get("menuKey") == "File" and file_menu is not None:
                for child in item["children"]:
                    if child["kind"] == "command" and not child["enabled"]:
                        continue  # placeholders such as a disabled New/Open
                    self._insert(file_menu, self.file_anchor, child)
                anchor = self.before
            else:
                self._insert(self.menu_bar, anchor, item)
        keys = {item.get("menuKey") for item in items}
        for key, action in self.page_replaces.items():
            action.setVisible(key not in keys)
        for key, (title, actions) in self.extras.items():
            if key in keys:
                menu = self._actions[
                    next(i["id"] for i in items if i.get("menuKey") == key)
                ].menu()
                menu.addSeparator()
            else:
                menu = QMenu(title, self.menu_bar)
                self.menu_bar.insertAction(self.before, menu.menuAction())
                self._added.append((self.menu_bar, menu.menuAction()))
            menu.addActions(actions)
        prepare_menus(self.menu_bar)

    def _insert(self, widget, before, item):
        if item["kind"] == "separator":
            action = QAction(widget)
            action.setSeparator(True)
        elif item["kind"] == "menu":
            menu = QMenu(item["label"].replace("&", "&&"), widget)
            menu.aboutToShow.connect(
                lambda: self.active_page and self.request_refresh(self.active_page)
            )
            for child in item["children"]:
                self._insert(menu, None, child)
            action = menu.menuAction()
        else:
            action = QAction(widget)
            action.triggered.connect(
                lambda checked=False, action=action, page=self.active_page, id=item[
                    "id"
                ]: self._trigger(action, page, id)
            )
        _apply(action, item)
        widget.insertAction(before, action)
        self._added.append((widget, action))
        self._actions[item["id"]] = action

    def _trigger(self, action, page_id, command_id):
        if page_id != self.active_page or self._actions.get(command_id) is not action:
            return
        self.send_command(
            page_id, self.active_revision, command_id, self.current_modifiers()
        )


def _walk(items):
    for item in items:
        yield item
        yield from _walk(item["children"])


def prepare_menus(menu):
    for action in menu.actions():
        if action.menu() is not None:
            prepare_menus(action.menu())
    menu.ensurePolished()
    hint = menu.sizeHint()
    # Qt omits the toggle from the menu width, clipping shortcuts.
    if any(action.isCheckable() for action in menu.actions()):
        menu.setMinimumWidth(hint.width() + TOGGLE_ROOM)


def _apply(action, item):
    if item["kind"] == "separator":
        return
    action.setText(_text(item))
    if item["kind"] == "command":
        action.setCheckable(item["checked"] is not None)
        action.setChecked(bool(item["checked"]))
    action.setEnabled(bool(item["enabled"]))
