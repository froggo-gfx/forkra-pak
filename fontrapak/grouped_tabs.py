"""Tab strip with collapsible project groups, rendered from a TabsModel."""

import json
import os

from PyQt6.QtCore import QMimeData, QPoint, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QDrag, QIcon, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from .tabs import HOME

MIME_TYPE = "application/x-fontra-desktop-tab"

ASSETS = os.path.join(os.path.dirname(__file__), "assets")
CLOSE_ICON = os.path.join(ASSETS, "close.svg")

STYLE = """
GroupedTabStrip, GroupedTabStrip > QWidget > QWidget { background: transparent; }
QFrame[role="groupFrame"] {
    background: white; border: 1px solid #ededed; border-radius: 8px;
}
QFrame[role="tabFrame"] {
    background: #f2f2f2; border: 1px solid #ededed; border-radius: 6px;
}
QFrame[role="tabFrame"][active="true"] { background: white; }
QFrame[role="tabFrame"][hover="true"] { border-color: #dadada; }
QFrame[role="tabFrame"][active="true"][hover="true"] { border-color: #d0eb49; }
QToolButton { border: none; background: transparent; color: #737373; }
QFrame[role="tabFrame"][hover="true"] QToolButton { color: #404040; }
QToolButton[role="tab"] { padding: 0 8px 0 10px; text-align: left; }
QToolButton[role="group"] { padding: 0 5px; border-radius: 6px; }
QToolButton[role="group"]:hover { background: #f2f2f2; }
QToolButton[role="group"]:hover { color: #404040; }
QToolButton[role="close"] { border-radius: 4px; }
QToolButton[role="close"]:hover { background: #ededed; }
"""


class _DragButton(QToolButton):
    """A button that starts a drag carrying {kind, id} once moved far enough."""

    def __init__(self, kind, item_id, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.item_id = item_id
        self._pressPos = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressPos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self._pressPos is None
            or not event.buttons() & Qt.MouseButton.LeftButton
            or (event.position().toPoint() - self._pressPos).manhattanLength()
            < QApplication.startDragDistance()
        ):
            return super().mouseMoveEvent(event)
        self._pressPos = None
        self.setDown(False)
        mime = QMimeData()
        mime.setData(
            MIME_TYPE, json.dumps({"kind": self.kind, "id": self.item_id}).encode()
        )
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        drag.exec(Qt.DropAction.MoveAction)

    def mouseReleaseEvent(self, event):
        self._pressPos = None
        super().mouseReleaseEvent(event)


