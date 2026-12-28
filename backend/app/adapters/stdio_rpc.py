"""Real Stdio JSON-RPC 2.0 Client for Codex App Server and ACP Clients (Section 6.2 & T28).

Protocol alignment (Codex Review §3D):
- Official Codex App Server JSON-RPC 2.0:
  1. `initialize` request -> response
  2. `initialized` client notification (no `id`)
  3. `thread/start` -> parses nested `thread.id` (falling back to `threadId`) & captures `thread/started`
  4. `turn/start` -> passes structured `input: [{"type": "text", "text": ...}]`, handles server-initiated
     approval requests (`item/commandExecution/requestApproval` / `approval/request`), and collects async
     `turn/started`, `item/started`, `item/completed`, `turn/completed` notifications
  5. `thread/resume` & `turn/interrupt`
- Official ACP (Antigravity / DeepSeek Harness / Kimi Code):
  `initialize`, `session/new`, `session/prompt`, `session/request_permission`, `session/resume`, `session/cancel`

Strictly uses `shell=False`, sanitized minimal environment, zero CoT retention, and clean teardown.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..security import sanitize_payload
from .discovery import resolve_agent_executable


class StdioRPCError(RuntimeError):
    def __init__(self, message: str, *, code: int = -32000, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


@dataclass
class RPCTraceRecord:
    protocol: str
    program_version: str
    handshake_ok: bool
    capabilities: dict[str, Any] = field(default_factory=dict)
    models: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)


class StdioJSONRPCClient:
    """Line-delimited JSON-RPC 2.0 over stdio with notifications, approvals, and zero CoT retention."""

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
        self._cancelled = threading.Event()
        self._line_queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self.notifications: list[dict[str, Any]] = []
        self.permission_requests: list[dict[str, Any]] = []

        allowed_keys_upper = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "SYSTEMDRIVE",
            "TEMP",
            "TMP",
            "HOME",
            "USERPROFILE",
            "HOMEDRIVE",
            "HOMEPATH",
            "LOCALAPPDATA",
            "APPDATA",
            "PROGRAMDATA",
            "COMPUTERNAME",
            "USERNAME",
            "OS",
            "PYTHONUTF8",
            "COMSPEC",
            "CODEX_HOME",
            "GEMINI_API_KEY",
            "SSL_CERT_FILE",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
            "ALL_PROXY",
        }
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed_keys_upper}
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
        self._reader_thread = threading.Thread(
            target=self._stdout_reader_loop,
            name="airva-stdio-reader",
            daemon=True,
        )
        self._reader_thread.start()

    def _stdout_reader_loop(self) -> None:
        try:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._line_queue.put(("line", line))
        except Exception as exc:
            self._line_queue.put(("err", str(exc)))
        finally:
            self._line_queue.put(("eof", ""))

    def terminate(self) -> None:
        """Immediately kill child process and unblock any waiting reader (true cancel)."""
        self._cancelled.set()
        if self.proc.poll() is None:
            try:
                self.proc.kill()
            except Exception:
                pass
        self._line_queue.put(("cancelled", ""))

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send a JSON-RPC 2.0 notification (explicitly omitting `id`)."""
        if not self.proc.stdin:
            raise StdioRPCError("子进程 stdin 管道不可用")
        with self._lock:
            msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                msg["params"] = params
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def _read_message(self, deadline: float) -> dict[str, Any]:
        if self._cancelled.is_set():
            raise StdioRPCError("运行已被取消", code=-32800)
        remaining = deadline - time.time()
        if remaining <= 0:
            self.terminate()
            raise StdioRPCError(f"等待运行时响应超时 ({self.timeout_s}s)", code=-32001)
        try:
            kind, payload = self._line_queue.get(timeout=remaining)
        except queue.Empty:
            self.terminate()
            raise StdioRPCError(f"等待运行时响应超时 ({self.timeout_s}s)", code=-32001) from None

        if kind == "cancelled" or self._cancelled.is_set():
            raise StdioRPCError("运行已被取消", code=-32800)
        if kind == "eof":
            rc = self.proc.poll()
            err_txt = ""
            if self.proc.stderr:
                try:
                    err_txt = self.proc.stderr.read()[:240]
                except Exception:
                    pass
            raise StdioRPCError(f"运行时进程意外退出 (exit={rc}): {err_txt}")
        if kind == "err":
            raise StdioRPCError(f"读取运行时输出异常: {payload}")
        return json.loads(payload.strip())

    def _handle_server_request(
        self,
        parsed: dict[str, Any],
        auto_permission_decision: str | None,
        *,
        codex_v2_approval: bool = False,
    ) -> None:
        req_clean = sanitize_payload(parsed)
        self.permission_requests.append(req_clean)
        decision = auto_permission_decision or "deny"
        method = str(parsed.get("method") or "")
        if codex_v2_approval and method in (
            "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
        ):
            v2_dec = "accept" if decision in ("allow", "accept") else "decline"
            reply = {"jsonrpc": "2.0", "id": parsed["id"], "result": {"decision": v2_dec}}
        elif method == "session/request_permission" and isinstance(parsed.get("params"), dict) and "options" in parsed["params"]:
            # Standard ACP request_permission reply format when options array is supplied.
            # Prefer non-cancelling reject/deny option so the agent can continue answering via read_file!
            opts = parsed["params"].get("options") or []
            chosen_id = None
            want_reject = decision not in ("allow", "accept")
            if want_reject:
                for pref in ("reject_once", "reject", "deny", "decline"):
                    for o in opts:
                        kind = str(o.get("kind") or o.get("optionId") or "").lower()
                        if pref in kind:
                            chosen_id = o.get("optionId")
                            break
                    if chosen_id:
                        break
            else:
                for pref in ("allow_once", "allow", "accept"):
                    for o in opts:
                        kind = str(o.get("kind") or o.get("optionId") or "").lower()
                        if pref in kind:
                            chosen_id = o.get("optionId")
                            break
                    if chosen_id:
                        break
            if chosen_id:
                reply = {
                    "jsonrpc": "2.0",
                    "id": parsed["id"],
                    "result": {"outcome": {"outcome": "selected", "optionId": chosen_id}},
                }
            else:
                reply = {
                    "jsonrpc": "2.0",
                    "id": parsed["id"],
                    "result": {"outcome": {"outcome": "cancelled"}},
                }
        else:
            reply = {
                "jsonrpc": "2.0",
                "id": parsed["id"],
                "result": {"decision": decision, "outcome": "approved" if decision == "allow" else "denied"},
            }
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(reply, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        auto_permission_decision: str | None = None,
        codex_v2_approval: bool = False,
    ) -> dict[str, Any]:
        """Send JSON-RPC request and wait for matching response within strict wall-clock deadline."""
        if not self.proc.stdin or not self.proc.stdout:
            raise StdioRPCError("子进程 stdio 管道不可用")

        with self._lock:
            self._id_counter += 1
            req_id = self._id_counter
            msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

            deadline = time.time() + self.timeout_s
            while True:
                try:
                    parsed = self._read_message(deadline)
                except json.JSONDecodeError:
                    continue

                if "method" in parsed and "id" in parsed and parsed.get("id") != req_id:
                    self._handle_server_request(
                        parsed,
                        auto_permission_decision,
                        codex_v2_approval=codex_v2_approval,
                    )
                    continue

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

    def wait_for_notification(
        self,
        target_method: str,
        *,
        auto_permission_decision: str | None = None,
        timeout_s: float | None = None,
        codex_v2_approval: bool = False,
    ) -> dict[str, Any]:
        """Pump stdout until an async notification matching `target_method` arrives within strict deadline."""
        for n in self.notifications:
            if n.get("method") == target_method:
                return n

        eff_timeout = timeout_s if timeout_s is not None else self.timeout_s
        deadline = time.time() + eff_timeout
        with self._lock:
            while True:
                try:
                    parsed = self._read_message(deadline)
                except json.JSONDecodeError:
                    continue
                if "method" in parsed and "id" in parsed:
                    self._handle_server_request(
                        parsed,
                        auto_permission_decision,
                        codex_v2_approval=codex_v2_approval,
                    )
                    continue
                if "method" in parsed and "id" not in parsed:
                    clean = sanitize_payload(parsed)
                    self.notifications.append(clean)
                    if clean.get("method") == target_method:
                        return clean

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
    """Execute official Codex App Server JSON-RPC 2.0 lifecycle:
    initialize -> initialized notification -> thread/start (thread.id) ->
    turn/start (structured input array + async turn/completed) -> thread/resume -> turn/interrupt.
    """
    client = StdioJSONRPCClient(argv, cwd=cwd)
    try:
        init = client.request("initialize", {"clientInfo": {"name": "AIRVA", "version": "0.2.0"}})
        # Official protocol requires client `initialized` notification before thread/start!
        client.notify("initialized", {})

        thread = client.request(
            "thread/start",
            {"cwd": cwd, "model": model_id, "reasoning_effort": reasoning_effort},
        )
        # Support official nested `thread.id` (preferred) while preserving fallback if older server uses `threadId`
        nested_thread = thread.get("thread") if isinstance(thread.get("thread"), dict) else {}
        thread_id = str(nested_thread.get("id") or thread.get("threadId") or "")
        if not thread_id:
            raise StdioRPCError("thread/start 返回结果缺少 thread.id")

        turn = client.request(
            "turn/start",
            {
                "threadId": thread_id,
                "input": [{"type": "text", "text": prompt}],
                "model": model_id,
                "reasoning_effort": reasoning_effort,
            },
            auto_permission_decision=permission_decision,
        )
        # Wait for async `turn/completed` notification
        completed_evt = client.wait_for_notification(
            "turn/completed", auto_permission_decision=permission_decision, timeout_s=5.0
        )
        turn_obj = turn.get("turn") if isinstance(turn.get("turn"), dict) else {}
        turn_id = str(turn_obj.get("id") or turn.get("turnId") or (completed_evt.get("params") or {}).get("turnId") or "")

        resumed = client.request("thread/resume", {"threadId": thread_id})
        cancel_res = client.request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id})
        return {
            "protocol": "codex_app_server",
            "handshake": init,
            "initialized_sent": True,
            "thread_id": thread_id,
            "turn_id": turn_id,
            "turn": turn,
            "turn_completed_event": completed_evt,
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
    model_id: str = "gemini-4-neon",
    reasoning_effort: str = "high",
    permission_decision: str = "deny",
) -> dict[str, Any]:
    """Execute full ACP JSON-RPC initialize, session/new, session/prompt, permission, resume & cancel test."""
    client = StdioJSONRPCClient(argv, cwd=cwd)
    try:
        init = client.request("initialize", {"protocolVersion": 1, "clientInfo": {"name": "AIRVA", "version": "0.2.0"}})
        sess = client.request("session/new", {"cwd": cwd, "model": model_id, "thinking_level": reasoning_effort})
        sid = str(sess.get("sessionId") or "")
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


