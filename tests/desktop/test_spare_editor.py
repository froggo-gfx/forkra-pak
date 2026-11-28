
import json
import shutil
import sys
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.desktop_gui,
    pytest.mark.skipif(sys.platform != "win32", reason="WebView2"),
]

FONT = Path(__file__).resolve().parents[1] / "data/MutatorSansLightCondensed.ufo"


def test_editor_opens_in_the_spare_page(qtbot, server, tmp_path):
    from PyQt6.QtCore import QUrl

    from fontrapak.projects import project_url
    from fontrapak.window import DesktopWindow

    font = tmp_path / "Light.ufo"
    shutil.copytree(FONT, font)
    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    window.show()

    window._ensureSpare()
    spare_view, spare_bridge = window._spare
    qtbot.waitUntil(lambda: spare_bridge.generation > 0, timeout=30000)

    url = QUrl(project_url(server.origin, font, False, "A"))
    with qtbot.waitSignal(window.viewReady, timeout=30000) as ready:
        view = window.add_page("editor", url)
    assert view is spare_view and window.bridges["editor"] is spare_bridge
    assert window._spare is None
    assert ready.args == ["editor", True, ""]

    out = {}
    view.runJavaScript("location.search", lambda text: out.update(v=json.loads(text)))
    qtbot.waitUntil(lambda: "v" in out, timeout=5000)
    assert out["v"].startswith("?project=")

    qtbot.waitUntil(lambda: window._spare is not None, timeout=5000)
    window.remove_page("editor")
    window.drop_spare()
    assert window._spare is None


def test_a_spare_still_loading_is_not_used(qtbot, server):
    from PyQt6.QtCore import QUrl

    from fontrapak.window import DesktopWindow

    window = DesktopWindow(server.origin)
    qtbot.addWidget(window)
    window._ensureSpare()
    spare = window._spare
    assert spare[1].generation == 0
    view = window.add_page("editor", QUrl(server.origin + "/editor.html?project=x"))
    assert view is not spare[0] and window._spare is spare
    window.remove_page("editor")
    window.drop_spare()
