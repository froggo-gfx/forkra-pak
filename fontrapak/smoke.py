"""Startup smoke test and logging. `Forkra.exe test-startup --probe-result RESULT_JSON [PROJECT]`
starts the app, waits for the server
(and the project's view), quits normally and writes the reached stage to RESULT_JSON. The
windowed build has no reliable stdout,
so the result file and exit code are the report.
"""

import faulthandler
import json
import logging
import logging.handlers
import os
import platform
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

STAGES = ["starting", "server", "view", "closing", "stopped"]


def startup_args(argv):
    """(is_test_startup, result_path, project_paths) from the command line."""
    args = list(argv[1:])
    result = None
    if "--probe-result" in args:
        index = args.index("--probe-result")
        if index + 1 < len(args):
            result = Path(args[index + 1]).resolve()
            del args[index : index + 2]
    isTest = "test-startup" in args
    paths = [a for a in args if not a.startswith("-") and a != "test-startup"]
    return isTest, result, [str(Path(p).resolve()) for p in paths]


def _write_result(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


class StartupProbe:
    def __init__(self, result_path, expect_view):
        self.result_path = result_path
        self.expect_view = expect_view
        self.data = {
            "ok": False,
            "stage": "starting",
            "error": None,
            "frozen": bool(getattr(sys, "frozen", False)),
            # Seconds from process creation to each stage.
            "seconds": {},
        }
        import psutil

        self._created = psutil.Process().create_time()
        self.done = False
        self._write()

    def stage(self, name):
        if not self.done:
            self.data["stage"] = name
            self.data["seconds"][name] = round(time.time() - self._created, 3)
            self._write()

    def fail(self, stage, error):
        if not self.done:
            self.done = True
            self.data.update(ok=False, stage=stage, error=error)
            self._write()

    def succeed(self):
        if not self.done:
            self.done = True
            self.data.update(ok=True, stage="stopped")
            self._write()

    def _write(self):
        if self.result_path is not None:
            _write_result(self.result_path, self.data)


def log_dir():
    override = os.environ.get("FONTRA_PAK_LOG_DIR")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "state"
    return Path(base) / "Forkra" / "logs"


_HOME = re.compile(re.escape(str(Path.home())).replace(r"\\", r"[\\/]+"), re.IGNORECASE)
LOG_NAMES = ["forkra", "server", "browser", "browser-server"]
MAX_FAULT_LOG_SIZE = 1 << 20
REPORT_LINES = 200

on_uncaught = None  # () -> None, set by the GUI to tell the user
_fault_file = None  # faulthandler needs this file open for the process lifetime


def scrub(text):
    """Anonymized: the home folder contains the account name."""
    return _HOME.sub("~", text)


class _ScrubbingFormatter(logging.Formatter):
    def format(self, record):
        return scrub(super().format(record))


def _install_crash_handlers(directory, name):
    global _fault_file
    path = directory / f"{name}-fault.log"
    # No rotation: a native crash cannot run Python.
    if path.exists() and path.stat().st_size > MAX_FAULT_LOG_SIZE:
        path.replace(path.with_suffix(".log.1"))
    _fault_file = open(path, "a", encoding="utf-8")
    faulthandler.enable(_fault_file)


def _log_uncaught(*info):
    logger.critical("uncaught exception", exc_info=info)
    if (
        on_uncaught is not None
        and threading.current_thread() is threading.main_thread()
    ):
        on_uncaught()


def _log_uncaught_in_thread(args):
    logger.critical(
        "uncaught exception in thread %s",
        args.thread.name if args.thread else "unknown",
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


def setup_logging(name="forkra"):
    """Logs to a file in user data, and to stderr when one exists. One file set per process
    (Windows cannot rotate a file another process holds)."""
    handlers = []
    try:
        directory = log_dir()
        directory.mkdir(parents=True, exist_ok=True)
        handlers.append(
            logging.handlers.RotatingFileHandler(
                directory / f"{name}.log",
                maxBytes=1 << 20,
                backupCount=3,
                encoding="utf-8",
            )
        )
        _install_crash_handlers(directory, name)
    except OSError:
        pass
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    formatter = _ScrubbingFormatter(
        "%(asctime)s %(name)-17s %(levelname)-8s %(message)s"
    )
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True)
    logging.getLogger("comtypes").setLevel(logging.WARNING)
    sys.excepthook = _log_uncaught
    threading.excepthook = _log_uncaught_in_thread


def _platform():
    # platform.platform() spawns `ver` on Windows (30 ms).
    if sys.platform == "win32":
        version = sys.getwindowsversion()
        return f"Windows-{version.major}.{version.minor}.{version.build}"
    return platform.platform()


def session_summary():
    """One line identifying build and machine, without personal data."""
    from fontra import __version__ as fontraVersion

    from . import __version__

    summary = (
        f"Forkra {__version__}, based on Fontra {fontraVersion}, "
        f"{_platform()}, Python {platform.python_version()}"
    )
    if getattr(sys, "frozen", False):
        manifest = Path(sys.executable).parent / "build-manifest.json"
        try:
            commits = json.loads(manifest.read_text(encoding="utf-8"))["commits"]
            summary += ", " + ", ".join(
                f"{key} {commits[key]['commit'][:7]}" for key in ["forkra", "fontra"]
            )
        except (OSError, ValueError, KeyError):
            pass
    return summary


def _session_marker():
    return log_dir() / "session-active"


def begin_session():
    """Marks a session running; True if the last one did not end cleanly."""
    marker = _session_marker()
    crashed = marker.exists()
    try:
        marker.touch()
    except OSError:
        pass
    return crashed


def end_session():
    try:
        _session_marker().unlink(missing_ok=True)
    except OSError:
        pass


def crash_report():
    """Recent log lines for the user to review before sharing."""
    parts = [session_summary()]
    for name in LOG_NAMES:
        for suffix in ["", "-fault"]:
            path = log_dir() / f"{name}{suffix}.log"
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            parts += [f"--- {path.name}", *lines[-REPORT_LINES:]]
    return scrub("\n".join(parts))
