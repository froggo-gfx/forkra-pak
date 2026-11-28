"""Optional UI-thread responsiveness diagnostics. FONTRA_DIAG=1 writes a line per second (when
anything happened) to %TEMP%\\fontra-diag.log:

12:03:04 stall max 48.2ms (>20ms: 3) | SourceChanged 41x 3.1ms | poll 33x 0.4ms

"stall" is the longest gap between event-loop turns; input to WebView2 pages waits meanwhile.
"""

import os
import tempfile
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

ENABLED = os.environ.get("FONTRA_DIAG") == "1"
LOG_PATH = Path(tempfile.gettempdir()) / "fontra-diag.log"
STALL_MS = 20


class _Diagnostics:
    def __init__(self):
        self.counts = defaultdict(int)
        self.seconds = defaultdict(float)
        self.stalls = []
        self._timer = None
        self._last = None
        self._log = None

    def start(self, parent):
        if not ENABLED or self._timer is not None:
            return
        from PyQt6.QtCore import Qt, QTimer

        self._log = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
        self._log.write(f"--- start {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        self._timer = QTimer(parent)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(5)
        self._timer.timeout.connect(self._tick)
        self._last = time.perf_counter()
        self._flushAt = self._last + 1
        self._timer.start()

    def count(self, name, seconds=0.0):
        if ENABLED:
            self.counts[name] += 1
            self.seconds[name] += seconds

    @contextmanager
    def timed(self, name):
        if not ENABLED:
            yield
            return
        start = time.perf_counter()
        try:
            yield
        finally:
            self.count(name, time.perf_counter() - start)

    def _tick(self):
        now = time.perf_counter()
        gap = (now - self._last) * 1000 - self._timer.interval()
        self._last = now
        if gap > STALL_MS:
            self.stalls.append(gap)
        if now >= self._flushAt:
            self._flushAt = now + 1
            self._flush()

    def _flush(self):
        if not self.stalls and not self.counts:
            return
        parts = []
        if self.stalls:
            parts.append(
                f"stall max {max(self.stalls):.1f}ms (>{STALL_MS}ms: {len(self.stalls)})"
            )
        for name in sorted(self.counts):
            parts.append(
                f"{name} {self.counts[name]}x {self.seconds[name] * 1000:.1f}ms"
            )
        self._log.write(f"{time.strftime('%H:%M:%S')} " + " | ".join(parts) + "\n")
        self.stalls.clear()
        self.counts.clear()
        self.seconds.clear()


diagnostics = _Diagnostics()
