
import ctypes
import sys
from ctypes import wintypes

import pytest

pytestmark = [
    pytest.mark.desktop_gui,
    pytest.mark.skipif(sys.platform != "win32", reason="Windows window styles"),
]

HTCLIENT, HTCAPTION, HTMAXBUTTON = 1, 2, 9
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTBOTTOMRIGHT = 10, 11, 12, 13, 17
WS_CAPTION, WS_THICKFRAME = 0xC00000, 0x40000
WM_NCHITTEST, WM_NCMOUSEMOVE, WM_NCLBUTTONDOWN = 0x84, 0xA0, 0xA1
WM_NCLBUTTONUP, WM_NCMOUSELEAVE = 0xA2, 0x2A2


@pytest.fixture
def user32():
    user32 = ctypes.WinDLL("user32")
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.SendMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    ]
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    return user32


@pytest.fixture
def window(qtbot):
    from fontrapak.window import DesktopWindow

    window = DesktopWindow(origin="http://localhost")
    qtbot.addWidget(window)
    window.resize(800, 500)
    window.show()
    qtbot.waitExposed(window)
    return window


def hwnd(window):
    return int(window.winId())


def rect_of(function, window):
    rect = wintypes.RECT()
    function(hwnd(window), ctypes.byref(rect))
    return rect


def size_of(rect):
    return rect.right - rect.left, rect.bottom - rect.top


def hit(user32, window, x, y):
    """The hit code at a logical position inside the window."""
    rect = rect_of(user32.GetWindowRect, window)
    ratio = window.devicePixelRatioF()
    px, py = rect.left + round(x * ratio), rect.top + round(y * ratio)
    lparam = (px & 0xFFFF) | ((py & 0xFFFF) << 16)
    return user32.SendMessageW(hwnd(window), WM_NCHITTEST, 0, lparam)


def center_of(window, widget):
    return widget.mapTo(window, widget.rect().center())


def has_frame_styles(user32, window):
    style = user32.GetWindowLongW(hwnd(window), -16)
    return bool(style & WS_CAPTION == WS_CAPTION and style & WS_THICKFRAME)


def test_window_has_the_styles_windows_snaps_by(user32, window):
    assert has_frame_styles(user32, window)


def test_the_app_paints_the_whole_window(user32, window):
    assert size_of(rect_of(user32.GetClientRect, window)) == size_of(
        rect_of(user32.GetWindowRect, window)
    )


def test_hit_areas(user32, window):
    w, h = window.width(), window.height()
    bar = window.titleBar
    assert hit(user32, window, 1, h / 2) == HTLEFT
    assert hit(user32, window, w - 2, h / 2) == HTRIGHT
    assert hit(user32, window, w / 2, 1) == HTTOP
    assert hit(user32, window, 1, 1) == HTTOPLEFT
    assert hit(user32, window, w - 2, h - 2) == HTBOTTOMRIGHT
    assert hit(user32, window, w / 2, h / 2) == HTCLIENT

    strip = center_of(window, bar.strip)
    assert hit(user32, window, strip.x(), strip.y()) == HTCAPTION
    logo = center_of(window, bar.logo)
    assert hit(user32, window, logo.x(), logo.y()) == HTCLIENT
    maximize = center_of(window, bar.buttons["maximize"])
    assert hit(user32, window, maximize.x(), maximize.y()) == HTMAXBUTTON
    for name in ("minimize", "close"):
        point = center_of(window, bar.buttons[name])
        assert hit(user32, window, point.x(), point.y()) == HTCLIENT


def test_maximized_fills_the_work_area_without_resize_edges(user32, window, qtbot):
    window.showMaximized()
    qtbot.waitUntil(window.isMaximized)
    qtbot.wait(200)
    available = window.screen().availableGeometry()
    ratio = window.devicePixelRatioF()
    assert size_of(rect_of(user32.GetClientRect, window)) == (
        round(available.width() * ratio),
        round(available.height() * ratio),
    )
    assert hit(user32, window, 1, window.height() / 2) == HTCLIENT
    assert hit(user32, window, window.width() / 2, 0) != HTTOP


def test_maximize_button_works_through_native_messages(user32, window, qtbot):
    button = window.titleBar.buttons["maximize"]

    def send(message):
        user32.SendMessageW(hwnd(window), message, HTMAXBUTTON, 0)

    send(WM_NCMOUSEMOVE)
    assert button.property("native") == "hover"
    send(WM_NCLBUTTONDOWN)
    assert button.property("native") == "pressed"
    send(WM_NCLBUTTONUP)
    qtbot.waitUntil(window.isMaximized)
    assert button.property("native") == "hover"
    send(WM_NCMOUSELEAVE)
    assert button.property("native") is None


def test_press_on_maximize_then_leaving_does_not_toggle(user32, window, qtbot):
    def send(message):
        user32.SendMessageW(hwnd(window), message, HTMAXBUTTON, 0)

    send(WM_NCLBUTTONDOWN)
    send(WM_NCMOUSELEAVE)
    send(WM_NCLBUTTONUP)
    qtbot.wait(100)
    assert not window.isMaximized()


def test_full_screen_and_back_keeps_the_frame(user32, window, qtbot):
    window.showFullScreen()
    qtbot.waitUntil(window.isFullScreen)
    assert hit(user32, window, 1, 1) == HTCLIENT
    window.showNormal()
    qtbot.waitUntil(lambda: not window.isFullScreen())
    qtbot.wait(100)
    assert has_frame_styles(user32, window)
    assert size_of(rect_of(user32.GetClientRect, window)) == size_of(
        rect_of(user32.GetWindowRect, window)
    )


def test_changing_window_flags_keeps_the_styles(user32, window, qtbot):
    from PyQt6.QtCore import Qt

    window.setWindowFlags(window.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    window.show()
    qtbot.waitExposed(window)
    assert has_frame_styles(user32, window)


def test_a_new_native_window_gets_the_styles_again(user32, window, qtbot):
    before = hwnd(window)
    window.hide()
    window.windowHandle().destroy()
    window.show()
    qtbot.waitExposed(window)
    assert hwnd(window) != before
    assert has_frame_styles(user32, window)
