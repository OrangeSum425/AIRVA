"""Deterministic stdio JSON-RPC 2.0 test stub aligned with Official Codex App Server & ACP specs.

Codex App Server strict checks (Codex Review §3D):
- Requires `initialized` notification after `initialize` BEFORE accepting `thread/start`
- Returns official nested `{"thread": {"id": "thr_stub_001"}}` AND emits `thread/started` notification
- Requires structured list `input: [{"type": "text", "text": ...}]` on `turn/start`
- Emits async `turn/started`, `item/started`, `item/completed`, and `turn/completed` notifications
- Injects forbidden `thinking` / `reasoning_content` fields to prove client CoT scrubbing
"""

from __future__ import annotations

import json
import sys


def send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "codex"
    initialized_done = False

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line)
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        # Client notification: initialized (must have NO id)
        if method == "initialized" and req_id is None:
            initialized_done = True
            continue

        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "serverInfo": {"name": f"mock-{mode}", "version": "1.3.0-stub"},
                    "capabilities": {"vision": True, "resume": True, "permissions": True},
                    "models": (
                        ["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol"]
                        if mode == "codex"
                        else ["gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"]
                    ),
                },
            })
        elif method == "thread/start":
            if mode == "codex" and not initialized_done:
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32002, "message": "Protocol error: missing 'initialized' notification"},
                })
                continue
            send({
                "jsonrpc": "2.0",
                "method": "thread/started",
                "params": {"thread": {"id": "thr_stub_001", "cwd": params.get("cwd")}},
            })
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"thread": {"id": "thr_stub_001", "cwd": params.get("cwd")}},
            })
        elif method == "session/new":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"sessionId": "acp_stub_001", "cwd": params.get("cwd")}})
        elif method == "turn/start":
            if not isinstance(params.get("input"), list) or not params["input"]:
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "Invalid params: 'input' must be structured item list"},
                })
                continue
            # Emit structured lifecycle notifications including forbidden CoT field to verify scrubbing
            send({
                "jsonrpc": "2.0",
                "method": "turn/started",
                "params": {"threadId": params.get("threadId"), "turnId": "turn_stub_001"},
            })
            send({
                "jsonrpc": "2.0",
                "method": "item/started",
                "params": {"item": {"id": "itm_1", "type": "agentMessage"}, "thinking": "INTERNAL_SECRET_COT_MUST_BE_SCRUBBED"},
            })
            # Return immediate response to turn/start, then perform server-initiated approval + async turn/completed!
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"turn": {"id": "turn_stub_001", "status": "inProgress"}},
            })
            # Server-initiated permission request during async turn execution
            send({
                "jsonrpc": "2.0",
                "id": 9001,
                "method": "item/commandExecution/requestApproval",
                "params": {"action": "write_file", "target": "isolated_tmp/out.json"},
            })
            reply_line = sys.stdin.readline().strip()
            perm_reply = json.loads(reply_line) if reply_line else {}
            decision = (perm_reply.get("result") or {}).get("decision", "deny")
            send({
                "jsonrpc": "2.0",
                "method": "item/completed",
                "params": {
                    "item": {"id": "itm_1", "type": "agentMessage", "text": f"stub-codex reply (decision={decision})"},
                    "reasoning_content": "ANOTHER_COT_MUST_BE_SCRUBBED",
                },
            })
            send({
                "jsonrpc": "2.0",
                "method": "turn/completed",
                "params": {
                    "threadId": params.get("threadId"),
                    "turnId": "turn_stub_001",
                    "status": "completed" if decision == "allow" else "permission_denied",
                    "permission_decision": decision,
                },
            })
        elif method == "session/prompt":
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"status": "running", "thinking": "INTERNAL_SECRET_COT_MUST_BE_SCRUBBED"},
            })
            send({
                "jsonrpc": "2.0",
                "id": 9001,
                "method": "session/request_permission",
                "params": {"action": "write_file", "target": "isolated_tmp/out.json"},
            })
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
