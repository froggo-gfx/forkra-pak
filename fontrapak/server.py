"""Managed Fontra server: a worker process plus a Qt-facing controller."""

import asyncio
import logging
import multiprocessing
import os
import queue
import re
import secrets
import sys
import traceback
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .server_process import PREFERRED_PORT, default_cache_dir, preopen_message

HOST = "127.0.0.1"

# The kerning view's autokern cache on disk (browser storage is per port and evictable): one folder
# per font, one file per source.
CACHE_NAME = re.compile(r'[^<>:"/\\|?*\x00-\x1f]{1,200}')
MAX_CACHE_FILE = 256 << 20

logger = logging.getLogger(__name__)


def cache_routes(root):
    """GET and PUT /autokern-cache?font=…&source=… for files under `root`."""
    from aiohttp import web

    root = Path(root)

    def target(request):
        parts = request.query.get("font", ""), request.query.get("source", "")
        # No "." or "..", no trailing dot or space (Windows drops them), so names stay in `root`
        # and cannot alias.
        if not all(
            CACHE_NAME.fullmatch(part) and part.strip(". ") and part[-1] not in ". "
            for part in parts
        ):
            raise web.HTTPBadRequest()
        return root.joinpath(*parts)

    read, write = _fileRoutes(target, MAX_CACHE_FILE)
    return [web.get("/autokern-cache", read), web.put("/autokern-cache", write)]


# Glyph set lists in app storage (never in a project), one file per list named by its URL's SHA-1.
GLYPH_SET_KEY = re.compile(r"[0-9a-f]{40}")
MAX_GLYPH_SET_FILE = 16 << 20


def glyph_set_routes(root):
    """GET and PUT /glyphset-cache?key=… for files under `root`."""
    from aiohttp import web

    root = Path(root)

    def target(request):
        key = request.query.get("key", "")
        if not GLYPH_SET_KEY.fullmatch(key):
            raise web.HTTPBadRequest()
        return root / f"{key}.txt"

    read, write = _fileRoutes(target, MAX_GLYPH_SET_FILE)
    return [web.get("/glyphset-cache", read), web.put("/glyphset-cache", write)]


def _fileRoutes(target, maxSize):
    from aiohttp import web

    async def read(request):
        path = target(request)
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def write(request):
        path = target(request)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        size = 0
        try:
            with open(temp, "wb") as file:
                async for chunk in request.content.iter_chunked(1 << 16):
                    size += len(chunk)
                    if size > maxSize:
                        raise web.HTTPRequestEntityTooLarge(maxSize, size)
                    file.write(chunk)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        os.replace(temp, path)  # a reader never sees half a file
        return web.Response(status=204)

    return read, write


def run_server(events, controls, preferred_port=PREFERRED_PORT, cache_dir=None):
    # No HTTPS here: the GUI's certifi bundle would cost aiohttp half a second at import.
    os.environ.pop("SSL_CERT_FILE", None)
    from .smoke import setup_logging

    setup_logging("server")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    try:
        asyncio.run(_serve(events, controls, preferred_port, cache_dir))
    except BaseException:
        logging.getLogger(__name__).exception("the server stopped")
        events.put({"type": "failed", "message": traceback.format_exc()})
        raise
    finally:
        # Fontra's pool is shut down without waiting and its workers can outlive the server; it
        # only reads and writes are drained, so ending them is safe.
        for child in multiprocessing.active_children():
            child.terminate()
            child.join(5)


async def stop_runner(runner, events):
    """Run cleanup hooks (close projects, drain writes); report `stopped` only on success."""
    try:
        await runner.cleanup()
    except Exception as error:
        events.put({"type": "failed", "message": str(error)})
    else:
        events.put({"type": "stopped"})


# Short, so requested projects start opening while their views are created.
CONTROL_POLL_SECONDS = 0.02


async def _handleControls(controls, projectManager):
    """Opens projects the app is about to show, until stopped."""
    opening = set()  # strong references: the loop keeps only weak ones to its tasks
    # Polls, so no executor thread blocks in `get` forever.
    while True:
        try:
            message = controls.get_nowait()
        except queue.Empty:
            await asyncio.sleep(CONTROL_POLL_SECONDS)
            continue
        if message == {"type": "stop"}:
            return
        if message.get("type") == "preopen":
            task = asyncio.create_task(
                _preopen(projectManager, message["project"], message["readOnly"])
            )
            opening.add(task)
            task.add_done_callback(opening.discard)


async def _preopen(projectManager, project, readOnly):
    # The page's connection then finds it open or joins the opening.
    try:
        await projectManager.getRemoteSubject(project, "", readOnly)
    except Exception:
        logger.exception("could not open %s ahead of its view", project)


def _ignore_closed_by_peer(loop, context):
    # Python 3.11's Windows loop logs an error when closing a socket the page already closed;
    # harmless.
    if isinstance(
        context.get("exception"), ConnectionResetError
    ) and "_call_connection_lost" in context.get("message", ""):
        return
    loop.default_exception_handler(context)


