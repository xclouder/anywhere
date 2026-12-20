import hmac
import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from queue import Queue
from threading import Thread

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from server.main import create_app
from server.store import Store
from server.webhook import post


def bearer(token):
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def client(tmp_path, monkeypatch):
    key = "admin-" + "x" * 32
    monkeypatch.setenv("ADMIN_TOKEN", key)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("MAX_SECONDS", "1")
    monkeypatch.delenv("ALLOW_LOCAL_WEBHOOKS", raising=False)
    monkeypatch.setattr("server.webhook.post", lambda *_: True)

    def recognize(data):
        if data == b"!!":
            raise RuntimeError("model unavailable")
        return "你好" if any(data) else ""

    with TestClient(create_app(recognize), headers=bearer(key)) as api:
        yield api


def setup(client):
    source = client.post("/api/sources", json={"name": "mic"}).json()
    app = client.post("/api/apps", json={"name": "one", "url": "https://example.org/events"}).json()
    return source, app


def grant(client, source, app, allowed=True):
    assert (
        client.put(
            "/api/grants",
            json={
                "source_id": source["id"],
                "app_id": app["id"],
                "allowed": allowed,
            },
        ).status_code
        == 200
    )


def connect(client, source):
    return client.websocket_connect("/v1/audio", headers=bearer(source["token"]))


def test_access(client):
    source, app = setup(client)
    assert client.get("/api/state", headers=bearer(source["token"])).status_code == 401
    assert (
        client.post(
            "/api/apps", headers=bearer(""), json={"name": "a", "url": "https://a"}
        ).status_code
        == 401
    )
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/v1/audio", headers=bearer(app["secret"])),
    ):
        pytest.fail("invalid token accepted")
    state = client.get("/api/state").text
    assert source["token"] not in state and app["secret"] not in state
    assert client.delete("/api/sources/" + source["id"]).is_success
    with pytest.raises(WebSocketDisconnect), connect(client, source):
        pytest.fail("deleted source accepted")


@pytest.mark.parametrize(
    "url",
    ["http://localhost", "https://name:pass@x", "file:///x", "https://x:65536", "https://x\r\nX:Y"],
)
def test_url(client, url):
    assert client.post("/api/apps", json={"name": "a", "url": url}).status_code == 422


def test_local_ip_denied():
    with pytest.raises(ValueError, match="Non-public"):
        post({"url": "https://127.0.0.1"}, False)


def test_signed_post_and_no_redirects():
    requests = Queue()

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            requests.put((self.path, self.headers, body))
            self.send_response(307)
            self.send_header("Location", "/redirected")
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            payload = '{"text":"开会"}'.encode()
            row = {
                "url": f"http://127.0.0.1:{server.server_port}/event?x=1",
                "body": payload,
                "secret": "test",
                "event_id": "abc",
            }
            assert not post(row, True)
            path, headers, body = requests.get(timeout=2)
            assert requests.empty() and path == "/event?x=1" and body == payload
            assert headers["Idempotency-Key"] == "abc"
            stamp = headers["X-Anywhere-Timestamp"]
            mac = hmac.digest(b"test", stamp.encode() + b"." + payload, "sha256")
            assert headers["X-Anywhere-Signature"] == "sha256=" + mac.hex()
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize(
    ("chunk", "reason"),
    [
        (None, "empty_audio"),
        (b"x", "invalid_frame"),
        (bytes(32002), "too_long"),
        (bytes(320), "no_speech"),
        (b"!!", "transcription_failed"),
        ("oops", "invalid_frame"),
    ],
)
def test_errors(client, chunk, reason):
    source, app = setup(client)
    grant(client, source, app)
    with connect(client, source) as ws:
        assert ws.receive_json()["type"] == "ready"
        if isinstance(chunk, str):
            ws.send_text(chunk)
        elif chunk:
            ws.send_bytes(chunk)
        if reason in {"empty_audio", "no_speech", "transcription_failed"}:
            ws.send_text("end")
        assert ws.receive_json()["error"] == reason
    assert not client.get("/api/state").json()["deliveries"]


def test_fanout(client, monkeypatch):
    sent = Queue()

    def capture(row, local):
        sent.put((row["secret"], json.loads(row["body"])))
        return True

    monkeypatch.setattr("server.webhook.post", capture)
    source, first = setup(client)
    _, second = setup(client)
    other, third = setup(client)
    grant(client, source, first)
    grant(client, source, second)
    grant(client, other, third)
    with connect(client, source) as ws:
        assert ws.receive_json()["max_ms"] == 1000
        with connect(client, source) as duplicate:
            assert duplicate.receive_json()["error"] == "busy"
        ws.send_bytes(b"ab" * 8000)
        ws.send_bytes(b"cd" * 8000)
        ws.send_text("end")
        event = ws.receive_json()
    assert event.pop("queued") == 2
    assert event["text"] == "你好" and event["duration_ms"] == 1000
    calls = [sent.get(timeout=3) for _ in range(2)]
    assert {key for key, _ in calls} == {first["secret"], second["secret"]}
    assert all(body == event for _, body in calls)
    assert len(client.get("/api/state").json()["deliveries"]) == 2


@pytest.mark.parametrize("action", ["regrant", "delete", "late", "disconnect"])
def test_no_retroactive_delivery(client, action):
    source, app = setup(client)
    if action != "late":
        grant(client, source, app)
    with connect(client, source) as ws:
        ws.receive_json()
        ws.send_bytes(b"ab" * 1000)
        if action == "regrant":
            grant(client, source, app, False)
            grant(client, source, app)
        elif action == "delete":
            client.delete("/api/sources/" + source["id"])
        elif action == "late":
            grant(client, source, app)
        if action != "disconnect":
            ws.send_text("end")
            result = ws.receive_json()
            if action == "delete":
                assert result["error"] == "revoked"
            else:
                assert result["queued"] == 0
    assert not client.get("/api/state").json()["deliveries"]


def test_retry_reopen_and_revoke(tmp_path, monkeypatch):
    now = time.time()
    monkeypatch.setattr("server.store.time.time", lambda: now)
    path = tmp_path / "store.db"
    db = Store(path)
    sid = db.add_source("s")["id"]
    aid = db.add_app("a", "https://example.org")["id"]
    db.authorize(sid, aid, True)
    db.enqueue({"id": "1", "source_id": sid}, db.recipients(sid))
    db.finish(db.next_delivery(), False)
    assert db.next_delivery() is None
    db.db.close()
    db = Store(path)
    now += 2
    assert db.next_delivery()["attempts"] == 1
    db.authorize(sid, aid, False)
    assert db.next_delivery() is None
    db.authorize(sid, aid, True)
    db.enqueue({"id": "2", "source_id": sid}, db.recipients(sid))
    for _ in range(5):
        db.finish(db.next_delivery(), False)
        now += 32
    assert db.next_delivery() is None
    assert db.state()["deliveries"][0]["status"] == "failed"
    assert db.db.execute("SELECT body FROM deliveries").fetchone()[0] is None
    db.db.close()
