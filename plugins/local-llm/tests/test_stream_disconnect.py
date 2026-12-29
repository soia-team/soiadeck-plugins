"""Regression tests for streaming disconnect cleanup without read1/close interlock."""

from __future__ import annotations

import http.client
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.service.chat_service import Answer  # noqa: E402


class _FakeService:
    def __init__(self) -> None:
        self.settled: list[tuple[str, str]] = []

    def _settle(self, message_id: str, state: str) -> None:
        self.settled.append((message_id, state))


class StreamDisconnectTest(unittest.TestCase):
    def test_answer_chunks_close_wakes_blocked_read1_immediately(self) -> None:
        server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server_sock.bind(("127.0.0.1", 0))
        server_sock.listen(1)
        port = int(server_sock.getsockname()[1])
        release_upstream = threading.Event()

        def _silent_upstream() -> None:
            conn, _addr = server_sock.accept()
            try:
                conn.recv(4096)
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: text/event-stream\r\n"
                    b"Connection: close\r\n\r\n"
                )
                release_upstream.wait(timeout=10.0)
            finally:
                conn.close()
                server_sock.close()

        upstream_thread = threading.Thread(target=_silent_upstream, daemon=True)
        upstream_thread.start()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            conn.request("POST", "/v1/chat/completions", body=b"{}")
            response = conn.getresponse()
            service = _FakeService()
            answer = Answer(
                service,  # type: ignore[arg-type]
                "cm_" + "a" * 32,
                "Alpha",
                "/models/Alpha",
                {"via": "direct", "port": port},
                response,
                time.monotonic(),
                stream=True,
            )
            chunks = answer.chunks()
            first = next(chunks)
            self.assertIn(b'"route"', first)
            # Give pump thread a moment to block inside response.read1(4096).
            time.sleep(0.05)

            started = time.monotonic()
            chunks.close()
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 2.0)
            self.assertEqual(service.settled, [("cm_" + "a" * 32, "cancelled")])
        finally:
            release_upstream.set()
            conn.close()
            upstream_thread.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
