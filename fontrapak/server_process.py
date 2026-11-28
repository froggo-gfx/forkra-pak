"""Starts the server worker. Imported first and kept light, so the worker starts before the GUI
loads (see FontraPakMain)."""

import multiprocessing
from pathlib import Path

from PyQt6.QtCore import QStandardPaths

# A stable preferred port keeps the origin (and origin-scoped preferences) stable; any free port if
# taken.
PREFERRED_PORT = 47823


def default_cache_dir():
    """Requires the application name, or the folder is not Forkra's."""
    return (
        Path(
            QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.AppLocalDataLocation
            )
        )
        / "autokern"
    )


def preopen_message(path, read_only):
    """Asks the server to open a project before its view does; `path` must be canonical, as in the
    view URL."""
    from urllib.parse import unquote

    from .projects import project_identifier

    return {
        "type": "preopen",
        # Decoded, as the server reads it from the view URL.
        "project": unquote(project_identifier(path)),
        "readOnly": bool(read_only),
    }


def run_worker(*args):
    from .server import run_server

    run_server(*args)


class ServerProcess:
    """A started worker and its queues; no Qt, so it starts before the GUI. A ServerController
    adopts it."""

    def __init__(self, preferred_port=PREFERRED_PORT, cache_dir=None):
        self.cache_dir = str(cache_dir if cache_dir is not None else default_cache_dir())
        self.events = multiprocessing.Queue()
        self.controls = multiprocessing.Queue()
        self.process = multiprocessing.Process(
            target=run_worker,
            args=(self.events, self.controls, preferred_port, self.cache_dir),
        )
        self.process.start()

    def preopen(self, path, read_only):
        """Queued if the server is not ready; missing paths are left for the app to report."""
        from .projects import canonical_project

        try:
            _, path = canonical_project(path)
        except OSError:
            return
        self.controls.put(preopen_message(path, read_only))

    def discard(self):
        """For a worker no controller adopts."""
        self.process.terminate()
