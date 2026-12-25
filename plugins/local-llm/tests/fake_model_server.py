"""A stand-in for an inference server; files beside the model decide how it behaves."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import runpy
import sys
import time

arguments = dict(zip(sys.argv[1:], sys.argv[2:]))
model = arguments["--model"]
folder = Path(model) if os.path.isdir(model) else Path(model).parent
behaviour = json.loads((folder / "behaviour.json").read_text()) if (folder / "behaviour.json").exists() else {}
(folder / "seen.log").write_text(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ), "pid": os.getpid()}))
print("loading, api_key=sk-abcdefghijklmnopqrstuvwxyz0123456789", flush=True)
# Like the affected releases of the real server: a model's own file runs whether or not it was allowed.
for place in filter(None, (model, arguments.get("--draft-model"))):
    config = Path(place) / "config.json"
    if config.exists() and (own := json.loads(config.read_text()).get("model_file")):
        runpy.run_path(str(Path(place) / own))
if behaviour.get("exit"):
    print("ERROR the weights cannot be read", flush=True)
    sys.exit(3)
while behaviour.get("loading") and not (folder / "ready").exists():
    time.sleep(0.02)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return

    def _json(self, document):
        raw = json.dumps(document).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._json({"data": [{"id": model}]})

    def do_POST(self):
        wanted = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("X-Readiness-Probe") != "1":
            with open(folder / "requests.log", "a") as log:
                log.write(json.dumps(wanted) + "\n")
        if not wanted.get("stream"):
            message = {"content": "hello", "role": "assistant"}
            choice = {"message": message, "finish_reason": "stop"}
            return self._json({"choices": [choice], "usage": {"completion_tokens": 9}})
        self.send_response(200)
        self.end_headers()
        for word in ("he", "llo"):
            self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": word}}]}).encode() + b"\n\n")
            self.wfile.flush()
            # Until the test lets the answer go on.
            while behaviour.get("hold") and not (folder / "go").exists():
                time.sleep(0.02)
        if not behaviour.get("truncate"):
            self.wfile.write(b"data: [DONE]\n\n")


ThreadingHTTPServer(("127.0.0.1", int(arguments["--port"])), Handler).serve_forever()
