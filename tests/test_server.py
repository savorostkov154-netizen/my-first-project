from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import request

from app import server


class _WebhookHandler(BaseHTTPRequestHandler):
    calls: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.__class__.calls.append(payload)
        self.send_response(200)
        self.end_headers()

    def log_message(self, format, *args):
        return


def _start_http_server(httpd):
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.05)
    return thread


def _json_request(url: str, payload: dict | None = None, method: str = "GET"):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = request.Request(url, data=data, headers={"Content-Type": "application/json"}, method=method)
    with request.urlopen(req, timeout=5) as response:
        body = response.read().decode("utf-8")
        return response.status, json.loads(body) if body else None


def setup_function() -> None:
    server.store.clear()
    _WebhookHandler.calls.clear()


def test_create_recording_and_list() -> None:
    httpd = server.create_server("127.0.0.1", 0)
    _start_http_server(httpd)
    host, port = httpd.server_address
    base = f"http://{host}:{port}"

    status, payload = _json_request(
        f"{base}/api/recordings",
        {
            "title": "Демо созвон",
            "transcript_text": "Обсудили план запуска и договорились по следующим шагам.",
        },
        "POST",
    )

    assert status == 201
    assert payload["title"] == "Демо созвон"
    assert "__" in payload["long_title"]
    assert payload["summary"].startswith("Саммари:")

    status, items = _json_request(f"{base}/api/recordings")
    assert status == 200
    assert len(items) == 1

    httpd.shutdown()
    httpd.server_close()


def test_send_to_n8n() -> None:
    app_server = server.create_server("127.0.0.1", 0)
    webhook_server = ThreadingHTTPServer(("127.0.0.1", 0), _WebhookHandler)
    _start_http_server(app_server)
    _start_http_server(webhook_server)

    app_host, app_port = app_server.server_address
    webhook_host, webhook_port = webhook_server.server_address
    base = f"http://{app_host}:{app_port}"
    webhook_url = f"http://{webhook_host}:{webhook_port}/hook"

    _, created = _json_request(
        f"{base}/api/recordings",
        {"title": "Интервью", "transcript_text": "Кандидат подходит по стеку и коммуникации."},
        "POST",
    )

    status, payload = _json_request(
        f"{base}/api/recordings/{created['id']}/send-to-n8n",
        {"webhook_url": webhook_url},
        "POST",
    )

    assert status == 200
    assert payload == {"status": "sent"}
    assert _WebhookHandler.calls[0]["event"] == "recording.created"
    assert _WebhookHandler.calls[0]["recording"]["id"] == created["id"]

    app_server.shutdown()
    app_server.server_close()
    webhook_server.shutdown()
    webhook_server.server_close()
