import pytest

pytestmark = pytest.mark.desktop_gui


def test_embedded_page(qtbot, server):
    from PyQt6.QtCore import QUrl

    from fontrapak.window import DesktopWindow

    window = DesktopWindow()
    window.origin = server.origin
    window.show()
    view = window.add_page(
        "settings", QUrl(server.origin + "/applicationsettings.html")
    )
    with qtbot.waitSignal(view.loadFinished, timeout=15000) as signal:
        view.reload()
    assert signal.args == [True]
    assert view.window() is window


def test_external_navigation_is_not_internal(server):
    from PyQt6.QtCore import QUrl

    from fontrapak.projects import is_internal

    assert is_internal(QUrl(server.origin + "/editor.html?project=x"), server.origin)
    assert not is_internal(QUrl("https://docs.fontra.xyz/"), server.origin)
    other = server.origin.rsplit(":", 1)[0] + ":1"
    assert not is_internal(QUrl(other + "/editor.html"), server.origin)
