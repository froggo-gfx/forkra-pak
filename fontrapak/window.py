"""The desktop application window: grouped tab strip above live embedded pages."""

import ctypes
import itertools
import json
import logging
import os
import sys
import time
import uuid
from urllib.parse import parse_qs, urlsplit

from PyQt6.QtCore import QEvent, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .bridge import DesktopBridge, bootstrap_script
from .close import CloseCoordinator
from .projects import is_internal
from .tabs import HOME, TabsModel, TabState
from .titlebar import TitleBar

if sys.platform == "win32":
    from . import native_frame
else:
    native_frame = None

_popupCounter = itertools.count(1)
logger = logging.getLogger(__name__)

APP_TITLE = "Forkra"
CLOSE_NOTICE_MS = 10_000
SPARE_DELAY_MS = 1000  # Delay after a view is ready before loading the spare editor.
VIEW_KINDS = {
    "editor",
    "fontoverview",
    "fontinfo",
    "kerning",
    "components",
    "applicationsettings",
}
RESIZE_MARGIN = 4  # px around the frameless window that resize it


def _project_of(url):
    """The `project` query value, decoded like the page's URLSearchParams."""
    if not isinstance(url, QUrl):
        return None
    query = urlsplit(bytes(url.toEncoded()).decode("ascii")).query
    return parse_qs(query).get("project", [None])[0]


