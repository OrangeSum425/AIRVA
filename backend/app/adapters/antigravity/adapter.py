"""Antigravity ACP (Neon) Adapter Registration & Contract (Section 6.2).

Runtime entry: `agy acp`
Shared ACP client. Neon is the preferred model family; reads actual IDs from available
options and strictly forbids silently switching models when unavailable.
Official ACP cannot directly resume historical conversations from Antigravity App/IDE.
"""

from __future__ import annotations

from ..acp_shared import SharedACPAdapter
from ..base import AgentProfileConfig, CapabilityMatrix, ProbeResult


class AntigravityACPAdapter(SharedACPAdapter):
    adapter_id = "antigravity"

    def validate_config(self, profile: AgentProfileConfig) -> list[str]:
        issues: list[str] = []
        if not profile.executable.strip():
            issues.append("缺少 agy 可执行程序配置")
        if "acp" not in profile.args:
            issues.append("Antigravity ACP 启动参数应包含 'acp'")
        if not profile.model_id:
            issues.append("未指定首选模型（建议 Neon 系列，且禁止静默回退其他模型）")
        elif profile.available_models and profile.model_id not in profile.available_models:
            issues.append(f"所选模型 '{profile.model_id}' 不在当前声明可用列表 {profile.available_models} 中（禁止静默换模型）")
        allowed = self.supported_efforts(profile.model_id)
        if profile.reasoning_effort and profile.reasoning_effort not in allowed:
            issues.append(f"所选思考强度 '{profile.reasoning_effort}' 不受模型 '{profile.model_id}' 支持（可选：{allowed}）")
        return issues

    def supported_efforts(self, model_id: str | None = None) -> list[str]:
        if (model_id or "gemini-4-neon").lower() in {"gemini-4-carbon", "gemini-carbon"}:
            return ["low", "medium", "high"]
        return ["low", "medium", "high", "xhigh"]

    def default_effort(self, model_id: str | None = None) -> str:
        sel = (model_id or "gemini-4-neon").lower()
        return "high" if ("neon" in sel or "hydrogen" in sel) else "medium"

    def capability_sample(self, model_id: str | None = None) -> CapabilityMatrix:
        sel = (model_id or "gemini-4-neon").lower()
        vision_capable = any(tok in sel for tok in ("neon", "carbon", "hydrogen", "helium", "gemini-4"))
        return CapabilityMatrix(
            protocol_support={
                "vision": True,
                "file_refs": True,
                "session_resume": True,
                "history_replay": False,  # Official ACP cannot directly resume App/IDE old chats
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
                message="未配置 agy 程序路径。",
                missing_requirements=missing,
            )

        found, ver, msg = self._safe_binary_probe(profile.executable, profile.runtime_cwd)
        if not found:
            return ProbeResult(
                agent_id=self.adapter_id,
                status="not_detected",
                available=False,
                version=None,
                capabilities=caps,
                models=profile.available_models,
                message=msg,
                missing_requirements=[*missing, f"本机未检测到 '{profile.executable}'", "待 M1 完成 ACP initialize 握手与模型列表核验"],
            )

        return ProbeResult(
            agent_id=self.adapter_id,
            status="detected_unverified_isolation",
            available=False,
            version=ver,
            capabilities=caps,
            models=profile.available_models,
            message=f"{msg}。注意：官方 ACP 无法直接恢复 Antigravity App/IDE 旧对话，Neon 不可用时禁止静默换模型。",
            missing_requirements=[*missing, "待 M1 完成 agy acp 握手与隔离验证"],
        )
