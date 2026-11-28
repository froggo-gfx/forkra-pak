"""Default desktop application: Home plus project groups of embedded pages."""

import itertools
import logging
from importlib.metadata import entry_points
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QEvent, Qt, QTimer, QUrl
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import QDialog, QFileDialog, QListView, QMessageBox, QTreeView

from .home import HomeWidget
from .menu import MenuAdapter, prepare_menus
from .preferences import PreferenceStore
from .projects import canonical_project, project_url
from .recent import RecentProjects
from .server import ServerController
from .tabs import HOME, TabState
from .theme import CONTRAST_KEY
from .webview2 import webview2_description
from .window import DesktopWindow

logger = logging.getLogger(__name__)

_pageCounter = itertools.count(1)

ZOOM_KEY = "desktop/zoom"
ZOOM_STEP, ZOOM_MIN, ZOOM_MAX = 0.1, 0.5, 3.0

# Same panels as fontra-menus.js's Settings menu.
SETTINGS_PANELS = [
    ("Shortcuts", "shortcuts"),
    ("Display Language", "display-language"),
    ("Clipboard", "clipboard"),
    ("Editor Behavior", "editor-behavior"),
    ("Plugin Manager", "plugins-manager"),
    ("Server info", "server-info"),
]


class DesktopApp:
    def __init__(
        self, app, make_operations, settings, paths=(), version="", server=None
    ):
        """make_operations(opener) returns the hidden font-operations widget (New Font, export,
        server messages).
        An already-started `server` is reused, so it starts before the window is built.
        """
        self.app = app
        self.settings = settings
        self.pendingPaths = [Path(p) for p in paths]
        self.quitting = False

        self.window = DesktopWindow()
        self.history = RecentProjects(settings)
        self.preferences = PreferenceStore(settings)
        self._settingsRevision = itertools.count(1)
        self.window.settings_snapshot = self.preferences.snapshot
        self.window.on_settings_patch = self._applySettingsPatch
        self.pendingRecent = {}  # tab id -> (key, path) until the project opens
        self.operations = make_operations(self.openPath)
        self.operations.setParent(self.window, self.operations.windowFlags())
        self.operations.dialogParent = self.window
        if hasattr(self.operations, "exports"):
            self.operations.exports.dialog_parent = self.window
        self.home = HomeWidget(settings, self.history, version)
        self.home.newRequested.connect(self.operations.newFont)
        self.home.openRequested.connect(self.openDialog)
        self.home.openFolderRequested.connect(self.openFolderDialog)
        self.home.recentRequested.connect(self.openPath)
        self.home.pathsDropped.connect(self._openPaths)
        self.window.set_home(self.home)
        self.window.viewReady.connect(self._viewReady)
        self.window.closeTabRequested.connect(self.closeTab)
        self.window.closeProjectRequested.connect(self.closeProject)
        self.window.closeEvent = self._closeEvent
        self.window.closer.on_complete = self._closeComplete
        self.window.setAcceptDrops(True)
        self.window.dragEnterEvent = self.home.dragEnterEvent
        self.window.dropEvent = self.home.dropEvent

        self.server = server or ServerController(parent=app)
        self.server.ready.connect(self._serverReady)
        self.server.failed.connect(self._serverFailed)
        self.server.stopped.connect(self._serverStopped)
        self.server.stopTimedOut.connect(self._serverStopSlow)
        self.server.message.connect(self.operations.messageFromServer)

        self._buildMenus()
        if self.preferences.snapshot().get(CONTRAST_KEY) == "true":
            self.window.titleBar.setMenuContrast(True)

    def run(self):
        geometry = self.settings.value("desktop/geometry")
        if geometry is not None:
            self.window.restoreGeometry(geometry)
        from .diag import diagnostics

        diagnostics.start(self.app)
        if self.server.state == "stopped":
            self.server.start()
        # Through openPath, so the server starts reading before views are ready.
        paths, self.pendingPaths = self.pendingPaths, []
        for path in paths:
            self.openPath(path)
        # Handle a queued server-ready message before the first paint, so the first view starts
        # while the window draws.
        self.server.deliver_events()
        self.window.show()
        code = self.app.exec()
        for tabId in list(self.window.views):
            self.window.remove_page(tabId)
        self.window.drop_spare()
        sip.delete(self.window)
        return code

    def openPath(self, path):
        path = Path(path)
        try:
            key, path = canonical_project(path)
        except OSError:
            QMessageBox.warning(
                self.window, "Cannot open project", f"“{path}” does not exist."
            )
            return
        group = self.window.model.groups.get(key)
        if group is not None:
            self.window.activate_tab(group.last_active or group.tab_ids[0])
            return
        readOnly = self.settings.value("openFontsInReadOnlyMode", False, type=bool)
        # The server reads the font while the view is created.
        self.server.preopen(path, readOnly)
        if self.server.origin is None:
            self.pendingPaths.append(path)
            return
        sampleText = self.settings.value("editorSampleText", "")
        url = project_url(self.server.origin, path, readOnly, sampleText)
        view = "editor" if sampleText else "fontoverview"
        self.window.model.add_project(key, path.name)
        tab = TabState(f"page-{next(_pageCounter)}", key, view, "")
        self.pendingRecent[tab.tab_id] = (key, path)
        self.window.open_tab(tab, QUrl(url))

    def _applySettingsPatch(self, changes):
        self.preferences.patch(changes)
        if CONTRAST_KEY in changes:
            self.window.titleBar.setMenuContrast(changes[CONTRAST_KEY] == "true")
        return next(self._settingsRevision)

    def _openSettings(self, panel):
        if self.server.origin is not None:
            self.window.open_view(
                HOME,
                f"{self.server.origin}/applicationsettings.html#{panel}-panel",
                "fontra.applicationsettings",
            )

    def _openPaths(self, paths):
        for path in paths:
            self.openPath(path)

    def _viewReady(self, tabId, ok, error):
        if ok:
            if tabId in self.pendingRecent:
                key, path = self.pendingRecent.pop(tabId)
                self.history.record(key, str(path))
                self.home.refresh()
            return
        if tabId not in self.window.views:
            return
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            "Cannot open project",
            "The project could not be opened.",
            QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Close,
            self.window,
        )
        box.setObjectName("open-failed")
        box.setInformativeText(error)

        def done(button):
            box.deleteLater()
            if button == QMessageBox.StandardButton.Retry:
                self.window.views[tabId].reload()
            else:
                self.closeTab(tabId)

        box.finished.connect(done)
        box.open()

    def openDialog(self):
        folder = self.settings.value("activeFolder", str(Path.home()))
        dialog = ProjectOpenDialog(self.window, folder)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            path = dialog.selectedFiles()[0]
            self.settings.setValue("activeFolder", str(Path(path).parent))
            self.openPath(path)

    def openFolderDialog(self):
        folder = self.settings.value("activeFolder", str(Path.home()))
        path = QFileDialog.getExistingDirectory(
            self.window, "Open Font Package (.ufo, .fontra, …)", folder
        )
        if path:
            self.settings.setValue("activeFolder", str(Path(path).parent))
            self.openPath(path)

    def _serverReady(self, origin):
        self.window.origin = origin
        paths, self.pendingPaths = self.pendingPaths, []
        for path in paths:
            self.openPath(path)

    def _serverFailed(self, message):
        logger.error("server failed: %s", message)
        if self.quitting:
            box = QMessageBox(self.window)
            box.setIcon(QMessageBox.Icon.Critical)
            box.setText("The Forkra server did not shut down cleanly.")
            box.setInformativeText("Some changes may not have been saved.")
            box.setDetailedText(message)
            box.exec()
            self.app.quit()
            return
        self.window.backend_lost("The Forkra server stopped.")
        _critical(self.window, message)

    def _serverStopped(self):
        if self.quitting:
            self.app.quit()

    def _serverStopSlow(self):
        box = QMessageBox(self.window)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("The Forkra server is still saving.")
        box.setInformativeText(
            "Force Exit stops it now. Changes not yet written will be lost."
        )
        box.addButton("Keep Waiting", QMessageBox.ButtonRole.AcceptRole)
        force = box.addButton("Force Exit", QMessageBox.ButtonRole.DestructiveRole)
        box.exec()
        if box.clickedButton() is force:
            self.server.force_stop()
        elif self.server.state == "stopping":
            QTimer.singleShot(self.server.STOP_TIMEOUT_MS, self._serverStopSlow)

    def showHome(self):
        self.window.activate_tab(HOME)

    def _showZoomPopup(self):
        popup = self.window.titleBar.zoomPopup
        popup.setZoom(self.window.zoom)
        popup.showBelow(self.window.titleBar.logo)

    def _zoom(self, step):
        factor = 1.0 if step == 0 else self.window.zoom + step * ZOOM_STEP
        factor = round(min(max(factor, ZOOM_MIN), ZOOM_MAX), 2)
        self.window.set_zoom(factor)
        self.window.titleBar.zoomPopup.setZoom(factor)
        self.settings.setValue(ZOOM_KEY, factor)

    def closeCurrent(self):
        self.closeTab(self.window.model.active_id)

    def closeTab(self, tabId):
        self.window.close_tabs([tabId], "tab")

    def closeProject(self, key):
        self.window.close_project(key)

    def _closeComplete(self, transaction, reason):
        self.pendingRecent = {
            tabId: entry
            for tabId, entry in self.pendingRecent.items()
            if tabId in self.window.views
        }
        if reason == "quit":
            self._shutDown()

    def cyclePage(self, step):
        self.window.cycle(step)

    def _buildMenus(self):
        menuBar = self.window.appMenu
        self._addAction(menuBar, "&Home", self.showHome, "Ctrl+Shift+H")
        menuBar.addSeparator()
        settingsMenu = menuBar.addMenu("&Settings")  # for Home, pages bring their own
        for title, panel in SETTINGS_PANELS:
            self._addAction(
                settingsMenu, title, lambda _=False, p=panel: self._openSettings(p)
            )
        fileMenu = menuBar.addMenu("&File")
        self._addAction(fileMenu, "&New Font…", self.operations.newFont, "Ctrl+N")
        self._addAction(fileMenu, "&Open…", self.openDialog, "Ctrl+O")
        self._addAction(fileMenu, "Open &Package Folder…", self.openFolderDialog)
        fileMenu.addSeparator()
        fontraFileItems = fileMenu.addSeparator()  # Fontra's File items go above
        self._addAction(fileMenu, "&Close View", self.closeCurrent, "Ctrl+W")

        windowMenu = menuBar.addMenu("&Window")
        self.window.set_zoom(float(self.settings.value(ZOOM_KEY, 1.0)))
        zoomAction = QAction("App Zoom…", self.window)
        zoomAction.triggered.connect(self._showZoomPopup)
        self.window.titleBar.zoomPopup.stepRequested.connect(self._zoom)
        self.window.attach_menus(
            MenuAdapter(
                menuBar,
                None,
                before=windowMenu.menuAction(),
                file_anchor=fontraFileItems,
                extras={"View": ("&View", [zoomAction])},
                page_replaces={"Settings": settingsMenu.menuAction()},
            )
        )
        self._addAction(windowMenu, "Next View", lambda: self.cyclePage(1), "Ctrl+Tab")
        self._addAction(
            windowMenu, "Previous View", lambda: self.cyclePage(-1), "Ctrl+Shift+Tab"
        )
        windowMenu.addSeparator()
        self._addAction(windowMenu, "Move View &Left", lambda: self._moveActive(-1))
        self._addAction(windowMenu, "Move View &Right", lambda: self._moveActive(1))
        self._addAction(windowMenu, "&Collapse or Expand Project", self._toggleActive)
        self._addAction(windowMenu, "Close &Project", self._closeActiveProject)

        menuBar.addSeparator()
        self._addAction(menuBar, "&Quit", self.window.close, "Ctrl+Q")

        self.home.add_info(f"Engine: {webview2_description()}")
        prepare_menus(menuBar)

    def _addAction(self, menu, text, callback, shortcut=None):
        action = QAction(text, self.window)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(lambda checked=False: callback())
        menu.addAction(action)
        self.window.addAction(action)  # shortcuts work while the menu is closed
        return action

    def _activeTab(self):
        model = self.window.model
        return model.tabs[model.active_id]

    def _moveActive(self, step):
        tab = self._activeTab()
        if tab.tab_id == HOME:
            return
        model = self.window.model
        siblings = (
            model.global_ids
            if tab.project_key is None
            else model.groups[tab.project_key].tab_ids
        )
        self.window.move_tab(tab.tab_id, max(0, siblings.index(tab.tab_id) + step))

    def _toggleActive(self):
        key = self._activeTab().project_key
        if key is not None:
            group = self.window.model.groups[key]
            self.window.collapse(key, not group.collapsed)

    def _closeActiveProject(self):
        key = self._activeTab().project_key
        if key is not None:
            self.closeProject(key)

    def _closeEvent(self, event):
        if self.quitting:
            event.accept()
            return
        # Only a completed quit may stop the server: every page first confirms its edits are saved
        # (close.py).
        event.ignore()
        exports = getattr(self.operations, "exports", None)
        if exports is None:
            self.window.close_all("quit")
        else:
            exports.before_quit(lambda: self.window.close_all("quit"))

    def _shutDown(self):
        self.settings.setValue("desktop/geometry", self.window.saveGeometry())
        self.settings.sync()
        self.window.write_measurements()
        self.quitting = True
        # The window stays until writes are confirmed, so failures can be shown.
        if self.server.state in ("starting", "running"):
            self.server.stop()
        elif self.server.state != "stopping":
            self.app.quit()


