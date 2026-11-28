"""Windows only: restores the native frame so Windows snaps, tiles and shows Snap Layouts, while
the app paints the whole window.
Qt still treats the window as frameless (no frame margins).
"""

import ctypes
from ctypes import wintypes

from PyQt6.QtCore import QPoint, Qt

GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
# SWP_NOSIZE | NOMOVE | NOZORDER | NOACTIVATE | FRAMECHANGED
SWP_FRAME_ONLY = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020

WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCMOUSEMOVE = 0x00A0
WM_NCLBUTTONDOWN = 0x00A1
WM_NCLBUTTONUP = 0x00A2
WM_NCLBUTTONDBLCLK = 0x00A3
WM_NCMOUSELEAVE = 0x02A2

HTCLIENT = 1
HTCAPTION = 2
HTMAXBUTTON = 9

MONITOR_DEFAULTTONEAREST = 2
TME_LEAVE = 0x0002
TME_NONCLIENT = 0x0010

_EDGE_CODES = {
    Qt.Edge.LeftEdge: 10,
    Qt.Edge.RightEdge: 11,
    Qt.Edge.TopEdge: 12,
    Qt.Edge.TopEdge | Qt.Edge.LeftEdge: 13,
    Qt.Edge.TopEdge | Qt.Edge.RightEdge: 14,
    Qt.Edge.BottomEdge: 15,
    Qt.Edge.BottomEdge | Qt.Edge.LeftEdge: 16,
    Qt.Edge.BottomEdge | Qt.Edge.RightEdge: 17,
}


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("hwndTrack", wintypes.HWND),
        ("dwHoverTime", wintypes.DWORD),
    ]


class _MARGINS(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_int),
        ("right", ctypes.c_int),
        ("top", ctypes.c_int),
        ("bottom", ctypes.c_int),
    ]


_user32 = ctypes.WinDLL("user32")
_dwmapi = ctypes.WinDLL("dwmapi")
_dwmapi.DwmExtendFrameIntoClientArea.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(_MARGINS),
]
_user32.GetWindowLongW.restype = ctypes.c_long
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.SetWindowLongW.restype = ctypes.c_long
_user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
_user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.IsZoomed.argtypes = [wintypes.HWND]
_user32.MonitorFromWindow.restype = wintypes.HANDLE
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
_user32.TrackMouseEvent.argtypes = [ctypes.POINTER(_TRACKMOUSEEVENT)]


def apply_styles(window):
    """Reapplies the styles; Qt drops them when it recreates the window."""
    hwnd = int(window.winId())
    style = _user32.GetWindowLongW(hwnd, GWL_STYLE)
    wanted = style | WS_CAPTION | WS_THICKFRAME
    if wanted != style and not window.isFullScreen():
        _user32.SetWindowLongW(hwnd, GWL_STYLE, wanted)
        _user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_FRAME_ONLY)
    # Keeping a frame gives the window Windows' shadow and corners.
    _dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(_MARGINS(top=1)))


def _work_area(hwnd):
    info = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
    monitor = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    _user32.GetMonitorInfoW(monitor, ctypes.byref(info))
    return info.rcWork


def _hit_test(window, lparam):
    if window.isFullScreen():
        return HTCLIENT
    # Signed 16-bit: monitors can sit left of the primary.
    x = ctypes.c_short(lparam & 0xFFFF).value
    y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
    rect = wintypes.RECT()
    _user32.GetWindowRect(int(window.winId()), ctypes.byref(rect))
    ratio = window.devicePixelRatioF()
    pos = QPoint(int((x - rect.left) / ratio), int((y - rect.top) / ratio))
    edges = window._edges(pos)
    if edges:
        return _EDGE_CODES[edges]
    bar = window.titleBar
    region = bar.regionAt(bar.mapFrom(window, pos))
    return {"caption": HTCAPTION, "maximize": HTMAXBUTTON}.get(region, HTCLIENT)


def _calc_size(msg):
    if not msg.wParam:
        return None
    # All client area; a maximized window overhangs by its frame, so clamp to the work area.
    # shortcut: an auto-hide taskbar cannot be revealed over a maximized window; use
    # SHAppBarMessage if reported.
    if _user32.IsZoomed(msg.hWnd):
        proposed = wintypes.RECT.from_address(msg.lParam)
        work = _work_area(msg.hWnd)
        proposed.left, proposed.top = work.left, work.top
        proposed.right, proposed.bottom = work.right, work.bottom
    return 0


def _maximize_button(bar, msg):
    """Windows reports the maximize button hover to the frame, so hover, press and click are
    tracked here."""
    kind = msg.message
    onButton = msg.wParam == HTMAXBUTTON
    if kind == WM_NCMOUSELEAVE or not onButton:
        bar.setMaximizeState(None)
        return None
    if kind == WM_NCMOUSEMOVE:
        if bar.maximizeState() != "pressed":
            bar.setMaximizeState("hover")
        track = _TRACKMOUSEEVENT(
            cbSize=ctypes.sizeof(_TRACKMOUSEEVENT),
            dwFlags=TME_LEAVE | TME_NONCLIENT,
            hwndTrack=msg.hWnd,
        )
        _user32.TrackMouseEvent(ctypes.byref(track))
        return None  # Windows' own handling of the move opens Snap Layouts.
    if kind == WM_NCLBUTTONUP:
        wasPressed = bar.maximizeState() == "pressed"
        bar.setMaximizeState("hover")
        if wasPressed:
            bar.buttons["maximize"].click()
    else:
        bar.setMaximizeState("pressed")
    return 0


def handle_message(window, message):
    """The result for a native message this frame answers, or None for Qt's default."""
    msg = wintypes.MSG.from_address(int(message))
    kind = msg.message
    if kind == WM_NCHITTEST:
        return _hit_test(window, msg.lParam)
    if kind == WM_NCCALCSIZE:
        return _calc_size(msg)
    if kind in (
        WM_NCMOUSEMOVE,
        WM_NCLBUTTONDOWN,
        WM_NCLBUTTONDBLCLK,
        WM_NCLBUTTONUP,
        WM_NCMOUSELEAVE,
    ):
        return _maximize_button(window.titleBar, msg)
    return None