class DesktopWindow(QMainWindow):
    pageAdded = pyqtSignal(str, object)  # tab_id, view widget
    activeChanged = pyqtSignal(str)
    closeTabRequested = pyqtSignal(str)
    closeProjectRequested = pyqtSignal(str)
    viewReady = pyqtSignal(str, bool, str)  # tab_id, ok, error

    def __init__(self, origin=None, parent=None):
        super().__init__(parent)
        self.origin = origin
        self.model = TabsModel()
        self.views = {}
        self.bridges = {}
        # message type → handler(tab_id, message) -> dict | None
        self.bridge_handlers = {"pageReady": self._pageReady}
        self._projects = {}  # tab_id → project identifier the page was opened with
        self._readyGenerations = {}  # tab_id → generation that reported readiness
        self._targets = {}  # (project_key, window.open target name) → tab_id
        self.menus = None
        self.bridge_handlers["menuSnapshot"] = self._menuSnapshot
        self.bridge_handlers["settingsPatch"] = self._settingsPatch
        self.settings_snapshot = dict  # () -> durable preferences, see DesktopApp
        self.on_settings_patch = None  # (changes: dict) -> revision, see DesktopApp
        self._crashed = set()  # tab_ids that can no longer answer or save
        self._errorPanels = {}  # tab_id → panel shown instead of the view
        # Opt-in timing (FONTRA_PAK_MEASURE): ms from tab activation to the next event-loop turn.
        self.measurements = [] if os.environ.get("FONTRA_PAK_MEASURE") else None
        self.zoom = 1.0
        self.closer = CloseCoordinator(self._sendClose, self.remove_page)
        self.closer.on_refused = self._closeRefused
        self._spare = None
        # Made after a view is up, so it does not slow that view.
        self.viewReady.connect(
            lambda *_: QTimer.singleShot(SPARE_DELAY_MS, self._ensureSpare)
        )

        # The title bar draws the caption.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        central = QWidget(self)
        central.setMouseTracking(True)
        self.setMouseTracking(True)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(*[RESIZE_MARGIN] * 4)
        layout.setSpacing(0)
        self.titleBar = TitleBar(self.model, self)
        self.strip = self.titleBar.strip
        self.appMenu = self.titleBar.appMenu  # takes the menu bar's place
        self.stack = QStackedWidget(central)
        self.home = QWidget(self.stack)
        self.stack.addWidget(self.home)
        for child in (self.titleBar, self.stack):  # keep the resize cursor out
            child.setCursor(Qt.CursorShape.ArrowCursor)
        layout.addWidget(self.titleBar)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.strip.activateRequested.connect(self.activate_tab)
        self.strip.collapseRequested.connect(self.collapse)
        self.strip.moveTabRequested.connect(self.move_tab)
        self.strip.moveGroupRequested.connect(self.move_group)
        self.strip.closeRequested.connect(self.closeTabRequested)
        self.strip.closeProjectRequested.connect(self.closeProjectRequested)

        self.appMenu.aboutToShow.connect(self._takeKeysFromPage)
        self.appMenu.aboutToHide.connect(lambda: self.focus_page(self.model.active_id))

        self.setWindowTitle(APP_TITLE)
        self.resize(1280, 800)

    # Frameless: resize from the margin and keep the maximize button current. On Windows the system
    # does it (native_frame).

    def event(self, event):
        if native_frame and event.type() == QEvent.Type.WinIdChange:
            # Qt is still creating the native window here.
            QTimer.singleShot(0, self._applyNativeStyles)
        return super().event(event)

    def _applyNativeStyles(self):
        native_frame.apply_styles(self)

    def showEvent(self, event):
        if native_frame:
            self._applyNativeStyles()
        super().showEvent(event)

    def nativeEvent(self, eventType, message):
        # Not super().nativeEvent: it crashes through PyQt, and Qt's just means "not handled".
        if native_frame:
            try:
                result = native_frame.handle_message(self, message)
            except Exception:
                # An exception out of a Qt virtual aborts the app.
                logger.exception("Native window message failed")
                result = None
            if result is not None:
                return True, result
        return False, 0

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange:
            edge = 0 if self.isMaximized() or self.isFullScreen() else RESIZE_MARGIN
            self.centralWidget().layout().setContentsMargins(*[edge] * 4)
            self.titleBar.windowStateChanged()
        super().changeEvent(event)

    def _edges(self, pos):
        E = Qt.Edge
        edges = Qt.Edge(0)
        if self.isMaximized() or self.isFullScreen():
            return edges
        if pos.x() < RESIZE_MARGIN:
            edges |= E.LeftEdge
        if pos.x() >= self.width() - RESIZE_MARGIN:
            edges |= E.RightEdge
        if pos.y() < RESIZE_MARGIN:
            edges |= E.TopEdge
        if pos.y() >= self.height() - RESIZE_MARGIN:
            edges |= E.BottomEdge
        return edges

    def mousePressEvent(self, event):
        edges = self._edges(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and edges:
            self.windowHandle().startSystemResize(edges)
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        E, C = Qt.Edge, Qt.CursorShape
        edges = self._edges(event.position().toPoint())
        if edges in (E.LeftEdge | E.TopEdge, E.RightEdge | E.BottomEdge):
            self.setCursor(C.SizeFDiagCursor)
        elif edges in (E.RightEdge | E.TopEdge, E.LeftEdge | E.BottomEdge):
            self.setCursor(C.SizeBDiagCursor)
        elif edges & (E.LeftEdge | E.RightEdge):
            self.setCursor(C.SizeHorCursor)
        elif edges:
            self.setCursor(C.SizeVerCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def set_home(self, widget):
        old = self.home
        self.home = widget
        self.stack.insertWidget(0, widget)
        self.stack.removeWidget(old)
        old.deleteLater()
        self._zoomHome()
        self.apply_model()

    def apply_model(self):
        """Re-renders tab buttons and shows the active widget; never reloads, navigates or deletes
        views."""
        self.strip.render()
        active = self.model.active_id
        widget = (
            self.home
            if active == HOME
            else self._errorPanels.get(active, self.views.get(active))
        )
        if widget is None:
            return
        if self.stack.currentWidget() is not widget:
            self.stack.setCurrentWidget(widget)
            if widget is not self.home:
                widget.setFocus()
        self._updateWindowTitle()

    def activate_tab(self, tab_id):
        changed = tab_id != self.model.active_id
        if changed and self.measurements is not None:
            started = time.perf_counter()
            QTimer.singleShot(
                0,
                lambda: self.measurements.append(
                    (time.perf_counter() - started) * 1000
                ),
            )
        self.model.activate(tab_id)
        self.apply_model()
        if changed:
            self.activeChanged.emit(tab_id)

    def cycle(self, delta):
        self.model.cycle(delta)
        self.apply_model()
        self.activeChanged.emit(self.model.active_id)

    def collapse(self, key, value):
        self.model.collapse(key, value)
        self.apply_model()

    def move_tab(self, tab_id, index):
        self.model.move_tab(tab_id, index)
        self.apply_model()

    def move_group(self, key, index):
        self.model.move_group(key, index)
        self.apply_model()

    def _updateWindowTitle(self):
        active = self.model.tabs[self.model.active_id]
        if active.tab_id == HOME:
            self.setWindowTitle(APP_TITLE)
        else:
            self.setWindowTitle(active.title or APP_TITLE)

    def open_tab(self, tab, url=None):
        self.model.add_tab(tab)
        try:
            view = self.add_page(tab.tab_id, url)
        except Exception:
            self.model.remove_tab(tab.tab_id)
            raise
        self.activate_tab(tab.tab_id)
        return view

    def add_page(self, tab_id, url=None):
        """Creates a tab's view; tabs not in the model are added as global tabs and activated."""
        assert tab_id not in self.views, tab_id
        unowned = tab_id not in self.model.tabs
        if unowned:
            self.model.add_tab(TabState(tab_id, None, "page", ""))
        spare = self._takeSpare(url)
        view, bridge = spare or self._newView()
        bridge.dispatch = lambda message, tab_id=tab_id: self._bridgeMessage(
            tab_id, message
        )
        bridge.documentStarted.connect(
            lambda _, page_id=bridge.page_id: self.menus and self.menus.forget(page_id)
        )
        self.bridges[tab_id] = bridge
        self._projects[tab_id] = _project_of(url)
        view.titleChanged.connect(
            lambda title, tab_id=tab_id: self._titleChanged(tab_id, title)
        )
        self.views[tab_id] = view
        view.setZoomFactor(self.zoom)
        if spare:
            bridge.notify("showView", {"url": QUrl(url).toString()})
        elif url is not None:
            view.setUrl(url)
        self.pageAdded.emit(tab_id, view)
        if unowned:
            self.activate_tab(tab_id)
        return view

    def _newView(self):
        bridge = DesktopBridge(uuid.uuid4().hex, 0, self.origin)
        view = self._makeWebView2(bridge)
        bridge.setParent(view)
        bridge.reserved_shortcuts = self.reserved_shortcuts
        bridge.settings_snapshot = self.settings_snapshot
        self.stack.addWidget(view)
        return view, bridge

    # A hidden, preloaded editor page (views-editor start.js "spare"), so opening a glyph skips
    # creating a view and loading code.

    def _ensureSpare(self):
        if self._spare is not None and self._spare[1].origin != self.origin:
            self.drop_spare()  # the server restarted elsewhere
        if self._spare is None and self.origin is not None:
            self._spare = self._newView()
            self._spare[0].setUrl(QUrl(f"{self.origin.rstrip('/')}/editor.html?spare"))

    def _takeSpare(self, url):
        if self._spare is None or url is None or QUrl(url).path() != "/editor.html":
            return None
        view, bridge = self._spare
        if bridge.generation == 0 or bridge.origin != self.origin:
            return None  # its page has not connected yet, or has another server
        self._spare = None
        return view, bridge

    def drop_spare(self):
        if self._spare is None:
            return
        view, bridge = self._spare
        self._spare = None
        bridge.dispose()
        self.stack.removeWidget(view)
        view.close_controller()
        view.deleteLater()

    def _titleChanged(self, tab_id, title):
        tab = self.model.tabs.get(tab_id)
        view = self.views.get(tab_id)
        if view is not None and title and view.url().toString().endswith(title):
            title = ""  # an untitled page reports its address: still loading
        if tab is None or tab.title == title:
            return
        tab.title = title
        self.apply_model()

    def _bridgeMessage(self, tab_id, message):
        handler = self.bridge_handlers.get(message["type"])
        if handler is None:
            raise RuntimeError(f"no handler for {message['type']}")
        return handler(tab_id, message)

    def reserved_shortcuts(self):
        """Pak's own shortcuts, handled before the page, in Fontra's format (Ctrl is `commandKey`
        outside macOS)."""
        M = Qt.KeyboardModifier
        reserved = []
        for action in self.findChildren(QAction):
            for sequence in action.shortcuts():
                combo = sequence[0]
                key, mods = combo.key(), combo.keyboardModifiers()
                if key == Qt.Key.Key_Backtab:
                    key, mods = Qt.Key.Key_Tab, mods | M.ShiftModifier
                if Qt.Key.Key_A.value <= key.value <= Qt.Key.Key_Z.value:
                    base = chr(key.value).lower()
                elif key == Qt.Key.Key_Tab:
                    base = "Tab"
                else:
                    continue  # shortcut: letters and Tab cover Pak's shortcuts
                definition = {"baseKey": base}
                for flag, name in [
                    (M.ControlModifier, "commandKey"),
                    (M.ShiftModifier, "shiftKey"),
                    (M.AltModifier, "altKey"),
                ]:
                    if mods & flag:
                        definition[name] = True
                definition["title"] = action.text().replace("&", "")
                reserved.append(definition)
        return reserved

    def attach_menus(self, adapter):
        self.menus = adapter
        adapter.send_command = self._invokeCommand
        adapter.request_refresh = self._refreshMenu
        self.activeChanged.connect(self._activeMenus)
        self._activeMenus(self.model.active_id)

    def _activeMenus(self, tab_id):
        if self.menus is not None:
            bridge = self.bridges.get(tab_id)
            self.menus.set_active(bridge.page_id if bridge else None)

    def _bridgeFor(self, page_id):
        return next((b for b in self.bridges.values() if b.page_id == page_id), None)

    def _menuSnapshot(self, tab_id, message):
        payload = message["payload"]
        revision, items = payload.get("revision"), payload.get("items")
        if self.menus is None or not isinstance(items, list):
            return
        if not isinstance(revision, int) or isinstance(revision, bool):
            return
        self.menus.accept_snapshot(self.bridges[tab_id].page_id, revision, items)

    def _settingsPatch(self, tab_id, message):
        changes = message["payload"].get("changes")
        if not isinstance(changes, dict) or not all(
            isinstance(key, str) and (value is None or isinstance(value, str))
            for key, value in changes.items()
        ):
            raise RuntimeError("invalid settingsPatch")
        if self.on_settings_patch is None:
            return {"revision": 0}
        revision = self.on_settings_patch(changes)
        others = [b for other_id, b in self.bridges.items() if other_id != tab_id]
        for bridge in others + ([self._spare[1]] if self._spare else []):
            bridge.notify("settingsPatch", {"changes": changes, "revision": revision})
        return {"revision": revision}

    def _takeKeysFromPage(self):
        # Popups do not activate, so keys go to the browser window unless Windows focus returns to
        # ours.
        ctypes.windll.user32.SetFocus(int(self.winId()))

    def focus_page(self, tab_id):
        view = self.views.get(tab_id)
        if view is None:
            return
        view.setFocus()
        view.focusPage()  # also when Qt focus never left the view

    def _invokeCommand(self, page_id, revision, command_id, event):
        bridge = self._bridgeFor(page_id)
        if bridge is None:
            return
        # A native menu took focus; WebView2 restores the page's focused element.
        self.focus_page(next(t for t, b in self.bridges.items() if b is bridge))

        def done(ok, value):
            if not ok:
                logger.info("menu command %s: %s", command_id, value.get("code"))
                if value.get("code") == "stale-menu":
                    self._refreshMenu(page_id)

        bridge.request(
            "invokeCommand",
            {"revision": revision, "id": command_id, "event": event},
            done,
        )

    def _refreshMenu(self, page_id):
        bridge = self._bridgeFor(page_id)
        if bridge is not None:
            bridge.notify("refreshMenu", {})

    def _pageReady(self, tab_id, message):
        payload = message["payload"]
        generation = message["generation"]
        if self._readyGenerations.get(tab_id) == generation:
            raise RuntimeError("readiness already reported for this document")
        if payload.get("projectIdentifier") != self._projects.get(tab_id):
            raise RuntimeError("page reported a different project")
        self._readyGenerations[tab_id] = generation
        if tab_id == self.model.active_id:
            # The view took focus before its page existed; hand keys to the page now.
            self.focus_page(tab_id)
        error = payload.get("error")
        self.viewReady.emit(
            tab_id, payload.get("ok") is True, error if isinstance(error, str) else ""
        )
        return {}

    def _makeWebView2(self, bridge):
        from .webview2 import WebView2Widget

        view = WebView2Widget(self.origin, self.stack)
        view.addStartupScript(bootstrap_script(bridge.page_id, 0, self.origin))
        view.webMessageReceived.connect(bridge.receive)
        # A new document cannot answer the old one's requests.
        view.urlChanged.connect(lambda _: bridge.fail_pending("stale-page"))
        bridge.send.connect(view.postMessage)
        view.rendererFailed.connect(
            lambda reason, view=view: self._rendererFailed(view, reason)
        )
        view.fullScreenChanged.connect(self.set_page_full_screen)
        view.newWindowRequested.connect(
            lambda url, name, view=view: self.open_view(self._tabIdFor(view), url, name)
        )
        return view

    def set_zoom(self, factor):
        self.zoom = factor
        for view in self.views.values():
            view.setZoomFactor(factor)
        self.titleBar.setZoom(factor)
        self._zoomHome()

    def _zoomHome(self):
        if hasattr(self.home, "setZoom"):  # the placeholder before set_home has none
            self.home.setZoom(self.zoom)

    def set_page_full_screen(self, on):
        self.titleBar.setVisible(not on)
        if on:
            self._wasMaximized = self.isMaximized()
            self.showFullScreen()
        elif getattr(self, "_wasMaximized", False):
            self.showMaximized()
        else:
            self.showNormal()

    def open_view(self, source_tab, url, target):
        """Routes a page's request to open `url` in `target`: named targets reuse their view within
        the project; the URL's project must match (or be none). Returns the tab id or None."""
        url = QUrl(url)
        kind = url.path().removeprefix("/").removesuffix(".html")
        if (
            source_tab not in self.model.tabs
            or not is_internal(url, self.origin)
            or url.path() != f"/{kind}.html"
            or kind not in VIEW_KINDS
        ):
            logger.warning("Rejected view request for %s", url.toString())
            return None
        project = _project_of(url)
        if project is None:
            key = None
        elif project == self._projects.get(source_tab):
            key = self.model.tabs[source_tab].project_key
        else:
            logger.warning("Rejected view of another project: %s", url.toString())
            return None
        named = target not in ("", "_blank")
        tab_id = self._targets.get((key, target)) if named else None
        if tab_id in self.views:
            self._projects[tab_id] = project
            self.views[tab_id].setUrl(url)
            self.activate_tab(tab_id)
            return tab_id
        tab_id = f"view-{next(_popupCounter)}"
        self.open_tab(TabState(tab_id, key, kind, ""), url)
        if named:
            self._targets[(key, target)] = tab_id
        return tab_id

    def _tabIdFor(self, view):
        for tab_id, candidate in self.views.items():
            if candidate is view:
                return tab_id
        return None

    def _rendererFailed(self, view, reason):
        logger.error("renderer failed: %s", reason)
        if self._spare and view is self._spare[0]:
            self.drop_spare()
            return
        tab_id = self._tabIdFor(view)
        if tab_id is None:
            return
        self._crashed.add(tab_id)
        self.show_page_error(
            tab_id,
            "This view stopped working. Reloading discards unsaved state in "
            f"this view.\n\n{reason}",
            can_reload=True,
        )

    def backend_lost(self, message):
        """The server is gone: pages lose their connection and pending requests fail now."""
        for tab_id, bridge in self.bridges.items():
            bridge.fail_pending("backend-lost")
            self._crashed.add(tab_id)  # cannot save any more: close directly
            self.show_page_error(
                tab_id,
                f"{message}\n\nEdits that the server had not yet confirmed "
                "may be lost. Close this view, then reopen the project.",
                can_reload=False,
            )

    def show_page_error(self, tab_id, message, can_reload):
        """Covers a view with an error panel; the view is reloaded only on Reload."""
        self._dropErrorPanel(tab_id)
        panel = QWidget(self.stack)
        layout = QVBoxLayout(panel)
        layout.addStretch(1)
        label = QLabel(message, panel)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(label)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        if can_reload:
            reload = QPushButton("Reload", panel)
            reload.setObjectName(f"reload-{tab_id}")
            reload.clicked.connect(lambda: self._reloadPage(tab_id))
            buttons.addWidget(reload)
        close = QPushButton("Close", panel)
        close.setObjectName(f"close-{tab_id}")
        close.clicked.connect(lambda: self.close_tabs([tab_id], "tab"))
        buttons.addWidget(close)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        layout.addStretch(1)
        self.stack.addWidget(panel)
        self._errorPanels[tab_id] = panel
        self.apply_model()

    def _reloadPage(self, tab_id):
        self._dropErrorPanel(tab_id)
        self._crashed.discard(tab_id)
        self.apply_model()
        self.views[tab_id].reload()

    def _dropErrorPanel(self, tab_id):
        panel = self._errorPanels.pop(tab_id, None)
        if panel is not None:
            self.stack.removeWidget(panel)
            panel.deleteLater()

    def remove_page(self, tab_id):
        previous = self.model.active_id
        view = self.views.pop(tab_id)
        bridge = self.bridges.pop(tab_id)
        bridge.dispose()
        if self.menus is not None:
            self.menus.forget(bridge.page_id)
        self._projects.pop(tab_id, None)
        self._readyGenerations.pop(tab_id, None)
        self._crashed.discard(tab_id)
        self._dropErrorPanel(tab_id)
        self._targets = {k: v for k, v in self._targets.items() if v != tab_id}
        if tab_id in self.model.tabs:
            self.model.remove_tab(tab_id)
        self.apply_model()
        self.stack.removeWidget(view)
        view.close_controller()
        view.deleteLater()
        if self.model.active_id != previous:
            self.activeChanged.emit(self.model.active_id)

    def close_tabs(self, tab_ids, reason):
        """Closes views only after each page drained and saved.
        Returns the transaction id or None."""
        targets = [t for t in tab_ids if t != HOME and t in self.views]
        transaction = self.closer.begin(targets, reason)
        if transaction is not None and self.closer.transaction == transaction:
            QTimer.singleShot(CLOSE_NOTICE_MS, lambda: self._closeNotice(transaction))
        return transaction

    def close_project(self, key):
        group = self.model.groups.get(key)
        return self.close_tabs(list(group.tab_ids) if group else [], "project")

    def close_all(self, reason="quit"):
        return self.close_tabs(list(self.views), reason)

    def _sendClose(self, tab_id, kind, payload):
        bridge = self.bridges[tab_id]
        if bridge.generation == 0 or tab_id in self._crashed:
            # No Fontra document ever connected, or the renderer is gone: nothing can owe a save.
            if kind == "prepareClose":
                self.closer.reply(tab_id, payload["transaction"], True)
            return
        if kind != "prepareClose":
            bridge.notify(kind, payload)
            return

        def done(ok, value, transaction=payload["transaction"]):
            accepted = ok and value.get("ok") is True
            error = value.get("error") if ok else value.get("message")
            self.closer.reply(tab_id, transaction, accepted, error)

        bridge.request(kind, payload, done)

    def _closeRefused(self, transaction, reason, error):
        error = error or "A page did not confirm that its edits were saved."
        logger.warning("close refused (%s): %s", reason, error)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("The view could not be closed.")
        box.setInformativeText(error)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()

    def _closeNotice(self, transaction):
        if self.closer.transaction != transaction:
            return
        self.closer.wait_for_user(transaction)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setText("Still waiting for open views to finish saving.")
        box.setInformativeText(
            "Closing continues when every view confirms its edits are saved."
        )
        keep = box.addButton("Keep Waiting", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel Close", QMessageBox.ButtonRole.RejectRole)
        force = None
        if self.closer.reason == "quit":
            force = box.addButton("Force Exit", QMessageBox.ButtonRole.DestructiveRole)
            box.setDetailedText(
                "Force Exit quits without waiting. Edits that were not yet "
                "saved will be lost."
            )

        def answered(_):
            if self.closer.transaction != transaction:
                return  # finished or cancelled while the notice was open
            clicked = box.clickedButton()
            if clicked is keep:
                self.closer.keep_waiting(transaction)
                QTimer.singleShot(
                    CLOSE_NOTICE_MS, lambda: self._closeNotice(transaction)
                )
            elif force is not None and clicked is force:
                self.closer.force(transaction)
            else:
                self.closer.cancel(transaction)

        box.finished.connect(answered)
        self.closer.on_settled = lambda: box.close() if box.isVisible() else None
        box.open()

    def write_measurements(self):
        """Appends this run's warm switches to the FONTRA_PAK_MEASURE file (measure_desktop.py
        format) when it names a .json file."""
        path = os.environ.get("FONTRA_PAK_MEASURE", "")
        if not self.measurements or not path.endswith(".json"):
            return
        try:
            with open(path, encoding="utf-8") as f:
                records = json.load(f)
        except (OSError, ValueError):
            records = []
        records.append(
            {
                "scenario": "warm-switch",
                "engine": "webview2",
                "valuesMs": self.measurements,
            }
        )
        with open(path, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=1)
