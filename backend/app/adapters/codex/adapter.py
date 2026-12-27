"""Codex App Server JSON-RPC Adapter Registration & Contract (Section 6.2).

Runtime entry: `codex app-server`
Independent JSON-RPC adapter (NOT ACP): handles initialize handshake,
thread / turn / item lifecycle, approvals, interrupts, and terminal states.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from ..base import (
    AgentAdapter,
    AgentProfileConfig,
    CapabilityMatrix,
    NormalizedAdapterEvent,
    ProbeResult,
    SessionHandle,
)


class CodexAppServerAdapter(AgentAdapter):
    adapter_id = "codex"
    transport_name = "codex_app_server"

    def __init__(self) -> None:
        self._sessions: dict[str, SessionHandle] = {}
        self._runs: dict[str, str] = {}

    def validate_config(self, profile: AgentProfileConfig) -> list[str]:
        issues: list[str] = []
        if not profile.executable.strip():
            issues.append("缺少 codex 可执行程序配置")
        if "app-server" not in profile.args:
            issues.append("Codex App Server 建议包含 'app-server' 启动参数")
        if not profile.model_id:
            issues.append("未选择模型 ID")
        allowed = self.supported_efforts(profile.model_id)
        if profile.reasoning_effort and profile.reasoning_effort not in allowed:
            issues.append(f"所选思考强度 '{profile.reasoning_effort}' 不受模型 '{profile.model_id}' 支持（可选：{allowed}）")
        return issues

    def supported_efforts(self, model_id: str | None = None) -> list[str]:
        return ["low", "medium", "high", "xhigh"]

    def default_effort(self, model_id: str | None = None) -> str:
        return "high"

    def capability_sample(self, model_id: str | None = None) -> CapabilityMatrix:
        # Unknown/unprobed custom models keep available_verified=False until M1 live handshake
        selected = (model_id or "gpt-6.3-astra").lower()
        vision_capable = any(tok in selected for tok in ("astra", "gpt-6", "gpt-5", "vision"))
        return CapabilityMatrix(
            protocol_support={
                "vision": True,
                "file_refs": True,
                "session_resume": True,
                "history_replay": True,
                "cancel": True,
                "permission_requests": True,
                "model_selection": True,
                "mcp": True,
            },
            model_available={
                "selected_model_vision": vision_capable,
                "available_verified": False,
            },
            verified_local_isolation=False,
        )

    def probe(self, profile: AgentProfileConfig) -> ProbeResult:
        missing = self.validate_config(profile)
        caps = self.capability_sample(profile.model_id)
        if not profile.executable.strip():
            return ProbeResult(
                agent_id=self.adapter_id,
                status="unconfigured",
                available=False,
                version=None,
                capabilities=caps,
                models=profile.available_models,
                message="未配置 codex 运行程序路径。",
                missing_requirements=missing,
            )

        resolved = (
            shutil.which(profile.executable)
            if not Path(profile.executable).is_absolute()
            else (profile.executable if Path(profile.executable).exists() else None)
        )
        if not resolved:
            return ProbeResult(
                agent_id=self.adapter_id,
                status="not_detected",
                available=False,
                version=None,
                capabilities=caps,
                models=profile.available_models,
                message=f"未检测到本机程序 '{profile.executable}'（M0 不自动安装或登录，可用离线回放验证契约）。",
                missing_requirements=[*missing, f"本机未安装或在 PATH 中找不到 '{profile.executable}'", "需在 M1 验证 Codex 沙箱只读隔离"],
            )

        ver: str | None = None
        try:
            proc = subprocess.run(
                [resolved, "--version"],
                capture_output=True,
                text=True,
                timeout=3.0,
                shell=False,
                env={k: v for k, v in os.environ.items() if k in {"PATH", "SystemRoot", "TEMP", "TMP", "HOME", "USERPROFILE"}},
            )
            lines = (proc.stdout or proc.stderr or "").strip().splitlines()
            ver = lines[0][:80] if lines else "detected"
        except Exception:
            ver = None

        return ProbeResult(
            agent_id=self.adapter_id,
            status="detected_unverified_isolation",
            available=False,  # Cannot dispatch real tasks until M1 handshake + isolation verified
            version=ver,
            capabilities=caps,
            models=profile.available_models,
            message=f"检测到本地 Codex 程序（{ver or '版本未知'}），但 M0 未执行 App Server 握手与只读沙箱实测，暂不派发真实任务。",
            missing_requirements=[*missing, "待 M1 完成 codex app-server 初始化握手与只读沙箱隔离验证"],
        )

    def open(self, profile: AgentProfileConfig, workspace: str, role: str, policy: dict[str, Any]) -> SessionHandle:
        raise RuntimeError("Codex App Server 实连将于 M1 启用；M0 请使用 Replay 适配器进行契约测试。")

    def resume(self, session_handle: SessionHandle) -> SessionHandle | str:
        return "unsupported"

    def start_turn(self, session_handle: SessionHandle, request: dict[str, Any]) -> str:
        raise RuntimeError("Codex App Server 实连将于 M1 启用。")

    def events(self, session_handle: SessionHandle, after_seq: int = 0) -> list[NormalizedAdapterEvent]:
        return []

    def answer_permission(self, request_id: str, decision: str) -> dict[str, Any]:
        return {"request_id": request_id, "decision": decision, "acknowledged": True}

    def cancel(self, run_id: str) -> str:
        return "unknown"

    def close(self, session_handle: SessionHandle) -> str:
        return "unknown"
