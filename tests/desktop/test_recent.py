import pytest
from PyQt6.QtCore import QSettings

from fontrapak.recent import SETTINGS_KEY, RecentProjects


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)


def keys(history):
    return [item["key"] for item in history.items()]


def test_recent_deduplicates_and_survives_restart(settings):
    history = RecentProjects(settings, limit=2)
    history.record("a", "C:/a.fontra")
    history.record("b", "C:/b.fontra")
    history.record("a", "C:/a.fontra")
    assert keys(RecentProjects(settings)) == ["a", "b"]
    history.remove("a")
    assert keys(history) == ["b"]


def test_capacity(settings):
    history = RecentProjects(settings)
    for i in range(21):
        history.record(str(i), f"C:/{i}.fontra")
    assert keys(history) == [str(i) for i in range(20, 0, -1)]


def test_removal_keeps_project_on_disk(settings, tmp_path):
    project = tmp_path / "Family.fontra"
    project.mkdir()
    (project / "font-data.json").write_text("{}")
    history = RecentProjects(settings)
    history.record("k", str(project))
    history.remove("k")
    history.record("k", str(project))
    history.clear()
    assert history.items() == []
    assert (project / "font-data.json").read_text() == "{}"


def test_missing_entries_stay_listed(settings, tmp_path):
    history = RecentProjects(settings)
    history.record("gone", str(tmp_path / "gone.fontra"))
    assert keys(history) == ["gone"]


@pytest.mark.parametrize(
    "stored", ["not json", '{"key": "a"}', '[1, {"key": 2, "path": "x"}]']
)
def test_corrupt_metadata_recovers(settings, stored):
    settings.setValue(SETTINGS_KEY, stored)
    history = RecentProjects(settings)
    assert history.items() == []
    history.record("a", "C:/a.fontra")
    assert keys(history) == ["a"]
