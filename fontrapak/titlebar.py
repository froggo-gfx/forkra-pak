"""Frameless window title bar: logo menu button, tab strip, minimize/maximize/close."""

import os
import sys

from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QFontDatabase, QFontMetrics, QIcon
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from .grouped_tabs import GroupedTabStrip, _TabFrame
from .menu import MenuStyle
from .theme import load_tokens, write_toggles

ASSETS = os.path.join(os.path.dirname(__file__), "assets").replace("\\", "/")

STYLE = """
TitleBar { background: #fafafa; border-bottom: 1px solid #ededed; }
QToolButton[role="logo"] { border: none; padding: 0; }
QToolButton[role="logo"]::menu-indicator { image: none; }
QToolButton[role="window"] {
    border: none; border-radius: 0; background: transparent; color: #1a1a1a;
}
QToolButton[role="window"]:hover { background: rgba(0, 0, 0, 0.06); }
QToolButton[role="window"]:pressed { background: rgba(0, 0, 0, 0.04); }
QToolButton[native="hover"] { background: rgba(0, 0, 0, 0.06); }
QToolButton[native="pressed"] { background: rgba(0, 0, 0, 0.04); }
QToolButton#closeWindow:hover { background: #c42b1c; color: white; }
QToolButton#closeWindow:pressed { background: #c83c31; color: white; }
"""


def menu_style(tokens, toggles, theme):
    return f"""
QMenu {{
    background: {tokens["--surface-base-basic-0"]};
    border: 1px solid {tokens["--line-base-basic-0"]}; padding: 3px;
    color: {tokens["--text-base-basic-3"]};
}}
QMenu::item {{ padding: 4px 16px 4px 6px; border-radius: 3px; }}
QMenu::item:selected {{
    background: {tokens["--surface-base-basic-2"]};
    color: {tokens["--text-base-basic-2"]};
}}
QMenu::item:disabled {{ color: {tokens["--text-base-basic-4"]}; }}
QMenu::separator {{
    height: 1px; background: {tokens["--line-base-basic-1"]}; margin: 3px -3px;
}}
QMenu::right-arrow {{
    image: url({ASSETS}/chevron-right.svg); width: 6px; height: 6px;
    margin-right: 6px;
}}
QMenu::indicator {{ width: 0; }}
QMenu::item:non-exclusive {{ padding-left: 10px; }}
QMenu::indicator:non-exclusive {{ width: 22px; height: 12px; left: 6px; }}
QMenu::indicator:non-exclusive:unchecked {{
    image: url({toggles}/toggle-off-{theme}.svg);
}}
QMenu::indicator:non-exclusive:unchecked:selected {{
    image: url({toggles}/toggle-off-hover-{theme}.svg);
}}
QMenu::indicator:non-exclusive:unchecked:disabled {{
    image: url({toggles}/toggle-off-disabled-{theme}.svg);
}}
QMenu::indicator:non-exclusive:checked {{
    image: url({toggles}/toggle-on-{theme}.svg);
}}
QMenu::indicator:non-exclusive:checked:selected {{
    image: url({toggles}/toggle-on-hover-{theme}.svg);
}}
QMenu::indicator:non-exclusive:checked:disabled {{
    image: url({toggles}/toggle-on-disabled-{theme}.svg);
}}
"""


# Segoe Fluent Icons (Windows 11) / Segoe MDL2 Assets (Windows 10) glyphs.
GLYPHS = {
    "minimize": "",
    "maximize": "",
    "restore": "",
    "close": "",
}

_families = {}  # font file → family name, "" when it failed to load


def _font(file, pixels, axes):
    if file not in _families:
        fontId = QFontDatabase.addApplicationFont(os.path.join(ASSETS, "fonts", file))
        families = QFontDatabase.applicationFontFamilies(fontId) if fontId >= 0 else []
        _families[file] = families[0] if families else ""
    font = QFont(_families[file]) if _families[file] else QFont()
    for tag, value in axes.items():
        font.setVariableAxis(QFont.Tag(tag), value)
    font.setPixelSize(pixels)
    return font


