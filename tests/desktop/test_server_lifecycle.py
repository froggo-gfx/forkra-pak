import asyncio
import shutil
import uuid
from pathlib import Path

import pytest

MUTATOR = Path(__file__).resolve().parents[1] / "data/MutatorSansLightCondensed.ufo"


def test_stop_waits_for_worker_ack(qapp):
    from fontrapak.server import ServerController

    controller = ServerController()
    sent = []
    controller.send_control = sent.append
    controller.state = "running"
    controller.stop()
    assert controller.state == "stopping"
    assert sent == [{"type": "stop"}]
    controller.handle_worker_event({"type": "stopped"})
    assert controller.state == "stopped"


def test_cleanup_error_is_failed_not_stopped(qtbot):
    from fontrapak.server import ServerController

    controller = ServerController()
    controller.send_control = lambda message: None
    controller.state = "running"
    controller.stop()
    with qtbot.waitSignal(controller.failed) as failed:
        controller.handle_worker_event({"type": "failed", "message": "boom"})
    assert failed.args == ["boom"] and controller.state == "failed"


def test_stop_nobody_asked_for_is_a_failure(qtbot):
    from fontrapak.server import ServerController

    controller = ServerController()
    controller.state = "running"
    with qtbot.assertNotEmitted(controller.stopped):
        with qtbot.waitSignal(controller.failed) as failed:
            controller.handle_worker_event({"type": "stopped"})
    assert controller.state == "failed"
    assert "stopped without being asked" in failed.args[0]

    with qtbot.assertNotEmitted(controller.failed):
        controller.handle_worker_event({"type": "failed", "message": "Traceback"})


def test_stop_timeout_asks_instead_of_killing(qtbot, monkeypatch):
    from fontrapak import server

    controller = server.ServerController()
    controller.send_control = lambda message: None
    controller.state = "running"
    killed = []
    monkeypatch.setattr(server, "_terminateTree", killed.append)
    controller.STOP_TIMEOUT_MS = 10
    with qtbot.waitSignal(controller.stopTimedOut, timeout=2000):
        controller.stop()
    assert killed == [] and controller.state == "stopping"


def test_stop_runner_reports_cleanup_failure():
    import queue

    from fontrapak.server import stop_runner

    class Runner:
        def __init__(self, error=None):
            self.error = error

        async def cleanup(self):
            if self.error:
                raise self.error

    events = queue.Queue()
    asyncio.run(stop_runner(Runner(), events))
    asyncio.run(stop_runner(Runner(OSError("disk full")), events))
    assert events.get_nowait() == {"type": "stopped"}
    assert events.get_nowait() == {"type": "failed", "message": "disk full"}


@pytest.fixture
def desktop(qtbot, qapp, tmp_path):
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QWidget

    from fontrapak.app import DesktopApp

    class Operations(QWidget):
        def newFont(self):
            pass

        def messageFromServer(self, item):
            pass

    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    desktop = DesktopApp(qapp, lambda opener: Operations(), settings)
    qtbot.addWidget(desktop.window)
    desktop.stops, desktop.quits = [], []
    desktop.server.stop = lambda: desktop.stops.append(True)
    desktop.server.state = "running"
    desktop.app = type("App", (), {"quit": lambda self: desktop.quits.append(1)})()
    return desktop


@pytest.mark.desktop_gui
@pytest.mark.parametrize("reason", ["tab", "project"])
def test_closing_views_keeps_the_server(desktop, reason):
    desktop._closeComplete("close-1", reason)
    assert desktop.stops == [] and not desktop.quitting


@pytest.mark.desktop_gui
def test_quit_from_home_stops_server_then_exits(desktop):
    desktop.window.close()
    assert desktop.stops == [True] and desktop.quits == []
    desktop._serverStopped()
    assert desktop.quits == [1]


async def _edit_glyph(origin, project):
    import aiohttp

    url = origin.replace("http", "ws") + f"/websocket?project={project}"
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(url) as ws:
            await ws.send_json({"client-uuid": str(uuid.uuid4())})
            calls = iter(range(1, 100))

            async def call(method, *args):
                callId = next(calls)
                await ws.send_json(
                    {"client-call-id": callId, "method-name": method, "arguments": args}
                )
                async for message in ws:
                    data = message.json()
                    if data.get("client-call-id") == callId:
                        assert "exception" not in data, data
                        return data.get("return-value")

            glyph = await call("getGlyph", "A")
            layerName = next(iter(glyph["layers"]))
            path = ["glyphs", "A", "layers", layerName, "glyph", "path"]
            await call(
                "editFinal",
                {"p": path, "f": "=xy", "a": [0, 20, 777]},
                {"p": path, "f": "=xy", "a": [0, 20, 0]},
                "test edit",
                False,
            )


def test_edit_then_quit_persists(qtbot, tmp_path):
    from fontrapak.server import ServerController

    font = tmp_path / "Edit.ufo"
    shutil.copytree(MUTATOR, font)
    controller = ServerController(preferred_port=0)
    with qtbot.waitSignal(controller.ready, timeout=15000):
        controller.start()
    asyncio.run(asyncio.wait_for(_edit_glyph(controller.origin, font), 30))
    with qtbot.waitSignal(controller.stopped, timeout=15000):
        controller.stop()
    assert controller.state == "stopped"
    assert 'y="777"' in (font / "glyphs" / "A_.glif").read_text(encoding="utf-8")


def test_autokern_cache_round_trip(server, tmp_path):
    import urllib.error
    import urllib.parse
    import urllib.request

    def url(font, source):
        query = urllib.parse.urlencode({"font": font, "source": source})
        return f"{server.origin}/autokern-cache?{query}"

    def status(request):
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, b""

    font, source = "wip.fontra (3f9a1c2e)", "ced5e3ec.json"
    assert status(url(font, source))[0] == 404
    put = urllib.request.Request(
        url(font, source), data=b'{"entries": []}', method="PUT"
    )
    assert status(put)[0] == 204
    assert status(url(font, source)) == (200, b'{"entries": []}')
    assert (tmp_path / "cache" / font / source).is_file()
    for bad_font, bad in [
        ("..", "x"),
        ("a", ".."),
        ("a", "b/c"),
        ("a", "b\\c"),
        ("a", "x."),
        ("a", "c:x"),
        ("", "x"),
    ]:
        assert status(url(bad_font, bad))[0] == 400


def test_glyph_set_store_round_trip(server, tmp_path):
    import urllib.error
    import urllib.request

    def url(key):
        return f"{server.origin}/glyphset-cache?key={key}"

    def status(request):
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, b""

    key = "0123456789abcdef0123456789abcdef01234567"
    assert status(url(key))[0] == 404
    put = urllib.request.Request(url(key), data=b"A\nB\n", method="PUT")
    assert status(put)[0] == 204
    assert status(url(key)) == (200, b"A\nB\n")
    assert (tmp_path / "glyph-sets" / f"{key}.txt").is_file()
    for bad in ["", "../x", key.upper(), key[:-1], key + "0", "a" * 39 + "/"]:
        assert status(url(bad))[0] == 400


def test_only_a_socket_the_page_closed_goes_unlogged():
    from fontrapak.server import _ignore_closed_by_peer

    reported = []
    loop = type("Loop", (), {"default_exception_handler": lambda self, c: reported.append(c)})()
    closed = {
        "message": "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)",
        "exception": ConnectionResetError(10054),
    }
    other = {"message": "Exception in callback other()", "exception": ConnectionResetError()}
    _ignore_closed_by_peer(loop, closed)
    _ignore_closed_by_peer(loop, other)
    assert reported == [other]
