from PyQt6.QtCore import QSettings

from fontrapak.preferences import PreferenceStore


def test_settings_merge_and_delete(tmp_path):
    store = PreferenceStore(
        QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    )
    store.patch({"fontra-theme": "dark"})
    store.patch({"fontra-language-language": "de"})
    store.patch({"fontra-theme": None})
    assert "fontra-theme" not in store.snapshot()
    assert store.snapshot()["fontra-language-language"] == "de"


def test_snapshot_survives_a_new_store_instance(tmp_path):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    PreferenceStore(settings).patch({"fontra-theme": "dark"})
    assert PreferenceStore(settings).snapshot() == {"fontra-theme": "dark"}


def test_deleting_an_absent_key_is_a_no_op(tmp_path):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    store = PreferenceStore(settings)
    store.patch({"fontra-theme": None})
    assert store.snapshot() == {}


def test_corrupt_settings_recover_to_empty(tmp_path):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    settings.setValue("desktop/preferencesV1", "not json")
    assert PreferenceStore(settings).snapshot() == {}
