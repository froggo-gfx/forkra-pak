import pytest


def make(on_complete=None):
    from fontrapak.close import CloseCoordinator

    sent, destroyed, completed = [], [], []
    coordinator = CloseCoordinator(lambda *x: sent.append(x), destroyed.append)
    coordinator.on_complete = lambda *x: completed.append(x)
    return coordinator, sent, destroyed, completed


def kinds(sent, kind):
    return [target for target, k, _ in sent if k == kind]


def test_one_refusal_keeps_all_views():
    from fontrapak.close import CloseCoordinator

    sent, destroyed = [], []
    coordinator = CloseCoordinator(lambda *x: sent.append(x), destroyed.append)
    transaction = coordinator.begin(["a", "b"], "project")
    coordinator.reply("a", transaction, True)
    coordinator.reply(
        "b", transaction, False, "Finish the current edit before closing."
    )
    assert destroyed == []
    assert any(item[1] == "resumeClose" for item in sent)


def test_all_acknowledged_commits_then_destroys():
    coordinator, sent, destroyed, completed = make()
    transaction = coordinator.begin(["a", "b"], "project")
    assert kinds(sent, "prepareClose") == ["a", "b"]
    assert all(payload == {"transaction": transaction} for _, _, payload in sent)
    coordinator.reply("b", transaction, True)
    assert destroyed == []
    coordinator.reply("a", transaction, True)
    assert kinds(sent, "commitClose") == ["a", "b"]
    assert destroyed == ["a", "b"]
    assert completed == [(transaction, "project")]
    assert coordinator.state == "idle"


def test_refusal_resumes_every_target_and_reports_error():
    coordinator, sent, destroyed, completed = make()
    errors = []
    coordinator.on_refused = lambda *x: errors.append(x)
    transaction = coordinator.begin(["a", "b"], "quit")
    coordinator.reply("a", transaction, False, "busy")
    assert kinds(sent, "resumeClose") == ["a", "b"]
    assert errors == [(transaction, "quit", "busy")]
    assert completed == [] and coordinator.state == "idle"


def test_duplicate_and_late_replies_are_ignored():
    coordinator, sent, destroyed, completed = make()
    first = coordinator.begin(["a", "b"], "tab")
    coordinator.reply("a", first, True)
    coordinator.reply("a", first, True)
    assert destroyed == []
    coordinator.cancel(first)
    second = coordinator.begin(["a"], "tab")
    assert second != first
    coordinator.reply("b", first, False, "late")
    coordinator.reply("x", second, True)
    assert coordinator.state == "preparing"
    coordinator.reply("a", second, True)
    assert destroyed == ["a"]


def test_only_one_transaction_at_a_time():
    coordinator, sent, destroyed, completed = make()
    coordinator.begin(["a"], "tab")
    assert coordinator.begin(["b"], "quit") is None
    assert kinds(sent, "prepareClose") == ["a"]


def test_empty_quit_completes_and_empty_close_is_noop():
    coordinator, sent, destroyed, completed = make()
    assert coordinator.begin([], "project") is None
    assert completed == [] and sent == []
    transaction = coordinator.begin([], "quit")
    assert completed == [(transaction, "quit")]
    assert coordinator.state == "idle"


def test_waiting_for_user_still_accepts_replies():
    coordinator, sent, destroyed, completed = make()
    transaction = coordinator.begin(["a"], "tab")
    coordinator.wait_for_user(transaction)
    assert coordinator.state == "waiting-for-user"
    coordinator.reply("a", transaction, True)
    assert destroyed == ["a"]
    coordinator.keep_waiting(transaction)
    assert coordinator.state == "idle"


def test_cancel_of_stale_transaction_is_ignored():
    coordinator, sent, destroyed, completed = make()
    transaction = coordinator.begin(["a"], "tab")
    coordinator.cancel("other")
    assert coordinator.state == "preparing"
    coordinator.cancel(transaction)
    assert coordinator.state == "idle"
    coordinator.cancel(transaction)
    assert kinds(sent, "resumeClose") == ["a"]