def probe_stdio_readiness_stages(
    executable: str,
    args: list[str],
    *,
    protocol: str,
    cwd: str | None = None,
    agent_id: str = "",
) -> dict[str, Any]:
    """Honestly separate the 4 live readiness stages requested in Codex Review §3D:
    1. path_detected      - resolved on current process PATH, standard user install dir, or explicit absolute path
    2. desktop_launchable - `--version` executes cleanly (records stderr warnings separately)
    3. handshake_verified - actual JSON-RPC `initialize` (+ `initialized` for Codex) succeeds
    4. real_task_verified - remains False until a real isolated task turn completes
    """
    stages: dict[str, Any] = {
        "executable": executable,
        "resolved_path": None,
        "path_detected": False,
        "desktop_launchable": False,
        "version_output": None,
        "stderr_warnings": None,
        "handshake_verified": False,
        "handshake_info": None,
        "real_task_verified": False,
        "error": None,
    }
    if not executable.strip():
        stages["error"] = "未配置可执行程序路径"
        return stages

    resolved = resolve_agent_executable(agent_id, executable)
    if not resolved:
        stages["error"] = f"当前进程环境中未找到 '{executable}'"
        return stages

    stages["resolved_path"] = resolved
    stages["path_detected"] = True

    try:
        vproc = subprocess.run(
            [resolved, "--version"],
            capture_output=True,
            text=True,
            timeout=5.0,
            shell=False,
            cwd=cwd or None,
        )
        stages["desktop_launchable"] = vproc.returncode == 0
        stages["version_output"] = (vproc.stdout or "").strip()[:160] or None
        stages["stderr_warnings"] = (vproc.stderr or "").strip()[:240] or None
    except Exception as exc:
        stages["error"] = f"--version 执行失败: {exc}"
        return stages

    # Attempt real JSON-RPC handshake only
    client = None
    try:
        client = StdioJSONRPCClient([resolved, *args], cwd=cwd, timeout_s=8.0)
        if protocol == "codex_app_server":
            init = client.request("initialize", {"clientInfo": {"name": "AIRVA", "version": "0.2.0"}})
            client.notify("initialized", {})
        else:
            init = client.request(
                "initialize",
                {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "AIRVA", "version": "0.2.0"}},
            )
        stages["handshake_verified"] = True
        stages["handshake_info"] = init
    except Exception as exc:
        stages["error"] = f"JSON-RPC 握手未通过: {exc}"
    finally:
        if client is not None:
            client.close()

    return stages
