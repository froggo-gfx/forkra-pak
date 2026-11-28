
import json
import sys

import pytest

pytestmark = pytest.mark.desktop_gui

REQUEST = """
(() => {
  window.location.hash = "#panel";
  window.fontraDesktopHost.request("openView", {}).then(
    () => { window.__bridge = "unexpected success"; },
    (error) => {
      window.__bridge = JSON.stringify({
        code: error.code, generation: window.fontraDesktopHost.generation,
      });
    }
  );
})();
"""


def run_js(window, view, script, callback):
    view.runJavaScript(
        script, lambda text: callback(json.loads(text) if text else None)
    )


def check_round_trip(qtbot, window, server):
    from PyQt6.QtCore import QUrl

    window.show()
    with qtbot.waitSignal(window.viewReady, timeout=30000) as ready:
        view = window.add_page(
            "settings", QUrl(server.origin + "/applicationsettings.html")
        )
    assert ready.args == ["settings", True, ""]

    run_js(window, view, REQUEST, lambda _: None)
    state = {}

    def poll():
        run_js(window, view, "window.__bridge ?? null", lambda v: state.update(v=v))
        return state.get("v") is not None

    qtbot.waitUntil(poll, timeout=15000)
    assert json.loads(state["v"]) == {"code": "operation-failed", "generation": 1}
    assert window.bridges["settings"].generation == 1

    window.remove_page("settings")
    assert "settings" not in window.bridges


@pytest.mark.skipif(sys.platform != "win32", reason="WebView2")
def test_webview2_bridge_round_trip(qtbot, server):
    from fontrapak.window import DesktopWindow

    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    check_round_trip(qtbot, window, server)
