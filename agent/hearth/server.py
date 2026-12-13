# SPDX-License-Identifier: GPL-3.0
"""Local web UI and JSON API. It listens on 127.0.0.1 and requires a token."""

from __future__ import annotations

import json
import logging
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import __version__
from .service import HearthAgent

log = logging.getLogger("hearth")


class HearthHandler(BaseHTTPRequestHandler):
    agent: HearthAgent
    server_version = "Hearth/" + __version__

    def do_GET(self) -> None:
        if not self._localhost():
            return
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            self._send_html(self._page())
            return
        if not self._token():
            return
        self._guard(lambda: self._get(path))

    def do_POST(self) -> None:
        if not self._localhost() or not self._token():
            return
        path = urlparse(self.path).path
        ctype = self.headers.get("Content-Type", "")
        if path == "/api/voice/transcribe":
            if not ctype.startswith("audio/"):
                self._send(415, {"error": "Send the recording as audio/wav."})
                return
            raw = self._body(10 * 1024 * 1024)
            self._guard(lambda: {"text": self.agent.voice.transcribe(raw)})
            return
        if not ctype.startswith("application/json"):
            self._send(415, {"error": "Send JSON."})
            return
        try:
            raw = self._body(1_000_000)
        except ValueError as exc:
            self._send(413, {"error": str(exc)})
            return
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._send(400, {"error": "The request was not valid JSON."})
            return
        if not isinstance(data, dict):
            self._send(400, {"error": "The request must be a JSON object."})
            return
        self._guard(lambda: self._post(path, data))

    def do_OPTIONS(self) -> None:
        self._send(403, {"error": "Hearth does not allow cross-origin calls."})

    def log_message(self, fmt: str, *args) -> None:
        log.info("%s - %s", self.address_string(), fmt % args)

    def _get(self, path: str):
        agent = self.agent
        if path == "/api/status":
            return agent.status()
        if path == "/api/audit":
            return {"entries": agent.audit.recent(100)}
        if path == "/api/memory":
            return agent.memory.load()
        if path == "/api/skills":
            return agent.skills.view()
        if path == "/api/settings":
            return agent.settings_view()
        if path == "/api/transcript":
            return {"messages": agent.transcript()}
        if path == "/api/snapshots":
            return {"snapshots": agent.snapshots.list()}
        if path == "/api/model":
            return agent.status()["model"]
        self._send(404, {"error": "Not found."})
        return None

    def _post(self, path: str, data: dict):
        agent = self.agent
        if path == "/api/chat":
            return agent.chat(str(data.get("message", "")))
        if path == "/api/confirm":
            return agent.confirm(
                str(data.get("id", "")),
                bool(data.get("approve")),
                str(data.get("phrase", "")),
            )
        if path == "/api/memory":
            return agent.update_memory(data)
        if path == "/api/settings":
            return agent.update_settings(data)
        if path == "/api/permissions":
            tools = data.get("tools")
            if not isinstance(tools, dict):
                raise ValueError("Permissions need a tools object.")
            return {"tools": agent.update_permissions(tools)}
        if path == "/api/skills/approve":
            return agent.approve_skill(str(data.get("name", "")))
        if path == "/api/skills/reject":
            return agent.reject_skill(str(data.get("name", "")))
        if path == "/api/skills/rollback":
            return agent.rollback_skill(str(data.get("phrase", "")))
        if path == "/api/changes/rollback":
            return agent.rollback_changes(str(data.get("phrase", "")))
        if path == "/api/model/download":
            model = data.get("model")
            return agent.start_download(None if not model else str(model))
        if path == "/api/model/cancel":
            agent.llm.cancel_download()
            return agent.llm.progress()
        if path == "/api/snapshots":
            return agent.create_snapshot(str(data.get("reason", "manual")))
        if path == "/api/snapshots/rollback":
            return agent.rollback_snapshot(str(data.get("id", "")), str(data.get("phrase", "")))
        if path == "/api/voice/speak":
            return agent.voice.speak(str(data.get("text", "")))
        self._send(404, {"error": "Not found."})
        return None

    def _guard(self, fn) -> None:
        from .llm import LLMError
        from .skills import SkillError
        from .tools import ToolError
        from .voice import VoiceError
        try:
            result = fn()
        except ValueError as exc:
            self._send(400, {"error": str(exc)})
            return
        except KeyError as exc:
            self._send(404, {"error": str(exc)})
            return
        except (ToolError, SkillError, VoiceError, LLMError) as exc:
            self._send(400, {"error": str(exc)})
            return
        except Exception:
            log.exception("request failed")
            self._send(500, {"error": "The assistant hit an unexpected error."})
            return
        if result is None:
            return
        if isinstance(result, bytes):
            self._send_bytes(200, result, "audio/wav")
            return
        self._send(200, result)

    def _localhost(self) -> bool:
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if host not in allowed:
            self._send(403, {"error": "Hearth only answers on localhost."})
            return False
        origin = self.headers.get("Origin")
        good_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        if origin and origin not in good_origins:
            self._send(403, {"error": "This page is not allowed to call Hearth."})
            return False
        return True

    def _token(self) -> bool:
        expected = self.agent.ensure_token().encode()
        got = self.headers.get("X-Hearth-Token", "").encode()
        try:
            ok = secrets.compare_digest(got, expected)
        except (TypeError, ValueError):
            ok = False
        if not ok:
            self._send(401, {"error": "Missing or wrong local token."})
            return False
        return True

    def _body(self, limit: int) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length < 0 or length > limit:
            raise ValueError("The request is too large.")
        return self.rfile.read(length) if length else b""

    def _page(self) -> bytes:
        html = (self.agent.config.package_dir / "static" / "index.html").read_text(encoding="utf-8")
        html = html.replace("{{TOKEN}}", self.agent.ensure_token()).replace("{{VERSION}}", __version__)
        return html.encode("utf-8")

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_html(self, body: bytes) -> None:
        self._send_bytes(200, body, "text/html; charset=utf-8")

    def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)


def make_server(agent: HearthAgent, host: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    class Handler(HearthHandler):
        pass

    Handler.agent = agent
    bind_host = host or agent.config.listen_host
    bind_port = agent.config.listen_port if port is None else port
    return ThreadingHTTPServer((bind_host, bind_port), Handler)


def serve(agent: HearthAgent) -> None:
    httpd = make_server(agent)
    bound = httpd.server_address
    message = f"Hearth agent ready on http://{bound[0]}:{bound[1]}/"
    log.info(message)
    _announce(message)
    httpd.serve_forever()


def _announce(message: str) -> None:
    for path in ("/dev/kmsg", "/dev/ttyS0", "/dev/tty1"):
        try:
            with open(path, "w", encoding="utf-8", errors="replace") as handle:
                handle.write(message + "\n")
        except OSError:
            continue
