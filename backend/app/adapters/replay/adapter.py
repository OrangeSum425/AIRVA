"""Dedicated Deterministic Offline Replay Adapter (Section 6.2 & T09).

Launches NO real CLI and makes NO network requests.
Always marked is_simulated=True ('模拟') and NEVER masquerades as online or verified real connection.
Replays 4 contract scenarios across all 4 registered providers:
1. normal (including Kimi post-turn background update isolation check)
2. permission_denied
3. no_vision
4. missing_auth
"""

from __future__ import annotations

import uuid
from typing import Any

from ..base import (
    AgentAdapter,
    AgentProfileConfig,
    CapabilityMatrix,
    NormalizedAdapterEvent,
    ProbeResult,
    SessionHandle,
)


VALID_REPLAY_SCENARIOS = ("normal", "permission_denied", "no_vision", "missing_auth")


class ReplayAdapter(AgentAdapter):
    adapter_id = "replay"
    transport_name = "replay"

    def __init__(self) -> None:
        self._sessions: dict[str, SessionHandle] = {}
        self._events: dict[str, list[NormalizedAdapterEvent]] = {}
        self._cancelled_runs: set[str] = set()

    def validate_config(self, profile: AgentProfileConfig) -> list[str]:
        return []

    def capability_sample(self, model_id: str | None = None) -> CapabilityMatrix:
        return CapabilityMatrix(
            protocol_support={
                "vision": True,
                "file_refs": True,
                "session_resume": True,
                "history_replay": True,
                "cancel": True,
                "permission_requests": True,
                "model_selection": False,
                "mcp": True,
            },
            model_available={
                "selected_model_vision": True,
                "available_verified": True,
            },
            verified_local_isolation=False,  # Replay is simulated, NOT verified OS isolation
        )

    def probe(self, profile: AgentProfileConfig) -> ProbeResult:
        return ProbeResult(
            agent_id=self.adapter_id,
            status="simulated",
            available=True,
            version="replay-m0.1",
            capabilities=self.capability_sample(),
            models=["deterministic-replay-v1"],
            message="离线确定性回放适配器已就绪（始终标注“模拟”，不启动外部 CLI，不发起网络请求）。",
            missing_requirements=[],
            is_simulated=True,
        )

    def open(
        self, profile: AgentProfileConfig, workspace: str, role: str, policy: dict[str, Any]
    ) -> SessionHandle:
        sid = f"replay_{profile.id}_{uuid.uuid4().hex[:8]}"
        handle = SessionHandle(
            session_id=sid,
            agent_profile_id=profile.id,
            transport="replay",
            role=role,
            workspace=workspace,
            model_id=f"{profile.model_id} [模拟]",
            reasoning_effort=profile.reasoning_effort,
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
        run_id = f"run_sim_{session_handle.agent_profile_id}_{uuid.uuid4().hex[:8]}"
        session_handle.active_run_id = run_id
        scenario = str(request.get("scenario", "normal"))
        artifact_id = str(request.get("artifact_id", "N2"))
        revision_id = str(request.get("revision_id", "rev_n2_v1"))
        prompt_text = str(request.get("prompt", "")).strip()
        target_agent = session_handle.agent_profile_id

        emitted = self.generate_scenario_events(
            target_agent=target_agent,
            scenario=scenario,
            run_id=run_id,
            session_id=session_handle.session_id,
            role=session_handle.role,
            artifact_id=artifact_id,
            revision_id=revision_id,
            prompt_text=prompt_text,
            model_id=str(request.get("model_id") or session_handle.model_id),
            reasoning_effort=str(request.get("reasoning_effort") or session_handle.reasoning_effort),
        )
        self._events.setdefault(session_handle.session_id, []).extend(emitted)
        session_handle.active_run_id = None
        return run_id

    def generate_scenario_events(
        self,
        *,
        target_agent: str,
        scenario: str,
        run_id: str,
        session_id: str,
        role: str,
        artifact_id: str,
        revision_id: str,
        prompt_text: str = "",
        model_id: str = "",
        reasoning_effort: str = "medium",
    ) -> list[NormalizedAdapterEvent]:
        if scenario not in VALID_REPLAY_SCENARIOS:
            raise ValueError(f"不支持的回放场景: {scenario}")

        events: list[NormalizedAdapterEvent] = []

        if scenario == "normal":
            events.append(
                NormalizedAdapterEvent(
                    event_type="progress",
                    run_id=run_id,
                    session_id=session_id,
                    role=role,
                    payload={
                        "simulated": True,
                        "adapter": target_agent,
                        "model_id": model_id,
                        "reasoning_effort": reasoning_effort,
                        "scenario": "normal",
                        "title": f"[{target_agent} · {model_id} · 思考:{reasoning_effort} · 模拟回放] 读取 {artifact_id}/{revision_id} 结构化证据",
                        "detail": "离线回放模式：不调用真实模型，不保存任何内部思维链。",
                    },
                )
            )
            events.append(
                NormalizedAdapterEvent(
                    event_type="tool",
                    run_id=run_id,
                    session_id=session_id,
                    role=role,
                    payload={
                        "simulated": True,
                        "adapter": target_agent,
                        "tool": "read_evidence_table",
                        "summary": f"校验 {artifact_id} 关联证据 counts_v1 摘要一致。",
                    },
                )
            )
            answer_text = (
                f"【模拟回放 · {target_agent} | {model_id} | 思考强度: {reasoning_effort}】已针对图件 {artifact_id}（版本 {revision_id}）完成核对。"
                + (f"针对提问“{prompt_text}”：" if prompt_text else "")
                + "请以右侧“正式输出”与独立复算面板为准；对话回复不会自动覆写正式结论。"
            )
            events.append(
                NormalizedAdapterEvent(
                    event_type="answer",
                    run_id=run_id,
                    session_id=session_id,
                    role=role,
                    payload={
                        "simulated": True,
                        "adapter": target_agent,
                        "model_id": model_id,
                        "reasoning_effort": reasoning_effort,
                        "scenario": "normal",
                        "artifact_id": artifact_id,
                        "revision_id": revision_id,
                        "text": answer_text,
                    },
                )
            )
            events.append(
                NormalizedAdapterEvent(
                    event_type="completed",
                    run_id=run_id,
                    session_id=session_id,
                    role=role,
                    payload={"simulated": True, "adapter": target_agent, "scenario": "normal", "status": "ok"},
                )
            )
            # Kimi-specific contract: post-turn background update MUST stay tagged & isolated!
            if target_agent == "kimi":
                events.append(
                    NormalizedAdapterEvent(
                        event_type="progress",
                        run_id=run_id,
                        session_id=session_id,
                        role=role,
                        is_background_late=True,
                        payload={
                            "simulated": True,
                            "adapter": "kimi",
                            "background_update": True,
                            "detail": "【Kimi 迟到后台更新（已按 run_id 隔离）】该后台状态更新归属原运行，未并入下一条正式结论。",
                        },
                    )
                )
        elif scenario == "permission_denied":
            perm_id = f"perm_{uuid.uuid4().hex[:8]}"
            events.append(
                NormalizedAdapterEvent(
                    event_type="permission",
                    run_id=run_id,
                    session_id=session_id,
                    role=role,
                    payload={
                        "simulated": True,
                        "adapter": target_agent,
                        "scenario": "permission_denied",
                        "permission_request_id": perm_id,
                        "requested_action": "write_outside_isolated_tmp",
                        "decision": "denied",
                        "message": f"[{target_agent} · 模拟回放] 权限请求 {perm_id} 被拒绝：受限只读策略禁止写授权外路径，任务已停止且未静默绕过。",
                    },
                )
            )
            events.append(
                NormalizedAdapterEvent(
                    event_type="error",
                    run_id=run_id,
                    session_id=session_id,
                    role=role,
                    payload={
                        "simulated": True,
                        "adapter": target_agent,
                        "scenario": "permission_denied",
                        "code": "permission_denied",
                        "message": f"[{target_agent} · 模拟回放] 因权限受拒中止本轮操作；原正式结论与投票状态不受影响。",
                    },
                )
            )
        elif scenario == "no_vision":
            events.append(
                NormalizedAdapterEvent(
                    event_type="error",
                    run_id=run_id,
                    session_id=session_id,
                    role=role,
                    payload={
                        "simulated": True,
                        "adapter": target_agent,
                        "scenario": "no_vision",
                        "code": "vision_capability_unavailable",
                        "message": f"[{target_agent} · 模拟回放] 当前所选模型缺少读图能力（selected_model_vision=false），已拒绝派发视觉审图；仅可分派可验证的数值复算或文字任务，且禁止静默换模型。",
                    },
                )
            )
        elif scenario == "missing_auth":
            events.append(
                NormalizedAdapterEvent(
                    event_type="error",
                    run_id=run_id,
                    session_id=session_id,
                    role=role,
                    payload={
                        "simulated": True,
                        "adapter": target_agent,
                        "scenario": "missing_auth",
                        "code": "missing_authentication",
                        "message": f"[{target_agent} · 模拟回放] 缺少官方客户端登录凭据（未检测到有效会话认证）。请通过官方客户端完成登录；系统不自动登录，模拟模式不记作实测在线。",
                    },
                )
            )

        return events

    def events(self, session_handle: SessionHandle, after_seq: int = 0) -> list[NormalizedAdapterEvent]:
        return self._events.get(session_handle.session_id, [])[after_seq:]

    def answer_permission(self, request_id: str, decision: str) -> dict[str, Any]:
        return {"request_id": request_id, "decision": decision, "acknowledged": True, "simulated": True}

    def cancel(self, run_id: str) -> str:
        self._cancelled_runs.add(run_id)
        return "stopped"

    def close(self, session_handle: SessionHandle) -> str:
        if session_handle.session_id not in self._sessions:
            return "unknown"
        session_handle.closed = True
        return "closed"