async def _serve(events, controls, preferred_port, cache_dir=None):
    asyncio.get_running_loop().set_exception_handler(_ignore_closed_by_peer)
    from aiohttp import web
    from fontra.core.server import FontraServer
    from fontra.filesystem.projectmanager import FileSystemProjectManager

    from .font_operations import FontraPakExportManager, ProjectOpenListener

    projectManager = FileSystemProjectManager(
        None,
        exportManager=FontraPakExportManager(events),
        projectOpenListener=ProjectOpenListener(events),
    )
    if cache_dir is not None:
        # Registered before Fontra's catch-all static route. Glyph sets live beside the autokern
        # folder.
        projectManager.setupWebRoutes = lambda server: server.httpApp.add_routes(
            cache_routes(cache_dir)
            + glyph_set_routes(Path(cache_dir).parent / "glyph-sets")
        )
    server = FontraServer(
        host=HOST,
        httpPort=0,
        projectManager=projectManager,
        versionToken=secrets.token_hex(4),
    )
    server.setup()

    runner = web.AppRunner(server.httpApp)
    await runner.setup()
    try:
        for port in ([preferred_port] if preferred_port else []) + [0]:
            site = web.TCPSite(runner, HOST, port)
            try:
                await site.start()
                break
            except OSError:
                if port == 0:
                    raise
        port = runner.addresses[0][1]
        server.httpPort = port
    except BaseException:
        await runner.cleanup()
        raise
    events.put({"type": "ready", "origin": f"http://{HOST}:{port}"})
    try:
        await _handleControls(controls, projectManager)
    finally:
        await stop_runner(runner, events)


class ServerController(QObject):
    """States: starting, running, stopping, stopped, failed. `stop()` asks the worker to shut down;
    it is only killed if the user forces it."""

    ready = pyqtSignal(str)
    failed = pyqtSignal(str)
    stopped = pyqtSignal()
    stopTimedOut = pyqtSignal()  # still stopping: the app may offer Force Exit
    message = pyqtSignal(object)  # (action, arguments) from the server

    STOP_TIMEOUT_MS = 8000

    def __init__(
        self, preferred_port=PREFERRED_PORT, parent=None, cache_dir=None, worker=None
    ):
        """Adopts an already started ServerProcess."""
        super().__init__(parent)
        self.preferred_port = preferred_port
        if worker is not None:
            cache_dir = worker.cache_dir
        elif cache_dir is None:
            cache_dir = default_cache_dir()
        self.cache_dir = str(cache_dir)
        self.origin = None
        self.process = None
        self.state = "stopped"
        self._worker = worker
        self._events = worker.events if worker else multiprocessing.Queue()
        self._controls = worker.controls if worker else multiprocessing.Queue()
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._poll)

    def start(self):
        self.state = "starting"
        if self._worker is not None:
            self.process, self._worker = self._worker.process, None
        else:
            self.process = multiprocessing.Process(
                target=run_server,
                args=(self._events, self._controls, self.preferred_port, self.cache_dir),
            )
            self.process.start()
        self._timer.start()

    def send_control(self, message):
        self._controls.put(message)

    def preopen(self, path, read_only):
        """Opens a project before its view asks; queued if the server is not ready."""
        self.send_control(preopen_message(path, read_only))

    def stop(self):
        if self.state not in ("starting", "running"):
            return
        self.state = "stopping"
        self.send_control({"type": "stop"})
        QTimer.singleShot(self.STOP_TIMEOUT_MS, self._stopTimeout)

    def force_stop(self):
        """Explicit Force Exit only: unsaved writes may be lost."""
        if self.state in ("stopped", "failed"):
            return
        logger.warning("Terminating the Fontra server on request")
        if self.process is not None:
            _terminateTree(self.process.pid)
        self._finish("stopped")
        self.stopped.emit()

    def handle_worker_event(self, message):
        kind = message.get("type")
        if self.state in ("stopped", "failed"):
            return  # already reported; a worker may send `failed` after `stopped`
        if kind == "ready":
            self.state = "running"
            self.origin = message["origin"]
            self.ready.emit(self.origin)
        elif kind == "failed":
            self._finish("failed")
            self.failed.emit(message.get("message", ""))
        elif kind == "stopped" and self.state != "stopping":
            # Unrequested (e.g. Ctrl+C): the worker's `failed` follows, but polling ends here.
            self._finish("failed")
            self.failed.emit("The Forkra server stopped without being asked to.")
        elif kind == "stopped":
            self._finish("stopped")
            self.stopped.emit()

    def deliver_events(self):
        """Process the worker's messages now."""
        if self.state in ("starting", "running", "stopping"):
            self._pollEvents()

    def _poll(self):
        from .diag import diagnostics

        with diagnostics.timed("server.poll"):
            self._pollEvents()

    def _pollEvents(self):
        while True:
            try:
                item = self._events.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, dict):
                self.handle_worker_event(item)
            else:
                self.message.emit(item)

        if self.state in ("starting", "running", "stopping") and not (
            self.process.is_alive()
        ):
            self._finish("failed")
            self.failed.emit(
                f"The Forkra server exited unexpectedly "
                f"(exit code {self.process.exitcode})."
            )

    def _finish(self, state):
        self.state = state
        self._timer.stop()

    def _stopTimeout(self):
        if self.state == "stopping":
            logger.warning("Fontra server is still stopping")
            self.stopTimedOut.emit()


def _terminateTree(pid):
    import psutil

    try:
        process = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    for p in process.children(recursive=True) + [process]:
        try:
            if sys.platform == "win32":
                p.terminate()
            else:
                p.send_signal(2)  # SIGINT
        except psutil.NoSuchProcess:
            pass
