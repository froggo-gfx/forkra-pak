import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# Keep test server logs out of the user's logs.
os.environ.setdefault(
    "FONTRA_PAK_LOG_DIR", tempfile.mkdtemp(prefix="forkra-test-logs-")
)


@pytest.fixture
def server(qtbot, tmp_path):
    from fontrapak.server import ServerController

    controller = ServerController(preferred_port=0, cache_dir=tmp_path / "cache")
    with qtbot.waitSignal(controller.ready, timeout=15000):
        controller.start()
    yield controller
    with qtbot.waitSignal(controller.stopped, timeout=15000):
        controller.stop()