class ProjectOpenDialog(QFileDialog):
    def __init__(self, parent, folder):
        super().__init__(parent, "Open Font", folder, open_filter())
        # Windows' native file picker always navigates into package folders.
        self.setOption(QFileDialog.Option.DontUseNativeDialog)
        self.setFileMode(QFileDialog.FileMode.ExistingFile)
        self._extensions = {
            "." + entry.name.lower()
            for entry in entry_points(group="fontra.filesystem.backends")
        }
        for view in self.findChildren(QListView) + self.findChildren(QTreeView):
            if view.objectName() in {"listView", "treeView"}:
                view.viewport().installEventFilter(self)

    def _isPackage(self, path):
        path = Path(path)
        return path.suffix.lower() in self._extensions and path.is_dir()

    def accept(self):
        paths = self.selectedFiles()
        if paths and self._isPackage(paths[0]):
            QDialog.accept(self)
        else:
            super().accept()

    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.Type.MouseButtonDblClick
            and event.button() == Qt.MouseButton.LeftButton
        ):
            view = watched.parent()
            index = view.indexAt(event.position().toPoint())
            if index.isValid():
                path = view.model().filePath(index)
                if self._isPackage(path):
                    self.selectFile(path)
                    self.accept()
                    return True
        return super().eventFilter(watched, event)


def open_filter():
    names = sorted(e.name for e in entry_points(group="fontra.filesystem.backends"))
    patterns = " ".join(f"*.{name}" for name in names)
    return f"Fonts ({patterns});;All files (*)"


def _critical(parent, message):
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Critical)
    box.setText("The Forkra server is not running.")
    box.setInformativeText(
        "Open projects cannot be edited or saved. Restart the application."
    )
    box.setDetailedText(message)
    box.exec()