class _StackButton(_DragButton):
    """Collapsed project: the active tab as the front card, with up to two cards peeking left for
    further hidden tabs."""

    PEEK = 3  # px each card behind shows on the left

    HEIGHT = 26

    def __init__(self, key, label, count, parent=None):
        super().__init__("group", key, parent)
        self.label = label
        self.count = count
        self.layers = min(count - 1, 2)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def _textWidth(self):
        return self.fontMetrics().horizontalAdvance(self.label)

    def _countWidth(self):
        return self.fontMetrics().horizontalAdvance(str(self.count))

    def sizeHint(self):
        width = 8 + 10 + 6 + self._textWidth() + 6 + self._countWidth() + 8
        return QSize(width + self.layers * self.PEEK + 1, self.HEIGHT + 2)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        hover = self.underMouse()
        offset = self.layers * self.PEEK
        front = QRectF(
            offset + 0.5,
            (self.height() - self.HEIGHT) / 2 + 0.5,
            self.width() - offset - 1,
            self.HEIGHT - 1,
        )
        for layer in range(self.layers, 0, -1):
            inset = 0.5 * layer  # each card back is 1 px shorter
            card = front.adjusted(0, inset, 0, -inset).translated(-layer * self.PEEK, 0)
            radius = 6 - 1.5 * layer  # and less rounded
            self._card(painter, card, QColor("#f2f2f2"), QColor("#e6e6e6"), radius)
        border = QColor("#d0eb49" if hover else "#ededed")
        self._card(painter, front, QColor("white"), border)

        x = front.left() + 8
        icon = QIcon(os.path.join(ASSETS, "chevron-right.svg"))
        icon.paint(painter, int(x), int(front.center().y() - 5), 10, 10)
        x += 16
        painter.setPen(QColor("#404040" if hover else "#737373"))
        textRect = QRectF(x, front.top(), self._textWidth() + 1, front.height())
        painter.drawText(textRect, Qt.AlignmentFlag.AlignVCenter, self.label)
        x += self._textWidth() + 6
        painter.setPen(QColor("#b8b8b8"))
        countRect = QRectF(x, front.top(), self._countWidth() + 1, front.height())
        painter.drawText(countRect, Qt.AlignmentFlag.AlignVCenter, str(self.count))

    @staticmethod
    def _card(painter, rect, fill, border, radius=6):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 8))
        painter.drawRoundedRect(rect.translated(0, 1), radius, radius)
        painter.setPen(QPen(border, 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, radius, radius)


class _TabFrame(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("role", "tabFrame")
        self.setProperty("hover", "false")
        self.button = None
        self.close = None

    def mousePressEvent(self, event):
        # The margin beside the close button also activates.
        if event.button() == Qt.MouseButton.LeftButton and self.button is not None:
            self.button.click()
        super().mousePressEvent(event)

    def _setHover(self, on):
        self.setProperty("hover", "true" if on else "false")
        self.setStyle(self.style())  # re-apply the stylesheet for [hover]
        if self.close is not None:
            self.close.setIcon(QIcon(CLOSE_ICON) if on else QIcon())

    def enterEvent(self, event):
        self._setHover(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._setHover(False)
        super().leaveEvent(event)


class GroupedTabStrip(QScrollArea):
    activateRequested = pyqtSignal(str)
    collapseRequested = pyqtSignal(str, bool)
    moveTabRequested = pyqtSignal(str, int)
    moveGroupRequested = pyqtSignal(str, int)
    closeRequested = pyqtSignal(str)
    closeProjectRequested = pyqtSignal(str)

    def __init__(self, model, parent=None, font=None):
        super().__init__(parent)
        self.model = model
        self.setObjectName("groupedTabStrip")
        self.setStyleSheet(STYLE)
        if font is not None:
            self.setFont(font)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        # shortcut: no title-bar scroll bar; overflowing tabs are reachable by wheel and Ctrl+Tab.
        # Add arrows if needed.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAcceptDrops(True)
        self.tabButtons = {}
        self.groupButtons = {}
        self.render()

    def render(self):
        self.tabButtons = {}
        self.groupButtons = {}
        content = QWidget()
        content.setFont(self.font())  # the stylesheet stops font propagation
        layout = QHBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # Home has no tab: the app menu opens it.
        globalIds = [t for t in self.model.global_ids if t != HOME]
        if globalIds:
            globalFrame, globalLayout = self._groupFrame(content)
            for tab_id in globalIds:
                globalLayout.addWidget(self._tabWidget(tab_id, globalFrame))
            layout.addWidget(globalFrame)

        for key, group in self.model.groups.items():
            frame, frameLayout = self._groupFrame(content)
            frameLayout.addWidget(self._groupButton(key, group, frame))
            if not group.collapsed:
                for tab_id in group.tab_ids:
                    frameLayout.addWidget(self._tabWidget(tab_id, frame))
            layout.addWidget(frame)

        layout.addStretch(1)
        old = self.takeWidget()
        self.setWidget(content)
        if old is not None:
            old.deleteLater()
        self.setFixedHeight(content.sizeHint().height())

    def wheelEvent(self, event):
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() - event.angleDelta().y())

    def _groupFrame(self, parent):
        frame = QFrame(parent)
        frame.setProperty("role", "groupFrame")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)
        return frame, layout

    def _groupButton(self, key, group, parent):
        # The overview tab names the project.
        if group.collapsed and group.tab_ids:
            active = self.model.tabs[group.last_active or group.tab_ids[0]]
            count = len(group.tab_ids)
            button = _StackButton(key, tab_label(active), count, parent)
            button.setText(f"{tab_label(active)} ({count})")  # accessible text
        else:
            button = _DragButton("group", key, parent)
            button.setIcon(QIcon(os.path.join(ASSETS, "chevron-down.svg")))
            button.setIconSize(QSize(10, 10))
            button.setMinimumHeight(26)
        button.setProperty("role", "group")
        button.setToolTip(f"{group.title}\n{key}")
        button.setAccessibleName(
            f"Project {group.title}, {'collapsed' if group.collapsed else 'expanded'}"
        )
        button.clicked.connect(
            lambda: self.collapseRequested.emit(key, not group.collapsed)
        )
        button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        button.customContextMenuRequested.connect(
            lambda pos: self._groupMenu(key, button.mapToGlobal(pos))
        )
        self.groupButtons[key] = button
        return button

    def _tabWidget(self, tab_id, parent):
        tab = self.model.tabs[tab_id]
        active = tab_id == self.model.active_id
        holder = _TabFrame(parent)
        holder.setProperty("active", "true" if active else "false")
        holder.setFixedHeight(26)
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(0)

        button = _DragButton("tab", tab_id, holder)
        button.setProperty("role", "tab")
        button.setProperty("active", "true" if active else "false")
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        holder.button = button
        title = tab.title or "Loading…"
        button.setText(_elide(tab_label(tab)))
        button.setToolTip(title)
        button.setAccessibleName(f"{title}{', active' if active else ''}")
        button.clicked.connect(lambda: self.activateRequested.emit(tab_id))
        button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        button.customContextMenuRequested.connect(
            lambda pos: self._tabMenu(tab_id, button.mapToGlobal(pos))
        )
        layout.addWidget(button)

        if tab_id != HOME:
            close = QToolButton(holder)
            close.setProperty("role", "close")
            close.setFixedSize(16, 16)
            close.setIconSize(QSize(8, 8))
            close.setToolTip("Close")
            close.setAccessibleName(f"Close {title}")
            close.clicked.connect(lambda: self.closeRequested.emit(tab_id))
            layout.addWidget(close)
            holder.close = close

        self.tabButtons[tab_id] = button
        return holder

    def _tabMenu(self, tab_id, globalPos):
        if tab_id == HOME:
            return
        tab = self.model.tabs[tab_id]
        siblings = self._siblings(tab)
        index = siblings.index(tab_id)
        lowest = 1 if tab.project_key is None else 0
        menu = QMenu(self)
        left = menu.addAction("Move Left")
        left.setEnabled(index > lowest)
        left.triggered.connect(lambda: self.moveTabRequested.emit(tab_id, index - 1))
        right = menu.addAction("Move Right")
        right.setEnabled(index < len(siblings) - 1)
        right.triggered.connect(lambda: self.moveTabRequested.emit(tab_id, index + 1))
        menu.addSeparator()
        menu.addAction("Close").triggered.connect(
            lambda: self.closeRequested.emit(tab_id)
        )
        if tab.project_key is not None:
            self._addProjectActions(menu, tab.project_key)
        menu.exec(globalPos)

    def _groupMenu(self, key, globalPos):
        menu = QMenu(self)
        self._addProjectActions(menu, key)
        menu.exec(globalPos)

    def _addProjectActions(self, menu, key):
        group = self.model.groups[key]
        keys = list(self.model.groups)
        index = keys.index(key)
        menu.addSeparator()
        collapse = menu.addAction(
            "Expand Project" if group.collapsed else "Collapse Project"
        )
        collapse.triggered.connect(
            lambda: self.collapseRequested.emit(key, not group.collapsed)
        )
        left = menu.addAction("Move Project Left")
        left.setEnabled(index > 0)
        left.triggered.connect(lambda: self.moveGroupRequested.emit(key, index - 1))
        right = menu.addAction("Move Project Right")
        right.setEnabled(index < len(keys) - 1)
        right.triggered.connect(lambda: self.moveGroupRequested.emit(key, index + 1))
        menu.addAction("Close Project").triggered.connect(
            lambda: self.closeProjectRequested.emit(key)
        )

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._dropTarget(event) is None:
            event.ignore()
        else:
            event.acceptProposedAction()

    def dropEvent(self, event):
        target = self._dropTarget(event)
        if target is None:
            event.ignore()
            return
        signal, item_id, index = target
        event.acceptProposedAction()
        signal.emit(item_id, index)

    def _dropTarget(self, event):
        """(signal, id, index) for a drop at the event position, or None if the
        drop isn't allowed (tabs can't leave their group)."""
        payload = _payload(event.mimeData())
        if payload is None:
            return None
        x = self.widget().mapFrom(self, event.position().toPoint()).x()
        if payload["kind"] == "group":
            key = payload["id"]
            if key not in self.model.groups:
                return None
            others = [k for k in self.model.groups if k != key]
            index = sum(1 for k in others if self._centerX(self.groupButtons[k]) < x)
            return self.moveGroupRequested, key, index

        tab = self.model.tabs.get(payload["id"])
        if tab is None or tab.tab_id == HOME:
            return None
        siblings = self._siblings(tab)
        if tab.project_key is not None and self.model.groups[tab.project_key].collapsed:
            return None
        buttons = [self.tabButtons[t] for t in siblings if t in self.tabButtons]
        if not buttons:
            return None
        left = min(self._leftX(b) for b in buttons)
        right = max(self._leftX(b) + b.parentWidget().width() for b in buttons)
        if not left - 20 <= x <= right + 20:
            return None
        others = [t for t in siblings if t != tab.tab_id and t in self.tabButtons]
        index = sum(1 for t in others if self._centerX(self.tabButtons[t]) < x)
        if tab.project_key is None:
            index = max(1, index)
        return self.moveTabRequested, tab.tab_id, index

    def _siblings(self, tab):
        if tab.project_key is None:
            return self.model.global_ids
        return self.model.groups[tab.project_key].tab_ids

    def _leftX(self, button):
        return button.mapTo(self.widget(), QPoint(0, 0)).x()

    def _centerX(self, button):
        return self._leftX(button) + button.width() // 2


def _payload(mime):
    if not mime.hasFormat(MIME_TYPE):
        return None
    try:
        payload = json.loads(bytes(mime.data(MIME_TYPE)).decode())
    except ValueError:
        return None
    if (
        not isinstance(payload, dict)
        or payload.get("kind") not in ("tab", "group")
        or not isinstance(payload.get("id"), str)
    ):
        return None
    return payload


def tab_label(tab):
    """Fontra titles pages "View — <project>"; in a group the header names the project, so tabs
    show only the view."""
    if not tab.title:
        return "Loading…"
    if tab.project_key is not None:
        view, separator, project = tab.title.partition(" — ")
        if separator and tab.kind == "fontoverview" and project:
            # The overview tab shows the font's name.
            name = project.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            return name.rsplit(".", 1)[0] or name
        if separator and view:
            return view
    return tab.title


def _elide(text, limit=32):
    return text if len(text) <= limit else text[: limit - 1] + "…"
