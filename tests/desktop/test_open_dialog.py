from pathlib import Path

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QListView, QTreeView

from fontrapak.app import ProjectOpenDialog


@pytest.mark.parametrize(
    "name", ["Family.fontra", "Family.ufo", "Family.glyphspackage"]
)
def test_open_package(qtbot, tmp_path, name):
    project = tmp_path / name
    project.mkdir()
    dialog = ProjectOpenDialog(None, str(tmp_path))
    qtbot.addWidget(dialog)
    dialog.selectFile(str(project))
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert Path(dialog.selectedFiles()[0]) == project


@pytest.mark.parametrize("detail", [False, True])
def test_double_click_package(qtbot, tmp_path, detail):
    project = tmp_path / "Family.fontra"
    project.mkdir()
    dialog = ProjectOpenDialog(None, str(tmp_path))
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.setViewMode(dialog.ViewMode.Detail if detail else dialog.ViewMode.List)
    view = dialog.findChild(
        QTreeView if detail else QListView, "treeView" if detail else "listView"
    )
    qtbot.waitUntil(lambda: view.model().rowCount(view.rootIndex()) > 0)
    index = view.model().index(str(project))
    qtbot.waitUntil(lambda: view.visualRect(index).isValid())
    qtbot.mouseDClick(
        view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center()
    )
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert Path(dialog.selectedFiles()[0]) == project


def test_file_and_cancel(qtbot, tmp_path):
    font = tmp_path / "Family.designspace"
    font.touch()
    dialog = ProjectOpenDialog(None, str(tmp_path))
    qtbot.addWidget(dialog)
    dialog.selectFile(str(font))
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert Path(dialog.selectedFiles()[0]) == font
    dialog.reject()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_ordinary_folder_remains_browsable(qtbot, tmp_path):
    folder = tmp_path / "Fonts"
    folder.mkdir()
    dialog = ProjectOpenDialog(None, str(tmp_path))
    qtbot.addWidget(dialog)
    dialog.selectFile(str(folder))
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert Path(dialog.directory().absolutePath()) == folder


def test_open_button_selects_package(qtbot, tmp_path):
    from PyQt6.QtWidgets import QDialogButtonBox

    project = tmp_path / "Family.fontra"
    project.mkdir()
    dialog = ProjectOpenDialog(None, str(tmp_path))
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.setViewMode(dialog.ViewMode.Detail)
    view = dialog.findChild(QTreeView, "treeView")
    qtbot.waitUntil(lambda: view.model().rowCount(view.rootIndex()) > 0)
    index = view.model().index(str(project))
    qtbot.waitUntil(lambda: view.visualRect(index).isValid())
    qtbot.mouseClick(
        view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center()
    )
    button = dialog.findChild(QDialogButtonBox).button(
        QDialogButtonBox.StandardButton.Open
    )
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert Path(dialog.selectedFiles()[0]) == project
