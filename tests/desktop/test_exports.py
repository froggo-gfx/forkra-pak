import pytest


class FakeProcess:
    def __init__(self, target=None, args=()):
        self.args = args
        self.alive = False
        self.exitcode = None
        self.terminated = False

    def start(self):
        self.alive = True

    def is_alive(self):
        return self.alive

    def terminate(self):
        self.terminated = True

    def join(self, timeout=None):
        pass

    def exit(self, code):
        self.alive = False
        self.exitcode = code


@pytest.fixture
def exports(qtbot, tmp_path):
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QWidget

    from fontrapak.exports import ExportController

    parent = QWidget()
    qtbot.addWidget(parent)
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    processes = []

    def factory(**kwargs):
        processes.append(FakeProcess(**kwargs))
        return processes[-1]

    controller = ExportController(parent, settings, process_factory=factory)
    controller.show_error = lambda *args: None
    controller.processes = processes
    return controller


def start(exports, tmp_path):
    exports.start(tmp_path / "a.fontra", tmp_path / "a.ttf", "ttf")
    return exports.processes[-1]


def test_finished_reports_success(qtbot, exports, tmp_path):
    process = start(exports, tmp_path)
    assert exports.is_busy()
    with qtbot.waitSignal(exports.finished) as done:
        process.exit(0)
    assert done.args == [True, ""]
    assert not exports.is_busy()


def test_failure_reports_log_line(qtbot, exports, tmp_path):
    process = start(exports, tmp_path)
    log = process.args[3]
    with open(log, "w", encoding="utf-8") as f:
        f.write("traceback\nValueError: bad glyph\n")
    with qtbot.waitSignal(exports.finished) as done:
        process.exit(1)
    assert done.args == [False, "ValueError: bad glyph"]


def test_cancel_waits_for_confirmed_exit(qtbot, exports, tmp_path):
    process = start(exports, tmp_path)
    exports.cancel()
    assert process.terminated and exports.is_busy()
    with qtbot.waitSignal(exports.finished) as done:
        process.exit(1)
    assert done.args == [False, "cancelled"]


@pytest.mark.parametrize(
    "choice, proceeds_before, proceeds_after, terminated",
    [
        ("wait", False, True, False),
        ("cancel-export", False, True, True),
        ("cancel-quit", False, False, False),
    ],
)
def test_quit_with_running_export(
    qtbot, exports, tmp_path, choice, proceeds_before, proceeds_after, terminated
):
    process = start(exports, tmp_path)
    proceeded = []
    exports.before_quit(lambda: proceeded.append(True), choice=choice)
    assert bool(proceeded) == proceeds_before
    assert process.terminated == terminated
    with qtbot.waitSignal(exports.finished):
        process.exit(1 if terminated else 0)
    assert bool(proceeded) == proceeds_after


def test_quit_without_export_proceeds_now(exports):
    proceeded = []
    exports.before_quit(lambda: proceeded.append(True))
    assert proceeded == [True]
