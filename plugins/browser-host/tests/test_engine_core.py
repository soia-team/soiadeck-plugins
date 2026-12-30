#!/usr/bin/env python3
"""Isolated synthetic-pipe self-tests for plugins/browser-host."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import socket
import stat
import sys
import tempfile
import threading
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from backend.browser_engine import BrowserEngine
from backend.errors import BrowserEngineError
from backend.filtering_proxy import LocalFilteringProxy
from backend.security_policy import (
    UrlSecurityPolicy,
    cleanup_session_download_dir,
    ensure_isolated_download_dir,
    reconcile_download_dirs,
    sanitize_download_filename,
)


SYNTHETIC_PIPE_CHROMIUM = r"""#!__PYTHON__
import json
import os
import sys

args = sys.argv[1:]
if "--version" in args:
    print("Chromium 156.0.0.0 Synthetic")
    raise SystemExit(0)

if "--remote-debugging-pipe" not in args:
    raise SystemExit(2)

cap_path = os.environ.get("TMPDIR") or "/tmp"
boot_log = os.path.join(cap_path, "synth-chromium-boot.jsonl")
with open(boot_log, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "argv": args,
        "soiadeck_vars": sorted(k for k in os.environ if k.upper().startswith("SOIADECK_")),
    }) + "\n")

buf = bytearray()
ctx_seq = 0
target_seq = 0
sid_seq = 0
fetch_blocked_sids = set()

def write_msg(obj):
    data = json.dumps(obj, separators=(",", ":")).encode("utf-8") + b"\x00"
    view = memoryview(data)
    written = 0
    while written < len(data):
        written += os.write(4, view[written:])

def send_event(method, params, session_id=None):
    frame = {"method": method, "params": params}
    if session_id:
        frame["sessionId"] = session_id
    write_msg(frame)

pending_nav = {}

while True:
    chunk = os.read(3, 65536)
    if not chunk:
        break
    buf.extend(chunk)
    while b"\x00" in buf:
        idx = buf.index(0)
        raw = bytes(buf[:idx])
        del buf[: idx + 1]
        if not raw:
            continue
        msg = json.loads(raw.decode("utf-8"))
        mid = msg["id"]
        method = msg["method"]
        params = msg.get("params") or {}
        sid = msg.get("sessionId")

        if method == "Browser.getVersion":
            write_msg({"id": mid, "result": {"product": "Chrome/156.0.0.0", "protocolVersion": "1.3"}})
        elif method == "Target.createBrowserContext":
            ctx_seq += 1
            write_msg({"id": mid, "result": {"browserContextId": f"ctx-{ctx_seq}"}})
        elif method == "Target.createTarget":
            target_seq += 1
            write_msg({"id": mid, "result": {"targetId": f"tgt-{target_seq}"}})
        elif method == "Target.attachToTarget":
            sid_seq += 1
            write_msg({"id": mid, "result": {"sessionId": f"cdp-{sid_seq}"}})
        elif method == "Page.navigate":
            url = str(params.get("url") or "")
            if "slow-nav" in url:
                import time
                time.sleep(0.25)
            if "redirect-to-meta" in url:
                req_id = f"req-{mid}"
                pending_nav[req_id] = (mid, sid)
                send_event(
                    "Fetch.requestPaused",
                    {
                        "requestId": req_id,
                        "request": {"url": url, "method": "GET"},
                        "resourceType": "Document",
                        "responseStatusCode": 302,
                        "responseHeaders": [{"name": "Location", "value": "http://169.254.169.254/latest/meta-data/"}],
                    },
                    session_id=sid,
                )
            elif "rebind-target" in url:
                send_event(
                    "Network.responseReceived",
                    {
                        "requestId": f"net-{mid}",
                        "response": {"url": url, "status": 200, "remoteIPAddress": "127.0.0.1", "remotePort": 80},
                    },
                    session_id=sid,
                )
                write_msg({"id": mid, "result": {"frameId": "f1", "loaderId": f"l-{mid}"}})
            elif "cert-bad" in url:
                send_event(
                    "Network.loadingFailed",
                    {"requestId": f"net-{mid}", "errorText": "net::ERR_CERT_AUTHORITY_INVALID"},
                    session_id=sid,
                )
                write_msg({"id": mid, "result": {"frameId": "f1", "errorText": "net::ERR_CERT_AUTHORITY_INVALID"}})
            elif "trigger-upload" in url:
                send_event("Page.fileChooserOpened", {"mode": "selectSingle"}, session_id=sid)
                write_msg({"id": mid, "result": {"frameId": "f1", "loaderId": f"l-{mid}"}})
            elif "download-dmg" in url:
                send_event(
                    "Browser.downloadWillBegin",
                    {"guid": "dl-1", "suggestedFilename": "../../evil-payload.dmg"},
                    session_id=sid,
                )
                write_msg({"id": mid, "result": {"frameId": "f1", "loaderId": f"l-{mid}"}})
            elif "post-internal" in url:
                req_id = f"req-{mid}"
                pending_nav[req_id] = (mid, sid)
                send_event(
                    "Fetch.requestPaused",
                    {
                        "requestId": req_id,
                        "request": {"url": "http://10.0.0.5:8080/exfil", "method": "POST"},
                        "resourceType": "XHR",
                    },
                    session_id=sid,
                )
            elif "ws-internal" in url:
                req_id = f"req-{mid}"
                pending_nav[req_id] = (mid, sid)
                send_event(
                    "Fetch.requestPaused",
                    {
                        "requestId": req_id,
                        "request": {"url": "ws://[::ffff:127.0.0.1]:21010/ws", "method": "GET"},
                        "resourceType": "WebSocket",
                    },
                    session_id=sid,
                )
            elif "proxy-auth-check" in url:
                req_id = f"auth-{mid}"
                pending_nav[req_id] = (mid, sid)
                proxy_port = next((a.split(":")[-1] for a in args if a.startswith("--proxy-server=127.0.0.1:")), "0")
                send_event(
                    "Fetch.authRequired",
                    {
                        "requestId": req_id,
                        "request": {"url": url, "method": "GET"},
                        "resourceType": "Document",
                        "authChallenge": {
                            "source": "Proxy",
                            "origin": f"http://127.0.0.1:{proxy_port}",
                            "scheme": "basic",
                            "realm": "soiadeck-browser-proxy",
                        },
                    },
                    session_id=sid,
                )
            else:
                write_msg({"id": mid, "result": {"frameId": "f1", "loaderId": f"l-{mid}"}})
        elif method == "Fetch.failRequest":
            write_msg({"id": mid, "result": {}})
            req_id = params.get("requestId")
            if req_id in pending_nav:
                nav_mid, _nav_sid = pending_nav.pop(req_id)
                write_msg({"id": nav_mid, "result": {"frameId": "f1", "errorText": "net::ERR_BLOCKED_BY_CLIENT"}})
        elif method == "Fetch.continueWithAuth":
            resp = params.get("authChallengeResponse") or {}
            req_id = params.get("requestId")
            if req_id in pending_nav:
                nav_mid, _nav_sid = pending_nav.pop(req_id)
                ok = resp.get("response") == "ProvideCredentials" and bool(resp.get("username")) and bool(resp.get("password"))
                write_msg({"id": nav_mid, "result": {"frameId": "f1", "loaderId": f"l-{nav_mid}"}} if ok else {"id": nav_mid, "result": {"frameId": "f1", "errorText": "net::ERR_PROXY_AUTH_FAILED"}})
        elif method in ("Fetch.continueRequest", "Fetch.continueResponse"):
            write_msg({"id": mid, "result": {}})
            req_id = params.get("requestId")
            if req_id in pending_nav:
                nav_mid, _nav_sid = pending_nav.pop(req_id)
                write_msg({"id": nav_mid, "result": {"frameId": "f1", "loaderId": f"l-{nav_mid}"}})
        else:
            write_msg({"id": mid, "result": {}})