def ui_font(pixels=9, weight=320):
    """Martian Mono at width 75: label/XS 9 px at weight 320, label/S 10 px at 200, tracked -0.03
    em."""
    font = _font("MartianMonoVF.ttf", pixels, {"wdth": 75, "wght": weight})
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.03 * pixels)
    return font


def heading_font(pixels=13):
    """Martian Grotesk uWd Md: width 200, weight 500, uppercase."""
    font = _font("MartianGroteskVF.ttf", pixels, {"wdth": 200, "wght": 500})
    font.setCapitalization(QFont.Capitalization.AllUppercase)
    return font


class ZoomPopup(QMenu):
    """App zoom popup: a menu styled like the dropdowns whose button row keeps it open; clicking
    elsewhere closes it."""

    stepRequested = pyqtSignal(int)  # +1 in, -1 out, 0 reset

    def __init__(self, parent=None):
        super().__init__(parent)
        row = self.row = QWidget(self)
        row.setFont(ui_font())
        column = QVBoxLayout(row)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        heading = QLabel("APP ZOOM", row)
        heading.setObjectName("zoomHeading")
        headingFont = ui_font(6)
        headingFont.setCapitalization(QFont.Capitalization.AllUppercase)
        heading.setFont(headingFont)
        column.addWidget(heading)
        buttons = QHBoxLayout()
        buttons.setSpacing(0)
        column.addLayout(buttons)
        self.value = QLabel(row)
        self.value.setObjectName("zoomValue")
        self.value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Sized for the widest value so buttons do not move.
        self.value.setFixedWidth(QFontMetrics(ui_font()).horizontalAdvance("000%") + 8)
        for text, step, name in (
            ("\u2212", -1, "Zoom out"),
            (None, None, None),
            ("+", 1, "Zoom in"),
            ("Reset", 0, "Reset zoom"),
        ):
            if text is None:
                buttons.addWidget(self.value)
                continue
            button = QToolButton(row)
            button.setText(text)
            button.setAccessibleName(name)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, s=step: self.stepRequested.emit(s))
            buttons.addWidget(button)
        action = QWidgetAction(self)
        action.setDefaultWidget(row)
        self.addAction(action)

    def setTheme(self, tokens):
        self.row.setStyleSheet(
            f"""
    QLabel#zoomHeading {{
        color: {tokens["--text-base-basic-4"]}; padding: 8px 6px 6px 6px;
    }}
    QLabel#zoomValue {{ color: {tokens["--text-base-basic-2"]}; }}
    QToolButton {{
        border: none; border-radius: 3px; background: transparent;
        color: {tokens["--text-base-basic-3"]};
        padding: 4px 6px; min-width: 10px; min-height: 10px;
    }}
    QToolButton:hover {{
        background: {tokens["--surface-base-basic-2"]};
        color: {tokens["--text-base-basic-2"]};
    }}
    QToolButton:pressed {{
        background: {tokens["--surface-color-lime-basic-3"]};
        color: {tokens["--text-color-lime-basic-2"]};
    }}
    """
        )

    def setZoom(self, factor):
        self.value.setText(f"{round(factor * 100)}%")

    def showBelow(self, widget):
        self.popup(widget.mapToGlobal(QPoint(0, widget.height() + 2)))


