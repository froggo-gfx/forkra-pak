import asyncio
import webbrowser

import pytest
from PyQt6.QtCore import QSettings

pytestmark = [pytest.mark.desktop_gui, pytest.mark.desktop_e2e]


def test_open_project_stays_in_app(qtbot, qapp, tmp_path, monkeypatch):
    from fontra.backends.populate import createNewFontAndPopulate

    import FontraPakMain
    from fontrapak.app import DesktopApp

    def noBrowser(*args, **kwargs):
        raise AssertionError("a browser was opened")

    monkeypatch.setattr(webbrowser, "open", noBrowser)
    project = tmp_path / "Embedded.fontra"
    asyncio.run(createNewFontAndPopulate(project))
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)

    desktop = DesktopApp(
        qapp,
        lambda opener: FontraPakMain.FontraMainWidget(
            None, opener=opener, embedded=True
        ),
        settings,
        [project],
    )
    desktop.window.show()
    assert desktop.window.stack.currentWidget() is desktop.home
    assert desktop.home.recentList.count() == 0

    with qtbot.waitSignal(desktop.window.pageAdded, timeout=15000) as added:
        desktop.server.start()
    view = added.args[1]
    assert view.window() is desktop.window
    qtbot.waitUntil(lambda: project.name in view.title(), timeout=15000)
    qtbot.waitUntil(lambda: desktop.home.recentList.count() == 1, timeout=5000)

    assert view.url().toString().startswith(desktop.server.origin)
    model = desktop.window.model
    assert [g.title for g in model.groups.values()] == [project.name]
    assert desktop.window.stack.currentWidget() is view

    desktop.showHome()
    desktop.openPath(project / ".")
    assert len(model.groups) == 1
    assert desktop.window.stack.currentWidget() is view

    desktop.closeCurrent()
    qtbot.waitUntil(lambda: model.groups == {}, timeout=15000)
    assert desktop.window.stack.currentWidget() is desktop.home
    assert [item["path"] for item in desktop.history.items()] == [str(project)]
    assert desktop.home.recentList.count() == 1

    with qtbot.waitSignal(desktop.server.stopped, timeout=15000):
        desktop.quitting = True
        desktop.server.stop()


def test_failed_open_is_not_recent(qtbot, qapp, tmp_path):
    from PyQt6.QtWidgets import QMessageBox

    import FontraPakMain
    from fontrapak.app import DesktopApp

    broken = tmp_path / "Broken.ufo"
    broken.mkdir()
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    desktop = DesktopApp(
        qapp,
        lambda opener: FontraPakMain.FontraMainWidget(
            None, opener=opener, embedded=True
        ),
        settings,
        [broken],
    )
    desktop.window.show()
    with qtbot.waitSignal(desktop.window.viewReady, timeout=30000) as ready:
        desktop.server.start()
    assert ready.args[1] is False
    assert desktop.history.items() == []

    box = desktop.window.findChild(QMessageBox, "open-failed")
    assert box is not None and box.isVisible()
    box.button(QMessageBox.StandardButton.Close).click()
    qtbot.waitUntil(lambda: desktop.window.model.groups == {}, timeout=15000)

    with qtbot.waitSignal(desktop.server.stopped, timeout=15000):
        desktop.quitting = True
        desktop.server.stop()


def test_open_filter_lists_backends():
    from fontrapak.app import open_filter

    text = open_filter()
    assert "*.designspace" in text and "*.woff2" in text
