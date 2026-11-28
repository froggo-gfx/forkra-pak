"""The Home tab: opening actions, recent projects, and launch options."""

import json
import os
import sys
from pathlib import Path

from PyQt6.QtCore import QEvent, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .smoke import crash_report, log_dir
from .titlebar import ASSETS, heading_font, ui_font

READ_ONLY_KEY = "openFontsInReadOnlyMode"
SAMPLE_TEXT_KEY = "editorSampleText"

# The editor's look (core.css, shared.css): white cards on grey, h1 headings, label text, basic
# buttons and fields.
STYLE = f"""
HomeWidget {{ background: #fafafa; }}
HomeWidget[dropping="true"] {{ border: 2px dashed #c4e61a; }}
QFrame#card {{
    background: white; border: 1px solid #ededed; border-radius: 14px;
}}
QLabel {{ color: #404040; background: transparent; }}
QLabel#cardHeading {{ color: #c9c9c9; }}
QLabel#fieldLabel {{ color: #737373; }}
QLabel#hint, QLabel#renderingInfo {{ color: #737373; }}
QLabel#renderingInfo {{ color: #b8b8b8; }}
QPushButton {{
    background: #f5f5f5; border: 1px solid #dadada; border-radius: 6px;
    color: #404040; padding: 6px 8px; text-align: left;
}}
QPushButton:hover {{ background: white; }}
QPushButton:pressed {{ background: #ededed; }}
QPushButton:disabled {{
    background: #fafafa; border-color: #ededed; color: #b8b8b8;
}}
QCheckBox {{ color: #404040; spacing: 6px; }}
QCheckBox::indicator {{
    width: 10px; height: 10px; border: 1px solid #c9c9c9; border-radius: 3px;
    background: white;
}}
QCheckBox::indicator:hover {{ border-color: #a7a7a7; }}
QCheckBox::indicator:checked {{
    border: none; width: 12px; height: 12px;
    image: url({ASSETS}/checkbox-on.svg);
}}
QCheckBox::indicator:checked:hover {{ image: url({ASSETS}/checkbox-on-hover.svg); }}
QPlainTextEdit {{
    background: #f5f5f5; border: 1px solid transparent; border-radius: 6px;
    color: #404040; padding: 3px; selection-background-color: #d0eb49;
    selection-color: #567305;
}}
QPlainTextEdit:hover {{ border-color: #dadada; }}
QPlainTextEdit:focus {{ background: white; border-color: #c4e61a; }}
QListWidget#recentList {{
    background: transparent; border: none; outline: none; color: #404040;
}}
QListWidget#recentList::item {{ padding: 6px; border-radius: 6px; margin: 1px 0; }}
QListWidget#recentList::item:hover {{ background: #f5f5f5; }}
QListWidget#recentList::item:selected {{ background: #f4fad5; color: #567305; }}
"""

ROLE_KEY = Qt.ItemDataRole.UserRole
ROLE_PATH = Qt.ItemDataRole.UserRole + 1


