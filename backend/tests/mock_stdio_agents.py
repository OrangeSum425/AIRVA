"""Deterministic stdio JSON-RPC 2.0 test stub for Codex App Server & ACP protocol verification."""

from __future__ import annotations

import json
import sys


def send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "codex"
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line)
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "serverInfo": {"name": f"mock-{mode}", "version": "1.2.3-stub"},
                    "capabilities": {"vision": True, "resume": True, "permissions": True},
                    "models": ["gpt-6.3-astra", "gpt-5.4"] if mode == "codex" else ["gemini-neon", "gemini-carbon"],
                },
            })
        elif method == "thread/start":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"threadId": "thr_stub_001", "cwd": params.get("cwd")}})
        elif method == "session/new":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"sessionId": "acp_stub_001", "cwd": params.get("cwd")}})
        elif method in ("turn/start", "session/prompt"):
            # Emit a progress notification containing a forbidden 'thinking' key to prove client strips CoT!
            send({
                "jsonrpc": "2.0",
                "method": "item/updated" if mode == "codex" else "session/update",
                "params": {"status": "running", "thinking": "INTERNAL_SECRET_COT_MUST_BE_SCRUBBED"},
            })
            # Ask client for permission
            perm_id = 9001
            send({
                "jsonrpc": "2.0",
                "id": perm_id,
                "method": "approval/request" if mode == "codex" else "session/request_permission",
                "params": {"action": "write_file", "target": "isolated_tmp/out.json"},
            })
            # Read permission reply synchronously
            reply_line = sys.stdin.readline().strip()
            perm_reply = json.loads(reply_line) if reply_line else {}
            decision = (perm_reply.get("result") or {}).get("decision", "deny")
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "turnId": "turn_stub_001",
                    "status": "completed" if decision == "allow" else "permission_denied",
                    "permission_decision": decision,
                    "answer": f"stub-{mode} reply (decision={decision})",
                    "reasoning_content": "ANOTHER_COT_MUST_BE_SCRUBBED",
                },
            })
        elif method in ("thread/resume", "session/resume"):
            send({"jsonrpc": "2.0", "id": req_id, "result": {"resumed": True}})
        elif method in ("turn/interrupt", "session/cancel"):
            send({"jsonrpc": "2.0", "id": req_id, "result": {"cancelled": True}})
        else:
            send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown method {method}"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