def test_only_quit_can_be_forced():
    coordinator, sent, destroyed, completed = make()
    transaction = coordinator.begin(["a"], "tab")
    coordinator.force(transaction)
    assert destroyed == []
    coordinator.cancel(transaction)
    transaction = coordinator.begin(["a", "b"], "quit")
    coordinator.reply("a", transaction, True)
    coordinator.force(transaction)
    assert destroyed == ["a", "b"] and completed == [(transaction, "quit")]


ORIGIN = "http://127.0.0.1:1"


def _url(project):
    from PyQt6.QtCore import QUrl

    return QUrl(f"{ORIGIN}/fontoverview.html?project={project}")


@pytest.fixture
def window(qtbot):
    from fontrapak.tabs import TabState
    from fontrapak.window import DesktopWindow

    window = DesktopWindow(ORIGIN)
    qtbot.addWidget(window)
    for key in ["a", "b"]:
        window.model.add_project(key, f"{key}.fontra")
        for n in [1, 2]:
            window.open_tab(TabState(f"{key}{n}", key, "fontoverview", ""), _url(key))
    for bridge in window.bridges.values():
        bridge.new_document()
    window.requests = requests = []
    for tab_id, bridge in window.bridges.items():
        bridge.request = lambda kind, payload, callback, tab_id=tab_id: requests.append(
            (tab_id, kind, payload, callback)
        )
        bridge.notify = lambda kind, payload, tab_id=tab_id: requests.append(
            (tab_id, kind, payload, None)
        )
    return window


def answer(window, kind="prepareClose", ok=True, error=None):
    for tab_id, k, payload, callback in list(window.requests):
        if k == kind and callback is not None:
            callback(True, {"ok": ok, "error": error})


@pytest.mark.desktop_gui
def test_project_close_keeps_other_project(window):
    window.close_project("a")
    assert {t for t, k, *_ in window.requests if k == "prepareClose"} == {"a1", "a2"}
    answer(window)
    assert set(window.views) == {"b1", "b2"}
    assert {t for t, k, *_ in window.requests if k == "commitClose"} == {"a1", "a2"}
    assert "a" not in window.model.groups or not window.model.groups["a"].tab_ids


@pytest.mark.desktop_gui
def test_background_tab_close_and_refusal(window):
    window.activate_tab("b2")
    window.close_tabs(["a1"], "tab")
    answer(window, ok=False, error="busy")
    assert "a1" in window.views
    assert ("a1", "resumeClose") in [(t, k) for t, k, *_ in window.requests]
    window.requests.clear()
    window.close_tabs(["a1"], "tab")
    answer(window)
    assert "a1" not in window.views and window.model.active_id == "b2"


@pytest.mark.desktop_gui
def test_refused_close_is_logged(window, caplog):
    window.close_tabs(["a1"], "tab")
    answer(window, ok=False, error="An edit could not be saved")
    assert "close refused (tab): An edit could not be saved" in caplog.text


@pytest.mark.desktop_gui
def test_stale_generation_refuses(window):
    window.close_tabs(["a1"], "tab")
    ((_, _, payload, callback),) = window.requests
    callback(False, {"code": "stale-page", "message": "stale-page"})
    assert "a1" in window.views


@pytest.mark.desktop_gui
def test_settings_only_and_unconnected_pages(window):
    from fontrapak.tabs import TabState

    window.open_tab(
        TabState("s", None, "applicationsettings", ""),
        _url("x").adjusted(_url("x").UrlFormattingOption.RemoveQuery),
    )
    window.close_tabs(["s"], "tab")
    assert "s" not in window.views
    assert not window.requests


@pytest.mark.desktop_gui
def test_home_is_never_a_target(window):
    from fontrapak.tabs import HOME

    window.close_tabs([HOME], "tab")
    assert window.closer.state == "idle" and not window.requests


@pytest.mark.desktop_gui
def test_quit_closes_everything_then_reports(window):
    done = []
    window.closer.on_complete = lambda *x: done.append(x[1])
    window.close_all("quit")
    answer(window)
    assert window.views == {} and done == ["quit"]
