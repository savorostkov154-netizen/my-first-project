from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib import error, request
from urllib.parse import urlparse
from uuid import uuid4

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def slugify(value: str) -> str:
    value = value.lower().strip()
    value = re.sub(r"[^a-zа-я0-9]+", "-", value, flags=re.IGNORECASE)
    value = re.sub(r"-+", "-", value).strip("-")
    return value[:80] or "record"


def build_long_title(base_title: str) -> str:
    now = utc_now().strftime("%Y%m%d-%H%M%S")
    short_id = uuid4().hex[:8]
    return f"{base_title}__{now}__{short_id}__{slugify(base_title)}"


def transcribe_text(manual_text: str | None) -> str:
    if manual_text and manual_text.strip():
        return manual_text.strip()
    return "Транскрипция пока не распознана. Нажмите кнопку распознавания речи в браузере или вставьте текст вручную."


def summarize_text(text: str) -> str:
    normalized = " ".join(text.split())
    if not normalized:
        return "Саммари недоступно: пустая запись."

    sentences = [part.strip() for part in re.split(r"[.!?]+", normalized) if part.strip()]
    if len(sentences) >= 2:
        return f"Саммари: {sentences[0]}. Ключевая мысль: {sentences[1]}."
    if len(normalized) <= 160:
        return f"Саммари: {normalized}"
    return f"Саммари: {normalized[:160]}..."


@dataclass
class Recording:
    id: str
    title: str
    long_title: str
    transcript: str
    summary: str
    created_at: str
    audio_base64: str | None = None
    mime_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RecordingStore:
    def __init__(self) -> None:
        self._items: dict[str, Recording] = {}
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def create(self, title: str, transcript_text: str | None, audio_base64: str | None, mime_type: str | None) -> Recording:
        transcript = transcribe_text(transcript_text)
        recording = Recording(
            id=uuid4().hex,
            title=title,
            long_title=build_long_title(title),
            transcript=transcript,
            summary=summarize_text(transcript),
            created_at=utc_now().isoformat(),
            audio_base64=audio_base64,
            mime_type=mime_type,
        )
        with self._lock:
            self._items[recording.id] = recording
        return recording

    def list(self) -> list[Recording]:
        with self._lock:
            return sorted(self._items.values(), key=lambda item: item.created_at, reverse=True)

    def get(self, recording_id: str) -> Recording | None:
        with self._lock:
            return self._items.get(recording_id)


store = RecordingStore()


HTML_INDEX = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
CSS_APP = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
JS_APP = (STATIC_DIR / "app.js").read_text(encoding="utf-8")


def json_response(handler: BaseHTTPRequestHandler, payload: Any, status: int = HTTPStatus.OK) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def text_response(handler: BaseHTTPRequestHandler, text: str, content_type: str = "text/html; charset=utf-8") -> None:
    body = text.encode("utf-8")
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    raw = handler.rfile.read(length) if length else b"{}"
    return json.loads(raw.decode("utf-8"))


def send_to_n8n(recording: Recording, webhook_url: str) -> None:
    payload = json.dumps({"event": "recording.created", "recording": recording.to_dict()}).encode("utf-8")
    req = request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with request.urlopen(req, timeout=10):
        return


class RecorderHandler(BaseHTTPRequestHandler):
    server_version = "RecorderServer/1.0"

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/":
            text_response(self, HTML_INDEX)
            return
        if parsed.path == "/app.css":
            text_response(self, CSS_APP, "text/css; charset=utf-8")
            return
        if parsed.path == "/app.js":
            text_response(self, JS_APP, "application/javascript; charset=utf-8")
            return
        if parsed.path == "/api/health":
            json_response(self, {"status": "ok"})
            return
        if parsed.path == "/api/recordings":
            json_response(self, [item.to_dict() for item in store.list()])
            return
        if parsed.path.startswith("/api/recordings/"):
            recording_id = parsed.path.rsplit("/", 1)[-1]
            item = store.get(recording_id)
            if not item:
                json_response(self, {"detail": "Recording not found"}, HTTPStatus.NOT_FOUND)
                return
            json_response(self, item.to_dict())
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/recordings":
            payload = read_json(self)
            title = str(payload.get("title", "")).strip()
            if len(title) < 3:
                json_response(self, {"detail": "title must be at least 3 characters"}, HTTPStatus.BAD_REQUEST)
                return

            item = store.create(
                title=title,
                transcript_text=payload.get("transcript_text"),
                audio_base64=payload.get("audio_base64"),
                mime_type=payload.get("mime_type"),
            )

            if payload.get("auto_send_to_n8n"):
                webhook_url = os.getenv("N8N_WEBHOOK_URL")
                if not webhook_url:
                    json_response(self, {"detail": "N8N_WEBHOOK_URL is not configured"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    send_to_n8n(item, webhook_url)
                except error.URLError as exc:
                    json_response(self, {"detail": f"n8n request failed: {exc}"}, HTTPStatus.BAD_GATEWAY)
                    return

            json_response(self, item.to_dict(), HTTPStatus.CREATED)
            return

        if parsed.path.endswith("/send-to-n8n") and parsed.path.startswith("/api/recordings/"):
            recording_id = parsed.path.split("/")[-2]
            item = store.get(recording_id)
            if not item:
                json_response(self, {"detail": "Recording not found"}, HTTPStatus.NOT_FOUND)
                return
            payload = read_json(self)
            webhook_url = payload.get("webhook_url") or os.getenv("N8N_WEBHOOK_URL")
            if not webhook_url:
                json_response(self, {"detail": "webhook_url or N8N_WEBHOOK_URL required"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                send_to_n8n(item, str(webhook_url))
            except error.URLError as exc:
                json_response(self, {"detail": f"n8n request failed: {exc}"}, HTTPStatus.BAD_GATEWAY)
                return
            json_response(self, {"status": "sent"})
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        return


def create_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), RecorderHandler)


def main() -> None:
    host = os.getenv("RECORDER_HOST", "127.0.0.1")
    port = int(os.getenv("RECORDER_PORT", "8000"))
    server = create_server(host, port)
    print(f"Recorder app started: http://{host}:{port}")
    print("Open the page in your browser, allow microphone access, and press 'Начать запись'.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