class HomeWidget(QWidget):
    newRequested = pyqtSignal()
    openRequested = pyqtSignal()
    openFolderRequested = pyqtSignal()
    recentRequested = pyqtSignal(str)
    pathsDropped = pyqtSignal(list)

    def __init__(self, settings, history, version="", parent=None):
        super().__init__(parent)
        self.settings = settings
        self.history = history
        self.setObjectName("home")
        self.zoom = 1.0
        self.setStyleSheet(STYLE)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAcceptDrops(True)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(8)

        left = QVBoxLayout()
        left.setContentsMargins(8, 12, 8, 8)
        left.setSpacing(10)
        title = QLabel("Forkra")
        title.setObjectName("cardHeading")
        left.addWidget(title)

        for text, signal in (
            ("&New Font…", self.newRequested),
            ("&Open Font…", self.openRequested),
            ("Open &Package Folder…", self.openFolderRequested),
        ):
            button = QPushButton(text)
            button.clicked.connect(signal)
            left.addWidget(button)

        hint = QLabel(
            "Or drop font files here. Fonts stay on your computer.\n"
            "Reads and writes .ufo, .designspace, .fontra and .rcjk; partial "
            ".glyphs/.glyphspackage support; reads .ttf, .otf, .woff, .woff2 "
            "and .ttx."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        left.addWidget(hint)

        options = QLabel("Options")
        options.setObjectName("cardHeading")
        left.addSpacing(6)
        left.addWidget(options)
        self.readOnlyBox = QCheckBox("Open fonts in read-only mode")
        self.readOnlyBox.setChecked(settings.value(READ_ONLY_KEY, False, type=bool))
        self.readOnlyBox.toggled.connect(
            lambda value: settings.setValue(READ_ONLY_KEY, value)
        )
        left.addWidget(self.readOnlyBox)

        sampleLabel = QLabel("sample text")
        sampleLabel.setObjectName("fieldLabel")
        left.addWidget(sampleLabel)
        self.sampleTextBox = QPlainTextEdit(settings.value(SAMPLE_TEXT_KEY, ""))
        self.sampleTextBox.setFixedHeight(56)  # scaled by setZoom
        self.sampleTextBox.setPlaceholderText(
            "Text to open in the glyph editor,\nor empty for the font overview"
        )
        self.sampleTextBox.textChanged.connect(
            lambda: settings.setValue(SAMPLE_TEXT_KEY, self.sampleTextBox.toPlainText())
        )
        left.addWidget(self.sampleTextBox)

        left.addStretch(1)
        logButtons = QHBoxLayout()
        for text, action in (("Open Logs", open_logs), ("Copy Report", copy_report)):
            button = QPushButton(text)
            button.clicked.connect(lambda checked=False, run=action: run())
            logButtons.addWidget(button)
        left.addLayout(logButtons)
        self.infoLayout = QVBoxLayout()
        left.addLayout(self.infoLayout)
        self.add_info(f"Forkra {__version__}")
        self.add_info(based_on_label(version))
        self.add_info("GPL-3.0. No warranty. See the licenses folder.")
        if getattr(sys, "frozen", False):
            manifest = Path(sys.executable).parent / "build-manifest.json"
            for line in build_info_lines(manifest):
                self.add_info(line)

        leftFrame = QFrame()
        leftFrame.setObjectName("card")
        leftFrame.setLayout(left)
        self.leftFrame = leftFrame
        leftFrame.setFixedWidth(310)  # scaled by setZoom
        outer.addWidget(leftFrame)

        right = QVBoxLayout()
        right.setContentsMargins(8, 12, 8, 8)
        right.setSpacing(10)
        header = QHBoxLayout()
        recentTitle = QLabel("Recent Projects")
        recentTitle.setObjectName("cardHeading")
        header.addWidget(recentTitle)
        header.addStretch(1)
        self.clearButton = QPushButton("Clear List")
        self.clearButton.clicked.connect(self._clear)
        header.addWidget(self.clearButton)
        right.addLayout(header)

        self.recentList = QListWidget()
        self.recentList.setObjectName("recentList")
        self.recentList.itemDoubleClicked.connect(self._itemActivated)
        self.recentList.installEventFilter(self)
        self.recentList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.recentList.customContextMenuRequested.connect(self._recentMenu)
        right.addWidget(self.recentList, 1)
        self.emptyLabel = QLabel("Projects you open will be listed here.")
        self.emptyLabel.setObjectName("hint")
        right.addWidget(self.emptyLabel, 1, Qt.AlignmentFlag.AlignTop)
        rightFrame = QFrame()
        rightFrame.setObjectName("card")
        rightFrame.setLayout(right)
        outer.addWidget(rightFrame, 1)

        self._applyFonts()
        self.refresh()

    def setZoom(self, factor):
        """App zoom scales Home's text, options card and field."""
        self.zoom = factor
        self.leftFrame.setFixedWidth(round(310 * factor))
        self.sampleTextBox.setFixedHeight(round(56 * factor))
        self._applyFonts()

    def _px(self, size):
        return round(size * self.zoom)

    def _applyFonts(self):
        # The stylesheet blocks font inheritance, so each widget gets its style: headings h1,
        # labels label/XS, hints label/S.
        label = ui_font(self._px(9))
        for widget in self.findChildren(QWidget):
            widget.setFont(label)
        for widget in self.findChildren(QLabel):
            name = widget.objectName()
            if name == "cardHeading":
                widget.setFont(heading_font(self._px(13)))
            elif name == "hint":
                widget.setFont(ui_font(self._px(10), 200))

    def add_info(self, text):
        label = QLabel(text)
        label.setObjectName("renderingInfo")
        label.setFont(ui_font(self._px(9)))
        label.setWordWrap(True)
        self.infoLayout.addWidget(label)

    def eventFilter(self, watched, event):
        # Qt's itemActivated can also fire on a single click, depending on style.
        if watched is self.recentList and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                item = self.recentList.currentItem()
                if item is not None:
                    self._itemActivated(item)
                return True
        return super().eventFilter(watched, event)

    def refresh(self):
        self.recentList.clear()
        items = self.history.items()
        for entry in items:
            path = Path(entry["path"])
            exists = path.exists()
            text = f"{path.name}\n{path.parent}"
            if not exists:
                text += "  (not found)"
            item = QListWidgetItem(text)
            item.setData(ROLE_KEY, entry["key"])
            item.setData(ROLE_PATH, entry["path"])
            item.setToolTip(entry["path"])
            if not exists:
                item.setForeground(QColor("#b8b8b8"))
            self.recentList.addItem(item)
        self.recentList.setVisible(bool(items))
        self.clearButton.setEnabled(bool(items))
        self.emptyLabel.setVisible(not items)

    def _itemActivated(self, item):
        path = item.data(ROLE_PATH)
        if os.path.exists(path):
            self.recentRequested.emit(path)

    def _recentMenu(self, pos):
        item = self.recentList.itemAt(pos)
        if item is None:
            return
        menu = QMenu(self)
        open_ = menu.addAction("Open")
        open_.setEnabled(os.path.exists(item.data(ROLE_PATH)))
        open_.triggered.connect(lambda: self._itemActivated(item))
        key = item.data(ROLE_KEY)
        menu.addAction("Remove from List").triggered.connect(lambda: self._remove(key))
        menu.exec(self.recentList.viewport().mapToGlobal(pos))

    def _remove(self, key):
        self.history.remove(key)
        self.refresh()

    def _clear(self):
        self.history.clear()
        self.refresh()

    def _setDropping(self, value):
        self.setProperty("dropping", "true" if value else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._setDropping(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._setDropping(False)

    def dropEvent(self, event):
        self._setDropping(False)
        paths = [url.toLocalFile() for url in event.mimeData().urls()]
        paths = [path for path in paths if path]
        event.acceptProposedAction()
        if paths:
            self.pathsDropped.emit(paths)


def open_logs():
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir())))


