"""Microsoft Edge WebView2 page host for Windows (COM via comtypes). Renders into its own child
HWND through the Windows compositor.
SDK files come from scripts/fetch_webview2_sdk.py. Runs on the Qt GUI thread (STA), where
WebView2 callbacks arrive.
"""

import ctypes
import logging
import sys
from pathlib import Path

from PyQt6.QtCore import (
    QEventLoop,
    QProcess,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
    pyqtSignal,
)
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QMessageBox, QProgressDialog, QWidget

from .diag import diagnostics as _diag

logger = logging.getLogger(__name__)

S_OK = 0

BOOTSTRAPPER = "MicrosoftEdgeWebview2Setup.exe"
BOOTSTRAPPER_ARGS = ["/silent", "/install"]
INSTALL_TIMEOUT_MS = 10 * 60_000
RUNTIME_PAGE = "https://developer.microsoft.com/microsoft-edge/webview2/consumer/"


def sdk_dir():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "fontrapak" / "webview2_sdk"


_wv = None
_loader = None


def _module():
    global _wv, _loader
    if _wv is None:
        import comtypes.client

        directory = sdk_dir()
        tlb = directory / "WebView2.tlb"
        if not tlb.exists():
            raise RuntimeError(
                f"WebView2 SDK missing in {directory}; "
                "run scripts/fetch_webview2_sdk.py"
            )
        _wv = comtypes.client.GetModule(str(tlb))
        _loader = ctypes.WinDLL(str(directory / "WebView2Loader.dll"))
        _loader.CreateCoreWebView2EnvironmentWithOptions.restype = ctypes.HRESULT
        _loader.CreateCoreWebView2EnvironmentWithOptions.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
    return _wv


def runtime_version():
    _module()
    version = ctypes.c_wchar_p()
    get = _loader.GetAvailableCoreWebView2BrowserVersionString
    get.restype = ctypes.HRESULT
    get.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_wchar_p)]
    try:
        get(None, ctypes.byref(version))
    except OSError:
        return None
    value = version.value
    if version:
        ctypes.windll.ole32.CoTaskMemFree(version)
    return value


def webview2_description():
    return f"Microsoft Edge WebView2 {runtime_version()}"


def _install_runtime():
    """Runs Microsoft's setup program, keeping the dialog responsive."""
    box = QProgressDialog(
        "Installing Microsoft Edge WebView2. This can take a few minutes.",
        None,
        0,
        0,
    )
    box.setWindowTitle("Forkra")
    box.setMinimumDuration(0)
    box.show()
    process = QProcess()
    loop = QEventLoop()
    process.finished.connect(loop.quit)
    QTimer.singleShot(INSTALL_TIMEOUT_MS, loop.quit)
    process.start(str(sdk_dir() / BOOTSTRAPPER), BOOTSTRAPPER_ARGS)
    if process.waitForStarted():
        loop.exec()
    else:
        logger.error("could not start %s: %s", BOOTSTRAPPER, process.errorString())
    box.close()


def ensure_runtime():
    """True when the runtime is present, installing it if needed."""
    if runtime_version():
        return True
    logger.warning("no WebView2 runtime: installing it")
    _install_runtime()
    if runtime_version():
        return True
    logger.error("the WebView2 runtime could not be installed")
    QMessageBox.critical(
        None,
        "Forkra",
        "Forkra needs the Microsoft Edge WebView2 Runtime and could not install it.\n\n"
        "Connect to the internet and start Forkra again, or install the runtime "
        f"from Microsoft:\n{RUNTIME_PAGE}",
    )
    return False


def _handler(interface, callback):
    import comtypes

    name = f"wv2.{getattr(callback, '__name__', 'callback').lstrip('_')}"

    class Handler(comtypes.COMObject):
        _com_interfaces_ = [interface]

        def Invoke(self, *args):
            try:
                with _diag.timed(name):
                    callback(*args)
            except Exception:
                logger.exception("WebView2 callback failed")
            return S_OK

    return Handler()


