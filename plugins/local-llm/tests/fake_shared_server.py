"""A stand-in for one process that serves every model of a directory; engine.json there drives it."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import runpy
import sys

arguments = dict(zip(sys.argv[1:], sys.argv[2:]))
# Like the real one: several directories, separated by commas; the first one drives the stand-in.
folders = [Path(part.strip()) for part in arguments["--model-dir"].split(",")]
folder = folders[0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return

    def do_POST(self):
        wanted = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with open(folder / "requests.log", "a") as log:
            log.write(json.dumps(wanted) + "\n")
        raw = json.dumps({"choices": [{"message": {"content": "hello"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        state = json.loads((folder / "engine.json").read_text())
        names = sorted(path.name for path in folder.iterdir() if path.is_dir())
        if self.path == "/v1/models":
            document = {"data": [{"id": name} for name in names]}
        elif self.path == "/v1/models/status" and "loaded" in state:
            document = {
                "models": [
                    {"id": name, "model_path": str(folder / name), "loaded": name in state["loaded"], "is_loading": False}
                    for name in names
                ]
            }
        else:
            return self.send_error(404)
        raw = json.dumps(document).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


(folder / "arguments.log").write_text(json.dumps(sys.argv[1:]))
(folder / "environment.log").write_text(json.dumps(dict(os.environ)))
for config in (found for place in folders for found in place.glob("**/config.json")):
    if own := json.loads(config.read_text()).get("model_file"):
        runpy.run_path(str(config.parent / own))
ThreadingHTTPServer(("127.0.0.1", int(arguments["--port"])), Handler).serve_forever()
