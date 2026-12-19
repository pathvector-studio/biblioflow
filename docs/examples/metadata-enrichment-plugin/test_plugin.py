#!/usr/bin/env python3
"""Local tests for the metadata enrichment plugin example (standard library only, no network)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import plugin


def _runtime_webhook_secret() -> str:
    return "".join(("bfwh_", secrets.token_hex(16)))


def _runtime_pat() -> str:
    return "".join(("bf_pat_", secrets.token_hex(16)))


def _sign(secret: str, timestamp: str, body: bytes) -> str:
    return "v1=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def _make_event(
    event_type: str = "paper.created",
    *,
    event_id: str | None = None,
    workspace_id: str | None = None,
    subject_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "id": event_id or str(uuid.uuid4()),
        "type": event_type,
        "version": "1",
        "occurred_at": "2026-12-18T12:00:00.000Z",
        "workspace_id": workspace_id or str(uuid.uuid4()),
        "subject_id": subject_id or str(uuid.uuid4()),
    }
    if extra:
        event.update(extra)
    return event


def _encode_event(event: dict[str, Any]) -> bytes:
    return json.dumps(event, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")


def _send_raw(addr: tuple[str, int], method: str, path: str, headers: dict[str, str | bytes], body: bytes = b"") -> tuple[int, bytes]:
    head = f"{method} {path} HTTP/1.1\r\nHost: plugin.example\r\nConnection: close\r\n".encode("ascii")
    for name, value in headers.items():
        val_bytes = value if isinstance(value, bytes) else value.encode("latin-1")
        head += name.encode("ascii") + b": " + val_bytes + b"\r\n"
    with socket.create_connection(addr, timeout=5) as sock:
        sock.sendall(head + b"\r\n" + body)
        chunks: list[bytes] = []
        while chunk := sock.recv(4096):
            chunks.append(chunk)
    raw = b"".join(chunks)
    assert raw, "server closed connection without response"
    header_block, _, resp_body = raw.partition(b"\r\n\r\n")
    status = int(header_block.split(b" ", 2)[1])
    return status, resp_body


class _MockBiblioFlowAPI:
    """Loopback mock of GET/PATCH /api/v1/papers/{id}."""

    def __init__(self, expected_pat: str, papers: dict[str, dict[str, Any]]) -> None:
        self.expected_pat = expected_pat
        self.papers = papers
        self.requests: list[tuple[str, str, dict[str, Any] | None]] = []
        self.force_status: int | None = None
        self.force_redirect: str | None = None
        self._lock = threading.Lock()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address
        return f"http://{host}:{port}"

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def _check_auth(self) -> bool:
                if self.headers.get("Authorization") != f"Bearer {mock.expected_pat}":
                    self.send_response(401)
                    self.end_headers()
                    return False
                return True

            def _write_json(self, status: int, data: dict[str, Any]) -> None:
                raw = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                if not self._check_auth():
                    return
                if mock.force_redirect:
                    self.send_response(302)
                    self.send_header("Location", mock.force_redirect)
                    self.end_headers()
                    return
                if mock.force_status is not None:
                    self.send_response(mock.force_status)
                    self.end_headers()
                    return
                paper_id = self.path.removeprefix("/api/v1/papers/")
                with mock._lock:
                    mock.requests.append(("GET", self.path, None))
                    paper = mock.papers.get(paper_id)
                if paper is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self._write_json(200, paper)

            def do_PATCH(self) -> None:  # noqa: N802
                if not self._check_auth():
                    return
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                paper_id = self.path.removeprefix("/api/v1/papers/")
                with mock._lock:
                    mock.requests.append(("PATCH", self.path, payload))
                    paper = mock.papers.get(paper_id)
                    if paper is not None:
                        paper.update(payload)
                if paper is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self._write_json(200, paper)

        return Handler

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class TestVerifySignature(unittest.TestCase):
    def test_valid_and_invalid_signatures(self) -> None:
        secret = _runtime_webhook_secret()
        body = _encode_event(_make_event())
        now = 1_766_050_000.0
        ts = str(int(now))
        sig = _sign(secret, ts, body)

        self.assertTrue(plugin.verify_signature(secret, ts, body, sig, now=now))
        # Boundary of the +/-300 s replay window
        self.assertTrue(plugin.verify_signature(secret, str(int(now) - 300), body, _sign(secret, str(int(now) - 300), body), now=now))
        self.assertTrue(plugin.verify_signature(secret, str(int(now) + 300), body, _sign(secret, str(int(now) + 300), body), now=now))

        bad_cases = [
            (secret, ts, body.replace(b"paper.created", b"paper.trashed"), sig),
            (secret, ts, body + b" ", sig),
            (_runtime_webhook_secret(), ts, body, sig),
            ("", ts, body, sig),
            (secret, str(int(ts) - 1), body, sig),
            (secret, ts, body, sig.upper()),
            (secret, ts, body, sig.removeprefix("v1=")),
            (secret, ts, body, ""),
            (secret, ts, body, "v1=" + "\xff" * 32),  # non-ASCII must return False, not raise
            (secret, "", body, sig),
            (secret, "abc", body, sig),
            (secret, "1e9", body, sig),
            (secret, f" {ts} ", body, sig),
        ]
        for skew in (-3600, -301, 301):
            shifted = str(int(now) + skew)
            bad_cases.append((secret, shifted, body, _sign(secret, shifted, body)))

        for args in bad_cases:
            with self.subTest(args=args[1:]):
                self.assertFalse(plugin.verify_signature(*args, now=now))


class TestValidateAndComputePatch(unittest.TestCase):
    def test_validate_event_payload_accepts_extra_fields(self) -> None:
        ev = _make_event(extra={"future_field": {"nested": True}})
        parsed = plugin.validate_event_payload(
            _encode_event(ev),
            header_event_id=ev["id"],
            header_event_type=ev["type"],
        )
        self.assertEqual(parsed["id"], ev["id"])
        self.assertEqual(parsed["future_field"], {"nested": True})

    def test_validate_event_payload_rejects_malformed(self) -> None:
        ev = _make_event()
        bad_bodies: list[tuple[bytes, dict[str, str | None]]] = [
            (b"\xff\xfe", {}),
            (b"{not-json", {}),
            (b"[]", {}),
            (b'"hello"', {}),
            (_encode_event({**ev, "version": "2"}), {}),
            (_encode_event({k: v for k, v in ev.items() if k != "subject_id"}), {}),
            (_encode_event({**ev, "id": ""}), {}),
            (_encode_event({**ev, "id": "abc\x00def"}), {}),
            (_encode_event(ev), {"header_event_id": str(uuid.uuid4())}),
            (_encode_event(ev), {"header_event_type": "paper.deleted"}),
        ]
        for raw, kwargs in bad_bodies:
            with self.subTest(raw=raw[:40], kwargs=kwargs):
                with self.assertRaises(ValueError):
                    plugin.validate_event_payload(raw, **kwargs)

    def test_compute_enrichment_patch_fills_only_missing_and_sanitizes(self) -> None:
        paper = {
            "id": str(uuid.uuid4()),
            "year": 2024,  # already present -> must not be overwritten
            "venue": None,
            "publisher": "  ",
            "abstract": "",
            "authors": [],
            "tags": ["Networking"],
        }
        candidate = {
            "year": 1999,
            "venue": "ACM SIGCOMM",
            "publisher": "ACM",
            "abstract": "Has\x00nul",  # NUL must be rejected
            "authors": [{"family": "Doe", "given": "Jane"}, {"family": "Bad\x00Name", "given": "X"}],
            "tags": ["networking", "enriched", "bad\x00tag"],
            "title": "must-not-be-patched",  # not in ALLOWED_PATCH_FIELDS
        }
        patch = plugin.compute_enrichment_patch(paper, candidate)
        self.assertEqual(
            patch,
            {
                "venue": "ACM SIGCOMM",
                "publisher": "ACM",
                "authors": [{"family": "Doe", "given": "Jane"}],
                "tags": ["Networking", "enriched"],
            },
        )
        # Second pass after applying patch produces empty diff (idempotent)
        updated = {**paper, **patch}
        self.assertEqual(plugin.compute_enrichment_patch(updated, candidate), {})


class TestHttpEndToEndAndIdempotency(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.state_db = str(Path(self.tmpdir.name) / "state.db")
        self.secret = _runtime_webhook_secret()
        self.pat = _runtime_pat()
        self.paper_id = str(uuid.uuid4())
        self.mock_api = _MockBiblioFlowAPI(
            self.pat,
            {
                self.paper_id: {
                    "id": self.paper_id,
                    "doi": "10.1145/3651890",
                    "arxiv_id": None,
                    "identifier": "10.1145_3651890",
                    "year": 2024,
                    "venue": None,
                    "publisher": None,
                    "abstract": None,
                    "authors": [{"family": "Smith", "given": "Alex"}],
                    "tags": ["existing"],
                }
            },
        )
        self.enrichment_map = {
            "10.1145/3651890": {
                "year": 2020,  # should NOT overwrite existing 2024
                "venue": "ACM SIGCOMM",
                "publisher": "ACM",
                "tags": ["existing", "enriched"],
            }
        }
        self._start_plugin_server()

    def _start_plugin_server(self) -> None:
        config = plugin.PluginConfig(
            webhook_secret=self.secret,
            biblioflow_api_url=self.mock_api.base_url,
            biblioflow_pat=self.pat,
            state_db_path=self.state_db,
            host="127.0.0.1",
            port=0,
        )
        self.plugin = plugin.EnrichmentPlugin(config, enrichment_map=self.enrichment_map)
        self.server = plugin.create_server(self.plugin)
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()

    def _stop_plugin_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.plugin.wait_idle()
        self.plugin.close()

    def tearDown(self) -> None:
        self._stop_plugin_server()
        self.mock_api.close()
        self.tmpdir.cleanup()

    def _signed_headers(self, event: dict[str, Any], body: bytes, *, secret: str | None = None, ts: str | None = None) -> dict[str, str]:
        timestamp = ts or str(int(time.time()))
        key = self.secret if secret is None else secret
        return {
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
            "X-BiblioFlow-Timestamp": timestamp,
            "X-BiblioFlow-Signature": _sign(key, timestamp, body),
            "X-BiblioFlow-Event-Id": event["id"],
            "X-BiblioFlow-Event": event["type"],
        }

    def test_healthz_and_unknown_routes(self) -> None:
        status, body = _send_raw(self.server.server_address, "GET", "/healthz", {})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok"})

        status, _ = _send_raw(self.server.server_address, "GET", "/missing", {})
        self.assertEqual(status, 404)

        status, _ = _send_raw(self.server.server_address, "POST", "/missing", {"Content-Length": "0"})
        self.assertEqual(status, 404)

    def test_signed_delivery_enrichment_and_idempotency(self) -> None:
        ev = _make_event("paper.created", subject_id=self.paper_id)
        body = _encode_event(ev)
        headers = self._signed_headers(ev, body)

        # First delivery: queued (202), fetches paper and patches only missing fields.
        status, _ = _send_raw(self.server.server_address, "POST", "/webhook", headers, body)
        self.assertEqual(status, 202)
        self.plugin.wait_idle()

        self.assertEqual(len(self.mock_api.requests), 2)
        self.assertEqual(self.mock_api.requests[0], ("GET", f"/api/v1/papers/{self.paper_id}", None))
        self.assertEqual(
            self.mock_api.requests[1],
            (
                "PATCH",
                f"/api/v1/papers/{self.paper_id}",
                {"venue": "ACM SIGCOMM", "publisher": "ACM", "tags": ["existing", "enriched"]},
            ),
        )
        # Existing year=2024 was preserved
        self.assertEqual(self.mock_api.papers[self.paper_id]["year"], 2024)

        # Duplicate delivery (same event id): accepted (204), zero additional API calls.
        status, _ = _send_raw(self.server.server_address, "POST", "/webhook", headers, body)
        self.assertEqual(status, 204)
        self.plugin.wait_idle()
        self.assertEqual(len(self.mock_api.requests), 2)

        # New event id for the same already-enriched paper: fetches once, skips PATCH (0 new writes).
        ev2 = _make_event("paper.created", subject_id=self.paper_id)
        body2 = _encode_event(ev2)
        status, _ = _send_raw(self.server.server_address, "POST", "/webhook", self._signed_headers(ev2, body2), body2)
        self.assertEqual(status, 202)
        self.plugin.wait_idle()
        self.assertEqual(len(self.mock_api.requests), 3)
        self.assertEqual(self.mock_api.requests[2][0], "GET")

        # Restart with same SQLite DB: replaying the first event id is still deduplicated.
        self._stop_plugin_server()
        self._start_plugin_server()
        status, _ = _send_raw(self.server.server_address, "POST", "/webhook", headers, body)
        self.assertEqual(status, 204)
        self.plugin.wait_idle()
        self.assertEqual(len(self.mock_api.requests), 3)

    def test_unsubscribed_and_unknown_event_types_are_ignored(self) -> None:
        for ev_type in ("webhook.test", "paper.trashed", "paper.future_event"):
            ev = _make_event(ev_type, subject_id=self.paper_id)
            body = _encode_event(ev)
            status, _ = _send_raw(self.server.server_address, "POST", "/webhook", self._signed_headers(ev, body), body)
            self.assertEqual(status, 204, ev_type)
        self.plugin.wait_idle()
        self.assertEqual(self.mock_api.requests, [])

    def test_invalid_signatures_and_bad_inputs_rejected(self) -> None:
        ev = _make_event("paper.created", subject_id=self.paper_id)
        body = _encode_event(ev)
        headers = self._signed_headers(ev, body)

        # Signature failures -> 401
        tampered = body.replace(b"paper.created", b"paper.deleted")
        self.assertEqual(
            _send_raw(self.server.server_address, "POST", "/webhook", {**headers, "Content-Length": str(len(tampered))}, tampered)[0],
            401,
        )
        self.assertEqual(
            _send_raw(self.server.server_address, "POST", "/webhook", self._signed_headers(ev, body, secret=_runtime_webhook_secret()), body)[0],
            401,
        )
        old_ts = str(int(time.time()) - 600)
        self.assertEqual(
            _send_raw(self.server.server_address, "POST", "/webhook", self._signed_headers(ev, body, ts=old_ts), body)[0],
            401,
        )
        non_ascii_sig = {**headers, "X-BiblioFlow-Signature": b"v1=" + b"\xff" * 32}
        self.assertEqual(_send_raw(self.server.server_address, "POST", "/webhook", non_ascii_sig, body)[0], 401)

        # Content-Length errors -> 400 / 413
        no_len = {k: v for k, v in headers.items() if k != "Content-Length"}
        self.assertEqual(_send_raw(self.server.server_address, "POST", "/webhook", no_len, body)[0], 400)
        for bad_len in ("abc", "-1", ""):
            self.assertEqual(
                _send_raw(self.server.server_address, "POST", "/webhook", {**headers, "Content-Length": bad_len}, body)[0],
                400,
            )
        self.assertEqual(
            _send_raw(self.server.server_address, "POST", "/webhook", {**headers, "Content-Length": str(plugin.MAX_BODY + 1)})[0],
            413,
        )

        # Signed but invalid JSON -> 400
        bad_json = b"{broken"
        ts = str(int(time.time()))
        bad_json_headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(bad_json)),
            "X-BiblioFlow-Timestamp": ts,
            "X-BiblioFlow-Signature": _sign(self.secret, ts, bad_json),
        }
        self.assertEqual(_send_raw(self.server.server_address, "POST", "/webhook", bad_json_headers, bad_json)[0], 400)

        # Signed path-traversal subject_id -> 400
        traversal_ev = _make_event("paper.created", subject_id="../tokens")
        traversal_body = _encode_event(traversal_ev)
        self.assertEqual(
            _send_raw(
                self.server.server_address,
                "POST",
                "/webhook",
                self._signed_headers(traversal_ev, traversal_body),
                traversal_body,
            )[0],
            400,
        )

        # Mismatched X-BiblioFlow-Event-Id header -> 400
        mismatched = {**headers, "X-BiblioFlow-Event-Id": str(uuid.uuid4())}
        self.assertEqual(_send_raw(self.server.server_address, "POST", "/webhook", mismatched, body)[0], 400)
        self.assertEqual(self.mock_api.requests, [])

    def test_redirect_refused_and_no_secrets_logged(self) -> None:
        self.mock_api.force_redirect = "http://127.0.0.1:9/evil"
        ev = _make_event("paper.created", subject_id=self.paper_id)
        body = _encode_event(ev)
        headers = self._signed_headers(ev, body)

        with self.assertLogs("biblioflow.metadata_plugin", level=logging.INFO) as logs:
            status, _ = _send_raw(self.server.server_address, "POST", "/webhook", headers, body)
            self.assertEqual(status, 202)
            self.plugin.wait_idle()

        joined = "\n".join(logs.output)
        self.assertNotIn(self.secret, joined)
        self.assertNotIn(self.pat, joined)
        self.assertIn("enrichment failed", joined)

        # Because the failed attempt released its in_progress claim, a retry succeeds once the API recovers.
        self.mock_api.force_redirect = None
        status, _ = _send_raw(self.server.server_address, "POST", "/webhook", headers, body)
        self.assertEqual(status, 202)
        self.plugin.wait_idle()
        self.assertEqual(len(self.mock_api.requests), 2)


class TestRealProcess(unittest.TestCase):
    """``python3 plugin.py`` as a real process configured only by its environment (``PluginConfig.from_env``) and the
    shipped ``enrichment-map.example.json``, bound to 127.0.0.1 and talking to the loopback mock API above.

    The classes above run ``create_server`` in a thread with an in-memory map; this one covers ``main()``: start-up,
    a found and a not-found enrichment, invalid deliveries, a configuration error and a clean SIGTERM shutdown.
    """

    HERE = Path(__file__).resolve().parent
    FOUND_DOI = "10.1145/3651890"  # in enrichment-map.example.json
    MISSING_DOI = "10.9999/not-in-the-map"

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.secret = _runtime_webhook_secret()
        self.pat = _runtime_pat()
        self.found_id = str(uuid.uuid4())
        self.missing_id = str(uuid.uuid4())
        self.mock_api = _MockBiblioFlowAPI(
            self.pat,
            {
                self.found_id: {"id": self.found_id, "doi": self.FOUND_DOI, "year": None, "venue": None, "tags": []},
                self.missing_id: {"id": self.missing_id, "doi": self.MISSING_DOI, "year": None, "venue": None, "tags": []},
            },
        )
        self.addCleanup(self.mock_api.close)

    def _env(self, **overrides: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BIBLIOFLOW_", "PLUGIN_"))}
        env.update(
            BIBLIOFLOW_WEBHOOK_SECRET=self.secret,
            BIBLIOFLOW_PAT=self.pat,
            BIBLIOFLOW_API_URL=self.mock_api.base_url,
            PLUGIN_HOST="127.0.0.1",
            PLUGIN_PORT=str(self.port),
            STATE_DB_PATH=str(Path(self.tmpdir.name) / "state.db"),
            ENRICHMENT_MAP_PATH=str(self.HERE / "enrichment-map.example.json"),
            PYTHONUNBUFFERED="1",
        )
        env.update(overrides)
        return env

    def _free_port(self) -> int:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def _start(self) -> subprocess.Popen[bytes]:
        self.port = self._free_port()
        proc = subprocess.Popen(
            [sys.executable, str(self.HERE / "plugin.py")],
            env=self._env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self.fail(f"plugin exited early with {proc.returncode}")
            try:
                if _send_raw(("127.0.0.1", self.port), "GET", "/healthz", {})[0] == 200:
                    return proc
            except OSError:
                time.sleep(0.05)
        proc.kill()
        self.fail("plugin did not answer /healthz")

    def _deliver(self, paper_id: str, *, secret: str | None = None) -> int:
        ev = _make_event("paper.created", subject_id=paper_id)
        body = _encode_event(ev)
        ts = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
            "X-BiblioFlow-Timestamp": ts,
            "X-BiblioFlow-Signature": _sign(secret or self.secret, ts, body),
            "X-BiblioFlow-Event-Id": ev["id"],
            "X-BiblioFlow-Event": ev["type"],
        }
        return _send_raw(("127.0.0.1", self.port), "POST", "/webhook", headers, body)[0]

    def _wait_for_requests(self, count: int) -> None:
        deadline = time.monotonic() + 10
        while len(self.mock_api.requests) < count and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)  # let a request that should not happen show up

    def test_found_not_found_and_invalid_against_a_running_process(self) -> None:
        proc = self._start()
        try:
            # found: the DOI is in the shipped map -> GET, then a fill-missing-only PATCH.
            self.assertEqual(self._deliver(self.found_id), 202)
            self._wait_for_requests(2)
            self.assertEqual(
                self.mock_api.requests,
                [
                    ("GET", f"/api/v1/papers/{self.found_id}", None),
                    (
                        "PATCH",
                        f"/api/v1/papers/{self.found_id}",
                        {"year": 2024, "venue": "ACM SIGCOMM", "publisher": "ACM", "tags": ["networking", "enriched"]},
                    ),
                ],
            )

            # not found: the DOI is not in the map -> GET only, no PATCH.
            self.assertEqual(self._deliver(self.missing_id), 202)
            self._wait_for_requests(3)
            self.assertEqual(self.mock_api.requests[2:], [("GET", f"/api/v1/papers/{self.missing_id}", None)])

            # invalid input: wrong signature -> 401, signed non-JSON -> 400, signed non-UUID subject -> 400.
            self.assertEqual(self._deliver(self.found_id, secret=_runtime_webhook_secret()), 401)
            ts = str(int(time.time()))
            bad = b"{broken"
            status, _ = _send_raw(
                ("127.0.0.1", self.port),
                "POST",
                "/webhook",
                {"Content-Length": str(len(bad)), "X-BiblioFlow-Timestamp": ts, "X-BiblioFlow-Signature": _sign(self.secret, ts, bad)},
                bad,
            )
            self.assertEqual(status, 400)
            self.assertEqual(self._deliver("../tokens"), 400)
            time.sleep(0.2)
            self.assertEqual(len(self.mock_api.requests), 3)
        finally:
            proc.send_signal(signal.SIGTERM)
            try:
                out, _ = proc.communicate(timeout=10)
            except Exception:
                proc.kill()
                raise
        self.assertEqual(proc.returncode, 0)
        log = out.decode("utf-8", "replace")
        self.assertIn("enriched fields", log)
        self.assertIn("nothing to enrich", log)
        self.assertNotIn(self.secret, log)
        self.assertNotIn(self.pat, log)

    def test_missing_configuration_exits_2_without_listening(self) -> None:
        self.port = self._free_port()
        result = subprocess.run(
            [sys.executable, str(self.HERE / "plugin.py")],
            env=self._env(BIBLIOFLOW_PAT=""),
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"BIBLIOFLOW_PAT is required", result.stderr)
        self.assertNotIn(self.secret.encode(), result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
