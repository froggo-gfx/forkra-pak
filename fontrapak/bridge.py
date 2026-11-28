"""Versioned message transport between the desktop host and one Fontra page.
WebView2 feeds `receive` from WebMessageReceived; `send` goes to PostWebMessageAsJson.
"""

import itertools
import json
import logging

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
MAX_MESSAGE_SIZE = 1 << 20
MAX_REQUEST_ID_LENGTH = 64
MAX_PAGE_ERRORS = 20
MAX_PAGE_ERROR_TEXT = 2000
CAPABILITIES = []

# Page to host; each request gets exactly one `response`.
PAGE_REQUESTS = {"pageReady", "openView", "settingsPatch"}
PAGE_NOTIFICATIONS = {"menuSnapshot", "titleChanged"}
# Sent by the bootstrap script, which does not know the generation.
PAGE_MESSAGES = (
    PAGE_REQUESTS | PAGE_NOTIFICATIONS | {"clientHello", "response", "pageError"}
)

ENVELOPE_KEYS = {"version", "pageId", "generation", "requestId", "type", "payload"}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


class DesktopBridge(QObject):
    send = pyqtSignal(str)
    documentStarted = pyqtSignal(int)

    def __init__(self, page_id, generation, origin, parent=None):
        super().__init__(parent)
        self.page_id = page_id
        self.generation = generation
        self.origin = origin
        self.dispatch = None
        self.disposed = False
        self._pending = {}  # requestId → callback(ok, value)
        self._pageErrors = 0
        self._requestIds = itertools.count(1)
        self.reserved_shortcuts = list  # () -> host-owned shortcuts, see window
        self.settings_snapshot = dict  # () -> durable preferences, see window

    @pyqtSlot(str)
    def receive(self, text):
        if self.disposed or len(text.encode("utf-8")) > MAX_MESSAGE_SIZE:
            return
        try:
            message = json.loads(text)
        except ValueError:
            return
        if not isinstance(message, dict) or set(message) != ENVELOPE_KEYS:
            return
        requestId = message["requestId"]
        if (
            not isinstance(requestId, str)
            or not 0 < len(requestId) <= MAX_REQUEST_ID_LENGTH
            or message["pageId"] != self.page_id
            or not _is_int(message["generation"])
            or not isinstance(message["payload"], dict)
        ):
            return
        if message["version"] != PROTOCOL_VERSION:
            self.respond_error(requestId, "unsupported-version", "unsupported-version")
            return
        kind = message["type"]
        if kind not in PAGE_MESSAGES:
            return
        if kind == "clientHello":
            self._clientHello()
            return
        if kind == "pageError":
            self._logPageError(message["payload"])
            return
        if message["generation"] != self.generation:
            return
        if kind == "response":
            self._response(requestId, message["payload"])
            return
        self._dispatch(requestId, kind, message)

    def _logPageError(self, payload):
        self._pageErrors += 1
        if self._pageErrors > MAX_PAGE_ERRORS:
            return
        logger.error(
            "page error: %s (%s:%s)\n%s",
            *(
                str(payload.get(key, ""))[:MAX_PAGE_ERROR_TEXT]
                for key in ("message", "source", "line", "stack")
            ),
        )
        if self._pageErrors == MAX_PAGE_ERRORS:
            logger.error("page error limit reached: later errors are not logged")

    def _dispatch(self, requestId, kind, message):
        try:
            if self.dispatch is None:
                raise RuntimeError(f"no handler for {kind}")
            result = self.dispatch(message)
        except Exception as error:
            logger.exception("bridge handler for %s failed", kind)
            if kind in PAGE_REQUESTS:
                self.respond_error(requestId, "operation-failed", str(error))
            return
        if kind in PAGE_REQUESTS:
            self.respond(requestId, result if isinstance(result, dict) else {})

    def _response(self, requestId, payload):
        callback = self._pending.pop(requestId, None)
        if callback is None:
            return
        if payload.get("ok") is True:
            callback(True, payload.get("result", {}))
        else:
            error = payload.get("error")
            callback(False, error if isinstance(error, dict) else {})

    def _clientHello(self):
        self.new_document()
        self._post("hello", "hostHello", self.hello_payload())
        self.documentStarted.emit(self.generation)

    def hello_payload(self):
        return {
            "version": PROTOCOL_VERSION,
            "capabilities": list(CAPABILITIES),
            "reservedShortcuts": self.reserved_shortcuts(),
            "settings": self.settings_snapshot(),
        }

    def hello(self):
        self._post("hello", "hostHello", self.hello_payload())

    def respond(self, requestId, result):
        self._post(requestId, "response", {"ok": True, "result": result})

    def respond_error(self, requestId, code, message):
        self._post(
            requestId,
            "response",
            {"ok": False, "error": {"code": code, "message": message}},
        )

    def request(self, kind, payload, callback):
        """Send a host request; `callback(ok, result_or_error)` runs once."""
        requestId = f"h{next(self._requestIds)}"
        if self.disposed:
            callback(False, _error("page-disposed"))
            return requestId
        self._pending[requestId] = callback
        self._post(requestId, kind, payload)
        return requestId

    def notify(self, kind, payload):
        self._post(f"h{next(self._requestIds)}", kind, payload)

    def _post(self, requestId, kind, payload):
        if self.disposed:
            return
        self.send.emit(
            json.dumps(
                dict(
                    version=PROTOCOL_VERSION,
                    pageId=self.page_id,
                    generation=self.generation,
                    requestId=requestId,
                    type=kind,
                    payload=payload,
                )
            )
        )

    def new_document(self):
        self.generation += 1
        self.fail_pending("stale-page")

    def dispose(self):
        self.fail_pending("page-disposed")
        self.disposed = True

    def fail_pending(self, code):
        pending, self._pending = self._pending, {}
        for callback in pending.values():
            callback(False, _error(code))