_VK_NAMES = {
    0x08: Qt.Key.Key_Backspace,
    0x09: Qt.Key.Key_Tab,
    0x0D: Qt.Key.Key_Return,
    0x1B: Qt.Key.Key_Escape,
    0x21: Qt.Key.Key_PageUp,
    0x22: Qt.Key.Key_PageDown,
    0x2E: Qt.Key.Key_Delete,
}


def qt_key(virtual_key):
    if 0x41 <= virtual_key <= 0x5A:
        return Qt.Key(Qt.Key.Key_A.value + virtual_key - 0x41)
    if 0x30 <= virtual_key <= 0x39:
        return Qt.Key(Qt.Key.Key_0.value + virtual_key - 0x30)
    if 0x70 <= virtual_key <= 0x87:
        return Qt.Key(Qt.Key.Key_F1.value + virtual_key - 0x70)
    return _VK_NAMES.get(virtual_key)


def _modifiers():
    state = ctypes.windll.user32.GetKeyState
    modifiers = Qt.KeyboardModifier.NoModifier
    for vk, modifier in (
        (0x11, Qt.KeyboardModifier.ControlModifier),
        (0x10, Qt.KeyboardModifier.ShiftModifier),
        (0x12, Qt.KeyboardModifier.AltModifier),
    ):
        if state(vk) & 0x8000:
            modifiers |= modifier
    return modifiers


def find_shortcut_action(window, virtual_key, modifiers):
    from PyQt6.QtCore import QKeyCombination
    from PyQt6.QtGui import QAction, QKeySequence

    key = qt_key(virtual_key)
    if key is None or window is None:
        return None
    candidates = [QKeySequence(QKeyCombination(modifiers, key))]
    if key == Qt.Key.Key_Tab and modifiers & Qt.KeyboardModifier.ShiftModifier:
        candidates.append(QKeySequence(QKeyCombination(modifiers, Qt.Key.Key_Backtab)))
    for action in window.findChildren(QAction):
        if not action.isEnabled():
            continue
        for shortcut in action.shortcuts():
            if any(
                shortcut.matches(c) == QKeySequence.SequenceMatch.ExactMatch
                for c in candidates
            ):
                return action
    return None


class WebView2Environment:
    """One shared browser environment (user data folder) per application."""

    _instance = None

    @classmethod
    def shared(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        wv = _module()
        self.environment = None
        self._waiting = []
        folder = Path(
            QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.AppLocalDataLocation
            )
        )
        self.userDataFolder = folder / "WebView2"
        self.userDataFolder.mkdir(parents=True, exist_ok=True)

        def created(errorCode, environment):
            if errorCode != S_OK or not environment:
                error = OSError(
                    f"WebView2 environment failed: {errorCode & 0xFFFFFFFF:#x}"
                )
                waiting, self._waiting = self._waiting, []
                for _, onError in waiting:
                    onError(error)
                return
            self.environment = environment.QueryInterface(wv.ICoreWebView2Environment)
            waiting, self._waiting = self._waiting, []
            for onReady, _ in waiting:
                onReady(self.environment)

        self._createdHandler = _handler(
            wv.ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler, created
        )
        pointer = self._createdHandler.QueryInterface(
            wv.ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler
        )
        self._createdPointer = pointer  # keep alive until the callback
        _loader.CreateCoreWebView2EnvironmentWithOptions(
            None,
            str(self.userDataFolder),
            None,
            ctypes.cast(pointer, ctypes.c_void_p),
        )

    def whenReady(self, onReady, onError):
        if self.environment is not None:
            onReady(self.environment)
        else:
            self._waiting.append((onReady, onError))


_warmUp = None  # {"host", "handler", "controller", "released"} while warming up


