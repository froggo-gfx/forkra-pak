import json

import pytest

ORIGIN = "http://127.0.0.1:8000"


def envelope(**overrides):
    message = dict(
        version=1,
        pageId="page-a",
        generation=1,
        requestId="r1",
        type="titleChanged",
        payload={},
    )
    message.update(overrides)
    return message


def make_bridge():
    from fontrapak.bridge import DesktopBridge

    received = []
    sent = []
    bridge = DesktopBridge("page-a", 1, ORIGIN)
    bridge.dispatch = received.append
    bridge.send.connect(lambda text: sent.append(json.loads(text)))
    return bridge, received, sent


def test_bridge_rejects_wrong_page(qapp):
    from fontrapak.bridge import DesktopBridge

    received = []
    bridge = DesktopBridge("page-a", 1, ORIGIN)
    bridge.dispatch = received.append
    bridge.receive(
        json.dumps(
            dict(
                version=1,
                pageId="page-b",
                generation=1,
                requestId="r1",
                type="openView",
                payload={},
            )
        )
    )
    assert received == []


def test_bridge_dispatches_notification_without_reply(qapp):
    bridge, received, sent = make_bridge()
    bridge.receive(json.dumps(envelope()))
    assert received == [envelope()]
    assert sent == []


def test_bridge_answers_page_requests(qapp):
    bridge, received, sent = make_bridge()
    bridge.dispatch = lambda message: {"tab": "a1"}
    bridge.receive(json.dumps(envelope(type="pageReady", requestId="r5")))
    assert sent == [
        envelope(
            type="response",
            requestId="r5",
            payload={"ok": True, "result": {"tab": "a1"}},
        )
    ]


def test_bridge_reports_failing_handler(qapp):
    bridge, _, sent = make_bridge()

    def fail(message):
        raise RuntimeError("boom")

    bridge.dispatch = fail
    bridge.receive(json.dumps(envelope(type="openView", requestId="r6")))
    assert sent[0]["payload"]["ok"] is False
    assert sent[0]["payload"]["error"]["code"] == "operation-failed"


def test_bridge_client_hello_starts_generation(qapp):
    bridge, received, sent = make_bridge()
    documents = []
    bridge.documentStarted.connect(documents.append)
    bridge.receive(
        json.dumps(envelope(type="clientHello", generation=0, requestId="hello"))
    )
    assert received == []
    assert documents == [2]
    assert sent[0]["type"] == "hostHello"
    assert sent[0]["generation"] == 2
    bridge.receive(json.dumps(envelope(generation=1)))
    assert received == []


def test_bridge_host_request_resolves_once(qapp):
    bridge, received, sent = make_bridge()
    results = []
    bridge.request(
        "invokeCommand", {"id": "x"}, lambda ok, value: results.append((ok, value))
    )
    response = envelope(
        type="response",
        requestId=sent[0]["requestId"],
        payload={"ok": True, "result": {"y": 1}},
    )
    bridge.receive(json.dumps(response))
    bridge.receive(json.dumps(response))
    assert results == [(True, {"y": 1})]
    assert received == []


def test_bridge_pending_host_requests_fail_on_new_document(qapp):
    bridge, _, _ = make_bridge()
    results = []
    bridge.request("invokeCommand", {}, lambda ok, value: results.append((ok, value)))
    bridge.new_document()
    assert results == [(False, {"code": "stale-page", "message": "stale-page"})]


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        json.dumps(envelope(type="noSuchType")),
        json.dumps(envelope(generation=2)),
        json.dumps(envelope(generation=True)),
        json.dumps(envelope(payload=[])),
        json.dumps(envelope(requestId="x" * 200)),
        json.dumps(envelope(requestId=7)),
        json.dumps(envelope(version=2)),
        json.dumps(envelope(payload={"blob": "x" * (1 << 20)})),
    ],
    ids=[
        "not-json",
        "not-object",
        "unknown-type",
        "stale-generation",
        "bool-generation",
        "array-payload",
        "long-request-id",
        "numeric-request-id",
        "unsupported-version",
        "oversized",
    ],
)
def test_bridge_drops_invalid_messages(qapp, text):
    bridge, received, _ = make_bridge()
    bridge.receive(text)
    assert received == []


def test_bridge_answers_unsupported_version_request(qapp):
    bridge, received, sent = make_bridge()
    bridge.receive(json.dumps(envelope(version=2, requestId="r9")))
    assert received == []
    assert sent[0]["type"] == "response"
    assert sent[0]["requestId"] == "r9"
    assert sent[0]["payload"]["error"]["code"] == "unsupported-version"


def test_bridge_accepts_webview2_object_messages(qapp):
    # WebView2 delivers postMessage(object) as already-parsed JSON text.
    bridge, received, _ = make_bridge()
    bridge.receive(json.dumps(envelope(), separators=(",", ":")))
    assert len(received) == 1


def test_bridge_request_response_and_hello(qapp):
    bridge, _, sent = make_bridge()
    bridge.hello()
    assert sent[0]["type"] == "hostHello"
    assert sent[0]["payload"]["version"] == 1
    bridge.respond("r1", {"x": 1})
    bridge.respond_error("r2", "operation-failed", "boom")
    assert sent[1] == dict(
        version=1,
        pageId="page-a",
        generation=1,
        requestId="r1",
        type="response",
        payload={"ok": True, "result": {"x": 1}},
    )
    assert sent[2]["payload"] == {
        "ok": False,
        "error": {"code": "operation-failed", "message": "boom"},
    }


def test_bridge_new_generation_rejects_old_document(qapp):
    bridge, received, sent = make_bridge()
    bridge.new_document()
    assert bridge.generation == 2
    bridge.receive(json.dumps(envelope(generation=1)))
    assert received == []
    bridge.receive(json.dumps(envelope(generation=2)))
    assert len(received) == 1


def test_bridge_disposed_ignores_everything(qapp):
    bridge, received, sent = make_bridge()
    bridge.dispose()
    bridge.receive(json.dumps(envelope()))
    bridge.respond("r1", {})
    assert received == [] and sent == []


def test_bootstrap_script_carries_identity():
    from fontrapak.bridge import bootstrap_script

    script = bootstrap_script("page-a", 3, ORIGIN)
    assert '"page-a"' in script
    assert "fontraDesktopExpected" in script
    assert ORIGIN in script
