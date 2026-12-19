"""Test-only metadata plugin for the CI compose job (specs/plugin-stage2-metadata.md S5). Not an official plugin.

Standard library only; it runs in the backend image with this file mounted read-only.
- ``GET /healthz`` answers 200.
- ``POST /resolve`` answers a title query with one result whose title is the query, so the worker's title check
  matches. The result has a venue and a publisher (meant to fill empty fields) and a year one off and other authors
  (meant to be ignored, because the paper already has them).
- A request carrying ``Authorization`` or ``Cookie``, or a body with keys other than the protocol's, gets 400, so
  the smoke test would see nothing filled.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8080
REQUEST_KEYS = {"version", "query", "kind", "limit"}
MAX_BODY = 64 * 1024


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: object) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        if self.path == "/healthz":
            self._send(200, {"status": "ok"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/resolve":
            self._send(404, {"error": "not found"})
            return
        if self.headers.get("Authorization") is not None or self.headers.get("Cookie") is not None:
            self._send(400, {"error": "credentials must not be sent to a plugin"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._send(400, {"error": "bad body"})
            return
        try:
            request = json.loads(self.rfile.read(length))
        except ValueError:
            self._send(400, {"error": "not JSON"})
            return
        if not isinstance(request, dict) or set(request) != REQUEST_KEYS or request["version"] != "1":
            self._send(400, {"error": "unexpected request shape"})
            return
        results = []
        if request["kind"] == "title":
            results.append(
                {
                    "title": request["query"],
                    "authors": [{"family": "Stub", "given": "Other"}],
                    "year": 2025,
                    "venue": "Proceedings of the Stub Plugin Workshop",
                    "publisher": "Stub Plugin Press",
                }
            )
        self._send(200, {"results": results})

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # Requests only (no bodies): enough to see in the CI log that the worker called.
        super().log_message(format, *args)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