def warm_up():
    """Starts the browser process early (the first controller would wait ~0.25 s) with a hidden
    controller the first view releases."""
    global _warmUp
    if _warmUp is not None:
        return
    wv = _module()
    host = QWidget()
    host.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
    hwnd = int(host.winId()) & 0xFFFFFFFF  # see _createController
    state = _warmUp = {"host": host, "controller": None, "released": False}

    def created(errorCode, controller):
        if errorCode == S_OK and controller:
            state["controller"] = controller.QueryInterface(wv.ICoreWebView2Controller)
            # Rendering a page starts the browser's compositor, so the first view's frames do not
            # wait. The host stays hidden.
            state["controller"].IsVisible = True
            state["controller"].CoreWebView2.NavigateToString("<html></html>")
            if state["released"]:
                _closeWarmUp(state)

    def ready(environment):
        state["handler"] = _handler(
            wv.ICoreWebView2CreateCoreWebView2ControllerCompletedHandler, created
        )
        environment.CreateCoreWebView2Controller(hwnd, state["handler"])

    WebView2Environment.shared().whenReady(ready, lambda error: None)


def _releaseWarmUp():
    if _warmUp is not None and not _warmUp["released"]:
        _warmUp["released"] = True
        if _warmUp["controller"] is not None:
            _closeWarmUp(_warmUp)


def _closeWarmUp(state):
    state["controller"].Close()
    state["controller"] = None
    state["host"].deleteLater()


