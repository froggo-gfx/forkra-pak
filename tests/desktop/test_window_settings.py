import pytest


def make_window(qapp):
    from fontrapak.window import DesktopWindow

    window = DesktopWindow()
    window.origin = "http://127.0.0.1:8000"
    return window


def test_settings_patch_applies_and_broadcasts_to_other_tabs(qapp, monkeypatch):
    from fontrapak.tabs import TabState

    window = make_window(qapp)
    applied = []
    window.on_settings_patch = lambda changes: (applied.append(changes), 7)[1]

    class FakeBridge:
        def __init__(self, page_id):
            self.page_id = page_id
            self.notified = []

        def notify(self, kind, payload):
            self.notified.append((kind, payload))

    window.model.add_tab(TabState("a", None, "editor", ""))
    window.model.add_tab(TabState("b", None, "editor", ""))
    window.bridges["a"] = FakeBridge("page-a")
    window.bridges["b"] = FakeBridge("page-b")

    message = {
        "payload": {"changes": {"fontra-theme": "dark"}},
        "generation": 0,
    }
    result = window._settingsPatch("a", message)

    assert applied == [{"fontra-theme": "dark"}]
    assert result == {"revision": 7}
    assert window.bridges["a"].notified == []
    assert window.bridges["b"].notified == [
        ("settingsPatch", {"changes": {"fontra-theme": "dark"}, "revision": 7})
    ]


def test_settings_patch_rejects_malformed_changes(qapp):
    window = make_window(qapp)
    window.on_settings_patch = lambda changes: 1
    with pytest.raises(RuntimeError):
        window._settingsPatch("a", {"payload": {"changes": {"x": 1}}, "generation": 0})
    with pytest.raises(RuntimeError):
        window._settingsPatch("a", {"payload": {"changes": "nope"}, "generation": 0})


def test_hello_payload_includes_settings_snapshot():
    from fontrapak.bridge import DesktopBridge

    bridge = DesktopBridge("page-a", 0, "http://127.0.0.1:8000")
    bridge.settings_snapshot = lambda: {"fontra-theme": "dark"}
    assert bridge.hello_payload()["settings"] == {"fontra-theme": "dark"}
