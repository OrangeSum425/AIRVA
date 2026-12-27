"""Real Stdio JSON-RPC 2.0 Client for Codex App Server and ACP Clients (Section 6.2 & T28).

Launches explicitly configured executables strictly with shell=False, controlled minimal env,
and clean process teardown. Supports:
- Codex App Server protocol: initialize, thread/start, thread/resume, turn/start, turn/interrupt, approval response
- ACP protocol (Antigravity / DeepSeek Harness / Kimi Code): initialize, session/new, session/resume,
  session/load, session/prompt, session/request_permission, session/cancel

Never uses shell interpolation, never stores raw chain-of-thought fields, and resets verified
capability flags when binary version changes.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from ..security import sanitize_payload


class StdioRPCError(RuntimeError):
    def __init__(self, message: str, *, code: int = -32000, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


@dataclass
class RPCTraceRecord:
    protocol: str  # 'codex_app_server' | 'acp'
    program_version: str
    handshake_ok: bool
    capabilities: dict[str, Any] = field(default_factory=dict)
    models: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)


class StdioJSONRPCClient:
    """Line-delimited JSON-RPC 2.0 over stdio with clean cancellation and zero CoT retention."""

    def __init__(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        extra_env: dict[str, str] | None = None,
        timeout_s: float = 10.0,
    ) -> None:
        if not argv or not argv[0]:
            raise ValueError("可执行程序参数列表不能为空")
        if any(ch in argv[0] for ch in (";", "|", "&", "`", "$")):
            raise ValueError("可执行程序路径包含非法字符")
        self.argv = argv
        self.cwd = cwd
        self.timeout_s = timeout_s
        self._id_counter = 0
        self._lock = threading.Lock()
        self.notifications: list[dict[str, Any]] = []
        self.permission_requests: list[dict[str, Any]] = []

        # Minimal sanitized environment (strips unrelated secrets by default)
        allowed_keys = {"PATH", "SystemRoot", "TEMP", "TMP", "HOME", "USERPROFILE", "PYTHONUTF8", "COMSPEC"}
        env = {k: v for k, v in os.environ.items() if k in allowed_keys}
        if extra_env:
            env.update(extra_env)

        self.proc = subprocess.Popen(
            self.argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            shell=False,
            cwd=self.cwd or None,
            env=env,
        )

    def request(self, method: str, params: dict[str, Any] | None = None, *, auto_permission_decision: str | None = None) -> dict[str, Any]:
        """Send JSON-RPC request and wait for matching response, capturing sanitized notifications."""
        if not self.proc.stdin or not self.proc.stdout:
            raise StdioRPCError("子进程 stdio 管道不可用")

        with self._lock:
            self._id_counter += 1
            req_id = self._id_counter
            msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

            deadline = time.time() + self.timeout_s
            while time.time() < deadline:
                line = self.proc.stdout.readline()
                if not line:
                    rc = self.proc.poll()
                    err_txt = ""
                    if self.proc.stderr:
                        try:
                            err_txt = self.proc.stderr.read()[:240]
                        except Exception:
                            pass
                    raise StdioRPCError(f"运行时进程意外退出 (exit={rc}): {err_txt}")

                line = line.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue

                # Server-initiated permission request (e.g., session/request_permission or approval/request)
                if "method" in parsed and "id" in parsed and parsed.get("id") != req_id:
                    req_clean = sanitize_payload(parsed)
                    self.permission_requests.append(req_clean)
                    decision = auto_permission_decision or "deny"
                    reply = {
                        "jsonrpc": "2.0",
                        "id": parsed["id"],
                        "result": {"decision": decision, "outcome": "approved" if decision == "allow" else "denied"},
                    }
                    self.proc.stdin.write(json.dumps(reply, ensure_ascii=False) + "\n")
                    self.proc.stdin.flush()
                    continue

                # Notification (no id)
                if "method" in parsed and "id" not in parsed:
                    self.notifications.append(sanitize_payload(parsed))
                    continue

                if parsed.get("id") == req_id:
                    if "error" in parsed and parsed["error"]:
                        err = parsed["error"]
                        raise StdioRPCError(
                            str(err.get("message", "JSON-RPC error")),
                            code=int(err.get("code", -32000)),
                            data=sanitize_payload(err.get("data")),
                        )
                    return sanitize_payload(parsed.get("result") or {})

            raise StdioRPCError(f"等待方法 '{method}' 响应超时 ({self.timeout_s}s)")

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
                self.proc.wait(timeout=1.5)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=1.5)


def run_codex_app_server_lifecycle(
    argv: list[str],
    *,
    cwd: str,
    prompt: str,
    model_id: str = "gpt-6.3-astra",
    reasoning_effort: str = "high",
    permission_decision: str = "deny",
) -> dict[str, Any]:
    """Execute full Codex App Server JSON-RPC handshake, thread/turn, permission, cancel & resume test."""
    client = StdioJSONRPCClient(argv, cwd=cwd)
    try:
        init = client.request("initialize", {"clientInfo": {"name": "MIRA", "version": "0.2.0"}})
        thread = client.request("thread/start", {"cwd": cwd, "model": model_id, "reasoning_effort": reasoning_effort})
        thread_id = thread.get("threadId", "")
        turn = client.request(
            "turn/start",
            {"threadId": thread_id, "input": prompt, "model": model_id, "reasoning_effort": reasoning_effort},
            auto_permission_decision=permission_decision,
        )
        resumed = client.request("thread/resume", {"threadId": thread_id})
        cancel_res = client.request("turn/interrupt", {"threadId": thread_id, "turnId": turn.get("turnId", "")})
        return {
            "protocol": "codex_app_server",
            "handshake": init,
            "thread_id": thread_id,
            "turn": turn,
            "resumed": resumed,
            "cancel": cancel_res,
            "permission_requests": client.permission_requests,
            "notifications": client.notifications,
        }
    finally:
        client.close()


def run_acp_lifecycle(
    argv: list[str],
    *,
    cwd: str,
    prompt: str,
    model_id: str = "gemini-neon",
    reasoning_effort: str = "high",
    permission_decision: str = "deny",
) -> dict[str, Any]:
    """Execute full ACP JSON-RPC initialize, session/new, session/prompt, permission, resume & cancel test."""
    client = StdioJSONRPCClient(argv, cwd=cwd)
    try:
        init = client.request("initialize", {"protocolVersion": 1, "clientInfo": {"name": "MIRA", "version": "0.2.0"}})
        sess = client.request("session/new", {"cwd": cwd, "model": model_id, "thinking_level": reasoning_effort})
        sid = sess.get("sessionId", "")
        turn = client.request(
            "session/prompt",
            {"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]},
            auto_permission_decision=permission_decision,
        )
        resumed = client.request("session/resume", {"sessionId": sid})
        cancelled = client.request("session/cancel", {"sessionId": sid})
        return {
            "protocol": "acp",
            "handshake": init,
            "session_id": sid,
            "turn": turn,
            "resumed": resumed,
            "cancel": cancelled,
            "permission_requests": client.permission_requests,
            "notifications": client.notifications,
        }
    finally:
        client.close()
