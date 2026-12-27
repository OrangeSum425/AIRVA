"""DeepSeek Harness ACP Adapter Registration & Contract (Section 6.2).

Official source dev example: `pnpm dsh --profile acp`
- Cannot assume global installation: executable, args, runtime_cwd, and model config are
  explicitly configurable; runtime_cwd may differ from the task's authorized workspace dir.
- History replay is backed by the local SQLite event store.
- Vision defaults to False; when vision is unavailable, only numeric/text audit tasks may dispatch.
"""

from __future__ import annotations

from ..acp_shared import SharedACPAdapter
from ..base import AgentProfileConfig, CapabilityMatrix, ProbeResult


class DeepSeekHarnessACPAdapter(SharedACPAdapter):
    adapter_id = "deepseek"

    def validate_config(self, profile: AgentProfileConfig) -> list[str]:
        issues: list[str] = []
        if not profile.executable.strip():
            issues.append("未配置可执行程序（源码开发示例：pnpm，参数：dsh --profile acp；不假定全局安装）")
        if not profile.runtime_cwd or not str(profile.runtime_cwd).strip():
            issues.append("未配置 DeepSeek Harness 运行程序目录 runtime_cwd（可独立于任务授权目录）")
        if not profile.model_id:
            issues.append("未配置 DeepSeek 模型 ID")
        allowed = self.supported_efforts(profile.model_id)
        if profile.reasoning_effort and profile.reasoning_effort not in allowed:
            issues.append(f"所选思考强度 '{profile.reasoning_effort}' 不受模型 '{profile.model_id}' 支持（可选：{allowed}）")
        return issues

    def supported_efforts(self, model_id: str | None = None) -> list[str]:
        sel = (model_id or "deepseek-v4-pro").lower()
        if "flash" in sel:
            return ["off", "low", "medium", "high"]
        return ["low", "high", "max"]

    def default_effort(self, model_id: str | None = None) -> str:
        sel = (model_id or "deepseek-v4-pro").lower()
        return "medium" if "flash" in sel else "high"

    def capability_sample(self, model_id: str | None = None) -> CapabilityMatrix:
        sel = (model_id or "deepseek-v4-pro").lower()
        # DeepSeek-V4.1-Flash (`deepseek-flash`) supports native multimodal vision;
        # DeepSeek-V4-Pro (`deepseek-v4-pro`) is text-only deep reasoning.
        vision_capable = "flash" in sel or "vision" in sel
        return CapabilityMatrix(
            protocol_support={
                "vision": True,
                "file_refs": True,
                "session_resume": True,
                "history_replay": False,  # Managed by local SQLite event store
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
                message="未配置 DeepSeek Harness 启动程序与源码目录（示例：pnpm dsh --profile acp）。仅使用其自动化能力，缺少读图能力时只派发数值或文字任务。",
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
                missing_requirements=[*missing, "待 M2 验证 DeepSeek Harness ACP 实连"],
            )

        return ProbeResult(
            agent_id=self.adapter_id,
            status="detected_unverified_isolation",
            available=False,
            version=ver,
            capabilities=caps,
            models=profile.available_models,
            message=f"{msg}。历史回放由本地事件库负责；当前模型不含读图能力。",
            missing_requirements=[*missing, "待 M2 完成 ACP 握手与隔离验证"],
        )
