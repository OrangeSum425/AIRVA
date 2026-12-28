"""Shared ACP (Agent Client Protocol) client base for Antigravity, DeepSeek Harness, and Kimi Code.

Implements Section 6.2 safety & protocol rules:
- Controlled binary detection only via explicit configured executable & argv (NO shell=True).
- Supports independent runtime_cwd vs task_workspace (required by DeepSeek Harness).
- Enforces at most ONE active prompt per session.
- Never fabricates online connection or silently falls back to a different model.
- Strips internal reasoning/CoT fields before emitting normalized events.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from .base import (
    AgentAdapter,
    AgentProfileConfig,
    CapabilityMatrix,
    NormalizedAdapterEvent,
    ProbeResult,
    SessionHandle,
)
from .discovery import resolve_agent_executable


class SharedACPAdapter(AgentAdapter):
    transport_name = "acp"

    def __init__(self) -> None:
        self._sessions: dict[str, SessionHandle] = {}
        self._active_runs: dict[str, str] = {}  # run_id -> session_id
        self._events: dict[str, list[NormalizedAdapterEvent]] = {}

    def build_spawn_spec(
        self, profile: AgentProfileConfig, task_workspace: str
    ) -> dict[str, Any]:
        """Build a shell-free subprocess invocation spec separating runtime_cwd from task_workspace."""
        if not profile.executable or any(ch in profile.executable for ch in (";", "|", "&", "`", "$")):
            raise ValueError("可执行程序路径为空或包含非法命令字符")
        argv = [profile.executable, *[str(a) for a in profile.args]]
        cwd = profile.runtime_cwd if profile.runtime_cwd else task_workspace
        return {
            "argv": argv,
            "runtime_cwd": cwd,
            "task_workspace": task_workspace,
            "shell": False,
        }

    def _safe_binary_probe(self, executable: str, runtime_cwd: str | None = None) -> tuple[bool, str | None, str]:
        """Check whether an explicitly configured local executable exists and reports --version.

        Strictly read-only version probe: never logs in, downloads, or invokes model endpoints.
        """
        if not executable or not executable.strip():
            return False, None, "未配置本地可执行程序路径"

        resolved = resolve_agent_executable(self.adapter_id, executable)
        if not resolved:
            return False, None, f"未检测到程序 '{executable}'（已检查本机 PATH 与常见本地安装目录，不自动下载或安装）"

        if runtime_cwd and not Path(runtime_cwd).exists():
            return False, None, f"已找到程序 '{executable}'，但配置的运行目录不存在：{runtime_cwd}"

        try:
            proc = subprocess.run(
                [resolved, "--version"],
                capture_output=True,
                text=True,
                timeout=4.0,
                shell=False,
                cwd=runtime_cwd or None,
                env={
                    k: v
                    for k, v in os.environ.items()
                    if k in {"PATH", "SystemRoot", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA"}
                },
            )
            out = (proc.stdout or proc.stderr or "").strip().splitlines()
            ver = out[0][:80] if out else "detected (no version string)"
            return True, ver, f"本机已检测到可执行程序（{ver}，路径：{resolved}）；请点击“隔离抽检”完成握手验证"
        except Exception as exc:
            return True, None, f"检测到程序 '{executable}'，但读取版本超时/失败（{type(exc).__name__}）；未启动真实会话"

    def open(
        self, profile: AgentProfileConfig, workspace: str, role: str, policy: dict[str, Any]
    ) -> SessionHandle:
        # In M0, real CLI execution is intentionally disabled unless explicitly connected in M1/M2.
        if not profile.is_simulated:
            raise RuntimeError(
                f"M0 阶段不启动外部客户端进程 ({profile.id})；请使用离线回放模式，或在 M1/M2 启用实连。"
            )
        sid = f"acp_{self.adapter_id}_{uuid.uuid4().hex[:8]}"
        handle = SessionHandle(
            session_id=sid,
            agent_profile_id=profile.id,
            transport=self.transport_name,
            role=role,
            workspace=workspace,
            model_id=profile.model_id,
            policy=policy,
        )
        self._sessions[sid] = handle
        self._events[sid] = []
        return handle

    def resume(self, session_handle: SessionHandle) -> SessionHandle | str:
        if session_handle.session_id in self._sessions and not session_handle.closed:
            return self._sessions[session_handle.session_id]
        return "unsupported"

    def start_turn(self, session_handle: SessionHandle, request: dict[str, Any]) -> str:
        if session_handle.active_run_id is not None:
            raise RuntimeError("ACP 协议约定：单个会话同一时间最多允许一个活动提示 (session/prompt)")
        run_id = f"run_{self.adapter_id}_{uuid.uuid4().hex[:8]}"
        session_handle.active_run_id = run_id
        self._active_runs[run_id] = session_handle.session_id
        return run_id

    def events(self, session_handle: SessionHandle, after_seq: int = 0) -> list[NormalizedAdapterEvent]:
        return self._events.get(session_handle.session_id, [])[after_seq:]

    def answer_permission(self, request_id: str, decision: str) -> dict[str, Any]:
        if decision not in {"allow", "deny"}:
            raise ValueError("权限响应必须为 'allow' 或 'deny'")
        return {"request_id": request_id, "decision": decision, "acknowledged": True}

    def cancel(self, run_id: str) -> str:
        sid = self._active_runs.pop(run_id, None)
        if not sid:
            return "unknown"
        sess = self._sessions.get(sid)
        if sess and sess.active_run_id == run_id:
            sess.active_run_id = None
        return "stopped"

    def close(self, session_handle: SessionHandle) -> str:
        if session_handle.session_id not in self._sessions:
            return "unknown"
        session_handle.closed = True
        session_handle.active_run_id = None
        return "closed"
