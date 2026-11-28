import pytest
from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QProxyStyle

from fontrapak.home import ROLE_PATH, HomeWidget
from fontrapak.recent import RecentProjects

pytestmark = pytest.mark.desktop_gui


@pytest.fixture
def home(qtbot, tmp_path):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    history = RecentProjects(settings)
    widget = HomeWidget(settings, history, "1.0")
    qtbot.addWidget(widget)
    return widget


def test_empty_state(home):
    assert home.recentList.count() == 0
    assert home.recentList.isHidden()
    assert not home.emptyLabel.isHidden()
    assert not home.clearButton.isEnabled()


def test_recent_list_opens_existing_projects(home, qtbot, tmp_path):
    present = tmp_path / "Present.fontra"
    present.mkdir()
    missing = tmp_path / "Missing.fontra"
    home.history.record("m", str(missing))
    home.history.record("p", str(present))
    home.refresh()

    assert home.recentList.count() == 2
    first, second = (home.recentList.item(i) for i in range(2))
    assert first.text().startswith("Present.fontra\n")
    assert second.text().endswith("(not found)")

    with qtbot.waitSignal(home.recentRequested) as requested:
        home._itemActivated(first)
    assert requested.args == [str(present)]
    with qtbot.assertNotEmitted(home.recentRequested):
        home._itemActivated(second)


@pytest.mark.parametrize("single_click_activation", [False, True])
def test_recent_mouse_selection_and_double_click(
    home, qtbot, tmp_path, single_click_activation
):
    class ActivationStyle(QProxyStyle):
        def styleHint(self, hint, option=None, widget=None, returnData=None):
            if hint == self.StyleHint.SH_ItemView_ActivateItemOnSingleClick:
                return int(single_click_activation)
            return super().styleHint(hint, option, widget, returnData)

    style = ActivationStyle()
    style.setParent(home.recentList)
    home.recentList.setStyle(style)
    project = tmp_path / "Family.fontra"
    project.mkdir()
    home.history.record("a", str(project))
    home.refresh()
    home.resize(800, 400)
    home.show()
    item = home.recentList.item(0)
    position = home.recentList.visualItemRect(item).center()
    requested = QSignalSpy(home.recentRequested)

    qtbot.mouseClick(
        home.recentList.viewport(), Qt.MouseButton.LeftButton, pos=position
    )
    assert item.isSelected()
    assert len(requested) == 0

    qtbot.mouseDClick(
        home.recentList.viewport(), Qt.MouseButton.LeftButton, pos=position
    )
    qtbot.mouseRelease(
        home.recentList.viewport(), Qt.MouseButton.LeftButton, pos=position
    )
    assert list(requested) == [[str(project)]]


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_recent_keyboard_activation(home, qtbot, tmp_path, key):
    project = tmp_path / "Family.fontra"
    project.mkdir()
    home.history.record("a", str(project))
    home.refresh()
    home.show()
    home.recentList.setCurrentRow(0)
    requested = QSignalSpy(home.recentRequested)

    qtbot.keyClick(home.recentList, key)

    assert list(requested) == [[str(project)]]


def test_remove_and_clear_keep_files(home, tmp_path):
    project = tmp_path / "Family.fontra"
    project.mkdir()
    home.history.record("a", str(project))
    home.history.record("b", str(tmp_path / "Other.fontra"))
    home.refresh()
    home._remove("a")
    assert [home.recentList.item(i).data(ROLE_PATH) for i in range(1)] == [
        str(tmp_path / "Other.fontra")
    ]
    home._clear()
    assert home.recentList.count() == 0
    assert project.is_dir()


def test_options_persist(home):
    home.readOnlyBox.setChecked(True)
    home.sampleTextBox.setPlainText("Hamburgefonstiv")
    assert home.settings.value("openFontsInReadOnlyMode", type=bool)
    assert home.settings.value("editorSampleText") == "Hamburgefonstiv"


def test_based_on_label():
    from fontrapak.home import based_on_label

    assert based_on_label("2026.9.3.dev1350+g41bcf835c") == "Based on Fontra 2026.9.3"
    assert based_on_label("0.1.dev15850+g41bcf835c") == "Based on Fontra"
    assert based_on_label("") == "Based on Fontra"


def test_build_info_lines(tmp_path):
    import json

    from fontrapak.home import build_info_lines

    assert build_info_lines(tmp_path / "missing.json") == []
    manifest = tmp_path / "build-manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "reproducible": False,
                "commits": {
                    "forkra": {"commit": "a" * 40, "dirty": False},
                    "fontra": {"commit": "b" * 40, "dirty": True},
                },
            }
        )
    )
    assert build_info_lines(manifest) == [
        "Built from forkra aaaaaaa, fontra bbbbbbb (modified)",
        "Development build: not reproducible",
    ]
