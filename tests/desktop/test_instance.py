import sys

from PyQt6.QtCore import QProcess

from fontrapak.platform import InstanceRouter


def test_first_launch_becomes_primary(qtbot, tmp_path):
    name = "fontra-test-" + tmp_path.name
    router = InstanceRouter(name, state_dir=tmp_path)
    assert router.forward_or_listen([]) is False


def test_second_launch_forwards(qtbot, tmp_path):
    name = "fontra-test-" + tmp_path.name
    first = InstanceRouter(name, state_dir=tmp_path)
    assert first.forward_or_listen([]) is False
    code = "\n".join(
        [
            "import sys",
            "from pathlib import Path",
            "from PyQt6.QtCore import QCoreApplication",
            "from fontrapak.platform import InstanceRouter",
            "app = QCoreApplication([])",
            "router = InstanceRouter(sys.argv[1], state_dir=Path(sys.argv[2]))",
            "sys.exit(0 if router.forward_or_listen(['C:/Family.fontra']) else 2)",
        ]
    )
    child = QProcess()
    with qtbot.waitSignal(first.pathsReceived, timeout=10000) as signal:
        child.start(sys.executable, ["-c", code, name, str(tmp_path)])
    qtbot.waitUntil(
        lambda: child.state() == QProcess.ProcessState.NotRunning, timeout=10000
    )
    assert child.exitCode() == 0
    assert signal.args == [["C:/Family.fontra"]]


def test_empty_forward_is_a_raise_signal(qtbot, tmp_path):
    name = "fontra-test-" + tmp_path.name
    first = InstanceRouter(name, state_dir=tmp_path)
    assert first.forward_or_listen([]) is False
    code = "\n".join(
        [
            "import sys",
            "from pathlib import Path",
            "from PyQt6.QtCore import QCoreApplication",
            "from fontrapak.platform import InstanceRouter",
            "app = QCoreApplication([])",
            "router = InstanceRouter(sys.argv[1], state_dir=Path(sys.argv[2]))",
            "sys.exit(0 if router.forward_or_listen([]) else 2)",
        ]
    )
    child = QProcess()
    with qtbot.waitSignal(first.pathsReceived, timeout=10000) as signal:
        child.start(sys.executable, ["-c", code, name, str(tmp_path)])
    qtbot.waitUntil(
        lambda: child.state() == QProcess.ProcessState.NotRunning, timeout=10000
    )
    assert child.exitCode() == 0
    assert signal.args == [[]]


def test_forward_rejects_too_many_paths(tmp_path):
    router = InstanceRouter("fontra-test-limit", state_dir=tmp_path)
    import pytest

    with pytest.raises(ValueError):
        router.forward_or_listen([f"path-{i}" for i in range(101)])


def test_non_holder_times_out_without_a_listener(qtbot, tmp_path):
    router = InstanceRouter("fontra-test-orphan", state_dir=tmp_path)
    lock_holder = InstanceRouter("fontra-test-orphan", state_dir=tmp_path)
    assert lock_holder.forward_or_listen([]) is False
    lock_holder._server.close()
    assert router.forward_or_listen(["x"]) is True
