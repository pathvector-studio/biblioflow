#!/usr/bin/env python3
"""A minimal BiblioFlow webhook receiver (standard library only). See docs/integrations.md.

    BIBLIOFLOW_WEBHOOK_SECRET=bfwh_... python3 webhook_receiver.py 8000

Put it behind HTTPS (a reverse proxy, Cloudflare Tunnel, Tailscale Funnel ...): BiblioFlow only sends to https URLs.
It checks the signature and the timestamp, drops repeated event ids, answers 204 at once and prints the event.
Events carry ids only; fetch the paper with a personal access token (GET /api/v1/papers/{subject_id}).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

TOLERANCE_SECONDS = 300  # refuse signatures older (or newer) than 5 minutes: replayed requests
MAX_BODY = 64 * 1024


def verify(secret: str, timestamp: str, body: bytes, signature: str, *, now: float | None = None) -> bool:
    """True when ``signature`` (the X-BiblioFlow-Signature header) is valid for this body and timestamp."""
    try:
        sent_at = int(timestamp)
    except ValueError:
        return False
    if abs((time.time() if now is None else now) - sent_at) > TOLERANCE_SECONDS:
        return False
    expected = "v1=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())  # bytes: str with non-ASCII would raise


SEEN: set[str] = set()  # use a database or a cache with expiry in real code


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 (http.server naming)
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:  # missing, not a number, negative (would read to the end) or too large
            self.send_response(413 if length > MAX_BODY else 400)
            self.end_headers()
            return
        body = self.rfile.read(length)
        ok = verify(
            os.environ["BIBLIOFLOW_WEBHOOK_SECRET"],
            self.headers.get("X-BiblioFlow-Timestamp", ""),
            body,
            self.headers.get("X-BiblioFlow-Signature", ""),
        )
        if not ok:
            self.send_response(401)
            self.end_headers()
            return
        self.send_response(204)  # answer first; do slow work elsewhere (BiblioFlow waits at most 10 s)
        self.end_headers()
        event = json.loads(body)
        if event["id"] in SEEN:  # a retry of an event already handled
            return
        SEEN.add(event["id"])
        # Unknown types and fields must be ignored: new ones are added in minor versions.
        print(event["type"], event["workspace_id"], event["subject_id"], flush=True)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8000), Handler).serve_forever()
