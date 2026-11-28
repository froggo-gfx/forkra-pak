import multiprocessing
import os
import sys

earlyServer = None
if __name__ == "__main__":
    # Frozen worker processes (server, export, Fontra's pool) run their target here and exit before
    # the GUI-only imports.
    multiprocessing.freeze_support()
    if sys.platform == "win32":
        # Start the server first, before loading anything else; runDesktopApp adopts it.
        from PyQt6.QtCore import QCoreApplication

        QCoreApplication.setApplicationName("Forkra")  # the server's cache folder

        from PyQt6.QtCore import QSettings

        from fontrapak.server_process import ServerProcess
        from fontrapak.smoke import startup_args

        earlyServer = ServerProcess()
        # Command-line fonts start opening once the server is up.
        readOnly = QSettings("Forkra", "Forkra").value(
            "openFontsInReadOnlyMode", False, type=bool
        )
        for path in startup_args(sys.argv)[2]:
            earlyServer.preopen(path, readOnly)

import hashlib
import json
import logging
import pathlib
import secrets
import signal
import tempfile
import threading
import webbrowser
from random import random
from urllib.request import urlopen

import certifi
import psutil
from importlib.metadata import entry_points

from fontra import __version__ as fontraVersion
from PyQt6.QtCore import (
    QEvent,
    QFileInfo,
    QObject,
    QPoint,
    QSettings,
    QSize,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import QAction, QIcon, QKeySequence
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFileIconProvider,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fontrapak import REPOSITORY, __version__
from fontrapak.exports import ExportController
from fontrapak.font_operations import (
    FontraPakExportManager,
    ProjectOpenListener,
    fileTypes,
)
from fontrapak.projects import project_url

# Same as fontra.filesystem.projectmanager; importing it would load the server stack into the GUI
# process (and again in the server).
fileExtensions = {
    f".{ep.name}" for ep in entry_points(group="fontra.filesystem.backends")
}

fileTypesMapping = {
    f"{name} (*.{extension})": f".{extension}" for name, extension in fileTypes
}

fileTypesMappingForNewFont = {
    key: value for key, value in fileTypesMapping.items() if "rcjk" not in value
}


latestReleasePageURL = f"https://github.com/{REPOSITORY}/releases/latest"

openFontFilter = f"Fonts ({' '.join(f'*{ext}' for ext in sorted(fileExtensions))})"

changelogURL = "https://fontra.xyz/changelog.html"
docsURL = "https://docs.fontra.xyz"


def resourcePath(relativePath):
    # sys._MEIPASS is set inside a PyInstaller bundle
    base = getattr(sys, "_MEIPASS", None)
    base = pathlib.Path(base) if base is not None else pathlib.Path(__file__).parent
    return base / relativePath


def runningAsFlatpak() -> bool:
    # Every Flatpak sandbox bind-mounts this file in, regardless of app ID.
    # More reliable than checking the FLATPAK_ID env var, which can be unset.
    return os.path.exists("/.flatpak-info")


def openURL(url):
    if sys.platform != "linux":
        return webbrowser.open(url)

    # PyInstaller points these at the bundle; xdg-open & co must not see them.
    names = ("LD_LIBRARY_PATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH")
    saved = {name: os.environ.pop(name, None) for name in names}
    if saved["LD_LIBRARY_PATH"] is not None and "LD_LIBRARY_PATH_ORIG" in os.environ:
        os.environ["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH_ORIG"]
    try:
        return webbrowser.open(url)
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


applicationSettings = QSettings("Forkra", "Forkra")

logger = logging.getLogger("fontrapak")
PROBE_TIMEOUT_MS = 90_000
# shortcut: hidden, with its update check, until Forkra has GitHub releases.
SHOW_DOWNLOAD_BUTTON = False
# shortcut: the docs are upstream Fontra's; enable when Forkra has its own.
SHOW_DOCS_BUTTON = False


class FontraApplication(QApplication):
    def __init__(self, argv, port):
        self.port = port
        super().__init__(argv)

    def event(self, event):
        """Handle macOS FileOpen events."""
        if event.type() == QEvent.Type.FileOpen:
            openFile(event.file(), self.port)
        else:
            return super().event(event)

        return True


def getFontPath(path, fileType, mapping):
    extension = mapping[fileType]
    if not path.endswith(extension):
        path += extension

    return path


def isFontPath(path):
    path = pathlib.Path(path)
    return path.suffix.lower() in fileExtensions and path.exists()


def isFontFolder(info):
    return info.isDir() and isFontPath(info.filePath())


class FontFolderIconProvider(QFileIconProvider):
    """Show font folders as documents rather than as folders"""

    def icon(self, info):
        if isinstance(info, QFileInfo) and isFontFolder(info):
            info = QFileIconProvider.IconType.File
        return super().icon(info)

    def type(self, info):
        return "Font Folder" if isFontFolder(info) else super().type(info)


class OpenFontDialog(QFileDialog):
    # Must outlive the file system models of all Open dialogs
    fontFolderIconProvider = FontFolderIconProvider()

    def __init__(self, parent, folder):
        super().__init__(parent, "Open Font...", folder, openFontFilter)
        if sys.platform != "darwin":
            # The native dialog on macOS can select files and folders. On other
            # platforms, it can select either files or folders, but not both.
            # So we use non-native dialog with a custom icon provider and
            # handle directoryEntered ourselves.
            self.setOption(QFileDialog.Option.DontUseNativeDialog)
            self.setFileMode(QFileDialog.FileMode.ExistingFile)
            self.setIconProvider(self.fontFolderIconProvider)
            self.directoryEntered.connect(self.folderWasEntered)
        self.setOption(QFileDialog.Option.ReadOnly)
        self.fontPaths = []

    def accept(self):
        paths = self.selectedFiles()
        missing = not all(os.path.exists(p) for p in paths)
        onlyFolders = all(os.path.isdir(p) and not isFontPath(p) for p in paths)
        if sys.platform != "darwin" and (missing or onlyFolders):
            super().accept()
        else:
            self.acceptPaths(paths)

    def folderWasEntered(self, path):
        if isFontPath(path):
            self.acceptPaths([path])

    def acceptPaths(self, paths):
        self.fontPaths = paths
        self.done(QDialog.DialogCode.Accepted)


class DropAreaFrame(QFrame):
    doubleClicked = pyqtSignal()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)

    def setDropping(self, dropping):
        self.setProperty("dropping", dropping)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()