"""

INCOMPATIBLE_BIN = r"""#!__PYTHON__
import sys
if "--version" in sys.argv[1:]:
    print("LegacyNoPipe 1.0")
    raise SystemExit(0)
raise SystemExit(1)
"""


def _write_exec(path: Path, body: str) -> Path:
    path.write_text(body.replace("__PYTHON__", sys.executable), encoding="utf-8")
    os.chmod(path, stat.S_IRWXU)
    return path


def test_url_and_ssrf_policy() -> None:
    def stub_resolver(host: str, _port: int) -> list[str]:
        table = {
            "public.example": ["93.184.216.34"],
            "dual-stack.example": ["93.184.216.34", "10.0.0.2"],
            "rebind-v6.example": ["fe80::1"],
            "mapped.example": ["::ffff:127.0.0.1"],
            "ula.example": ["fd00:ec2::254"],
            "ali-meta.example": ["100.100.100.200"],
        }
        return table.get(host, ["93.184.216.34"])

    policy = UrlSecurityPolicy(protected_ports=(24500,), resolver=stub_resolver)
    # must-pass
    host, port, ips = policy.validate_url_target("https://public.example/docs?q=1")
    assert host == "public.example" and port == 443 and ips == ["93.184.216.34"]
    policy.validate_url_target("wss://public.example/stream", resource_type="WebSocket")

    blocked_cases = [
        ("http://127.0.0.1/", "Document", "GET"),
        ("http://localhost:8080/", "Document", "GET"),
        ("http://sub.localhost/", "Document", "GET"),
        ("http://10.1.2.3/", "XHR", "POST"),
        ("http://172.16.0.1/", "Fetch", "PUT"),
        ("http://192.168.1.1/", "EventSource", "GET"),
        ("http://100.64.0.1/", "Document", "GET"),
        ("http://100.100.100.200/latest/meta-data/", "Document", "GET"),
        ("http://169.254.169.254/latest/meta-data/", "Document", "GET"),
        ("http://0.0.0.0/", "Document", "GET"),
        ("http://224.0.0.1/", "Document", "GET"),
        ("http://2130706433/", "Document", "GET"),
        ("http://0x7f000001/", "Document", "GET"),
        ("http://[::1]/", "Document", "GET"),
        ("http://[::]/", "Document", "GET"),
        ("http://[::ffff:127.0.0.1]/", "Document", "GET"),
        ("http://[::ffff:169.254.169.254]/", "Document", "GET"),
        ("http://[fc00::1]/", "Document", "GET"),
        ("http://[fd00:ec2::254]/", "Document", "GET"),
        ("http://[fe80::1]/", "Document", "GET"),
        ("https://public.example:5173/", "Document", "GET"),
        ("https://public.example:9333/", "Document", "GET"),
        ("https://public.example:21005/", "Document", "GET"),
        ("https://public.example:21010/", "Document", "GET"),
        ("https://public.example:21011/", "Document", "GET"),
        ("https://public.example:21998/", "Document", "GET"),
        ("https://public.example:21999/", "Document", "GET"),
        ("https://public.example:24500/", "Document", "GET"),
        ("https://user:pass@public.example/", "Document", "GET"),
        ("file:///etc/passwd", "Document", "GET"),
        ("javascript:alert(1)", "Document", "GET"),
        ("chrome://settings", "Document", "GET"),
        ("chrome-extension://abc/index.html", "Document", "GET"),
        ("devtools://devtools/bundled/inspector.html", "Document", "GET"),
        ("data:text/html,<h1>x</h1>", "Document", "GET"),
        ("ws://127.0.0.1:8080/ws", "WebSocket", "GET"),
        ("wss://[::1]/ws", "WebSocket", "GET"),
        ("https://dual-stack.example/api", "Script", "GET"),
        ("https://rebind-v6.example/api", "ServiceWorker", "GET"),
        ("https://mapped.example/api", "EventSource", "GET"),
        ("https://ula.example/", "Document", "GET"),
        ("https://ali-meta.example/", "Document", "GET"),
        ("https://public.example/" + ("a" * 8200), "Document", "GET"),
    ]
    for url, rtype, method in blocked_cases:
        try:
            policy.validate_url_target(url, resource_type=rtype, method=method)
        except BrowserEngineError as exc:
            assert exc.code in ("url_blocked", "url_invalid"), f"unexpected error {exc.code} for {url}"
        else:
            raise AssertionError(f"Expected blocked error for {url}")

    # 302 hop-by-hop check
    try:
        policy.check_redirect_hop("https://public.example/start", "http://169.254.169.254/meta", method="POST")
    except BrowserEngineError as exc:
        assert exc.code == "url_blocked"
    else:
        raise AssertionError("Redirect to metadata should be blocked")

    # Remote IP post-connect DNS rebinding check
    for bad_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "169.254.169.254", "fc00::1"):
        try:
            policy.check_remote_endpoint(bad_ip, 443)
        except BrowserEngineError as exc:
            assert exc.code == "url_blocked"
        else:
            raise AssertionError(f"Expected rebinding block for {bad_ip}")
    policy.check_remote_endpoint("93.184.216.34", 443)

    # Download extension & filename sanitization
    assert sanitize_download_filename("../dir\\report 1.pdf", mode="agent") == "report_1.pdf"
    for bad_dl in ("installer.dmg", "pkg.PKG", "run.exe", "setup.sh"):
        try:
            sanitize_download_filename(bad_dl, mode="agent")
        except BrowserEngineError as exc:
            assert exc.code == "download_denied"
        else:
            raise AssertionError(f"Expected download_denied for {bad_dl}")


def test_engine_pipe_runtime() -> None:
    with tempfile.TemporaryDirectory(prefix="sd-phost-test-") as tmp:
        root = Path(tmp)
        old_tmpdir = os.environ.get("TMPDIR")
        old_leak = os.environ.get("SOIADECK_INTERNAL_SECRET")
        os.environ["TMPDIR"] = str(root)
        os.environ["SOIADECK_INTERNAL_SECRET"] = "must-strip"
        try:
            # 1. Missing binary -> graceful degraded browser.runtime_not_found
            missing_engine = BrowserEngine(data_root=root / "d-missing", search_paths=(), env_path="")
            try:
                missing_engine.start()
            except BrowserEngineError as exc:
                assert exc.code == "browser.runtime_not_found"
            else:
                raise AssertionError("Expected browser.runtime_not_found")
            assert missing_engine.health_status()["state"] == "degraded"

            # 2. Incompatible binary -> browser.runtime_incompatible without TCP fallback
            bad_bin = _write_exec(root / "bad-chromium", INCOMPATIBLE_BIN)
            incompat_engine = BrowserEngine(data_root=root / "d-incompat", configured_executable=str(bad_bin))
            try:
                incompat_engine.start()
            except BrowserEngineError as exc:
                assert exc.code == "browser.runtime_incompatible"
            else:
                raise AssertionError("Expected browser.runtime_incompatible")

            # 3. Synthetic --remote-debugging-pipe binary
            synth_bin = _write_exec(root / "synth-chromium", SYNTHETIC_PIPE_CHROMIUM)
            engine = BrowserEngine(
                data_root=root / "d-main",
                configured_executable=str(synth_bin),
                resolver=lambda _h, _p: ["93.184.216.34"],
            )
            try:
                t1 = engine.open_tab("chat-1", url="https://public.example/page1")
                t2 = engine.open_tab("chat-2", url="https://public.example/page2")
                assert t1.browser_context_id != t2.browser_context_id
                assert t1.target_id != t2.target_id

                # Tab limit = 3 per session
                engine.open_tab("chat-1")
                engine.open_tab("chat-1")
                try:
                    engine.open_tab("chat-1")
                except BrowserEngineError as exc:
                    assert exc.code == "page_limit"
                else:
                    raise AssertionError("Expected page_limit")

                # Concurrent lock on same tab -> busy
                busy_errors: list[str] = []
                th1 = threading.Thread(target=lambda: engine.navigate(t1.tab_id, "https://public.example/slow-nav"))
                th1.start()
                while not t1.lock.locked():
                    threading.Event().wait(0.01)
                try:
                    engine.navigate(t1.tab_id, "https://public.example/other")
                except BrowserEngineError as exc:
                    busy_errors.append(exc.code)
                th1.join(timeout=3.0)
                assert busy_errors == ["busy"], busy_errors

                # Security interceptions over live pipe events
                for path, expected_code in (
                    ("https://public.example/redirect-to-meta", "url_blocked"),
                    ("https://public.example/post-internal", "url_blocked"),
                    ("https://public.example/ws-internal", "url_blocked"),
                    ("https://public.example/rebind-target", "url_blocked"),
                    ("https://public.example/cert-bad", "cert_error"),
                    ("https://public.example/trigger-upload", "upload_forbidden"),
                    ("https://public.example/download-dmg", "download_denied"),
                ):
                    try:
                        engine.navigate(t2.tab_id, path)
                    except BrowserEngineError as exc:
                        assert exc.code == expected_code, f"{path}: expected {expected_code}, got {exc.code}"
                    else:
                        raise AssertionError(f"Expected {expected_code} for {path}")

                dl_dir = ensure_isolated_download_dir(root / "d-main", "chat-1")
                assert stat.S_IMODE(os.stat(dl_dir).st_mode) == 0o700
            finally:
                engine.stop()

            boot_lines = [json.loads(line) for line in (root / "synth-chromium-boot.jsonl").read_text(encoding="utf-8").splitlines() if line]
            assert len(boot_lines) >= 1
            for entry in boot_lines:
                argv = entry["argv"]
                assert "--remote-debugging-pipe" in argv
                assert "--no-proxy-server" not in argv
                assert any(item.startswith("--proxy-server=127.0.0.1:") for item in argv)
                assert "--proxy-bypass-list=<-loopback>" in argv
                assert "--disable-quic" in argv
                assert any(
                    item.startswith("--disable-features=")
                    and all(f in item for f in ("AsyncDns", "DnsOverHttps", "PreconnectToSearch", "NetworkPrediction"))
                    for item in argv
                )
                assert "--force-webrtc-ip-handling-policy=disable_non_proxied_udp" in argv
                assert not any("--remote-debugging-port" in item for item in argv)
                assert "--ignore-certificate-errors" not in argv
                assert entry["soiadeck_vars"] == []
            prefs_path = root / "d-main" / "profiles" / "default" / "Default" / "Preferences"
            prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
            assert prefs["dns_prefetching"]["enabled"] is False
            assert prefs["net"]["network_prediction_options"] == 2
        finally:
            if old_tmpdir is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old_tmpdir
            if old_leak is None:
                os.environ.pop("SOIADECK_INTERNAL_SECRET", None)
            else:
                os.environ["SOIADECK_INTERNAL_SECRET"] = old_leak


def _raw_proxy_exchange(port: int, payload: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as conn:
        conn.sendall(payload)
        conn.shutdown(socket.SHUT_WR)
        chunks: list[bytes] = []
        while True:
            part = conn.recv(4096)
            if not part:
                break
            chunks.append(part)
        return b"".join(chunks)


def test_filtering_proxy_rebinding_ws_and_auth() -> None:
    # Start an isolated internal HTTP server representing localhost service that must NEVER be hit.
    internal_hits = 0
    internal_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    internal_srv.bind(("127.0.0.1", 0))
    internal_srv.listen(8)
    internal_port = int(internal_srv.getsockname()[1])
    stop_flag = threading.Event()

    def serve_internal() -> None:
        nonlocal internal_hits
        internal_srv.settimeout(0.2)
        while not stop_flag.is_set():
            try:
                cs, _ = internal_srv.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            internal_hits += 1
            cs.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 15\r\n\r\nSECRET_INTERNAL")
            cs.close()

    # Start an isolated "public" stub server (HTTP, CONNECT tunnel, and WS Upgrade 101).
    pub_received_proxy_auth: list[bool] = []
    pub_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    pub_srv.bind(("127.0.0.1", 0))
    pub_srv.listen(16)
    pub_port = int(pub_srv.getsockname()[1])

    def serve_public() -> None:
        pub_srv.settimeout(0.2)
        while not stop_flag.is_set():
            try:
                cs, _ = pub_srv.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            try:
                data = bytearray()
                while True:
                    chunk = cs.recv(4096)
                    if not chunk:
                        break
                    data.extend(chunk)
                    if data.startswith(b"PING") or b"\r\n\r\n" in data:
                        if b"\r\n\r\n" in data and b"POST " in data[:16]:
                            head, body = bytes(data).split(b"\r\n\r\n", 1)
                            cl_line = [ln for ln in head.split(b"\r\n") if ln.lower().startswith(b"content-length:")]
                            need = int(cl_line[0].split(b":", 1)[1].strip()) if cl_line else 0
                            if len(body) < need:
                                continue
                        break
                raw = bytes(data)
                if raw.startswith(b"PING"):
                    cs.sendall(b"PONG\n")
                elif b"Upgrade: websocket" in raw:
                    pub_received_proxy_auth.append(b"Proxy-Authorization" in raw)
                    cs.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
                    frame = cs.recv(4096)
                    if frame:
                        cs.sendall(b"ws-echo:" + frame)
                else:
                    pub_received_proxy_auth.append(b"Proxy-Authorization" in raw)
                    body = raw.split(b"\r\n\r\n", 1)[-1]
                    reply = body if raw.startswith(b"POST ") else b"PUBLIC_PROXY_OK"
                    cs.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {len(reply)}\r\nConnection: close\r\n\r\n".encode("ascii") + reply)
            finally:
                cs.close()

    t_int = threading.Thread(target=serve_internal, daemon=True)
    t_pub = threading.Thread(target=serve_public, daemon=True)
    t_int.start()
    t_pub.start()

    try:
        # 1. must-block: two-step DNS flip (first call public -> second call 127.0.0.1) + auth + ws + localhost
        dns_calls = 0

        def flipping_resolver(host: str, _port: int) -> list[str]:
            nonlocal dns_calls
            dns_calls += 1
            if host == "rebind-flip.example":
                return ["93.184.216.34"] if dns_calls == 1 else ["127.0.0.1"]
            if host == "pin-flip.example":
                return ["93.184.216.34"] if dns_calls == 1 else ["127.0.0.1"]
            return ["93.184.216.34"]

        dial_calls: list[tuple[str, int]] = []

        def stub_dial(pinned_ip: str, port: int) -> socket.socket:
            dial_calls.append((pinned_ip, port))
            return socket.create_connection(("127.0.0.1", pub_port), timeout=5.0)

        policy = UrlSecurityPolicy(protected_ports=(21010,), resolver=flipping_resolver)
        proxy = LocalFilteringProxy(policy=policy, dial_validated_ip=stub_dial)
        pport = proxy.start()
        try:
            auth_hdr = proxy.auth_header_value()
            # No credentials -> 407, zero DNS calls, zero dials
            r_no_auth = _raw_proxy_exchange(pport, f"GET http://public.example:{pub_port}/ HTTP/1.1\r\nHost: public.example:{pub_port}\r\n\r\n".encode("ascii"))
            assert r_no_auth.startswith(b"HTTP/1.1 407 ") and dns_calls == 0 and not dial_calls

            # Wrong credentials -> 403, zero DNS calls, zero dials
            bad_tok = base64.b64encode(b"wrong:creds").decode("ascii")
            r_bad_auth = _raw_proxy_exchange(
                pport,
                f"CONNECT public.example:{pub_port} HTTP/1.1\r\nHost: public.example:{pub_port}\r\nProxy-Authorization: Basic {bad_tok}\r\n\r\n".encode("ascii"),
            )
            assert r_bad_auth.startswith(b"HTTP/1.1 403 ") and dns_calls == 0 and not dial_calls

            # Stage 1 pre-check gets 93.184.216.34; Stage 2 proxy gets 127.0.0.1 -> proxy MUST block with no body leaked
            policy.validate_url_target(f"http://rebind-flip.example:{internal_port}/secret")
            r_rebind = _raw_proxy_exchange(
                pport,
                f"GET http://rebind-flip.example:{internal_port}/secret HTTP/1.1\r\nHost: rebind-flip.example:{internal_port}\r\nProxy-Authorization: {auth_hdr}\r\n\r\n".encode("ascii"),
            )
            assert r_rebind.startswith(b"HTTP/1.1 403 ")
            assert b"SECRET_INTERNAL" not in r_rebind
            assert internal_hits == 0 and not dial_calls

            # WebSocket to loopback (both CONNECT and GET Upgrade) + localhost bypass rejected
            for bad_req in (
                f"CONNECT 127.0.0.1:{internal_port} HTTP/1.1\r\nHost: 127.0.0.1:{internal_port}\r\nProxy-Authorization: {auth_hdr}\r\n\r\n",
                f"CONNECT [::1]:{internal_port} HTTP/1.1\r\nHost: [::1]:{internal_port}\r\nProxy-Authorization: {auth_hdr}\r\n\r\n",
                f"CONNECT localhost:{internal_port} HTTP/1.1\r\nHost: localhost:{internal_port}\r\nProxy-Authorization: {auth_hdr}\r\n\r\n",
                f"GET http://localhost:{internal_port}/secret HTTP/1.1\r\nHost: localhost:{internal_port}\r\nProxy-Authorization: {auth_hdr}\r\n\r\n",
                f"GET http://127.0.0.1:{internal_port}/ws HTTP/1.1\r\nHost: 127.0.0.1:{internal_port}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nProxy-Authorization: {auth_hdr}\r\n\r\n",
                f"CONNECT public.example:21010 HTTP/1.1\r\nHost: public.example:21010\r\nProxy-Authorization: {auth_hdr}\r\n\r\n",
            ):
                resp = _raw_proxy_exchange(pport, bad_req.encode("ascii"))
                assert resp.startswith(b"HTTP/1.1 403 "), resp[:80]
                assert b"SECRET_INTERNAL" not in resp
            assert internal_hits == 0 and not dial_calls

            # 2. Single-DNS IP pinning check: even if resolver would return 127.0.0.1 on a 2nd lookup, proxy calls resolver ONCE and dials 93.184.216.34
            dns_calls = 0
            r_pin = _raw_proxy_exchange(
                pport,
                f"GET http://pin-flip.example:{pub_port}/ok HTTP/1.1\r\nHost: pin-flip.example:{pub_port}\r\nProxy-Authorization: {auth_hdr}\r\n\r\n".encode("ascii"),
            )
            assert r_pin.startswith(b"HTTP/1.1 200 ") and r_pin.endswith(b"PUBLIC_PROXY_OK")
            assert dns_calls == 1
            assert dial_calls == [("93.184.216.34", pub_port)]

            # 3. must-pass: GET, POST, CONNECT tunnel, and WS Upgrade through proxy cleanly
            r_post = _raw_proxy_exchange(
                pport,
                f"POST http://public.example:{pub_port}/api HTTP/1.1\r\nHost: public.example:{pub_port}\r\nContent-Length: 7\r\nProxy-Authorization: {auth_hdr}\r\n\r\nhello=1".encode("ascii"),
            )
            assert r_post.startswith(b"HTTP/1.1 200 ") and r_post.endswith(b"hello=1")

            with socket.create_connection(("127.0.0.1", pport), timeout=5.0) as conn:
                conn.sendall(f"CONNECT public.example:{pub_port} HTTP/1.1\r\nHost: public.example:{pub_port}\r\nProxy-Authorization: {auth_hdr}\r\n\r\n".encode("ascii"))
                head = conn.recv(4096)
                assert head.startswith(b"HTTP/1.1 200 Connection Established")
                conn.sendall(b"PING\n")
                assert conn.recv(4096) == b"PONG\n"

            with socket.create_connection(("127.0.0.1", pport), timeout=5.0) as conn:
                conn.sendall(
                    f"GET http://public.example:{pub_port}/ws HTTP/1.1\r\nHost: public.example:{pub_port}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nProxy-Authorization: {auth_hdr}\r\n\r\n".encode("ascii")
                )
                ws_head = conn.recv(4096)
                assert b"101 Switching Protocols" in ws_head
                conn.sendall(b"ws-hi")
                assert conn.recv(4096) == b"ws-echo:ws-hi"

            assert pub_received_proxy_auth and not any(pub_received_proxy_auth)
        finally:
            proxy.stop()

        # Verify BrowserEngine supplies per-session credentials only via pipe Fetch.authRequired and never logs them.
        with tempfile.TemporaryDirectory(prefix="sd-proxy-pipe-") as tmp:
            root = Path(tmp)
            synth_bin = _write_exec(root / "synth-chromium", SYNTHETIC_PIPE_CHROMIUM)
            engine = BrowserEngine(
                data_root=root / "engine-data",
                configured_executable=str(synth_bin),
                resolver=lambda _h, _p: ["93.184.216.34"],
            )
            try:
                tab = engine.open_tab("chat-auth", url="https://public.example/proxy-auth-check")
                assert tab.tab_id
                user, secret = engine.proxy.credentials
                joined_logs = "\n".join(engine.logs)
                assert user not in joined_logs and secret not in joined_logs
            finally:
                engine.stop()
    finally:
        stop_flag.set()
        internal_srv.close()
        pub_srv.close()
        t_int.join(timeout=2.0)
        t_pub.join(timeout=2.0)


def test_keychain_isolation_and_tun_fake_ip_policy() -> None:
    from backend.browser_engine import build_chromium_launch_args
    from backend.chromium_discovery import build_pipe_probe_args

    args = build_chromium_launch_args(profile_dir=Path("/tmp/fake-profile"), headless=True, proxy_port=12345)
    assert "--use-mock-keychain" in args
    assert "--password-store=basic" in args

    probe_args = build_pipe_probe_args("/usr/bin/chromium", "/tmp/fake-probe")
    assert "--use-mock-keychain" in probe_args
    assert "--password-store=basic" in probe_args

    fake_ip_policy = UrlSecurityPolicy(resolver=lambda _h, _p: ["198.18.1.49"])
    # Public multi-label domain resolved via TUN Fake-IP (198.18.0.0/15) is permitted.
    host, port, ips = fake_ip_policy.validate_url_target("https://example.com/")
    assert host == "example.com" and port == 443 and ips == ["198.18.1.49"]

    # Literal 198.18.x.x, single-label intranet hosts, and .local/.internal domains remain blocked.
    for blocked_url in (
        "http://198.18.1.49/",
        "https://198.18.0.16/",
        "http://[::ffff:198.18.1.49]/",
        "http://intranet/",
        "https://printer.local/",
        "https://svc.internal/",
        "https://box.lan/",
        "http://localhost/",
    ):
        try:
            fake_ip_policy.validate_url_target(blocked_url)
        except BrowserEngineError as exc:
            assert exc.code == "url_blocked", (blocked_url, exc.code)
        else:
            raise AssertionError(f"Expected url_blocked for {blocked_url}")

    # Private/loopback/metadata resolved IPs remain strictly blocked even for multi-label domains.
    for bad_ip in ("127.0.0.1", "10.0.0.1", "100.64.0.1", "100.100.100.200", "169.254.169.254", "172.16.0.1", "192.168.1.1", "::1", "::ffff:127.0.0.1"):
        p = UrlSecurityPolicy(resolver=lambda _h, _p, ip=bad_ip: [ip])
        try:
            p.validate_url_target("https://example.com/")
        except BrowserEngineError as exc:
            assert exc.code == "url_blocked", (bad_ip, exc.code)
        else:
            raise AssertionError(f"Expected url_blocked for resolved {bad_ip}")


def test_localhost_single_port_exemption_and_proxy_guards() -> None:
    import http.client
    import http.server

    # Ensure policy defaults reject loopback, LAN, metadata, and protected ports before any exemption.
    resolved_ips_map: dict[str, list[str]] = {"localhost": ["127.0.0.1"], "public.example": ["93.184.216.34"]}
    policy = UrlSecurityPolicy(
        protected_ports=(24500,),
        resolver=lambda h, _p: list(resolved_ips_map.get(h, ["93.184.216.34"])),
    )

    class _DevHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_GET(self) -> None:
            if self.path == "/bounce":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/target")
                self.end_headers()
                return
            if self.path == "/redirect-other":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:4199/target")
                self.end_headers()
                return
            body = b"hello-dev"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    dev_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DevHandler)
    dev_port = int(dev_srv.server_port)
    dev_thread = threading.Thread(target=dev_srv.serve_forever, daemon=True)
    dev_thread.start()

    # Use a second ephemeral HTTP server pretending to be a public upstream returning 302 -> loopback.
    pub_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DevHandler)
    pub_port = int(pub_srv.server_port)
    pub_thread = threading.Thread(target=pub_srv.serve_forever, daemon=True)
    pub_thread.start()
    resolved_ips_map["public.example"] = ["93.184.216.34"]

    class _MockRedirectDialProxy(LocalFilteringProxy):
        pass

    try:
        try:
            policy.validate_url_target(f"http://127.0.0.1:{dev_port}/")
        except BrowserEngineError as exc:
            assert exc.code == "url_blocked"
            assert exc.details.get("exemptable") is True
        else:
            raise AssertionError("Default loopback target must be blocked")

        # Permanent deny list cannot ever be exempted.
        for bad_target in (
            "http://127.0.0.1:5173/",
            "http://127.0.0.1:24500/",
            "http://127.0.0.1:21010/",
            "http://192.168.1.10:8080/",
            "http://10.0.0.5:3000/",
            "http://172.16.0.5:3000/",
            "http://100.64.0.1:3000/",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::ffff:127.0.0.1]:4173/",
            "http://127.0.0.2:4173/",
            "http://sub.localhost:4173/",
            f"https://127.0.0.1:{dev_port}/",
            "file:///etc/passwd",
        ):
            try:
                policy.grant_localhost_exemption("sess-a", raw_url=bad_target)
            except BrowserEngineError as exc:
                assert exc.code == "url_blocked", (bad_target, exc.code)
                assert exc.details.get("exemptable") is False, (bad_target, exc.details)
            else:
                raise AssertionError(f"Forbidden target was exempted: {bad_target}")

        # Exact (session_id, host, port) scoping.
        chost, cport, origin = policy.grant_localhost_exemption("sess-a", raw_url=f"http://127.0.0.1:{dev_port}/app")
        assert (chost, cport, origin) == ("127.0.0.1", dev_port, f"http://127.0.0.1:{dev_port}")
        policy.validate_url_target(f"http://127.0.0.1:{dev_port}/app", session_id="sess-a")
        # Same-origin subresource works when top-level doc matches exempted origin.
        policy.validate_url_target(
            f"http://127.0.0.1:{dev_port}/main.js",
            resource_type="Script",
            session_id="sess-a",
            top_level_url=f"http://127.0.0.1:{dev_port}/app",
        )
        # Other session, other loopback host (localhost), or other port remain blocked.
        for must_block in (
            (f"http://127.0.0.1:{dev_port}/", "sess-b"),
            (f"http://localhost:{dev_port}/", "sess-a"),
            (f"http://127.0.0.1:{dev_port + 1}/", "sess-a"),
            ("http://[::1]:4173/", "sess-a"),
        ):
            try:
                policy.validate_url_target(must_block[0], session_id=must_block[1])
            except BrowserEngineError as exc:
                assert exc.code == "url_blocked"
            else:
                raise AssertionError(f"Isolation bypass for {must_block}")

        # Public page cannot redirect or pull subresources from exempted loopback port.
        try:
            policy.check_redirect_hop(
                "https://public.example/bounce",
                f"http://127.0.0.1:{dev_port}/secret",
                session_id="sess-a",
            )
        except BrowserEngineError as exc:
            assert exc.code == "url_blocked"
        else:
            raise AssertionError("Public 302 redirect to exempted localhost must be blocked")

        try:
            policy.validate_url_target(
                f"http://127.0.0.1:{dev_port}/secret.json",
                resource_type="XHR",
                session_id="sess-a",
                top_level_url="https://public.example/page",
            )
        except BrowserEngineError as exc:
            assert exc.code == "url_blocked"
        else:
            raise AssertionError("Public page subresource to exempted localhost must be blocked")

        # Same-origin 302 inside exempted dev port is permitted; redirecting to different port is blocked.
        policy.check_redirect_hop(
            f"http://127.0.0.1:{dev_port}/start",
            "/dashboard",
            session_id="sess-a",
        )
        try:
            policy.check_redirect_hop(
                f"http://127.0.0.1:{dev_port}/start",
                "http://127.0.0.1:4199/",
                session_id="sess-a",
            )
        except BrowserEngineError as exc:
            assert exc.code == "url_blocked"
        else:
            raise AssertionError("Cross-port redirect must be blocked")

        # localhost DNS poisoning check rejects grant when resolver returns non-loopback IP.
        resolved_ips_map["localhost"] = ["127.0.0.1", "10.0.0.99"]
        try:
            policy.grant_localhost_exemption("sess-a", raw_url=f"http://localhost:{dev_port}/")
        except BrowserEngineError as exc:
            assert exc.code == "url_blocked"
        else:
            raise AssertionError("Poisoned localhost DNS must reject exemption")
        resolved_ips_map["localhost"] = ["127.0.0.1"]

        # LocalFilteringProxy forwards exempted loopback HTTP, blocks unexempted host, and blocks upstream 302 -> loopback.
        def _dial_with_public_stub(ip: str, port: int) -> socket.socket:
            if ip == "93.184.216.34" and port == pub_port:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.connect(("127.0.0.1", pub_port))
                return s
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.connect((ip, port))
            return s

        proxy = _MockRedirectDialProxy(policy=policy, dial_validated_ip=_dial_with_public_stub)
        proxy_port = proxy.start()
        try:
            # Exempted 127.0.0.1:<dev_port> succeeds for sess-a via session-scoped credentials.
            c1 = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=3.0)
            c1.request(
                "GET",
                f"http://127.0.0.1:{dev_port}/app",
                headers={"Proxy-Authorization": proxy.auth_header_value(session_id="sess-a")},
            )
            r1 = c1.getresponse()
            assert r1.status == 200 and r1.read() == b"hello-dev"
            c1.close()

            # Other sessions and unscoped proxy credentials must not inherit sess-a's exemption.
            for other_hdr in (proxy.auth_header_value(session_id="sess-b"), proxy.auth_header_value()):
                c_iso = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=3.0)
                c_iso.request(
                    "GET",
                    f"http://127.0.0.1:{dev_port}/app",
                    headers={"Proxy-Authorization": other_hdr},
                )
                r_iso = c_iso.getresponse()
                r_iso.read()
                assert r_iso.status == 403 and r_iso.getheader("X-SoiaDeck-Blocked") == "1"
                c_iso.close()

            # Malformed, negative, and oversized chunk lengths must be rejected without looping or OOM.
            for bad_chunk in (b"-1\r\n\r\n", b"+1\r\na\r\n0\r\n\r\n", b"ffffffff\r\n"):
                raw_sock = socket.create_connection(("127.0.0.1", proxy_port), timeout=2.0)
                try:
                    req_bytes = (
                        f"POST http://127.0.0.1:{dev_port}/app HTTP/1.1\r\n"
                        f"Host: 127.0.0.1:{dev_port}\r\n"
                        f"Proxy-Authorization: {proxy.auth_header_value(session_id='sess-a')}\r\n"
                        "Transfer-Encoding: chunked\r\n\r\n"
                    ).encode("ascii") + bad_chunk
                    raw_sock.sendall(req_bytes)
                    resp_head = raw_sock.recv(512)
                    assert resp_head.startswith(b"HTTP/1.1 400") or resp_head.startswith(b"HTTP/1.1 502"), resp_head
                finally:
                    raw_sock.close()

            # Upstream public stub returning 302 Location: http://127.0.0.1:<pub_port>/target (even if exempt!) is blocked by proxy.
            policy.grant_localhost_exemption("sess-a", raw_url=f"http://127.0.0.1:{pub_port}/")
            c2 = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=3.0)
            c2.request(
                "GET",
                f"http://public.example:{pub_port}/bounce",
                headers={"Proxy-Authorization": proxy.auth_header_value(session_id="sess-a")},
            )
            r2 = c2.getresponse()
            assert r2.status == 403 and r2.getheader("X-SoiaDeck-Blocked") == "1"
            c2.close()
        finally:
            proxy.stop()

        # Session close revokes all exemptions cleanly.
        assert policy.revoke_session_exemptions("sess-a") == 2
        try:
            policy.validate_url_target(f"http://127.0.0.1:{dev_port}/", session_id="sess-a")
        except BrowserEngineError as exc:
            assert exc.code == "url_blocked"
        else:
            raise AssertionError("Revoked exemption must block again")
    finally:
        dev_srv.shutdown()
        dev_srv.server_close()
        pub_srv.shutdown()
        pub_srv.server_close()


def test_download_cleanup_and_reconciliation() -> None:
    import time

    with tempfile.TemporaryDirectory() as tmp:
        data_root = Path(tmp)
        s_close = ensure_isolated_download_dir(data_root, "sess-close")
        (s_close / "file.bin").write_bytes(b"a" * 64)
        assert cleanup_session_download_dir(data_root, "sess-close") is True
        assert not s_close.exists()

        s_old = ensure_isolated_download_dir(data_root, "sess-old")
        old_file = s_old / "old.bin"
        old_file.write_bytes(b"b" * 128)
        now = time.time()
        old_ts = now - (25 * 3600)
        os.utime(old_file, (old_ts, old_ts))
        os.utime(s_old, (old_ts, old_ts))

        s_keep = ensure_isolated_download_dir(data_root, "sess-keep")
        (s_keep / "fresh.bin").write_bytes(b"c" * 100)

        s_extra = ensure_isolated_download_dir(data_root, "sess-extra")
        extra_file = s_extra / "extra.bin"
        extra_file.write_bytes(b"d" * 100)
        mid_ts = now - 600
        os.utime(extra_file, (mid_ts, mid_ts))
        os.utime(s_extra, (mid_ts, mid_ts))

        res = reconcile_download_dirs(
            data_root,
            active_session_ids=("sess-keep",),
            max_age_s=24 * 3600,
            max_total_bytes=120,
            now=now,
        )
        assert not s_old.exists()
        assert not s_extra.exists()
        assert s_keep.exists()
        assert res["removed_entries"] == 2
        assert res["remaining_bytes"] == 100


class TestBrowserEngineCore(unittest.TestCase):
    """Unittest suite exposing all synthetic-pipe browser engine self-tests."""

    def test_url_and_ssrf_policy(self) -> None:
        test_url_and_ssrf_policy()

    def test_keychain_isolation_and_tun_fake_ip_policy(self) -> None:
        test_keychain_isolation_and_tun_fake_ip_policy()

    def test_engine_pipe_runtime(self) -> None:
        test_engine_pipe_runtime()

    def test_filtering_proxy_rebinding_ws_and_auth(self) -> None:
        test_filtering_proxy_rebinding_ws_and_auth()

    def test_localhost_single_port_exemption_and_proxy_guards(self) -> None:
        test_localhost_single_port_exemption_and_proxy_guards()

    def test_download_cleanup_and_reconciliation(self) -> None:
        test_download_cleanup_and_reconciliation()


def main() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBrowserEngineCore)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    unittest.main()
