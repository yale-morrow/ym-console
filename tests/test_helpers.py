"""Shared test utilities (DRY repo-path bootstrap and reusable MockHttpServer)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import sys
import threading
from typing import Any, Callable


def ensure_repo_on_path() -> Path:
    repo_root = Path(__file__).resolve().parents[1]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    return repo_root


class MockHttpServer:
    """Reusable localhost HTTP test server with lowercase header capture and configurable responder."""

    def __init__(
        self,
        responder: Callable[[str, str, dict[str, str], bytes], tuple[int, dict[str, str], bytes]] | None = None,
    ) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responder = responder
        self._server: HTTPServer | None = None
        self.base_url: str = ""

    def start(self) -> str:
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length) if length > 0 else b""
                headers = {k.lower(): v for k, v in self.headers.items()}
                parent.requests.append({"method": method, "path": self.path, "headers": headers, "body_len": len(body)})

                if parent.responder:
                    status, resp_headers, resp_body = parent.responder(method, self.path, headers, body)
                else:
                    status, resp_headers, resp_body = (201 if method == "PUT" else 200), {}, b"ok"

                self.send_response(status)
                for k, v in resp_headers.items():
                    self.send_header(k, v)
                if resp_body and "Content-Length" not in resp_headers:
                    self.send_header("Content-Length", str(len(resp_body)))
                self.end_headers()
                if resp_body:
                    self.wfile.write(resp_body)

            def do_GET(self) -> None:  # noqa: N802
                self._handle("GET")

            def do_PUT(self) -> None:  # noqa: N802
                self._handle("PUT")

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = HTTPServer(("127.0.0.1", 0), _Handler)
        host, port = self._server.server_address
        self.base_url = f"http://{host}:{port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self.base_url

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