class WebView2Widget(QWidget):
    """A Qt widget hosting one WebView2 controller, with the view signals the window uses."""

    loadFinished = pyqtSignal(bool)
    titleChanged = pyqtSignal(str)
    urlChanged = pyqtSignal(QUrl)
    newWindowRequested = pyqtSignal(str, str)  # url, target name
    rendererFailed = pyqtSignal(str)
    webMessageReceived = pyqtSignal(str)  # JSON
    fullScreenChanged = pyqtSignal(bool)
    ready = pyqtSignal()

    def __init__(self, origin=None, parent=None):
        super().__init__(parent)
        self.origin = origin
        self.controller = None
        self.webview = None
        self._pendingUrl = None
        self._title = ""
        self._url = QUrl()
        self._urlDirty = False
        self._handlers = []
        self._startupScripts = []
        self._zoomFactor = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        WebView2Environment.shared().whenReady(self._createController, self._failed)

    def setUrl(self, url):
        url = url.toString() if isinstance(url, QUrl) else url
        if self.webview is None:
            self._pendingUrl = url
            self._url = QUrl(url)
        else:
            self.webview.Navigate(url)

    def url(self):
        # Read lazily: Fontra rewrites its URL constantly and each read is a synchronous
        # cross-process call.
        if self._urlDirty and self.webview is not None:
            self._url = QUrl(self.webview.Source)
            self._urlDirty = False
        return self._url

    def title(self):
        return self._title

    def setZoomFactor(self, factor):
        self._zoomFactor = factor
        if self.controller is not None:
            self.controller.ZoomFactor = factor

    def reload(self):
        if self.webview is not None:
            self.webview.Reload()

    def runJavaScript(self, script, callback=None):
        if self.webview is None:
            return
        wv = _module()

        def done(errorCode, resultJson):
            if callback is not None:
                callback(resultJson if errorCode == S_OK else None)

        handler = _handler(wv.ICoreWebView2ExecuteScriptCompletedHandler, done)
        self._handlers.append(handler)
        self.webview.ExecuteScript(script, handler)

    def addStartupScript(self, script):
        """Runs `script` in every later document; call before the controller exists (the first
        navigation waits)."""
        assert self.webview is None, "startup scripts must precede the controller"
        self._startupScripts.append(script)

    def postMessage(self, json_text):
        if self.webview is not None:
            self.webview.PostWebMessageAsJson(json_text)

    def close_controller(self):
        if self.controller is not None:
            self.controller.Close()
            self.controller = None
            self.webview = None

    def _failed(self, error):
        logger.error("%s", error)
        self.rendererFailed.emit(str(error))

    def _createController(self, environment):
        wv = _module()

        def created(errorCode, controller):
            if errorCode != S_OK or not controller:
                self._failed(
                    OSError(f"WebView2 controller failed: {errorCode & 0xFFFFFFFF:#x}")
                )
                return
            self._setupController(controller.QueryInterface(wv.ICoreWebView2Controller))

        handler = _handler(
            wv.ICoreWebView2CreateCoreWebView2ControllerCompletedHandler, created
        )
        self._handlers.append(handler)
        # The type library declares HWND as 32-bit; window handles fit (shared with WOW64).
        hwnd = int(self.winId()) & 0xFFFFFFFF
        environment.CreateCoreWebView2Controller(hwnd, handler)

    def _setupController(self, controller):
        wv = _module()
        self.controller = controller
        self.webview = controller.CoreWebView2
        controller.ZoomFactor = self._zoomFactor
        settings = self.webview.Settings
        settings.AreDevToolsEnabled = True
        settings.IsStatusBarEnabled = False
        settings.IsZoomControlEnabled = False
        settings.AreDefaultContextMenusEnabled = True
        settings.IsWebMessageEnabled = True

        self._on(
            self.webview.add_NavigationStarting,
            wv.ICoreWebView2NavigationStartingEventHandler,
            self._navigationStarting,
        )
        self._on(
            self.webview.add_NavigationCompleted,
            wv.ICoreWebView2NavigationCompletedEventHandler,
            self._navigationCompleted,
        )
        self._on(
            self.webview.add_DocumentTitleChanged,
            wv.ICoreWebView2DocumentTitleChangedEventHandler,
            self._documentTitleChanged,
        )
        self._on(
            self.webview.add_SourceChanged,
            wv.ICoreWebView2SourceChangedEventHandler,
            self._sourceChanged,
        )
        self._on(
            self.webview.add_NewWindowRequested,
            wv.ICoreWebView2NewWindowRequestedEventHandler,
            self._newWindowRequested,
        )
        self._on(
            self.webview.add_ProcessFailed,
            wv.ICoreWebView2ProcessFailedEventHandler,
            self._processFailed,
        )
        self._on(
            self.webview.add_ContainsFullScreenElementChanged,
            wv.ICoreWebView2ContainsFullScreenElementChangedEventHandler,
            lambda sender, args: self.fullScreenChanged.emit(
                bool(self.webview.ContainsFullScreenElement)
            ),
        )
        self._on(
            self.webview.add_PermissionRequested,
            wv.ICoreWebView2PermissionRequestedEventHandler,
            self._permissionRequested,
        )
        self._on(
            self.webview.add_WebMessageReceived,
            wv.ICoreWebView2WebMessageReceivedEventHandler,
            self._webMessageReceived,
        )
        self._on(
            self.controller.add_MoveFocusRequested,
            wv.ICoreWebView2MoveFocusRequestedEventHandler,
            self._moveFocusRequested,
        )
        self._on(
            self.controller.add_AcceleratorKeyPressed,
            wv.ICoreWebView2AcceleratorKeyPressedEventHandler,
            self._acceleratorKeyPressed,
        )

        self._updateBounds()
        self.controller.IsVisible = self.isVisible()
        _releaseWarmUp()  # this view keeps the browser process running now
        self.ready.emit()
        self._addStartupScripts(self._navigatePending)

    def _addStartupScripts(self, done):
        # Navigate only after every script is registered.
        wv = _module()
        remaining = len(self._startupScripts)
        if not remaining:
            done()
            return

        def added(errorCode, scriptId):
            nonlocal remaining
            if errorCode != S_OK:
                self._failed(
                    OSError(
                        f"WebView2 startup script failed: {errorCode & 0xFFFFFFFF:#x}"
                    )
                )
                return
            remaining -= 1
            if not remaining:
                done()

        for script in self._startupScripts:
            handler = _handler(
                wv.ICoreWebView2AddScriptToExecuteOnDocumentCreatedCompletedHandler,
                added,
            )
            self._handlers.append(handler)
            self.webview.AddScriptToExecuteOnDocumentCreated(script, handler)

    def _navigatePending(self):
        if self._pendingUrl is not None and self.webview is not None:
            url, self._pendingUrl = self._pendingUrl, None
            self.webview.Navigate(url)

    def _on(self, add, interface, callback):
        handler = _handler(interface, callback)
        self._handlers.append(handler)
        add(handler)

    def _isInternal(self, url):
        from .projects import is_internal

        return is_internal(QUrl(url), self.origin)

    def _navigationStarting(self, sender, args):
        url = args.uri
        if self._isInternal(url) or url.startswith(("about:", "data:")):
            return
        args.Cancel = True
        qurl = QUrl(url)
        if qurl.scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(qurl)
        else:
            logger.warning("Rejected navigation to %s", url)

    def _navigationCompleted(self, sender, args):
        self.loadFinished.emit(bool(args.IsSuccess))

    def _documentTitleChanged(self, sender, args):
        title = self.webview.DocumentTitle
        if title != self._title:
            self._title = title
            self.titleChanged.emit(title)

    def _sourceChanged(self, sender, args):
        self._urlDirty = True
        if args.IsNewDocument:
            self.urlChanged.emit(self.url())

    def _newWindowRequested(self, sender, args):
        url = args.uri
        args.Handled = True
        if self._isInternal(url):
            wv = _module()
            name = args.QueryInterface(
                wv.ICoreWebView2NewWindowRequestedEventArgs2
            ).name
            self.newWindowRequested.emit(url, name or "")
        elif QUrl(url).scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(QUrl(url))

    def _processFailed(self, sender, args):
        self.rendererFailed.emit(f"process failed (kind {args.ProcessFailedKind})")

    def _permissionRequested(self, sender, args):
        # Fontra's Paste reads the clipboard; a native menu click is not a page gesture, so allow
        # it without a prompt.
        wv = _module()
        if (
            args.PermissionKind == wv.COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ
            and self._isInternal(args.uri)
        ):
            args.State = wv.COREWEBVIEW2_PERMISSION_STATE_ALLOW

    def _webMessageReceived(self, sender, args):
        if self._isInternal(args.Source):
            self.webMessageReceived.emit(args.webMessageAsJson)

    def _moveFocusRequested(self, sender, args):
        # Tab leaving the page continues Qt's focus chain.
        args.Handled = True
        self.focusNextPrevChild(True)

    def _acceleratorKeyPressed(self, sender, args):
        # Focus is in the browser window, so route host shortcuts (Ctrl+W, Ctrl+Tab, ...) here.
        wv = _module()
        if args.KeyEventKind not in (
            wv.COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN,
            wv.COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN,
        ):
            return
        action = find_shortcut_action(self.window(), args.VirtualKey, _modifiers())
        if action is not None:
            args.Handled = True
            QTimer.singleShot(0, action.trigger)

    def _updateBounds(self):
        if self.controller is None:
            return
        wv = _module()
        ratio = self.devicePixelRatioF()
        rect = wv.tagRECT()
        rect.left = rect.top = 0
        rect.right = round(self.width() * ratio)
        rect.bottom = round(self.height() * ratio)
        self.controller.Bounds = rect

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._updateBounds()

    def moveEvent(self, event):
        super().moveEvent(event)
        if self.controller is not None:
            self.controller.NotifyParentWindowPositionChanged()

    def showEvent(self, event):
        super().showEvent(event)
        if self.controller is not None:
            self.controller.IsVisible = True
            self._updateBounds()

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.controller is not None:
            self.controller.IsVisible = False

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focusPage()

    def focusPage(self):
        if self.controller is not None:
            wv = _module()
            self.controller.MoveFocus(wv.COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC)

    def paintEvent(self, event):
        pass  # WebView2 paints its own child window

    def closeEvent(self, event):
        self.close_controller()
        super().closeEvent(event)