def _error(code):
    return {"code": code, "message": code}


def bootstrap_script(page_id, generation, origin):
    """Document-creation script: publishes `window.fontraDesktopExpected` with a transport, only in
    a top-level document on the host's origin;
    desktop-host.js does the handshake. `generation` is informational (the page learns it from
    hostHello).
    """
    config = json.dumps(
        {
            "pageId": page_id,
            "origin": origin.rstrip("/"),
            "engine": "webview2",
            "initialGeneration": generation,
            "protocolVersion": PROTOCOL_VERSION,
        }
    )
    return _BOOTSTRAP.replace("__CONFIG__", config)


_BOOTSTRAP = """\
(() => {
  const config = __CONFIG__;
  if (window !== window.top || window.location.origin !== config.origin) return;
  if (window.fontraDesktopExpected) return;
  const listeners = [];
  const deliver = (message) => {
    for (const listener of listeners.slice()) {
      try { listener(message); } catch (error) { console.error(error); }
    }
  };
  const webview = window.chrome && window.chrome.webview;
  if (!webview) return;
  webview.addEventListener("message", (event) => deliver(event.data));
  const post = (message) => webview.postMessage(message);
  const ready = Promise.resolve();
  const reportError = (payload) => {
    try {
      post({
        version: config.protocolVersion,
        pageId: config.pageId,
        generation: config.initialGeneration,
        requestId: "page-error",
        type: "pageError",
        payload,
      });
    } catch (error) {}  // no transport yet, or a closing page: no one to tell
  };
  window.addEventListener("error", (event) =>
    reportError({
      message: event.message,
      source: event.filename,
      line: event.lineno,
      stack: event.error && event.error.stack,
    })
  );
  window.addEventListener("unhandledrejection", (event) =>
    reportError({
      message: String(event.reason),
      stack: event.reason && event.reason.stack,
    })
  );
  const transport = Object.freeze({
    ready,
    post(message) {
      post(message);
    },
    addListener(listener) {
      listeners.push(listener);
      return () => {
        const index = listeners.indexOf(listener);
        if (index >= 0) listeners.splice(index, 1);
      };
    },
  });
  Object.defineProperty(window, "fontraDesktopExpected", {
    value: Object.freeze({
      pageId: config.pageId, engine: config.engine, transport,
    }),
  });
})();
"""
