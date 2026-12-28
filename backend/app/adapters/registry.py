"""Central Agent Registry combining the 4 real adapter definitions and the Replay adapter."""

from __future__ import annotations

import json
import uuid
from typing import Any

from ..db import Database, append_event, utc_now_iso
from .antigravity import AntigravityACPAdapter
from .base import AgentAdapter, AgentProfileConfig, ProbeResult
from .codex import CodexAppServerAdapter
from .deepseek import DeepSeekHarnessACPAdapter
from .kimi import KimiCodeACPAdapter
from .replay import ReplayAdapter, VALID_REPLAY_SCENARIOS
from .stdio_rpc import probe_stdio_readiness_stages


class AgentRegistry:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.adapters: dict[str, AgentAdapter] = {
            "codex": CodexAppServerAdapter(),
            "antigravity": AntigravityACPAdapter(),
            "deepseek": DeepSeekHarnessACPAdapter(),
            "kimi": KimiCodeACPAdapter(),
            "replay": ReplayAdapter(),
        }
        self.replay = ReplayAdapter()

    def _row_to_config(self, row: Any) -> AgentProfileConfig:
        return AgentProfileConfig(
            id=row["id"],
            display_name=row["display_name"],
            transport=row["transport"],
            role_default=row["role_default"],
            executable=row["executable"],
            args=json.loads(row["args_json"]),
            runtime_cwd=row["runtime_cwd"],
            config_source=row["config_source"],
            model_id=row["model_id"],
            available_models=json.loads(row["available_models_json"]),
            reasoning_effort=row["reasoning_effort"] if "reasoning_effort" in row.keys() else "medium",
            outbound_policy=json.loads(row["outbound_policy_json"]),
            is_simulated=bool(row["is_simulated"]),
        )

    def _serialize_profile(self, row: Any) -> dict[str, Any]:
        cfg = self._row_to_config(row)
        adapter = self.adapters.get(cfg.id)
        validation_issues = adapter.validate_config(cfg) if adapter else []
        caps = adapter.capability_sample(cfg.model_id) if adapter else None
        proto_caps = json.loads(row["protocol_capabilities_json"])
        model_caps = json.loads(row["model_capabilities_json"])
        native_caps_raw = (
            json.loads(row["native_capabilities_json"])
            if "native_capabilities_json" in row.keys() and row["native_capabilities_json"]
            else {}
        )
        cap_label_map = {
            "skills_list": "项目技能列表",
            "instruction_sources": "实际指令来源",
            "tool_approval": "工具审批拦截",
            "thread_resume": "原线程恢复",
            "sandbox_isolation": "本机只读隔离",
            "model_and_effort": "模型与思考强度",
            "slash_commands": "斜杠命令",
            "file_diff": "文件差异预览",
            "desktop_chat_resume": "旧桌面会话续接",
            "controlled_cwd": "受控运行目录分离",
            "mcp_tools": "MCP 工具调用",
            "native_cards": "原生交互卡片",
            "multi_dir_root": "多目录根扩展",
            "session_load_vs_resume": "历史加载与会话恢复区分",
            "vision_input": "多模态读图输入",
            "background_updates_isolation": "后台迟到更新隔离",
            "project_cwd_match": "项目目录绑定核对",
            "deterministic_replay": "离线确定性回放",
            "resume_mode": "会话恢复模式",
        }
        status_alias = {"policy_disabled": "policy_blocked"}
        native_caps_structured: dict[str, dict[str, str]] = {}
        for k, v in native_caps_raw.items():
            if k == "resume_mode":
                continue
            if isinstance(v, dict):
                native_caps_structured[k] = v
            else:
                st = status_alias.get(str(v), str(v))
                native_caps_structured[k] = {
                    "status": st,
                    "label": cap_label_map.get(k, k),
                }
        if caps:
            # Ensure newly selected model vision flag stays accurate without faking verified status
            model_caps["selected_model_vision"] = caps.model_available["selected_model_vision"]
        supported_efforts = adapter.supported_efforts(cfg.model_id) if adapter else ["low", "medium", "high"]
        supported_efforts_by_model = {
            m: (adapter.supported_efforts(m) if adapter else ["low", "medium", "high"])
            for m in cfg.available_models
        }
        return {
            "id": row["id"],
            "display_name": row["display_name"],
            "transport": row["transport"],
            "role_default": row["role_default"],
            "executable": row["executable"],
            "args": json.loads(row["args_json"]),
            "runtime_cwd": row["runtime_cwd"],
            "config_source": row["config_source"],
            "model_id": row["model_id"],
            "available_models": json.loads(row["available_models_json"]),
            "reasoning_effort": cfg.reasoning_effort,
            "supported_efforts": supported_efforts,
            "supported_efforts_by_model": supported_efforts_by_model,
            "capabilities": {
                "protocol_support": proto_caps,
                "model_available": model_caps,
                "native_capabilities": native_caps_raw,
                "verified_local_isolation": bool(row["verified_isolation"]),
            },
            "native_capabilities": native_caps_structured,
            "probe_status": row["probe_status"],
            "probe_version": row["probe_version"],
            "probe_message": row["probe_message"],
            "can_dispatch_real_task": bool(
                row["probe_status"] == "verified_ready"
                and bool(row["verified_isolation"])
                and not bool(row["is_simulated"])
            ),
            "outbound_policy": json.loads(row["outbound_policy_json"]),
            "is_simulated": bool(row["is_simulated"]),
            "missing_requirements": validation_issues,
            "notes": row["notes"],
            "updated_at": row["updated_at"],
        }

    def list_agents(self) -> list[dict[str, Any]]:
        order = {"codex": 1, "antigravity": 2, "deepseek": 3, "kimi": 4, "replay": 5}
        with self.db.readonly() as conn:
            rows = conn.execute("SELECT * FROM agent_profiles").fetchall()
        items = [self._serialize_profile(r) for r in rows]
        items.sort(key=lambda x: order.get(x["id"], 99))
        return items

    def update_config(self, agent_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        if agent_id not in self.adapters:
            raise KeyError(f"未注册的 Agent: {agent_id}")

        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()
            if not row:
                raise KeyError(f"未找到 Agent 配置: {agent_id}")

            executable = updates.get("executable", row["executable"])
            args = updates.get("args", json.loads(row["args_json"]))
            runtime_cwd = updates.get("runtime_cwd", row["runtime_cwd"])
            model_id = updates.get("model_id", row["model_id"])
            role_default = updates.get("role_default", row["role_default"])
            outbound_policy = updates.get("outbound_policy", json.loads(row["outbound_policy_json"]))
            available_models = json.loads(row["available_models_json"])
            if "available_models" in updates and isinstance(updates["available_models"], list):
                cleaned_models = []
                for m in updates["available_models"]:
                    ms = str(m or "").strip()
                    if ms and ms not in cleaned_models:
                        cleaned_models.append(ms)
                if not cleaned_models:
                    raise ValueError("候选模型列表不能为空")
                available_models = cleaned_models
            explicit_effort = "reasoning_effort" in updates
            reasoning_effort = updates.get("reasoning_effort", row["reasoning_effort"])

            if role_default not in {"author", "reviewer", "extra_reviewer"}:
                raise ValueError(f"非法角色配置: {role_default}")

            # Antigravity/Neon rule: never silently substitute an unavailable model
            if model_id and available_models and model_id not in available_models:
                raise ValueError(
                    f"模型 '{model_id}' 不在 {agent_id} 的可用选项 {available_models} 中，禁止静默切换模型。"
                )

            adapter = self.adapters[agent_id]
            allowed_efforts = adapter.supported_efforts(model_id)
            if explicit_effort:
                if reasoning_effort not in allowed_efforts:
                    raise ValueError(
                        f"模型 '{model_id}' 不支持思考强度 '{reasoning_effort}'（可选：{allowed_efforts}），禁止静默降档。"
                    )
            elif reasoning_effort not in allowed_efforts:
                # When switching ONLY model_id and old effort isn't valid on the new model, use new model's declared default
                reasoning_effort = adapter.default_effort(model_id)

            caps = adapter.capability_sample(model_id)

            conn.execute(
                """
                UPDATE agent_profiles
                SET executable = ?, args_json = ?, runtime_cwd = ?, model_id = ?,
                    available_models_json = ?,
                    reasoning_effort = ?, supported_efforts_json = ?,
                    role_default = ?, outbound_policy_json = ?, config_source = 'local_user_override',
                    model_capabilities_json = ?,
                    probe_status = CASE WHEN executable != ? OR args_json != ? THEN 'unverified' ELSE probe_status END,
                    verified_isolation = CASE WHEN executable != ? OR args_json != ? THEN 0 ELSE verified_isolation END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    str(executable or "").strip(),
                    json.dumps(list(args) if isinstance(args, list) else [], ensure_ascii=False),
                    runtime_cwd if runtime_cwd is not None else None,
                    str(model_id or "").strip(),
                    json.dumps(available_models, ensure_ascii=False),
                    str(reasoning_effort),
                    json.dumps(allowed_efforts, ensure_ascii=False),
                    role_default,
                    json.dumps(outbound_policy, ensure_ascii=False),
                    json.dumps(caps.model_available, ensure_ascii=False),
                    str(executable or "").strip(),
                    json.dumps(list(args) if isinstance(args, list) else [], ensure_ascii=False),
                    str(executable or "").strip(),
                    json.dumps(list(args) if isinstance(args, list) else [], ensure_ascii=False),
                    utc_now_iso(),
                    agent_id,
                ),
            )
            updated = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()
            return self._serialize_profile(updated)

    def probe_agent(self, agent_id: str, *, verify_isolation: bool = False) -> dict[str, Any]:
        if agent_id not in self.adapters:
            raise KeyError(f"未注册的 Agent: {agent_id}")

        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()
            if not row:
                raise KeyError(f"未找到 Agent: {agent_id}")
            cfg = self._row_to_config(row)
            adapter = self.adapters[agent_id]
            result: ProbeResult = adapter.probe(cfg)
            readiness_stages = (
                probe_stdio_readiness_stages(
                    cfg.executable,
                    cfg.args,
                    protocol=cfg.transport,
                    cwd=cfg.runtime_cwd,
                    agent_id=agent_id,
                )
                if not cfg.is_simulated and cfg.executable
                else {
                    "path_detected": False,
                    "desktop_launchable": False,
                    "handshake_verified": False,
                    "real_task_verified": False,
                }
            )
            effective_status = result.status
            resolved_exe_path = readiness_stages.get("resolved_path")
            if not cfg.is_simulated and readiness_stages.get("handshake_verified"):
                effective_status = "detected_unverified_isolation"

            # If a bare default CLI name (e.g. 'codex', 'agy') resolved to a real user-local binary,
            # preserve existing verified_ready if executable didn't change, and record clean status.
            if (
                not cfg.is_simulated
                and row["probe_status"] == "verified_ready"
                and bool(row["verified_isolation"])
                and readiness_stages.get("handshake_verified")
                and not verify_isolation
            ):
                effective_status = "verified_ready"
                keep_iso = 1
            else:
                keep_iso = 1 if result.capabilities.verified_local_isolation else 0

            conn.execute(
                """
                UPDATE agent_profiles
                SET probe_status = ?, probe_version = ?, probe_message = ?,
                    protocol_capabilities_json = ?, model_capabilities_json = ?,
                    verified_isolation = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    effective_status,
                    readiness_stages.get("version_output") or result.version,
                    (
                        f"已通过受控探测与 JSON-RPC 握手（{readiness_stages.get('version_output') or result.version or ''}，路径：{resolved_exe_path}）；点击“隔离抽检”即可启用真实任务调用。"
                        if (not cfg.is_simulated and readiness_stages.get("handshake_verified") and effective_status != "verified_ready")
                        else (row["probe_message"] if effective_status == "verified_ready" else result.message)
                    ),
                    json.dumps(result.capabilities.protocol_support, ensure_ascii=False),
                    json.dumps(result.capabilities.model_available, ensure_ascii=False),
                    keep_iso,
                    utc_now_iso(),
                    agent_id,
                ),
            )
            updated = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()

        isolation_res = None
        if verify_isolation and not cfg.is_simulated and readiness_stages.get("handshake_verified"):
            from ..services.live_executor import LiveAgentExecutor

            isolation_res = LiveAgentExecutor(self.db).verify_agent_isolation(agent_id)
            if isolation_res.get("verified_ready"):
                readiness_stages["real_task_verified"] = True
                effective_status = "verified_ready"
            with self.db.readonly() as conn:
                updated = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()

        serialized = self._serialize_profile(updated)
        serialized["probe_result"] = {
            "status": effective_status,
            "available": result.available or bool(readiness_stages.get("handshake_verified")),
            "version": readiness_stages.get("version_output") or result.version,
            "message": updated["probe_message"],
            "missing_requirements": result.missing_requirements,
            "is_simulated": result.is_simulated,
            "readiness_stages": readiness_stages,
            "isolation_verification": isolation_res,
        }
        return serialized

    def auto_discover_agents(self) -> list[dict[str, Any]]:
        """Read-only auto-discovery across all 4 local CLI profiles (no downloads, no LLM token spend)."""
        results: list[dict[str, Any]] = []
        for aid in ("antigravity", "codex", "deepseek", "kimi"):
            try:
                results.append(self.probe_agent(aid, verify_isolation=False))
            except Exception:
                continue
        return results

    def simulate_contract_scenario(
        self,
        *,
        task_id: str,
        agent_id: str,
        scenario: str,
        artifact_id: str = "N2",
        revision_id: str = "rev_n2_v1",
        prompt_text: str = "",
        model_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        """Run T09 deterministic replay scenario for any of the 4 providers without faking real status."""
        if agent_id not in {"codex", "antigravity", "deepseek", "kimi", "replay"}:
            raise KeyError(f"未注册的 Agent: {agent_id}")
        if scenario not in VALID_REPLAY_SCENARIOS:
            raise ValueError(f"不支持的场景: {scenario}，可选 {VALID_REPLAY_SCENARIOS}")

        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()
            if not row:
                raise KeyError(f"未找到 Agent: {agent_id}")
            cfg = self._row_to_config(row)
            adapter = self.adapters[agent_id]

            effective_model = model_id or cfg.model_id
            if cfg.available_models and effective_model not in cfg.available_models:
                raise ValueError(
                    f"模型 '{effective_model}' 不在 {agent_id} 的可用选项 {cfg.available_models} 中，禁止静默换模型。"
                )
            allowed_efforts = adapter.supported_efforts(effective_model)
            effective_effort = reasoning_effort or cfg.reasoning_effort
            if effective_effort not in allowed_efforts:
                raise ValueError(
                    f"模型 '{effective_model}' 不支持思考强度 '{effective_effort}'（可选：{allowed_efforts}），禁止静默降档。"
                )

            cfg.model_id = effective_model
            cfg.reasoning_effort = effective_effort

            # NOTE: Replay NEVER updates real probe_status to online!
            session = self.replay.open(
                cfg,
                workspace="synthetic_demo",
                role=cfg.role_default,
                policy=cfg.outbound_policy,
            )
            run_id = self.replay.start_turn(
                session,
                {
                    "scenario": scenario,
                    "artifact_id": artifact_id,
                    "revision_id": revision_id,
                    "prompt": prompt_text,
                    "model_id": effective_model,
                    "reasoning_effort": effective_effort,
                },
            )
            norm_events = self.replay.events(session, 0)

            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO agent_runs (
                    id, task_id, agent_profile_id, session_id, bound_role, transport,
                    actual_program_version, actual_model, actual_reasoning_effort,
                    capabilities_snapshot_json, status, is_simulated, started_at, ended_at
                ) VALUES (?, ?, ?, ?, ?, 'replay', 'replay-m0.1', ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    run_id,
                    task_id,
                    agent_id,
                    session.session_id,
                    cfg.role_default,
                    f"{effective_model} [模拟]",
                    effective_effort,
                    json.dumps(adapter.capability_sample(effective_model).to_dict(), ensure_ascii=False),
                    "completed" if scenario == "normal" else "failed",
                    now,
                    now,
                ),
            )

            stored_events = []
            for ev in norm_events:
                stored = append_event(
                    conn,
                    task_id,
                    ev.event_type,
                    {
                        **ev.payload,
                        "model_id": effective_model,
                        "reasoning_effort": effective_effort,
                        "is_background_late": ev.is_background_late,
                        "simulated_notice": "模拟回放事件（不记作实测在线）",
                    },
                    run_id=run_id,
                    role=ev.role,
                    target_revision_id=revision_id,
                )
                stored_events.append(stored)

            return {
                "agent_id": agent_id,
                "model_id": effective_model,
                "reasoning_effort": effective_effort,
                "scenario": scenario,
                "run_id": run_id,
                "session_id": session.session_id,
                "is_simulated": True,
                "counts_as_real_probe": False,
                "events": stored_events,
            }
