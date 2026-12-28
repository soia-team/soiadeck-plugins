"""B-tier subprocess IPC worker for opencode (soiadeck.acp-tier-b-ipc/v1)."""

import json
import shutil
import sys

AGENT_ID = 'opencode'
COMMAND = 'opencode'


def handle(method: str, params: dict) -> dict:
    if method == "probe":
        exe = shutil.which(COMMAND)
        return {"agent_id": AGENT_ID, "available": bool(exe), "command": COMMAND}
    if method == "list_models":
        return {"models": []}
    if method == "normalize_event":
        event = params.get("event") if isinstance(params, dict) else {}
        return {"event": event if isinstance(event, dict) else {}}
    if method == "auth_status":
        return {"agent_id": AGENT_ID, "status": "unknown"}
    raise ValueError(f"unsupported method: {method}")


def main() -> int:
    raw = sys.stdin.readline()
    if not raw:
        return 1
    req = json.loads(raw)
    req_id = req.get("id")
    try:
        result = handle(req.get("method", ""), req.get("params") or {})
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}))
        return 0
    except Exception as exc:
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": type(exc).__name__}}))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
