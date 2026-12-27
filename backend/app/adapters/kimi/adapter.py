"""Kimi Code CLI ACP Adapter Registration & Contract (Section 6.2).

Runtime entry: `kimi acp`
- Shared ACP client.
- Explicitly distinguishes `session/load` (history) vs `session/resume` (live handle only).
- Post-turn background updates MUST be tagged with (session_id, run_id) and isolated
  so they NEVER pollute the next formal output or claim.
"""

from __future__ import annotations

from ..acp_shared import SharedACPAdapter
from ..base import AgentProfileConfig, CapabilityMatrix, ProbeResult


class KimiCodeACPAdapter(SharedACPAdapter):
    adapter_id = "kimi"

    def validate_config(self, profile: AgentProfileConfig) -> list[str]:
        issues: list[str] = []
        if not profile.executable.strip():
            issues.append("缺少 kimi 可执行程序配置")
        if "acp" not in profile.args:
            issues.append("Kimi Code CLI ACP 参数应包含 'acp'")
        if not profile.model_id:
            issues.append("未选择 Kimi 模型 ID")
        allowed = self.supported_efforts(profile.model_id)
        if profile.reasoning_effort and profile.reasoning_effort not in allowed:
            issues.append(f"所选思考强度 '{profile.reasoning_effort}' 不受模型 '{profile.model_id}' 支持（可选：{allowed}）")
        return issues

    def supported_efforts(self, model_id: str | None = None) -> list[str]:
        selected = (model_id or "k3.1-pro").lower()
        if "pro" in selected or "coding" in selected:
            return ["low", "medium", "high", "xhigh"]
        return ["off", "low", "medium", "high"]

    def default_effort(self, model_id: str | None = None) -> str:
        selected = (model_id or "k3.1-pro").lower()
        return "high" if ("pro" in selected or "coding" in selected) else "medium"

    def capability_sample(self, model_id: str | None = None) -> CapabilityMatrix:
        selected = (model_id or "k3.1-pro").lower()
        # Kimi K3 / K3.1 Pro / K3.2 Flash / kimi-for-coding all support native multimodal vision
        vision_capable = "text-only" not in selected and any(
            tok in selected for tok in ("k3", "kimi-for-coding", "vision")
        )
        return CapabilityMatrix(
            protocol_support={
                "vision": True,
                "file_refs": True,
                "session_resume": True,
                "history_replay": True,  # Distinguishes session/load vs session/resume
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
                message="未配置 kimi 程序路径。",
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
                missing_requirements=[*missing, f"本机未检测到 '{profile.executable}'", "待 M2 完成 kimi acp 实连与隔离验证"],
            )

        return ProbeResult(
            agent_id=self.adapter_id,
            status="detected_unverified_isolation",
            available=False,
            version=ver,
            capabilities=caps,
            models=profile.available_models,
            message=f"{msg}。注意：单轮结束后收到的后台更新将按会话与运行 ID 归档，绝不混入正式结论。",
            missing_requirements=[*missing, "待 M2 完成 kimi acp 握手与隔离验证"],
        )
