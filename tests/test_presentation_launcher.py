"""The launcher must not reuse an unrelated or outdated local service."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import pytest

from raascal_watch import __version__
from raascal_watch.launcher import server_state


@contextmanager
def local_server(health, presentation_status):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/health/live":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(health).encode())
            else:
                self.send_response(presentation_status)
                self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize(
    "application,version,page_status,expected",
    [
        ("raascal-watch", __version__, 200, "ready"),
        ("raascal-watch", "0.10.2", 200, "occupied"),
        ("different-app", __version__, 200, "occupied"),
        ("raascal-watch", __version__, 404, "occupied"),
    ],
)
def test_existing_server_must_match_and_serve_the_presentation(
    application, version, page_status, expected
):
    health = {"application": application, "version": version, "status": "ok"}
    with local_server(health, page_status) as port:
        assert server_state(port, "/presentation#slide=1") == expected
        # A check leaves even an outdated or unrelated listener running.
        assert server_state(port, "/presentation#slide=1") == expected
    assert server_state(port, "/presentation#slide=1") == "free"


def test_replay_launcher_accepts_the_casebook_path(monkeypatch):
    import raascal_watch.launcher as launcher

    checked = []

    def free_server(port, path):
        checked.append((port, path))
        return "free"

    monkeypatch.setattr(launcher, "server_state", free_server)
    monkeypatch.setattr(
        launcher.sys, "argv", ["launcher", "check", "--port", "8765", "--path", "/incident-replay"]
    )
    assert launcher.main() == 3
    assert checked == [(8765, "/incident-replay")]


def test_private_rehearsal_override_and_download(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import raascal_watch.app as app_module

    monkeypatch.setattr(app_module, "PROJECT_ROOT", tmp_path)
    # File routes need no application lifespan or database initialization.
    client = TestClient(app_module.app, raise_server_exceptions=True)
    try:
        bundled = client.get("/presentation")
        assert bundled.status_code == 200
        assert "Someone Is Betting Against You" in bundled.text
        private_file = tmp_path / "presentation" / "RaaScal_Watch_BSides_Presentation.html"
        private_file.parent.mkdir()
        private_file.write_text("<!doctype html><title>Private rehearsal fixture</title>")
        override = client.get("/presentation")
        assert override.content == private_file.read_bytes()
        assert override.headers["cache-control"] == "no-store"
        download = client.get("/presentation?download=true")
        assert download.content == override.content
        assert "attachment;" in download.headers["content-disposition"]
        assert "RaaScal_Watch_BSides_Presentation.html" in download.headers["content-disposition"]
    finally:
        client.close()