def copy_report():
    QApplication.clipboard().setText(crash_report())


def show_crash_notice(parent, text):
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText(text)
    box.setInformativeText(
        "Forkra keeps its logs on this computer and sends nothing. "
        "Read a report before you share it: it can contain font file names."
    )
    logs = box.addButton("Open Logs", QMessageBox.ButtonRole.ActionRole)
    report = box.addButton("Copy Report", QMessageBox.ButtonRole.ActionRole)
    box.addButton(QMessageBox.StandardButton.Close)
    box.exec()
    if box.clickedButton() is logs:
        open_logs()
    elif box.clickedButton() is report:
        copy_report()


def based_on_label(fontra_version):
    """Checkouts without upstream tags report 0.1.devN: not a release."""
    base = fontra_version.split(".dev")[0]
    if not base or base.startswith("0."):
        return "Based on Fontra"
    return f"Based on Fontra {base}"


def build_info_lines(manifest_path):
    """Description of a packaged build from its build-manifest.json (written by
    scripts/build_desktop.py)."""
    try:
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    parts = []
    for name in ["forkra", "fontra"]:
        source = manifest.get("commits", {}).get(name)
        if source:
            dirty = " (modified)" if source.get("dirty") else ""
            parts.append(f"{name} {source['commit'][:7]}{dirty}")
    lines = [f"Built from {', '.join(parts)}"] if parts else []
    if not manifest.get("reproducible", True):
        lines.append("Development build: not reproducible")
    return lines
