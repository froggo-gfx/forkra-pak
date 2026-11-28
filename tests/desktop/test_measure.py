import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def measure():
    spec = importlib.util.spec_from_file_location(
        "measure_desktop", ROOT / "scripts/measure_desktop.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_percentile95(measure):
    assert measure.percentile95([5.0]) == 5.0
    assert measure.percentile95(list(range(1, 101))) == 95
    assert measure.percentile95([3, 1, 2]) == 3
    with pytest.raises(ValueError):
        measure.percentile95([])


def test_summary_merges_runs_and_checks_targets(measure, tmp_path):
    results = tmp_path / "metrics.json"
    results.write_text(
        json.dumps(
            [
                {
                    "scenario": "warm-switch",
                    "engine": "webview2",
                    "valuesMs": [10] * 60,
                },
                {
                    "scenario": "warm-switch",
                    "engine": "webview2",
                    "valuesMs": [200] * 40,
                },
                {"scenario": "drag-frame", "engine": "webview2", "valuesMs": [16.7]},
            ]
        )
    )
    rows = measure.summarize(json.loads(results.read_text()))
    switch = rows[("warm-switch", "webview2")]
    assert switch["count"] == 100 and switch["p95"] == 200
    assert switch["target"] == "p95 <= 100 ms" and switch["pass"] is False
    assert rows[("drag-frame", "webview2")]["pass"] is None
    assert measure.main(["--results", str(results)]) == 1


def test_window_records_warm_switches_only_when_enabled(qtbot, monkeypatch):
    from PyQt6.QtCore import QUrl

    from fontrapak.tabs import HOME, TabState
    from fontrapak.window import DesktopWindow

    monkeypatch.setenv("FONTRA_PAK_MEASURE", "1")
    window = DesktopWindow("http://127.0.0.1:1")
    qtbot.addWidget(window)
    window.model.add_project("p", "p.fontra")
    window.open_tab(TabState("a", "p", "fontoverview", ""), QUrl("about:blank"))
    qtbot.wait(50)
    window.measurements.clear()
    for _ in range(3):
        window.activate_tab(HOME)
        window.activate_tab("a")
    qtbot.waitUntil(lambda: len(window.measurements) == 6, timeout=5000)
    assert all(value >= 0 for value in window.measurements)

    monkeypatch.delenv("FONTRA_PAK_MEASURE")
    plain = DesktopWindow("http://127.0.0.1:1")
    qtbot.addWidget(plain)
    assert plain.measurements is None
