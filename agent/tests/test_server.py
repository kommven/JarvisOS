# SPDX-License-Identifier: GPL-3.0

import json
import threading
import urllib.error
import urllib.request

from hearth.server import make_server


def _start(agent):
    httpd = make_server(agent, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd


def _request(port, path, token=None, payload=None, origin=None, method=None):
    headers = {}
    if token is not None:
        headers["X-Hearth-Token"] = token
    if origin:
        headers["Origin"] = origin
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        headers=headers,
        method=method or ("POST" if payload is not None else "GET"),
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read()
            return response.status, body
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_chat_requires_the_local_token_and_answers(agent):
    httpd = _start(agent)
    port = httpd.server_address[1]
    token = agent.ensure_token()
    try:
        status, _ = _request(port, "/api/chat", payload={"message": "hello"})
        assert status == 401
        status, body = _request(port, "/api/chat", token=token, payload={"message": "hello"})
        assert status == 200
        reply = json.loads(body)["reply"]
        assert "Hearth" in reply
        status, _ = _request(
            port, "/api/chat", token=token, payload={"message": "hello"}, origin="http://evil.example"
        )
        assert status == 403
        status, page = _request(port, "/")
        assert status == 200
        assert b"Hearth" in page
        assert token.encode() in page
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_destructive_confirm_over_http(agent):
    httpd = _start(agent)
    port = httpd.server_address[1]
    token = agent.ensure_token()
    target = agent.config.home_dir / "gone.txt"
    target.write_text("x")
    agent.llm.override = lambda messages: (
        'TOOL {"tool":"files.delete","args":{"path":"%s"}}' % target
    )
    try:
        status, body = _request(port, "/api/chat", token=token, payload={"message": "delete the file now"})
        assert status == 200
        pending = json.loads(body)["pending"]
        assert pending["destructive"] is True
        status, _ = _request(
            port, "/api/confirm", token=token, payload={"id": pending["id"], "approve": True, "phrase": "no"}
        )
        assert status == 400
        assert target.exists()
        status, body = _request(
            port, "/api/confirm", token=token, payload={"id": pending["id"], "approve": True, "phrase": "YES"}
        )
        assert status == 200
        assert not target.exists()
    finally:
        httpd.shutdown()
        httpd.server_close()
