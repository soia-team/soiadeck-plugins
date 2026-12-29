"""Form submit truthfulness, multiline Enter, confirmation gate, and sensitive-page tests."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.browser_engine import BrowserEngine
from backend.chromium_discovery import discover_compatible_chromium
from backend.engine_adapters import BrowserEngineCdpTransport, EngineBrowserPageAdapter
from backend.errors import BrowserEngineError
from backend.main import _UnifiedServer, _make_handler
from backend.mcp_errors import BrowserToolError
from backend.mcp_tools import InMemoryStubPageEngine
from backend.mcp_takeover_service import P13BrowserService
from backend.session_runtime.http_server import BrowserHostP14Runtime
from backend.takeover_notifications import InMemoryNotificationSink
from backend.takeover_state import detect_sensitive_reason, is_multiline_element, sanitize_element_for_agent

_HTML_PAGES = {
    "/plain": """<!doctype html><html><head><title>Plain Form</title></head><body>
    <form id="f" action="/done" method="GET">
      <input name="q" placeholder="Query" />
      <button type="submit">Submit</button>
    </form></body></html>""",
    "/done": """<!doctype html><html><head><title>Submitted Page</title></head><body><h1>SUBMITTED</h1></body></html>""",
    "/prevented-change": """<!doctype html><html><head><title>Prevented Form</title></head><body>
    <form id="f" action="/done" method="GET">
      <input name="q" placeholder="Query" />
      <button type="submit">Submit</button>
    </form>
    <p id="status">idle</p>
    <script>
      window.__submits = 0;
      document.getElementById('f').addEventListener('submit', (e) => {
        window.__submits += 1;
        e.preventDefault();
        document.getElementById('status').textContent = 'blocked-by-script';
      });
    </script></body></html>""",
    "/prevented-silent": """<!doctype html><html><head><title>Silent Prevented Form</title></head><body>
    <form id="f" action="/done" method="GET">
      <input name="q" placeholder="Query" />
      <button type="submit">Submit</button>
    </form>
    <script>
      window.__submits = 0;
      document.getElementById('f').addEventListener('submit', (e) => {
        window.__submits += 1;
        e.preventDefault();
      });
    </script></body></html>""",
    "/multiline": """<!doctype html><html><head><title>Multiline Form</title></head><body>
    <form id="f" action="/done" method="GET">
      <textarea id="ta" name="body" placeholder="Body" style="width:220px;height:80px;"></textarea>
      <button type="submit">Send</button>
    </form></body></html>""",
    "/contenteditable": """<!doctype html><html><head><title>Contenteditable Form</title></head><body>
    <form id="f" action="/done" method="GET">
      <div id="ce" role="textbox" aria-multiline="true" contenteditable="true" style="width:220px;height:80px;border:1px solid #333;"></div>
      <button type="submit">Send</button>
    </form></body></html>""",
    "/no-button": """<!doctype html><html><head><title>No Button Form</title></head><body>
    <form id="f" action="/done" method="GET">
      <input name="a" placeholder="Field A" />
      <input name="b" placeholder="Field B" />
    </form></body></html>""",
    "/no-button-single": """<!doctype html><html><head><title>Single Input No Button</title></head><body>
    <form id="f" action="/done" method="GET">
      <input name="a" placeholder="Only Field" />
    </form></body></html>""",
    "/secret-field": """<!doctype html><html><head><title>Account Profile</title></head><body>
    <form id="f" action="/done" method="GET">
      <input name="email" placeholder="Email" />
      <input type="password" name="pw" placeholder="Current value" />
      <button type="submit">Save</button>
    </form></body></html>""",
    "/checkout": """<!doctype html><html><head><title>Order Review</title></head><body>
    <form id="f" action="/done" method="GET">
      <input name="note" placeholder="Order note" />
      <button type="submit">Pay</button>
    </form></body></html>""",
    "/captcha": """<!doctype html><html><head><title>Verify You Are Human</title></head><body>
    <form id="f" action="/done" method="GET">
      <input name="answer" placeholder="Code" />
      <button type="submit">Verify</button>
    </form></body></html>""",
    "/click-loop": """<!doctype html><html><head><title>Click Loop</title></head><body>
    <button id="inc" type="button" onclick="window.__clicks=(window.__clicks||0)+1;document.getElementById('cnt').textContent='clicks:'+window.__clicks;">Increment</button>
    <p id="cnt">clicks:0</p>
    </body></html>""",
}


def _start_local_fixture_server() -> tuple[ThreadingHTTPServer, str, dict[str, int]]:
    hits: dict[str, int] = {}

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            hits[path] = hits.get(path, 0) + 1
            body = _HTML_PAGES.get(path, "not found").encode("utf-8")
            self.send_response(200 if path in _HTML_PAGES else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}", hits


class FormSubmitStubContractTests(unittest.TestCase):
    """Deterministic contract tests for confirmation gate, outcomes, multiline, and sensitive blocks."""

    def test_confirmation_gate_single_use_and_plain_handback_does_not_approve(self) -> None:
        engine = InMemoryStubPageEngine(
            route_catalog={
                "https://app.example.test/form": {
                    "title": "Search",
                    "elements": [
                        {"ref": "e1", "role": "textbox", "name": "Query", "navigate_to": "https://app.example.test/results"},
                        {"ref": "e2", "role": "button", "name": "Search"},
                    ],
                },
                "https://app.example.test/results": {
                    "title": "Results",
                    "elements": [
                        {"ref": "e1", "role": "textbox", "name": "Filter", "navigate_to": "https://app.example.test/filtered"},
                    ],
                },
            }
        )
        sink = InMemoryNotificationSink()
        service = P13BrowserService(engine=engine, notification_sink=sink)
        sid = "sess-confirm"
        pid = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://app.example.test/form"})["structuredContent"]["page_id"]

        # Unconfirmed submit is blocked before touching the page.
        blocked = service.dispatcher.call_tool(
            sid,
            "browser_type",
            {"page_id": pid, "ref": "e1", "text": "hello", "submit": True},
        )
        self.assertTrue(blocked["isError"])
        self.assertEqual(blocked["structuredContent"]["error"]["code"], "confirmation_required")
        self.assertEqual(service.takeover.snapshot_state(sid)["state"], "awaiting_human")
        self.assertEqual(len(sink.active), 1)
        self.assertEqual(engine.get_page_summary(sid, pid)["url"], "https://app.example.test/form")

        # Plain handback never implicitly approves form submission.
        service.control(sid, action="handback")
        still_blocked = service.dispatcher.call_tool(
            sid,
            "browser_type",
            {"page_id": pid, "ref": "e1", "text": "hello", "submit": True},
        )
        self.assertTrue(still_blocked["isError"])
        self.assertEqual(still_blocked["structuredContent"]["error"]["code"], "confirmation_required")

        # Single-use host approval submits once and clears the notification.
        service.control(sid, action="approve_submit", page_id=pid, ref="e1")
        self.assertEqual(len(sink.active), 0)
        ok = service.dispatcher.call_tool(
            sid,
            "browser_type",
            {"page_id": pid, "ref": "e1", "text": "hello", "submit": True},
        )
        self.assertFalse(ok["isError"])
        sc = ok["structuredContent"]
        self.assertTrue(sc["submitted"])
        self.assertTrue(sc["navigated"])
        self.assertEqual(sc["outcome"], "navigated")
        self.assertEqual(sc["url"], "https://app.example.test/results")

        # Second submit without a fresh approval is rejected again.
        replay = service.dispatcher.call_tool(
            sid,
            "browser_type",
            {"page_id": pid, "ref": "e1", "text": "again", "submit": True},
        )
        self.assertTrue(replay["isError"])
        self.assertEqual(replay["structuredContent"]["error"]["code"], "confirmation_required")

        # Agent cannot smuggle a self-asserted confirmation field.
        smuggled = service.dispatcher.call_tool(
            sid,
            "browser_type",
            {"page_id": pid, "ref": "e1", "text": "again", "submit": True, "confirmed": True},
        )
        self.assertTrue(smuggled["isError"])

    def test_stub_outcomes_prevented_no_button_and_multiline(self) -> None:
        engine = InMemoryStubPageEngine(
            route_catalog={
                "https://app.example.test/prevent-change": {
                    "title": "Prevent Change",
                    "elements": [{"ref": "e1", "role": "textbox", "name": "Q", "submit_action": "prevent_change"}],
                },
                "https://app.example.test/prevent-silent": {
                    "title": "Prevent Silent",
                    "elements": [{"ref": "e1", "role": "textbox", "name": "Q", "submit_action": "prevent_silent"}],
                },
                "https://app.example.test/no-btn": {
                    "title": "No Button",
                    "elements": [{"ref": "e1", "role": "textbox", "name": "A", "submit_action": "none"}],
                },
                "https://app.example.test/ml": {
                    "title": "Multiline",
                    "elements": [
                        {"ref": "e1", "role": "textbox", "tag": "textarea", "multiline": True, "name": "Body"},
                        {"ref": "e2", "role": "textbox", "aria_multiline": "true", "contenteditable": True, "name": "Notes"},
                    ],
                },
            }
        )
        service = P13BrowserService(engine=engine, submit_confirmer=lambda *_args: True)
        sid = "sess-outcomes"

        p1 = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://app.example.test/prevent-change"})["structuredContent"]["page_id"]
        r1 = service.dispatcher.call_tool(sid, "browser_type", {"page_id": p1, "ref": "e1", "text": "abc", "submit": True})
        self.assertFalse(r1["isError"])
        self.assertFalse(r1["structuredContent"]["submitted"])
        self.assertFalse(r1["structuredContent"]["navigated"])
        self.assertTrue(r1["structuredContent"]["changed"])
        self.assertTrue(r1["structuredContent"]["default_prevented"])
        self.assertEqual(r1["structuredContent"]["outcome"], "page_changed")
        self.assertIn("not retried", r1["structuredContent"]["message"])
        self.assertIn("not retried", r1["content"][0]["text"])
        self.assertEqual(engine._pages[p1].history[0]["elements"][0]["submit_count"], 1)

        p2 = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://app.example.test/prevent-silent"})["structuredContent"]["page_id"]
        r2 = service.dispatcher.call_tool(sid, "browser_type", {"page_id": p2, "ref": "e1", "text": "abc", "submit": True})
        self.assertFalse(r2["isError"])
        self.assertFalse(r2["structuredContent"]["submitted"])
        self.assertFalse(r2["structuredContent"]["changed"])
        self.assertEqual(r2["structuredContent"]["outcome"], "no_effect")
        self.assertEqual(engine._pages[p2].history[0]["elements"][0]["submit_count"], 1)

        p3 = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://app.example.test/no-btn"})["structuredContent"]["page_id"]
        r3 = service.dispatcher.call_tool(sid, "browser_type", {"page_id": p3, "ref": "e1", "text": "abc", "submit": True})
        self.assertFalse(r3["isError"])
        self.assertFalse(r3["structuredContent"]["submitted"])
        self.assertFalse(r3["structuredContent"]["changed"])
        self.assertEqual(r3["structuredContent"]["outcome"], "no_effect")
        self.assertIn("no navigation or visible page change", r3["content"][0]["text"])

        service.dispatcher.call_tool(sid, "browser_close", {"page_id": p1})
        p4 = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://app.example.test/ml"})["structuredContent"]["page_id"]
        r4 = service.dispatcher.call_tool(sid, "browser_type", {"page_id": p4, "ref": "e1", "text": "line1", "submit": True})
        self.assertFalse(r4["isError"])
        self.assertFalse(r4["structuredContent"]["submitted"])
        self.assertEqual(r4["structuredContent"]["outcome"], "newline_inserted")
        self.assertEqual(engine._pages[p4].history[0]["elements"][0]["value"], "line1\n")

        r5 = service.dispatcher.call_tool(sid, "browser_type", {"page_id": p4, "ref": "e2", "text": "note", "submit": True})
        self.assertFalse(r5["isError"])
        self.assertEqual(r5["structuredContent"]["outcome"], "newline_inserted")

    def test_sensitive_detection_supports_type_autocomplete_and_blocks_submit_approval(self) -> None:
        self.assertEqual(
            detect_sensitive_reason(
                url="https://app.example.test/profile",
                title="Account",
                elements=[{"ref": "e1", "role": "textbox", "type": "password", "name": "Secret"}],
            ),
            "login",
        )
        self.assertEqual(
            detect_sensitive_reason(
                url="https://app.example.test/order",
                title="Order",
                elements=[{"ref": "e1", "role": "textbox", "autocomplete": "cc-number", "name": "Num"}],
            ),
            "payment",
        )
        self.assertTrue(is_multiline_element({"tag": "textarea"}))
        self.assertTrue(is_multiline_element({"aria_multiline": "true"}))
        self.assertTrue(is_multiline_element({"contenteditable": True}))
        redacted = sanitize_element_for_agent(
            {"ref": "e1", "role": "textbox", "type": "password", "name": "Key", "value": "secret123"}
        )
        self.assertEqual(redacted["value"], "[REDACTED]")

        # Typing into a sensitive page triggers awaiting_human even if approve_submit is attempted.
        engine = InMemoryStubPageEngine(
            route_catalog={
                "https://app.example.test/profile": {
                    "title": "Account",
                    "elements": [
                        {"ref": "e1", "role": "textbox", "type": "password", "name": "Key"},
                    ],
                },
            }
        )
        sink = InMemoryNotificationSink()
        service = P13BrowserService(engine=engine, notification_sink=sink, submit_confirmer=lambda *_args: True)
        sid = "sess-sensitive"
        pid = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://app.example.test/profile"})["structuredContent"]["page_id"]
        self.assertEqual(service.takeover.snapshot_state(sid)["reason"], "login")
        with self.assertRaises(BrowserToolError) as ctx:
            service.control(sid, action="approve_submit", page_id=pid, ref="e1")
        self.assertEqual(ctx.exception.code, "user_takeover")
        res = service.dispatcher.call_tool(sid, "browser_type", {"page_id": pid, "ref": "e1", "text": "pw", "submit": True})
        self.assertTrue(res["isError"])
        self.assertEqual(res["structuredContent"]["error"]["code"], "user_takeover")

        # Even if a password field appears dynamically after open, browser_type blocks before typing.
        dyn_engine = InMemoryStubPageEngine(
            route_catalog={
                "https://app.example.test/dyn": {
                    "title": "Dynamic",
                    "elements": [{"ref": "e1", "role": "textbox", "name": "User"}],
                },
            }
        )
        dyn_service = P13BrowserService(engine=dyn_engine, notification_sink=InMemoryNotificationSink(), submit_confirmer=lambda *_args: True)
        dpid = dyn_service.dispatcher.call_tool("s-dyn", "browser_open", {"url": "https://app.example.test/dyn"})["structuredContent"]["page_id"]
        dyn_engine._pages[dpid].history[0]["elements"].append({"ref": "e2", "role": "textbox", "type": "password", "name": "Pin"})
        dres = dyn_service.dispatcher.call_tool("s-dyn", "browser_type", {"page_id": dpid, "ref": "e1", "text": "alice", "submit": True})
        self.assertTrue(dres["isError"])
        self.assertEqual(dres["structuredContent"]["error"]["code"], "user_takeover")
        self.assertNotIn("value", dyn_engine._pages[dpid].history[0]["elements"][0])

    def test_post_submit_navigation_to_sensitive_page_triggers_takeover(self) -> None:
        engine = InMemoryStubPageEngine(
            route_catalog={
                "https://app.example.test/start": {
                    "title": "Start",
                    "elements": [{"ref": "e1", "role": "textbox", "name": "Go", "navigate_to": "https://app.example.test/checkout"}],
                },
                "https://app.example.test/checkout": {
                    "title": "Checkout",
                    "elements": [{"ref": "e1", "role": "button", "name": "Pay"}],
                },
            }
        )
        sink = InMemoryNotificationSink()
        service = P13BrowserService(engine=engine, notification_sink=sink, submit_confirmer=lambda *_args: True)
        sid = "sess-post-sens"
        pid = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://app.example.test/start"})["structuredContent"]["page_id"]
        res = service.dispatcher.call_tool(sid, "browser_type", {"page_id": pid, "ref": "e1", "text": "order", "submit": True})
        self.assertFalse(res["isError"])
        self.assertTrue(res["structuredContent"]["takeover_required"])
        self.assertEqual(res["structuredContent"]["reason"], "payment")
        self.assertEqual(service.takeover.snapshot_state(sid)["state"], "awaiting_human")
        self.assertEqual(len(sink.active), 1)

    def test_submit_outcome_ignores_unrelated_noise_when_submit_not_fired(self) -> None:
        from types import SimpleNamespace

        cases = [
            # Form input with submit_fired=False ignores DOM changes and network traffic.
            (True, False, 10, 10, [("Other", "http://127.0.0.1:9000/favicon.ico")], "no_effect", False),
            (True, False, 10, 11, [("Fetch", "http://127.0.0.1:9000/api/poll")], "no_effect", False),
            # Form input with submit_fired=True still reports DOM changes.
            (True, True, 10, 11, [], "page_changed", True),
            # Non-form input ignores favicon noise but reports real fetch activity.
            (False, False, 10, 10, [("Other", "http://127.0.0.1:9000/favicon.ico")], "no_effect", False),
            (False, False, 10, 10, [("Fetch", "http://127.0.0.1:9000/api/search")], "page_changed", True),
        ]
        for has_form, submit_fired, body_before, body_after, extra_net, expected_outcome, expected_changed in cases:
            net_rows: list[dict[str, str]] = [{"resource_type": "Document", "url": "http://127.0.0.1:9000/page"}]
            probe_calls = [0]
            tab = SimpleNamespace(tab_id="t1", chat_session_id="s1", cdp_session_id="c1", current_url="http://127.0.0.1:9000/page")

            class _FakeEngine:
                def call_cdp(self, *_args: object, **_kwargs: object) -> dict[str, object]:
                    return {}

                def get_network_requests(self, *_args: object, **_kwargs: object) -> list[dict[str, str]]:
                    return list(net_rows)

            adapter = EngineBrowserPageAdapter(_FakeEngine())  # type: ignore[arg-type]
            adapter._tab_for_session_page = lambda _s, _p, _t=tab: _t  # type: ignore[method-assign]
            adapter._resolve_ref_coords = lambda _t, _r: (10.0, 10.0)  # type: ignore[method-assign]
            adapter._disarm_submit_probe = lambda _t: None  # type: ignore[method-assign]

            def _probe(_t: object, _r: str, *, arm: bool) -> dict[str, object]:
                if arm:
                    return {
                        "url": "http://127.0.0.1:9000/page",
                        "title": "Test",
                        "time_origin": 1.0,
                        "body_len": body_before,
                        "body_hash": body_before,
                        "el_len": 0,
                        "el_hash": 0,
                        "multiline": False,
                        "has_form": has_form,
                        "submit_fired": False,
                        "default_prevented": False,
                    }
                probe_calls[0] += 1
                if probe_calls[0] == 1:
                    for rtype, url in extra_net:
                        net_rows.append({"resource_type": rtype, "url": url})
                return {
                    "url": "http://127.0.0.1:9000/page",
                    "title": "Test",
                    "time_origin": 1.0,
                    "body_len": body_after,
                    "body_hash": body_after,
                    "el_len": 1,
                    "el_hash": 1,
                    "multiline": False,
                    "has_form": has_form,
                    "submit_fired": submit_fired,
                    "default_prevented": submit_fired,
                }

            adapter._probe_submit_state = _probe  # type: ignore[method-assign]
            res = adapter.type_ref("s1", "t1", ref="e1", text="x", submit=True)
            self.assertEqual(res["outcome"], expected_outcome, (has_form, submit_fired, extra_net))
            self.assertEqual(res["changed"], expected_changed, (has_form, submit_fired, extra_net))
            self.assertFalse(res["submitted"])


class FormSubmitRealBrowserTests(unittest.TestCase):
    """End-to-end form submit tests against a local isolated HTTP server in headless Chromium."""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            discover_compatible_chromium(probe_pipe=True)
        except BrowserEngineError as exc:
            raise unittest.SkipTest(f"No compatible Chromium available: {exc.code}")
        cls.server, cls.base_url, cls.hits = _start_local_fixture_server()
        cls.tmpdir = tempfile.TemporaryDirectory(prefix="sd-bh-submit-")
        cls.engine = BrowserEngine(data_root=Path(cls.tmpdir.name), headless=True)
        cls.adapter = EngineBrowserPageAdapter(cls.engine)
        cls.sink = InMemoryNotificationSink()
        cls.service = P13BrowserService(engine=cls.adapter, notification_sink=cls.sink)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.engine.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmpdir.cleanup()

    def _open_page(self, sid: str, path: str) -> tuple[str, dict[str, object]]:
        self.hits.clear()
        self.engine.grant_localhost_exemption(sid, url=self.base_url)
        opened = self.service.dispatcher.call_tool(sid, "browser_open", {"url": f"{self.base_url}{path}"})
        self.assertFalse(opened["isError"], f"open failed: {opened}")
        return opened["structuredContent"]["page_id"], opened["structuredContent"]

    def _close_page(self, sid: str, pid: str) -> None:
        self.service.control(sid, action="handback")
        self.service.dispatcher.call_tool(sid, "browser_close", {"page_id": pid})
        self.service.close_session(sid)

    def test_plain_form_requires_confirmation_then_submits_once(self) -> None:
        sid = "e2e-plain"
        pid, _ = self._open_page(sid, "/plain")
        try:
            snap = self.service.dispatcher.call_tool(sid, "browser_snapshot", {"page_id": pid})
            ref = snap["structuredContent"]["elements"][0]["ref"]

            blocked = self.service.dispatcher.call_tool(
                sid,
                "browser_type",
                {"page_id": pid, "ref": ref, "text": "hello", "submit": True},
            )
            self.assertTrue(blocked["isError"])
            self.assertEqual(blocked["structuredContent"]["error"]["code"], "confirmation_required")
            self.assertEqual(self.hits.get("/done", 0), 0)

            self.service.control(sid, action="approve_submit", page_id=pid, ref=ref)
            ok = self.service.dispatcher.call_tool(
                sid,
                "browser_type",
                {"page_id": pid, "ref": ref, "text": "hello", "submit": True},
            )
            self.assertFalse(ok["isError"])
            sc = ok["structuredContent"]
            self.assertEqual(sc["outcome"], "navigated")
            self.assertTrue(sc["submitted"])
            self.assertTrue(sc["navigated"])
            self.assertIn("/done?q=hello", sc["url"])
            self.assertEqual(self.hits.get("/done", 0), 1)
        finally:
            self._close_page(sid, pid)

    def test_script_prevented_forms_report_truthful_outcome_without_retry(self) -> None:
        sid = "e2e-prevent-change"
        pid, _ = self._open_page(sid, "/prevented-change")
        try:
            snap = self.service.dispatcher.call_tool(sid, "browser_snapshot", {"page_id": pid})
            ref = snap["structuredContent"]["elements"][0]["ref"]
            self.service.control(sid, action="approve_submit", page_id=pid, ref=ref)
            res = self.service.dispatcher.call_tool(
                sid,
                "browser_type",
                {"page_id": pid, "ref": ref, "text": "abc", "submit": True},
            )
            self.assertFalse(res["isError"])
            sc = res["structuredContent"]
            self.assertFalse(sc["submitted"])
            self.assertFalse(sc["navigated"])
            self.assertTrue(sc["changed"])
            self.assertTrue(sc["default_prevented"])
            self.assertEqual(sc["outcome"], "page_changed")
            self.assertEqual(self.hits.get("/done", 0), 0)
            submits = self.service.dispatcher.call_tool(sid, "browser_evaluate", {"page_id": pid, "expression": "window.__submits"})
            self.assertEqual(submits["structuredContent"]["result"], 1)
        finally:
            self._close_page(sid, pid)

        sid2 = "e2e-prevent-silent"
        pid2, _ = self._open_page(sid2, "/prevented-silent")
        try:
            snap2 = self.service.dispatcher.call_tool(sid2, "browser_snapshot", {"page_id": pid2})
            ref2 = snap2["structuredContent"]["elements"][0]["ref"]
            self.service.control(sid2, action="approve_submit", page_id=pid2, ref=ref2)
            res2 = self.service.dispatcher.call_tool(
                sid2,
                "browser_type",
                {"page_id": pid2, "ref": ref2, "text": "abc", "submit": True},
            )
            self.assertFalse(res2["isError"])
            sc2 = res2["structuredContent"]
            self.assertFalse(sc2["submitted"])
            self.assertFalse(sc2["changed"])
            self.assertTrue(sc2["default_prevented"])
            self.assertEqual(sc2["outcome"], "no_effect")
            self.assertEqual(self.hits.get("/done", 0), 0)
            submits2 = self.service.dispatcher.call_tool(sid2, "browser_evaluate", {"page_id": pid2, "expression": "window.__submits"})
            self.assertEqual(submits2["structuredContent"]["result"], 1)
        finally:
            self._close_page(sid2, pid2)

    def test_multiline_textarea_and_contenteditable_insert_newline_without_submit(self) -> None:
        sid = "e2e-textarea"
        pid, _ = self._open_page(sid, "/multiline")
        try:
            snap = self.service.dispatcher.call_tool(sid, "browser_snapshot", {"page_id": pid})
            ref = snap["structuredContent"]["elements"][0]["ref"]
            r1 = self.service.dispatcher.call_tool(
                sid,
                "browser_type",
                {"page_id": pid, "ref": ref, "text": "line1", "submit": True},
            )
            self.assertFalse(r1["isError"])
            self.assertEqual(r1["structuredContent"]["outcome"], "newline_inserted")
            self.assertFalse(r1["structuredContent"]["submitted"])
            self.assertEqual(self.hits.get("/done", 0), 0)
            tab = self.adapter._tab_for_session_page(sid, pid)
            self.engine.call_cdp("Input.insertText", {"text": "line2"}, cdp_session_id=tab.cdp_session_id)
            val = self.service.dispatcher.call_tool(sid, "browser_evaluate", {"page_id": pid, "expression": "document.getElementById('ta').value"})
            self.assertEqual(val["structuredContent"]["result"], "line1 line2")
            raw_nl = self.service.dispatcher.call_tool(sid, "browser_evaluate", {"page_id": pid, "expression": "document.getElementById('ta').value.includes('\\n')"})
            self.assertTrue(raw_nl["structuredContent"]["result"])
        finally:
            self._close_page(sid, pid)

        sid2 = "e2e-ce"
        pid2, _ = self._open_page(sid2, "/contenteditable")
        try:
            snap2 = self.service.dispatcher.call_tool(sid2, "browser_snapshot", {"page_id": pid2})
            ref2 = snap2["structuredContent"]["elements"][0]["ref"]
            r2 = self.service.dispatcher.call_tool(
                sid2,
                "browser_type",
                {"page_id": pid2, "ref": ref2, "text": "ce1", "submit": True},
            )
            self.assertFalse(r2["isError"])
            self.assertEqual(r2["structuredContent"]["outcome"], "newline_inserted")
            self.assertFalse(r2["structuredContent"]["submitted"])
            self.assertEqual(self.hits.get("/done", 0), 0)
            tab2 = self.adapter._tab_for_session_page(sid2, pid2)
            self.engine.call_cdp("Input.insertText", {"text": "ce2"}, cdp_session_id=tab2.cdp_session_id)
            html = self.service.dispatcher.call_tool(sid2, "browser_evaluate", {"page_id": pid2, "expression": "document.getElementById('ce').innerHTML"})
            self.assertIn("ce2", html["structuredContent"]["result"])
            self.assertNotEqual(html["structuredContent"]["result"], "ce1ce2")
        finally:
            self._close_page(sid2, pid2)

    def test_no_button_forms_multi_input_no_effect_and_single_input_submits(self) -> None:
        sid = "e2e-nobtn-multi"
        pid, _ = self._open_page(sid, "/no-button")
        try:
            snap = self.service.dispatcher.call_tool(sid, "browser_snapshot", {"page_id": pid})
            ref = snap["structuredContent"]["elements"][0]["ref"]
            self.service.control(sid, action="approve_submit", page_id=pid, ref=ref)
            res = self.service.dispatcher.call_tool(
                sid,
                "browser_type",
                {"page_id": pid, "ref": ref, "text": "hello", "submit": True},
            )
            self.assertFalse(res["isError"])
            sc = res["structuredContent"]
            self.assertEqual(sc["outcome"], "no_effect")
            self.assertFalse(sc["submitted"])
            self.assertFalse(sc["changed"])
            self.assertEqual(self.hits.get("/done", 0), 0)
            self.assertIn("no navigation or visible page change", res["structuredContent"]["message"])
            self.assertIn("no navigation or visible page change", res["content"][0]["text"])
        finally:
            self._close_page(sid, pid)

        sid2 = "e2e-nobtn-single"
        pid2, _ = self._open_page(sid2, "/no-button-single")
        try:
            snap2 = self.service.dispatcher.call_tool(sid2, "browser_snapshot", {"page_id": pid2})
            ref2 = snap2["structuredContent"]["elements"][0]["ref"]
            self.service.control(sid2, action="approve_submit", page_id=pid2, ref=ref2)
            res2 = self.service.dispatcher.call_tool(
                sid2,
                "browser_type",
                {"page_id": pid2, "ref": ref2, "text": "solo", "submit": True},
            )
            self.assertFalse(res2["isError"])
            sc2 = res2["structuredContent"]
            self.assertEqual(sc2["outcome"], "navigated")
            self.assertTrue(sc2["submitted"])
            self.assertIn("/done?a=solo", sc2["url"])
            self.assertEqual(self.hits.get("/done", 0), 1)
        finally:
            self._close_page(sid2, pid2)

    def test_sensitive_pages_remain_blocked(self) -> None:
        for path, expected_reason in (
            ("/secret-field", "login"),
            ("/checkout", "payment"),
            ("/captcha", "captcha"),
        ):
            sid = f"e2e-sens-{expected_reason}"
            pid, opened = self._open_page(sid, path)
            try:
                self.assertTrue(opened["takeover_required"], f"{path} must trigger takeover")
                self.assertEqual(opened["reason"], expected_reason)
                res = self.service.dispatcher.call_tool(
                    sid,
                    "browser_type",
                    {"page_id": pid, "ref": "e1", "text": "nope", "submit": True},
                )
                self.assertTrue(res["isError"])
                self.assertEqual(res["structuredContent"]["error"]["code"], "user_takeover")
                self.assertEqual(self.hits.get("/done", 0), 0)
            finally:
                self._close_page(sid, pid)

    def test_localhost_exemption_real_button_click_and_control_handback_loop(self) -> None:
        sid = "e2e-exempt-click"
        proxy_token = "loop-test-token"
        transport = BrowserEngineCdpTransport(self.engine)
        # Use an isolated service so handback profile tainting does not disable browser_evaluate for sibling tests.
        local_sink = InMemoryNotificationSink()
        local_service = P13BrowserService(engine=self.adapter, notification_sink=local_sink)

        def _exemption_handler(
            *,
            session_id: str,
            action: str,
            url: str | None = None,
            host: str | None = None,
            port: int | None = None,
            protected_ports: tuple[int, ...] = (),
        ) -> dict[str, object]:
            if action == "grant":
                chost, cport, origin = self.engine.grant_localhost_exemption(
                    session_id,
                    url=url,
                    host=host,
                    port=port,
                    extra_protected_ports=protected_ports,
                )
                return {"ok": True, "action": "grant", "session_id": session_id, "host": chost, "port": cport, "origin": origin}
            if url is None and host is None and port is None:
                count = self.engine.revoke_session_exemptions(session_id)
                return {"ok": True, "action": "revoke", "session_id": session_id, "revoked_count": count}
            removed = self.engine.revoke_localhost_exemption(session_id, url=url, host=host, port=port)
            return {"ok": True, "action": "revoke", "session_id": session_id, "revoked": removed}

        p14 = BrowserHostP14Runtime(
            transport,
            data_dir=Path(self.tmpdir.name) / "p14-loop",
            proxy_token=proxy_token,
            navigate_handler=lambda s, act, u, w, h: transport.navigate_session(s, action=act, url=u, width=w, height=h),
            exemption_handler=_exemption_handler,
            security_policy=self.engine.policy,
        )
        server = _UnifiedServer(("127.0.0.1", 0), _make_handler(local_service, self.engine, p14, cdp_transport=transport), p14)
        port = int(server.server_address[1])
        st_thread = threading.Thread(target=server.serve_forever, daemon=True)
        st_thread.start()

        def _post(path: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                raw = json.dumps(payload).encode("utf-8")
                conn.request(
                    "POST",
                    path,
                    body=raw,
                    headers={
                        "Content-Type": "application/json",
                        "Content-Length": str(len(raw)),
                        "X-SoiaDeck-Proxy-Token": proxy_token,
                    },
                )
                resp = conn.getresponse()
                return resp.status, json.loads(resp.read().decode("utf-8"))
            finally:
                conn.close()

        pid = ""
        try:
            self.hits.clear()
            blocked_st, blocked_body = _post(
                f"/api/plugins/browser-host/sessions/{sid}/navigate",
                {"action": "goto", "url": f"{self.base_url}/click-loop"},
            )
            self.assertEqual(blocked_st, 403)
            self.assertEqual(blocked_body["code"], "browser.url_blocked")

            grant_st, grant_body = _post(
                f"/api/plugins/browser-host/sessions/{sid}/localhost-exemptions",
                {"action": "grant", "url": self.base_url},
            )
            self.assertEqual(grant_st, 200)
            self.assertEqual(grant_body["origin"], self.base_url)

            opened = local_service.dispatcher.call_tool(sid, "browser_open", {"url": f"{self.base_url}/click-loop"})
            self.assertFalse(opened["isError"], f"open failed: {opened}")
            pid = opened["structuredContent"]["page_id"]

            snap = local_service.dispatcher.call_tool(sid, "browser_snapshot", {"page_id": pid})
            self.assertFalse(snap["isError"])
            btn = next(el for el in snap["structuredContent"]["elements"] if el.get("role") == "button")
            clicked = local_service.dispatcher.call_tool(sid, "browser_click", {"page_id": pid, "ref": btn["ref"]})
            self.assertFalse(clicked["isError"], f"click failed: {clicked}")

            cnt = local_service.dispatcher.call_tool(
                sid,
                "browser_evaluate",
                {"page_id": pid, "expression": "document.getElementById('cnt').textContent"},
            )
            self.assertEqual(cnt["structuredContent"]["result"], "clicks:1")

            started = time.monotonic()
            takeover_res = local_service.dispatcher.call_tool(
                sid,
                "browser_request_human_takeover",
                {"page_id": pid, "reason": "manual_review"},
            )
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 2.0)
            self.assertFalse(takeover_res["isError"])
            self.assertEqual(takeover_res["structuredContent"]["status"], "awaiting_human")
            self.assertFalse(takeover_res["structuredContent"]["waited"])
            self.assertEqual(len(local_sink.active), 1)

            for tool_name, args in (
                ("browser_navigate", {"page_id": pid, "action": "reload"}),
                ("browser_close", {"page_id": pid}),
                ("browser_click", {"page_id": pid, "ref": btn["ref"]}),
            ):
                blocked = local_service.dispatcher.call_tool(sid, tool_name, args)
                self.assertTrue(blocked["isError"], f"{tool_name} must be blocked while awaiting_human")
                self.assertEqual(blocked["structuredContent"]["error"]["code"], "user_takeover")

            hb_st, hb_body = _post(
                f"/api/plugins/browser-host/sessions/{sid}/control",
                {"action": "handback", "note": "verified"},
            )
            self.assertEqual(hb_st, 200)
            self.assertEqual(hb_body["state"], "agent_active")
            self.assertEqual(len(local_sink.active), 0)

            nav_after = local_service.dispatcher.call_tool(
                sid,
                "browser_navigate",
                {"page_id": pid, "url": f"{self.base_url}/done"},
            )
            self.assertFalse(nav_after["isError"])
            close_after = local_service.dispatcher.call_tool(sid, "browser_close", {"page_id": pid})
            self.assertFalse(close_after["isError"])
            pid = ""

            rv_st, _ = _post(
                f"/api/plugins/browser-host/sessions/{sid}/localhost-exemptions",
                {"action": "revoke", "url": self.base_url},
            )
            self.assertEqual(rv_st, 200)
            denied_st, _ = _post(
                f"/api/plugins/browser-host/sessions/{sid}/navigate",
                {"action": "goto", "url": f"{self.base_url}/click-loop"},
            )
            self.assertEqual(denied_st, 403)
        finally:
            if pid:
                local_service.control(sid, action="handback")
                local_service.dispatcher.call_tool(sid, "browser_close", {"page_id": pid})
            local_service.close_session(sid)
            local_service.stop()
            server.shutdown()
            server.server_close()
            st_thread.join(timeout=2.0)
            p14.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