class FontraMainWidget(QMainWindow):
    def __init__(self, port, opener=None, embedded=False):
        super().__init__()
        self.port = port
        self.opener = opener or (lambda path: openFile(path, self.port))
        self.embedded = embedded
        self.dialogParent = self
        self.exports = ExportController(self, applicationSettings)
        self.openProjects = set()
        self.preferencesWindow = None

        from fontrapak.home import based_on_label

        menuBar = self.menuBar()

        fileMenu = menuBar.addMenu("&File")
        fileMenu.addAction("New Font...", QKeySequence.StandardKey.New, self.newFont)
        fileMenu.addAction("Open Font...", QKeySequence.StandardKey.Open, self.openFont)
        self.recentMenu = fileMenu.addMenu("Open Recent")
        self.recentMenu.setToolTipsVisible(True)
        self.recentMenu.aboutToShow.connect(self.updateRecentFilesMenu)
        fileMenu.addSeparator()
        fileMenu.addAction(
            "Close",
            QKeySequence.StandardKey.Close,
            lambda: QApplication.focusWindow().close(),
        )
        fileMenu.addSeparator()
        fileMenu.addAction(
            "Preferences...", QKeySequence.StandardKey.Preferences, self.preferences
        ).setMenuRole(QAction.MenuRole.PreferencesRole)
        fileMenu.addSeparator()
        fileMenu.addAction(
            "Quit",
            QKeySequence.StandardKey.Quit,
            lambda: QApplication.instance().quit(),
        ).setMenuRole(QAction.MenuRole.QuitRole)

        helpMenu = menuBar.addMenu("&Help")
        helpMenu.addAction("Documentation", lambda: openURL(docsURL)).setVisible(
            SHOW_DOCS_BUTTON
        )
        helpMenu.addAction("Changelog", lambda: openURL(changelogURL)).setVisible(
            SHOW_DOCS_BUTTON
        )
        helpMenu.addSeparator()
        helpMenu.addAction("Download latest Forkra", self.goToLatestDownload).setVisible(
            SHOW_DOWNLOAD_BUTTON
        )
        helpMenu.addAction("About Forkra", self.aboutFontra).setMenuRole(
            QAction.MenuRole.AboutRole
        )

        self.setWindowTitle("Forkra")
        self.resize(720, 480)

        self.resize(applicationSettings.value("size", QSize(720, 480)))
        self.move(applicationSettings.value("pos", QPoint(50, 50)))

        self.setAcceptDrops(True)

        layout = QVBoxLayout()

        buttonNew = QPushButton("&New Font...", self)
        buttonNew.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        buttonNew.clicked.connect(self.newFont)

        buttonOpen = QPushButton("&Open Font...", self)
        buttonOpen.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        buttonOpen.clicked.connect(self.openFont)

        buttonsLayout = QHBoxLayout()
        buttonsLayout.addWidget(buttonNew)
        buttonsLayout.addWidget(buttonOpen)
        buttonsLayout.addStretch()

        if (
            SHOW_DOWNLOAD_BUTTON
            and not embedded
            and sys.platform in {"darwin", "win32", "linux"}
            and not runningAsFlatpak()
        ):
            self.downloadButton = QPushButton("‼️ A new version is available ‼️", self)
            self.downloadButton.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )
            self.downloadButton.clicked.connect(self.goToLatestDownload)
            self.downloadButton.setVisible(False)
            buttonsLayout.addWidget(self.downloadButton)
            if "test-startup" not in sys.argv:
                self.checkForUpdate(1500)

        layout.addLayout(buttonsLayout)

        self.dropAreaFrame = DropAreaFrame()
        self.dropAreaFrame.doubleClicked.connect(self.openFont)
        dropAreaLayout = QVBoxLayout(self.dropAreaFrame)
        dropAreaLayout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dropAreaTexts = [
            "Drop font files here",
            "or double-click to browse",
            "Your fonts stay on your computer\nand are never uploaded anywhere.",
            "<b>Read and write:</b> .ufo, .designspace, .fontra, .rcjk<br>"
            "<b>Partial read and write:</b> .glyphs, .glyphspackage<br>"
            "<b>Read only:</b> .ttf, .otf, .woff, .woff2, .ttx",
        ]
        dropAreaTextsObjectNames = ["dropAreaTitle", "dropAreaSubtitle", None, None]
        for text, name in zip(dropAreaTexts, dropAreaTextsObjectNames):
            dropAreaText = QLabel(text)
            dropAreaText.setObjectName(name)
            dropAreaLayout.addWidget(dropAreaText)

        layout.addWidget(self.dropAreaFrame, 1)

        readOnlyCheckBox = QCheckBox("Open fonts in read-only mode")
        readOnlyCheckBox.setCheckState(
            Qt.CheckState.Checked
            if applicationSettings.value("openFontsInReadOnlyMode", False, type=bool)
            else Qt.CheckState.Unchecked
        )
        readOnlyCheckBox.stateChanged.connect(
            lambda s: applicationSettings.setValue("openFontsInReadOnlyMode", bool(s))
        )
        layout.addWidget(readOnlyCheckBox)

        self.sampleTextBox = QPlainTextEdit(
            applicationSettings.value("editorSampleText", ""), self
        )
        self.sampleTextBox.setTabChangesFocus(True)
        self.sampleTextBox.setFixedHeight(50)
        self.sampleTextBox.setPlaceholderText(
            "Enter some text to launch into the editor view,\n"
            + "or leave empty to launch into the font overview"
        )

        self.sampleTextBox.textChanged.connect(
            lambda: applicationSettings.setValue(
                "editorSampleText", self.sampleTextBox.toPlainText()
            )
        )
        layout.addWidget(QLabel("Sample text:"))
        layout.addWidget(self.sampleTextBox)

        layout.addWidget(
            QLabel(f"Forkra {__version__}. {based_on_label(fontraVersion)}")
        )

        widget = QWidget()
        widget.setLayout(layout)
        self.setCentralWidget(widget)
        if not embedded:
            self.show()

    def closeEvent(self, event):
        if self.openProjects:
            response = showMessageDialog(
                "There are still open fonts, are you sure you want to quit?",
                "Quitting Forkra will cause open browser tabs to stop working.",
                buttons=QMessageBox.StandardButton.Close
                | QMessageBox.StandardButton.Cancel,
                defaultButton=QMessageBox.StandardButton.Cancel,
                parent=self,
            )
            if response == QMessageBox.StandardButton.Cancel:
                event.ignore()

        applicationSettings.setValue("size", self.size())
        applicationSettings.setValue("pos", self.pos())

        if self.preferencesWindow is not None:
            self.preferencesWindow.close()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.accept()
            self.dropAreaFrame.setDropping(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.dropAreaFrame.setDropping(False)

    def dropEvent(self, event):
        self.dropAreaFrame.setDropping(False)

        files = [u.toLocalFile() for u in event.mimeData().urls()]
        for path in self._filterFontPaths(files):
            self.opener(path)

        event.acceptProposedAction()

    @property
    def activeFolder(self):
        activeFolder = applicationSettings.value(
            "activeFolder", os.path.expanduser("~")
        )
        if not os.path.isdir(activeFolder):
            activeFolder = os.path.expanduser("~")
        return activeFolder

    def newFont(self):
        fontPath, fileType = QFileDialog.getSaveFileName(
            self.dialogParent,
            "New Font...",
            os.path.join(self.activeFolder, "Untitled"),
            ";;".join(fileTypesMappingForNewFont),
        )

        if not fontPath:
            # User cancelled
            return

        fontPath = getFontPath(fontPath, fileType, fileTypesMappingForNewFont)

        applicationSettings.setValue("activeFolder", os.path.dirname(fontPath))

        # Create a new empty project on disk
        import asyncio

        from fontra.backends.populate import createNewFontAndPopulate

        try:
            asyncio.run(createNewFontAndPopulate(fontPath))
        except Exception as e:
            showMessageDialog(
                "The new font could not be saved", repr(e), parent=self.dialogParent
            )
            return

        if os.path.exists(fontPath):
            self.opener(fontPath)

    def openFont(self):
        dialog = OpenFontDialog(self, self.activeFolder)
        paths = dialog.fontPaths if dialog.exec() else []

        fontPaths = self._filterFontPaths(paths)

        if fontPaths:
            applicationSettings.setValue("activeFolder", str(fontPaths[0].parent))

        for fontPath in fontPaths:
            openFile(fontPath, self.port)

    def _filterFontPaths(self, paths):
        fontPaths = [pathlib.Path(p) for p in paths if isFontPath(p)]
        notFonts = [f"“{pathlib.Path(p).name}”" for p in paths if not isFontPath(p)]
        if notFonts:
            showMessageDialog(
                "Cannot open " + ", ".join(notFonts),
                "Not a font, or not a supported font format",
                parent=self.dialogParent,
            )
        return fontPaths

    def updateRecentFilesMenu(self):
        self.recentMenu.clear()
        recentFiles = applicationSettings.value("recentFiles", [], type=list)
        recentFiles = [path for path in recentFiles if isFontPath(path)]

        if not recentFiles:
            self.recentMenu.addAction("No recent files").setEnabled(False)
            return

        for path in recentFiles:
            self.recentMenu.addAction(
                pathlib.Path(path).name,
                lambda checked=False, path=path: self.opener(path),
            ).setToolTip(path)

        self.recentMenu.addSeparator()
        self.recentMenu.addAction("Clear recent files", self.clearRecentFiles)

    def clearRecentFiles(self):
        applicationSettings.remove("recentFiles")
        self.updateRecentFilesMenu()

    def preferences(self):
        if self.preferencesWindow is None or not self.preferencesWindow.isVisible():
            self.preferencesWindow = PreferencesWindow()
        self.preferencesWindow.show()
        self.preferencesWindow.activateWindow()
        self.preferencesWindow.raise_()

    def quit(self):
        QApplication.instance().quit()

    def messageFromServer(self, item):
        action, arguments = item
        handler = getattr(self, action, None)
        if handler is not None:
            handler(*arguments)
        else:
            print("unknown server action:", action)

    def exportAs(self, path, options):
        self.exports.dialog_parent = self.dialogParent
        self.exports.export_as(path, options)

    def projectOpened(self, projectIdentifier):
        self.openProjects.add(projectIdentifier)

    def projectClosed(self, projectIdentifier):
        self.openProjects.discard(projectIdentifier)

    def checkForUpdate(self, msDelay):
        QTimer.singleShot(msDelay, lambda: callInNewThread(self._checkForUpdate))

    def _checkForUpdate(self):
        logger.info("checking for an update")

        latestVersion, _ = fetchLatestReleaseInfo()

        # 0.0.0 means the check failed.
        if latestVersion not in ("0.0.0", __version__, f"v{__version__}"):
            callInMainThread(self.downloadButton.setVisible, True)
        else:
            # Try again in a bit more than a day
            hours = 24 + 4 * random()
            minutes = hours * 60
            seconds = minutes * 60
            msDelay = seconds * 1000
            callInMainThread(self.checkForUpdate, int(msDelay))

    def goToLatestDownload(self):
        _, downloadURL = fetchLatestReleaseInfo()

        if downloadURL is None:
            downloadURL = latestReleasePageURL

        openURL(downloadURL)

    def aboutFontra(self):
        from fontrapak.home import based_on_label

        showMessageDialog(
            "Forkra",
            f"Forkra {__version__}. {based_on_label(fontraVersion)}",
            icon=QMessageBox.Icon.Information,
            buttons=QMessageBox.StandardButton.Ok,
            defaultButton=QMessageBox.StandardButton.Ok,
            parent=self,
        )


class PreferencesWindow(QWidget):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("Forkra Preferences")
        self.setMinimumWidth(450)
        self.setMinimumHeight(100)
        self.setMaximumHeight(100)

        pluginsLabel = QLabel("Plugins folder:")

        buttonAskFolder = QPushButton("&Choose...", self)
        buttonAskFolder.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        buttonAskFolder.clicked.connect(self.askFolder)

        self.pluginsDirectoryLabel = QLabel(
            applicationSettings.value("plugins-dir", "")
        )
        self.pluginsDirectoryLabel.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        pathLayout = QHBoxLayout()
        pathLayout.addWidget(buttonAskFolder)
        pathLayout.addWidget(self.pluginsDirectoryLabel)

        layout = QVBoxLayout()
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(pluginsLabel)
        layout.addLayout(pathLayout)
        layout.addStretch()

        self.setLayout(layout)

        self.resize(applicationSettings.value("prefs-size", QSize(600, 150)))
        self.move(applicationSettings.value("prefs-pos", QPoint(150, 150)))

    def askFolder(self):
        previousPath = applicationSettings.value("plugins-dir", "")
        result = QFileDialog.getExistingDirectory(directory=previousPath)
        if result:
            applicationSettings.setValue("plugins-dir", result)
            self.pluginsDirectoryLabel.setText(result)

    def closeEvent(self, event):
        applicationSettings.setValue("prefs-size", self.size())
        applicationSettings.setValue("prefs-pos", self.pos())


def fetchLatestReleaseInfo() -> tuple[str, str | None]:
    try:
        return _fetchLatestReleaseInfo()
    except Exception:
        logger.warning("failed to fetch release info", exc_info=True)

    return "0.0.0", None


def _fetchLatestReleaseInfo() -> tuple[str, str | None]:
    url = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
    response = urlopen(url)
    latestRelease = json.loads(response.read().decode("utf-8"))
    latestVersion = latestRelease["tag_name"]

    assetNamePart = None
    match sys.platform:
        case "darwin":
            assetNamePart = "MacOS"
        case "win32":
            assetNamePart = "Browser"
        case "linux":
            assetNamePart = "Ubuntu"

    if assetNamePart is None:
        return latestVersion, None

    assetInfos = [
        asset for asset in latestRelease["assets"] if assetNamePart in asset["name"]
    ]

    return latestVersion, assetInfos[0]["browser_download_url"] if assetInfos else None


def openFile(path, port):
    path = pathlib.Path(path).resolve()

    recentFiles = applicationSettings.value("recentFiles", [], type=list)
    recentFiles = [p for p in recentFiles if p != str(path)]
    applicationSettings.setValue("recentFiles", [str(path), *recentFiles][:10])

    readOnly = applicationSettings.value("openFontsInReadOnlyMode", False, type=bool)
    sampleText = applicationSettings.value("editorSampleText", "")
    openURL(project_url(f"http://localhost:{port}", path, readOnly, sampleText))


def showMessageDialog(
    message,
    infoText,
    detailedText=None,
    icon=QMessageBox.Icon.Warning,
    buttons=None,
    defaultButton=None,
    parent=None,
):
    dialog = QMessageBox(parent)
    dialog.setWindowTitle("Forkra")
    if icon is not None:
        dialog.setIcon(icon)
    dialog.setText(message)
    dialog.setInformativeText(infoText)
    if detailedText is not None:
        dialog.setDetailedText(detailedText)
    if buttons is not None:
        dialog.setStandardButtons(buttons)
    if defaultButton is not None:
        dialog.setDefaultButton(defaultButton)
        # FIXME: The following does *not* make "escape" equivalent to the default button
        dialog.setEscapeButton(defaultButton)

    return dialog.exec()


def runFontraServer(host, port, pluginsDirectory, queue):
    from fontra.core.server import FontraServer
    from fontra.filesystem.projectmanager import FileSystemProjectManager

    from fontrapak.smoke import setup_logging

    setup_logging("browser-server")

    projectManager = FileSystemProjectManager(
        None,
        exportManager=FontraPakExportManager(queue),
        projectOpenListener=ProjectOpenListener(queue),
    )

    server = FontraServer(
        host=host,
        httpPort=port,
        projectManager=projectManager,
        versionToken=secrets.token_hex(4),
        pluginsDirectory=(
            pathlib.Path(pluginsDirectory) if pluginsDirectory is not None else None
        ),
    )
    server.setup()
    server.run(showLaunchBanner=False)


class CallInMainThreadScheduler(QObject):
    signal = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.signal.connect(self.receive)
        self.items = {}

    def receive(self, identifier):
        assert threading.current_thread() is threading.main_thread()
        function, args, kwargs = self.items.pop(identifier)
        function(*args, **kwargs)

    def schedule(self, function, args, kwargs):
        identifier = secrets.token_hex(4)
        self.items[identifier] = function, args, kwargs
        self.signal.emit(identifier)


_callInMainThreadScheduler = CallInMainThreadScheduler()


def callInMainThread(function, *args, **kwargs):
    _callInMainThreadScheduler.schedule(function, args, kwargs)


def callInNewThread(function, *args, **kwargs):
    thread = threading.Thread(target=function, args=args, kwargs=kwargs)
    thread.start()
    return thread


def queueGetter(queue, callback):
    while True:
        item = queue.get()
        if item is None:
            break

        callInMainThread(callback, item)


def _openForwardedPaths(desktop, paths):
    if not paths:
        desktop.window.show()
        desktop.window.raise_()
        desktop.window.activateWindow()
        return
    for path in paths:
        desktop.openPath(path)


def _discardEarlyServer():
    if earlyServer is not None:
        earlyServer.discard()


def runDesktopApp():
    from fontrapak import smoke
    from fontrapak.app import DesktopApp
    from fontrapak.home import show_crash_notice
    from fontrapak.platform import InstanceRouter
    from fontrapak.server import ServerController
    from fontrapak.smoke import session_summary, setup_logging, startup_args
    from fontrapak.webview2 import ensure_runtime, warm_up, webview2_description

    setup_logging()
    logger.info("%s", session_summary())
    # FreeType reads installed fonts several times faster than DirectWrite and still applies
    # variable axes.
    app = QApplication(sys.argv + ["-platform", "windows:fontengine=freetype"])
    app.setApplicationName("Forkra")
    app.setWindowIcon(QIcon(str(resourcePath("icon/ForkraIcon.ico"))))
    isTestStartup, probeResult, paths = startup_args(sys.argv)

    if isTestStartup:
        # Smoke tests use an isolated identity so they never forward into a real session.
        router = InstanceRouter(
            "forkra-test-" + secrets.token_hex(4),
            state_dir=pathlib.Path(tempfile.mkdtemp(prefix="forkra-test-")),
        )
    else:
        router = InstanceRouter("forkra")
    if router.forward_or_listen(paths):
        _discardEarlyServer()
        return 0
    if not ensure_runtime():
        _discardEarlyServer()
        return 1
    logger.info("engine: %s", webview2_description())
    warm_up()  # the browser process starts while the window is built

    # Adopts the server started at the top of this file (none when imported).
    server = ServerController(parent=app, worker=earlyServer)
    server.start()
    desktop = DesktopApp(
        app,
        lambda opener: FontraMainWidget(None, opener=opener, embedded=True),
        applicationSettings,
        paths,
        version=fontraVersion,
        server=server,
    )
    desktop.instanceRouter = router  # hold the lock for the process lifetime
    router.pathsReceived.connect(lambda paths: _openForwardedPaths(desktop, paths))

    probe = None
    if isTestStartup:
        probe = _startupProbe(desktop, probeResult, bool(paths))
    else:
        _watchForCrashes(desktop, smoke, show_crash_notice)

    code = desktop.run()
    if not isTestStartup:
        smoke.end_session()
    if probe is not None:
        if desktop.server.state == "stopped":
            probe.succeed()
        else:
            probe.fail(probe.data["stage"], f"server state {desktop.server.state}")
        print("test-startup")  # legacy stdout marker; absent in windowed builds
        return 0 if probe.data["ok"] else 1
    return code


def _watchForCrashes(desktop, smoke, show_crash_notice):
    """Report the last session's crash and this session's first internal error; never during a
    smoke test."""
    if smoke.begin_session():
        logger.warning("the last session did not end cleanly")
        QTimer.singleShot(
            0,
            lambda: show_crash_notice(
                desktop.window, "The last Forkra session ended unexpectedly."
            ),
        )

    def uncaught():
        smoke.on_uncaught = None
        QTimer.singleShot(
            0,
            lambda: show_crash_notice(
                desktop.window,
                "Forkra hit an internal error. Save your work and restart.",
            ),
        )

    smoke.on_uncaught = uncaught


def _startupProbe(desktop, resultPath, expectView):
    from fontrapak.smoke import StartupProbe

    probe = StartupProbe(resultPath, expectView)

    def quit():
        probe.stage("closing")
        desktop.window.close()

    def serverReady(origin):
        probe.stage("server")
        if not expectView:
            QTimer.singleShot(500, quit)

    def viewReady(tabId, ok, error):
        if ok:
            probe.stage("view")
            QTimer.singleShot(500, quit)
        else:
            probe.fail("view", error or "the project did not load")
            desktop.window.close()  # still quit cleanly: the server must stop

    def failed(message):
        probe.fail(probe.data["stage"], message)
        desktop.app.exit(1)

    def timeout():
        probe.fail(probe.data["stage"], "timed out")
        desktop.server.force_stop()
        desktop.app.exit(1)

    desktop.server.ready.connect(serverReady)
    desktop.server.failed.connect(failed)
    desktop.window.viewReady.connect(viewReady)
    QTimer.singleShot(PROBE_TIMEOUT_MS, timeout)
    return probe


def openPathsFromArguments(args, port):
    """Open fonts passed on the command line (e.g. from a file manager)."""
    for arg in args:
        if isFontPath(arg):
            openFile(arg, port)


def getSingleInstanceName():
    # A different copy of the app (another install, a frozen build, a source
    # checkout) gets its own name, so copies never hand files to each other.
    appPath = sys.executable if getattr(sys, "frozen", False) else __file__
    digest = hashlib.sha256(os.path.realpath(appPath).encode("utf-8")).hexdigest()
    return f"Forkra.Browser.{digest[:12]}"


singleInstanceName = getSingleInstanceName()


def getFontPathsFromArguments(args):
    return [str(pathlib.Path(arg).resolve()) for arg in args if isFontPath(arg)]


def connectToRunningInstance(paths):
    """Return True if another instance of this app is running. Send it the
    paths, if there are any."""
    socket = QLocalSocket()
    socket.connectToServer(singleInstanceName)
    if not socket.waitForConnected(500):
        return False
    if paths:
        socket.write(json.dumps(paths).encode("utf-8"))
        socket.flush()
        socket.waitForBytesWritten(1000)
    socket.disconnectFromServer()
    if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
        socket.waitForDisconnected(1000)
    return True


class SingleInstanceServer(QObject):
    """Receive font paths from later launches of the app."""

    def __init__(self, port):
        super().__init__()
        self.port = port
        self.server = QLocalServer(self)
        self.server.newConnection.connect(self.newConnection)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        # We only get here if no running instance answered, so an existing
        # socket file is stale.
        QLocalServer.removeServer(singleInstanceName)
        if not self.server.listen(singleInstanceName):
            print("single instance server failed:", self.server.errorString())

    def newConnection(self):
        socket = self.server.nextPendingConnection()
        socket.disconnected.connect(socket.deleteLater)
        socket.readyRead.connect(lambda: self.readPaths(socket))
        if socket.bytesAvailable():
            self.readPaths(socket)

    def readPaths(self, socket):
        data = bytes(socket.readAll())
        if not data:
            return
        try:
            paths = json.loads(data.decode("utf-8"))
        except ValueError:
            return
        if not isinstance(paths, list):
            return
        socket.disconnectFromServer()
        for path in paths:
            if isinstance(path, str) and isFontPath(path):
                openFile(path, self.port)


def requireWindows():
    # shortcut: macOS and Linux are untested.
    if sys.platform != "win32":
        sys.exit("Forkra runs only on Windows for now.")


def main():
    requireWindows()
    os.environ["SSL_CERT_FILE"] = certifi.where()
    sys.exit(runDesktopApp())


def browserMain():
    requireWindows()
    from fontrapak.smoke import session_summary, setup_logging

    os.environ["SSL_CERT_FILE"] = certifi.where()
    setup_logging("browser")
    logger.info("%s", session_summary())

    from fontra.core.server import findFreeTCPPort

    queue = multiprocessing.Queue()
    host = "localhost"
    port = findFreeTCPPort(host=host)
    serverProcess = multiprocessing.Process(
        target=runFontraServer,
        args=(
            host,
            port,
            applicationSettings.value("plugins-dir") or None,
            queue,
        ),
    )
    serverProcess.start()

    app = FontraApplication(sys.argv, port)
    app.setWindowIcon(QIcon(str(resourcePath("icon/ForkraIcon.ico"))))

    # macOS already hands files to the running instance itself
    singleInstance = sys.platform != "darwin" and "--new-instance" not in sys.argv
    paths = getFontPathsFromArguments(app.arguments()[1:])
    instanceRunning = singleInstance and connectToRunningInstance(paths)

    if instanceRunning and paths:
        serverProcess.terminate()
        serverProcess.join()
        sys.exit(0)

    if singleInstance and not instanceRunning:
        singleInstanceServer = SingleInstanceServer(port)  # noqa: F841

    def cleanup():
        queue.put(None)
        thread.join()
        process = psutil.Process(serverProcess.pid)
        for p in [process] + process.children(recursive=True):
            if sys.platform != "win32":
                p.send_signal(signal.SIGINT)
            else:
                p.terminate()

    app.aboutToQuit.connect(cleanup)

    mainWindow = FontraMainWidget(port)

    app.setStyleSheet(resourcePath("style/style.qss").read_text(encoding="utf-8"))

    thread = callInNewThread(queueGetter, queue, mainWindow.messageFromServer)

    mainWindow.show()

    # app.arguments()[0] is the program name; Qt has already removed its own options
    QTimer.singleShot(0, lambda: openPathsFromArguments(app.arguments()[1:], port))

    if "test-startup" in sys.argv:

        def delayedQuit():
            print("test-startup")
            app.quit()

        QTimer.singleShot(1500, delayedQuit)

    sys.exit(app.exec())


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