class TitleBar(QWidget):
    def __init__(self, model, window):
        super().__init__(window)
        app = QApplication.instance()
        if not isinstance(app.style(), MenuStyle):
            app.setStyle(MenuStyle(app.style()))
        self.window_ = window
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        left = QHBoxLayout()
        left.setContentsMargins(4, 4, 4, 6)
        left.setSpacing(2)
        layout.addLayout(left, 1)

        # Menus are separate windows and do not inherit fonts, so each gets the UI font when first
        # laid out (eventFilter) and on zoom changes.
        self.menuFont = ui_font()
        QApplication.instance().installEventFilter(self)
        self.appMenu = QMenu(self)
        self.logo = QToolButton(self)
        self.logo.setProperty("role", "logo")
        self.logo.setIcon(QIcon(os.path.join(ASSETS, "logo.svg")))
        self.logo.setIconSize(QSize(32, 32))
        self.logo.setToolTip("Menu")
        self.logo.setAccessibleName("Application menu")
        self.logo.setMenu(self.appMenu)
        self.logo.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        left.addWidget(self.logo)

        self.zoomPopup = ZoomPopup(self)
        self.setMenuContrast(False)

        self.strip = GroupedTabStrip(model, self, ui_font())
        left.addWidget(self.strip, 1)

        # Windows 11 caption buttons: 46 px wide, full bar height, square.
        glyphFont = QFont("Segoe Fluent Icons")
        glyphFont.setPixelSize(10)
        self.buttons = {}
        for name, slot in [
            ("minimize", window.showMinimized),
            ("maximize", self._toggleMaximized),
            ("close", window.close),
        ]:
            button = QToolButton(self)
            button.setProperty("role", "window")
            button.setObjectName(f"{name}Window")
            button.setFont(glyphFont)
            button.setFixedWidth(46)
            button.setText(GLYPHS[name])
            button.setToolTip(name.capitalize())
            button.setAccessibleName(name.capitalize())
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
            button.clicked.connect(slot)
            layout.addWidget(button)
            self.buttons[name] = button
        if sys.platform != "win32":
            # shortcut: text fallbacks off Windows, where the glyph font is missing.
            for name, text in zip(self.buttons, ["–", "□", "×"]):
                self.buttons[name].setText(text)

    def setZoom(self, factor):
        """App zoom scales tab labels and menu text; the bar keeps its size."""
        font = ui_font(round(9 * factor))
        self.menuFont = font
        for widget in QApplication.allWidgets():
            if isinstance(widget, QMenu) and widget is not self.zoomPopup:
                widget.setFont(font)
        self.strip.setFont(font)
        self.strip.render()

    def _toggleMaximized(self):
        if self.window_.isMaximized():
            self.window_.showNormal()
        else:
            self.window_.showMaximized()

    def setMenuContrast(self, contrast):
        tokens = load_tokens(contrast)
        theme = "contrast" if contrast else "default"
        toggles = write_toggles(tokens, theme)
        self.window_.setStyleSheet(menu_style(tokens, toggles, theme))
        self.zoomPopup.setTheme(tokens)

    def eventFilter(self, obj, event):
        # Polish comes before a menu first computes its size.
        if (
            event.type() == QEvent.Type.Polish
            and isinstance(obj, QMenu)
            and obj is not self.zoomPopup
        ):
            obj.setFont(self.menuFont)
        return False

    def windowStateChanged(self):
        maximized = self.window_.isMaximized()
        button = self.buttons["maximize"]
        if sys.platform == "win32":
            button.setText(GLYPHS["restore" if maximized else "maximize"])
        button.setToolTip("Restore" if maximized else "Maximize")
        button.setAccessibleName(button.toolTip())

    # Hit testing for native_frame on Windows.

    def regionAt(self, pos):
        """"maximize", "caption" (empty space that moves the window), or None."""
        if not self.isVisible() or not self.rect().contains(pos):
            return None
        widget = self.childAt(pos)
        if widget is self.buttons["maximize"]:
            return "maximize"
        while widget is not None and widget is not self:
            if isinstance(widget, (QAbstractButton, _TabFrame)):
                return None
            widget = widget.parentWidget()
        return "caption"

    def maximizeState(self):
        return self.buttons["maximize"].property("native")

    def setMaximizeState(self, state):
        button = self.buttons["maximize"]
        if button.property("native") != state:
            button.setProperty("native", state)
            button.style().unpolish(button)
            button.style().polish(button)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().windowHandle().startSystemMove()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggleMaximized()
