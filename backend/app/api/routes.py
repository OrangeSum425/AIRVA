"""REST + SSE HTTP routes (M0 + Round 2 Section 7 full contract)."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..config import APP_VERSION, LOCAL_SESSION_TOKEN, SYNTHETIC_DIR
from ..db import append_event, utc_now_iso
from ..security import sanitize_payload
from ..services.import_export import export_task_snapshot, import_legacy_agent_sync
from ..services.migration import migrate_legacy_runtime
from ..services.review_engine import ActionError


class ActionRequest(BaseModel):
    action_type: str
    request_id: str | None = None
    expected_snapshot_id: str | None = None
    target_entity_version: str | None = None
    run_id: str | None = None
    actor_role: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class ExportRequest(BaseModel):
    format: str = "markdown"
    artifact_id: str | None = None


class ImportLegacyRequest(BaseModel):
    relative_path: str = "legacy_agent_sync.md"


class AgentConfigUpdateRequest(BaseModel):
    executable: str | None = None
    args: list[str] | None = None
    runtime_cwd: str | None = None
    model_id: str | None = None
    available_models: list[str] | None = None
    reasoning_effort: str | None = None
    role_default: str | None = None
    outbound_policy: dict[str, Any] | None = None


class AgentSimulateRequest(BaseModel):
    task_id: str = "task-demo-01"
    scenario: str = "normal"
    artifact_id: str = "N2"
    revision_id: str = "rev_n2_v1"
    prompt: str = ""
    model_id: str | None = None
    reasoning_effort: str | None = None


class ChatSendRequest(BaseModel):
    content: str
    artifact_id: str | None = None
    revision_id: str | None = None
    model_id: str | None = None
    reasoning_effort: str | None = None
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    outbound_scope: dict[str, Any] = Field(default_factory=dict)
    scenario: str = "normal"
    retry_message_id: str | None = None


class MCPCallRequest(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class WorkspaceModeRequest(BaseModel):
    mode: str  # 'real' | 'demo'


class ProjectCreateRequest(BaseModel):
    name: str
    authorized_root: str
    research_question: str = ""
    readonly_inputs: list[str] = Field(default_factory=list)
    output_dir: str = ""
    default_agent_id: str = "codex"


class TaskCreateRequest(BaseModel):
    title: str
    research_question: str = ""
    create_session: bool = True
    session_kind: str = "main_dispatch"
    agent_profile_id: str | None = None


class SessionCreateRequest(BaseModel):
    session_kind: str = "direct_agent"
    agent_profile_id: str = "codex"
    title: str = ""
    resume_capability: str | None = None


class SessionTurnRequest(BaseModel):
    content: str
    artifact_id: str | None = None
    revision_id: str | None = None
    model_id: str | None = None
    reasoning_effort: str | None = None
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    scenario: str = "normal"


class DispatchRequest(BaseModel):
    goal_text: str
    mode: str = "auto_dispatch"  # 'auto_dispatch' | 'direct_agent'
    lead_agent_id: str | None = None
    pinned_agent_id: str | None = None
    available_agent_ids: list[str] | None = None
    scenario: str = "auto"
    input_files: list[str] | None = None
    input_pointer: str | None = None
    expected_sha256: str | None = None
    confirm_dispatch_id: str | None = None
    async_mode: bool = False
    request_id: str | None = None


class SessionResumeRequest(BaseModel):
    actor: str = "human"  # 'human' | 'background'


class TelemetryEventRequest(BaseModel):
    event_kind: str
    session_id: str | None = None
    actor: str = "human"
    detail: str = ""


class PermissionReceiptRequest(BaseModel):
    executed: bool
    exit_code: int = 0
    produced_files: list[str] = Field(default_factory=list)
    note: str = ""


class ApprovalCreateRequest(BaseModel):
    project_id: str
    task_id: str
    category: str
    title: str
    summary: str = ""
    requestor_role: str = "reviewer"
    requestor_agent_id: str | None = None
    session_id: str | None = None
    run_id: str | None = None
    target_snapshot_id: str = ""
    working_dir: str = ""
    action_detail: dict[str, Any] = Field(default_factory=dict)
    affected_files: list[str] = Field(default_factory=list)
    outbound_target: str = "none"
    expected_side_effects: str = ""
    evidence_context: dict[str, Any] = Field(default_factory=dict)
    options: list[str] | None = None
    expires_at: str | None = None


class PermissionDecisionRequest(BaseModel):
    decision: str  # 'allow_once' | 'reject'
    reason: str = ""
    expected_version: int | None = None
    expected_project_id: str | None = None
    expected_session_id: str | None = None
    expected_snapshot_id: str | None = None
    request_id: str | None = None


class InboxDecisionRequest(BaseModel):
    decision_choice: str
    reason: str = ""
    expected_version: int | None = None
    expected_project_id: str | None = None
    expected_snapshot_id: str | None = None
    request_id: str | None = None


class RecordCreateRequest(BaseModel):
    question: str
    statement: str
    record_type: str = "conclusion"
    status: str = "pending_verify"
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    decision_reason: str = ""
    evidence_version: str = ""
    evidence_sha256: str = ""
    artifact_id: str | None = None
    revision_id: str | None = None
    task_id: str | None = None
    source_session_id: str | None = None
    source_dispatch_id: str | None = None
    owner: str = "human"
    upstream_record_ids: list[str] = Field(default_factory=list)
    supersedes_id: str | None = None


class RecordInvalidateRequest(BaseModel):
    reason: str
    new_evidence_sha256: str | None = None


class CrossProjectRefRequest(BaseModel):
    source_project_id: str
    source_record_id: str | None = None
    source_artifact_id: str | None = None
    source_revision_id: str | None = None
    recipient_agent_id: str | None = None
    visible_summary: str = ""


class LegacyMigrateRequest(BaseModel):
    source_runtime_dir: str
    simulate_interrupt: bool = False


def _handle_action_error(exc: ActionError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "ok": False,
            "code": exc.code,
            "detail": exc.message,
            "blocking_reasons": exc.blocking_reasons,
            "current_snapshot_id": exc.current_snapshot_id,
        },
    )


def build_router(ctx: Any, app: FastAPI) -> APIRouter:
    router = APIRouter(prefix="/api")

    def active() -> dict[str, Any]:
        return ctx.active

    def sync_app_state() -> None:
        a = active()
        app.state.paths = a["paths"]
        app.state.db = a["db"]
        app.state.snapshots = a["snapshots"]
        app.state.engine = a["engine"]
        app.state.registry = a["registry"]
        app.state.mcp_facade = a["mcp_facade"]

    # ------------------------------------------------------------------
    # Bootstrap, Workspace Mode (Real vs Isolated Demo), & Lifecycle
    # ------------------------------------------------------------------
    @router.get("/bootstrap")
    def bootstrap(response: Response) -> dict[str, Any]:
        a = active()
        response.set_cookie(
            key="workbench_session",
            value=LOCAL_SESSION_TOKEN,
            httponly=True,
            samesite="strict",
            path="/",
        )
        with a["db"].readonly() as conn:
            ui_row = conn.execute(
                "SELECT value_json FROM ui_state WHERE key = 'workspace_view'"
            ).fetchone()
            tasks = [
                {
                    "id": t["id"],
                    "project_id": t["project_id"],
                    "title": t["title"],
                    "state": t["state"],
                    "review_snapshot_id": t["review_snapshot_id"],
                }
                for t in conn.execute("SELECT id, project_id, title, state, review_snapshot_id FROM tasks").fetchall()
            ]
        projects = a["projects"].list_projects(include_archived=False)
        inbox = a["inbox_records"].list_inbox(status_filter="pending")
        return {
            "app_name": "AIRVA",
            "app_version": APP_VERSION,
            "session_token": LOCAL_SESSION_TOKEN,
            "workspace_mode": ctx.current_mode,
            "mode": "offline_replay_demo" if ctx.current_mode == "demo" else "local_workspace",
            "mode_label": "模拟" if ctx.current_mode == "demo" else "本地工作区",
            "data_dir": str(a["paths"].base_dir),
            "ui_state": json.loads(ui_row["value_json"]) if ui_row else {},
            "projects": projects,
            "tasks": tasks,
            "pending_inbox_count": inbox["pending_count"],
        }

    @router.post("/workspace/mode")
    def switch_workspace_mode(body: WorkspaceModeRequest) -> dict[str, Any]:
        if body.mode not in {"real", "demo"}:
            raise HTTPException(status_code=400, detail="workspace mode 必须为 'real' 或 'demo'")
        ctx.switch_mode(body.mode)
        sync_app_state()
        a = active()
        return {
            "ok": True,
            "workspace_mode": ctx.current_mode,
            "projects": a["projects"].list_projects(include_archived=False),
            "pending_inbox_count": a["inbox_records"].list_inbox(status_filter="pending")["pending_count"],
        }

    @router.get("/desktop/lifecycle-status")
    def desktop_lifecycle_status() -> dict[str, Any]:
        """Used by Windows tray/close handler to decide whether closing hides to tray or exits."""
        a = active()
        with a["db"].readonly() as conn:
            active_dispatches = conn.execute(
                "SELECT id, project_id, goal_text, status FROM dispatches WHERE status IN ('running', 'awaiting_decision')"
            ).fetchall()
            pending_approvals = conn.execute(
                "SELECT COUNT(*) AS c FROM approvals WHERE status = 'pending'"
            ).fetchone()["c"]
            ui_row = conn.execute("SELECT value_json FROM ui_state WHERE key = 'workspace_view'").fetchone()
            ui = json.loads(ui_row["value_json"]) if ui_row else {}
        return {
            "workspace_mode": ctx.current_mode,
            "active_dispatches": [dict(r) for r in active_dispatches],
            "active_count": len(active_dispatches),
            "pending_approvals": int(pending_approvals),
            "should_keep_in_tray": len(active_dispatches) > 0 or int(pending_approvals) > 0 or ui.get("close_behavior") == "always_tray",
            "close_behavior": ui.get("close_behavior", "tray_when_active"),
            "notifications_enabled": bool(ui.get("notifications_enabled", True)),
            "theme": ui.get("theme", "dark"),
        }

    @router.get("/ui-state")
    def get_ui_state() -> dict[str, Any]:
        with active()["db"].readonly() as conn:
            row = conn.execute("SELECT value_json FROM ui_state WHERE key = 'workspace_view'").fetchone()
        return {"ui_state": json.loads(row["value_json"]) if row else {}}

    @router.put("/ui-state")
    def save_ui_state(body: dict[str, Any]) -> dict[str, Any]:
        clean = sanitize_payload(body)
        with active()["db"].transaction() as conn:
            existing = conn.execute("SELECT value_json FROM ui_state WHERE key = 'workspace_view'").fetchone()
            merged = json.loads(existing["value_json"]) if existing else {}
            merged.update(clean)
            conn.execute(
                "INSERT OR REPLACE INTO ui_state (key, value_json, updated_at) VALUES ('workspace_view', ?, ?)",
                (json.dumps(merged, ensure_ascii=False), utc_now_iso()),
            )
        return {"ok": True, "ui_state": merged}

    # ------------------------------------------------------------------
    # Multi-Project APIs (Section 7)
    # ------------------------------------------------------------------
    @router.get("/projects")
    def list_projects(include_archived: bool = Query(default=False)) -> dict[str, Any]:
        return {
            "workspace_mode": ctx.current_mode,
            "projects": active()["projects"].list_projects(include_archived=include_archived),
        }

    @router.post("/projects")
    def create_project(body: ProjectCreateRequest):
        try:
            proj = active()["projects"].create_project(
                name=body.name,
                authorized_root=body.authorized_root,
                research_question=body.research_question,
                readonly_inputs=body.readonly_inputs,
                output_dir=body.output_dir,
                default_agent_id=body.default_agent_id,
            )
            return {"ok": True, "project": proj}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.patch("/projects/{project_id}")
    def patch_project(project_id: str, body: dict[str, Any]):
        try:
            proj = active()["projects"].update_project(project_id, body)
            return {"ok": True, "project": proj}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.get("/projects/{project_id}/tasks")
    def get_project_tasks(project_id: str):
        try:
            return {"project_id": project_id, "tasks": active()["projects"].list_project_tasks(project_id)}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/projects/{project_id}/tasks")
    def create_project_task(project_id: str, body: TaskCreateRequest):
        try:
            created = active()["projects"].create_task(
                project_id,
                title=body.title,
                research_question=body.research_question,
                create_session=body.create_session,
                session_kind=body.session_kind,
                agent_profile_id=body.agent_profile_id,
            )
            return {"ok": True, **created}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.get("/projects/{project_id}/search")
    def search_project(project_id: str, q: str = Query(default="")):
        try:
            return active()["projects"].search_project(project_id, q)
        except ActionError as exc:
            return _handle_action_error(exc)

    # Cross-project authorized references
    @router.post("/tasks/{task_id}/references")
    def add_task_reference(task_id: str, body: CrossProjectRefRequest):
        try:
            ref = active()["projects"].add_cross_project_reference(
                task_id,
                source_project_id=body.source_project_id,
                source_record_id=body.source_record_id,
                source_artifact_id=body.source_artifact_id,
                source_revision_id=body.source_revision_id,
                recipient_agent_id=body.recipient_agent_id,
                visible_summary=body.visible_summary,
            )
            return {"ok": True, "reference": ref}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.get("/tasks/{task_id}/references")
    def list_task_references(task_id: str):
        return {"task_id": task_id, "references": active()["projects"].list_task_references(task_id)}

    @router.post("/references/{ref_id}/revoke")
    def revoke_reference(ref_id: str):
        try:
            return {"ok": True, "reference": active()["projects"].revoke_cross_project_reference(ref_id)}
        except ActionError as exc:
            return _handle_action_error(exc)

    # ------------------------------------------------------------------
    # Independent Sessions & Per-Session ViewState (Section 7)
    # ------------------------------------------------------------------
    @router.post("/tasks/{task_id}/sessions")
    def create_session(task_id: str, body: SessionCreateRequest):
        try:
            s = active()["projects"].create_session(
                task_id,
                session_kind=body.session_kind,
                agent_profile_id=body.agent_profile_id,
                title=body.title,
                resume_capability=body.resume_capability,
            )
            return {"ok": True, "session": s}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.get("/projects/{project_id}/inputs")
    def list_project_inputs(project_id: str):
        a = active()
        with a["db"].readonly() as conn:
            proj = conn.execute("SELECT id, authorized_root FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")
        cands, _ = a["dispatch"].list_project_input_candidates(proj["authorized_root"])
        return {
            "project_id": project_id,
            "inputs": [
                {
                    "rel_path": c["rel_path"],
                    "filename": c["filename"],
                    "pointer": c["pointer"],
                    "sample_key": c["sample_key"],
                    "evidence_ref": c["evidence_ref"],
                    "sha256": c["sha256"],
                }
                for c in cands
            ],
        }

    @router.get("/sessions/{session_id}")
    def get_session(session_id: str, user_opened: bool = Query(default=False)):
        try:
            return active()["projects"].get_session(session_id, user_opened=user_opened)
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.put("/sessions/{session_id}/view")
    def save_session_view(session_id: str, body: dict[str, Any]):
        try:
            return {"ok": True, "view": active()["projects"].save_session_view(session_id, body)}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/sessions/{session_id}/resume")
    def resume_session(session_id: str, body: SessionResumeRequest | None = None):
        try:
            actor = body.actor if body else "human"
            return active()["projects"].resume_session(session_id, actor=actor)
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/sessions/{session_id}/turns")
    def start_session_turn(session_id: str, body: SessionTurnRequest):
        """Direct single-agent turn bound strictly to this session & project (T14, T18 & Codex §2 M1).

        In REAL workspace mode: NEVER falls back to ReplayAdapter or Demo figure N2!
        Requires a server-verified (`verified_ready` + `verified_isolation`) stdio runtime and runs
        through the shared `LiveAgentExecutor`.
        In DEMO workspace mode: allows explicit offline contract replay clearly labeled `is_simulated=1`.
        """
        from ..services.live_executor import LiveAgentExecutor

        a = active()
        try:
            detail = a["projects"].get_session(session_id)
        except ActionError as exc:
            return _handle_action_error(exc)

        sess = detail["session"]
        if not sess["binding_valid"]:
            return JSONResponse(status_code=409, content={"ok": False, "detail": "会话目录绑定冲突，请新建会话。"})

        agent_id = sess["agent_profile_id"] or "codex"
        content = body.content.strip()
        if not content:
            raise HTTPException(status_code=400, detail="消息内容不能为空")

        with a["db"].readonly() as conn:
            proj = conn.execute("SELECT is_demo, authorized_root FROM projects WHERE id = ?", (sess["project_id"],)).fetchone()
            prof = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()
        is_demo_project = bool(proj and proj["is_demo"]) and a["mode"] == "demo"

        if not is_demo_project:
            # REAL WORKSPACE: shared LiveAgentExecutor — block honestly if not verified_ready!
            if not prof or prof["probe_status"] != "verified_ready" or not bool(prof["verified_isolation"]) or bool(prof["is_simulated"]):
                return JSONResponse(
                    status_code=409,
                    content={
                        "ok": False,
                        "code": "agent_not_verified_ready",
                        "live_response": False,
                        "is_simulated": False,
                        "detail": (
                            f"Agent '{agent_id}' 当前探测状态为 '{prof['probe_status'] if prof else 'unknown'}'，"
                            "尚未完成真实连接与只读隔离核验。真实工作区禁止使用模拟回放或演示图件替代真实回答；"
                            "如需离线演示，请切换到独立“离线示例空间”。"
                        ),
                    },
                )

            receipt = LiveAgentExecutor(a["db"]).execute_stdio_turn(
                project_id=sess["project_id"],
                task_id=sess["task_id"],
                session_id=session_id,
                agent_id=agent_id,
                bound_role="author",
                cwd=sess["actual_cwd"],
                prompt=content,
                model_id=body.model_id or sess["model_id"] or None,
                reasoning_effort=body.reasoning_effort or sess["reasoning_effort"] or None,
                permission_decision="deny",
            )
            now = utc_now_iso()
            reply_status = "delivered" if receipt.ok else "error"
            reply_text = receipt.answer_text if receipt.ok else f"实时执行失败：{receipt.error or receipt.status}"
            with a["db"].transaction() as conn:
                if receipt.ok and receipt.provider_session_ref:
                    conn.execute(
                        "UPDATE sessions SET vendor_session_id = ?, updated_at = ? WHERE id = ?",
                        (receipt.provider_session_ref, now, session_id),
                    )
                conn.execute(
                    """
                    INSERT INTO chat_messages (
                        id, task_id, agent_profile_id, session_id, run_id, sender,
                        artifact_id, revision_id, content, model_id, reasoning_effort,
                        attachments_json, outbound_scope_json, status, is_background_late, is_simulated, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'user', ?, ?, ?, ?, ?, ?, '{}', 'delivered', 0, 0, ?)
                    """,
                    (
                        f"msg_{uuid.uuid4().hex[:10]}", sess["task_id"], agent_id, session_id, receipt.run_id,
                        body.artifact_id, body.revision_id, content, receipt.model_id, receipt.reasoning_effort,
                        json.dumps(sanitize_payload(body.attachments), ensure_ascii=False), now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO chat_messages (
                        id, task_id, agent_profile_id, session_id, run_id, sender,
                        artifact_id, revision_id, content, model_id, reasoning_effort,
                        attachments_json, outbound_scope_json, status, is_background_late, is_simulated, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'agent', ?, ?, ?, ?, ?, '[]', '{}', ?, 0, 0, ?)
                    """,
                    (
                        f"msg_{uuid.uuid4().hex[:10]}", sess["task_id"], agent_id, session_id, receipt.run_id,
                        body.artifact_id, body.revision_id, reply_text, receipt.model_id, receipt.reasoning_effort,
                        reply_status, utc_now_iso(),
                    ),
                )
                conn.execute("UPDATE session_views SET draft_text = '', updated_at = ? WHERE session_id = ?", (now, session_id))

            return {
                "ok": receipt.ok,
                "run_id": receipt.run_id,
                "model_id": receipt.model_id,
                "reasoning_effort": receipt.reasoning_effort,
                "live_response": receipt.ok,
                "is_simulated": False,
                "is_test_stub": receipt.is_test_stub,
                "answer": reply_text,
                "session": a["projects"].get_session(session_id),
            }

        # DEMO WORKSPACE ONLY: explicit deterministic contract replay
        try:
            sim = a["registry"].simulate_contract_scenario(
                task_id=sess["task_id"],
                agent_id=agent_id,
                scenario=body.scenario,
                artifact_id=body.artifact_id or "N2",
                revision_id=body.revision_id or "rev_n2_v1",
                prompt_text=content,
                model_id=body.model_id or sess["model_id"] or None,
                reasoning_effort=body.reasoning_effort or sess["reasoning_effort"] or None,
            )
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        reply_texts = []
        reply_status = "delivered"
        for ev in sim["events"]:
            p = ev["payload"]
            if ev["event_type"] == "answer":
                reply_texts.append(p.get("text") or "")
            elif ev["event_type"] in ("error", "permission"):
                reply_status = "error" if ev["event_type"] == "error" else "permission_blocked"
                reply_texts.append(p.get("message") or "")
        reply_content = "\n".join(t for t in reply_texts if t) or "【模拟回放】已完成单 Agent 直接答复。"

        now = utc_now_iso()
        with a["db"].transaction() as conn:
            conn.execute("UPDATE agent_runs SET project_id = ?, session_id = ? WHERE id = ?", (sess["project_id"], session_id, sim["run_id"]))
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, task_id, agent_profile_id, session_id, run_id, sender,
                    artifact_id, revision_id, content, model_id, reasoning_effort,
                    attachments_json, outbound_scope_json, status, is_background_late, is_simulated, created_at
                ) VALUES (?, ?, ?, ?, ?, 'user', ?, ?, ?, ?, ?, ?, '{}', 'delivered', 0, 1, ?)
                """,
                (
                    f"msg_{uuid.uuid4().hex[:10]}", sess["task_id"], agent_id, session_id, sim["run_id"],
                    body.artifact_id, body.revision_id, content, sim["model_id"], sim["reasoning_effort"],
                    json.dumps(sanitize_payload(body.attachments), ensure_ascii=False), now,
                ),
            )
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, task_id, agent_profile_id, session_id, run_id, sender,
                    artifact_id, revision_id, content, model_id, reasoning_effort,
                    attachments_json, outbound_scope_json, status, is_background_late, is_simulated, created_at
                ) VALUES (?, ?, ?, ?, ?, 'agent', ?, ?, ?, ?, ?, '[]', '{}', ?, 0, 1, ?)
                """,
                (
                    f"msg_{uuid.uuid4().hex[:10]}", sess["task_id"], agent_id, session_id, sim["run_id"],
                    body.artifact_id, body.revision_id, reply_content, sim["model_id"], sim["reasoning_effort"],
                    reply_status, utc_now_iso(),
                ),
            )
            # Clear unsent draft after sending
            conn.execute("UPDATE session_views SET draft_text = '', updated_at = ? WHERE session_id = ?", (now, session_id))

        return {
            "ok": True,
            "run_id": sim["run_id"],
            "model_id": sim["model_id"],
            "reasoning_effort": sim["reasoning_effort"],
            "is_simulated": True,
            "session": a["projects"].get_session(session_id),
        }

    @router.post("/runs/{run_id}/cancel")
    def cancel_single_run(run_id: str):
        """Cancel strictly this single run_id AND terminate any live stdio process (T14 & Codex L01–L02)."""
        from ..services.live_executor import cancel_active_run_process

        a = active()
        now = utc_now_iso()
        with a["db"].transaction() as conn:
            row = conn.execute("SELECT * FROM agent_runs WHERE id = ?", (run_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail=f"运行不存在: {run_id}")
            conn.execute(
                "UPDATE agent_runs SET status = 'cancelled', cancelled_at = COALESCE(cancelled_at, ?), ended_at = COALESCE(ended_at, ?) WHERE id = ?",
                (now, now, run_id),
            )
            append_event(
                conn,
                row["task_id"],
                "completed",
                {"action": "single_run_cancelled", "run_id": run_id, "session_id": row["session_id"]},
                run_id=run_id,
                role="human",
            )
        # Terminate live subprocess immediately so late output cannot complete or trigger reviewer!
        process_terminated = cancel_active_run_process(run_id)
        return {
            "ok": True,
            "run_id": run_id,
            "status": "cancelled",
            "cancel_requested": True,
            "process_terminated": process_terminated,
        }

    # ------------------------------------------------------------------
    # Main-Window Dispatch APIs (Section 2.6 & T29–T33)
    # ------------------------------------------------------------------
    @router.get("/tasks/{task_id}/dispatch")
    def get_task_dispatch(task_id: str):
        try:
            return active()["dispatch"].get_dispatch_state(task_id)
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/tasks/{task_id}/dispatch")
    def post_task_dispatch(task_id: str, body: DispatchRequest):
        try:
            return active()["dispatch"].submit_dispatch(
                task_id,
                goal_text=body.goal_text,
                mode=body.mode,
                lead_agent_id=body.lead_agent_id,
                pinned_agent_id=body.pinned_agent_id,
                available_agent_ids=body.available_agent_ids,
                scenario=body.scenario,
                input_files=body.input_files,
                input_pointer=body.input_pointer,
                expected_sha256=body.expected_sha256,
                confirm_dispatch_id=body.confirm_dispatch_id,
                async_mode=body.async_mode,
                idempotency_key=body.request_id,
            )
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/tasks/{task_id}/dispatch/{dispatch_id}/telemetry")
    def post_dispatch_telemetry(task_id: str, dispatch_id: str, body: TelemetryEventRequest):
        try:
            return active()["dispatch"].record_telemetry_event(
                task_id,
                dispatch_id,
                event_kind=body.event_kind,
                session_id=body.session_id,
                actor=body.actor,
                detail=body.detail,
            )
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/tasks/{task_id}/dispatch/{dispatch_id}/cancel")
    def cancel_task_dispatch(task_id: str, dispatch_id: str):
        try:
            return active()["dispatch"].cancel_dispatch(task_id, dispatch_id)
        except ActionError as exc:
            return _handle_action_error(exc)

    # ------------------------------------------------------------------
    # Unified Approval Center / Inbox APIs (Section 2.5 & T24)
    # ------------------------------------------------------------------
    @router.get("/inbox")
    def list_inbox(status: str = Query(default="all"), project_id: str | None = Query(default=None)):
        return active()["inbox_records"].list_inbox(status_filter=status, project_id=project_id)

    @router.get("/inbox/events")
    async def inbox_events(request: Request, after: int = Query(default=0, ge=0), format: str = Query(default="json")):
        if format == "json":
            return active()["inbox_records"].list_inbox_events(after_seq=after)

        async def stream():
            cursor = after
            batch = active()["inbox_records"].list_inbox_events(after_seq=cursor)["events"]
            for ev in batch:
                cursor = ev["seq"]
                yield f"id: {ev['seq']}\nevent: {ev['event_kind']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                await asyncio.sleep(0.8)
                more = active()["inbox_records"].list_inbox_events(after_seq=cursor)["events"]
                for ev in more:
                    cursor = ev["seq"]
                    yield f"id: {ev['seq']}\nevent: {ev['event_kind']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @router.post("/approvals")
    def create_approval(body: ApprovalCreateRequest):
        try:
            apr = active()["inbox_records"].create_approval(**body.model_dump())
            return {"ok": True, "approval": apr}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.get("/inbox/{approval_id}")
    def get_inbox_detail(approval_id: str):
        try:
            return {"approval": active()["inbox_records"].get_approval(approval_id)}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/runs/{run_id}/permissions/{request_id}")
    def post_execution_permission(run_id: str, request_id: str, body: PermissionDecisionRequest):
        try:
            return active()["inbox_records"].decide_execution_permission(
                run_id=run_id,
                request_id=request_id,
                decision=body.decision,
                reason=body.reason,
                expected_version=body.expected_version,
                expected_project_id=body.expected_project_id,
                expected_session_id=body.expected_session_id,
                expected_snapshot_id=body.expected_snapshot_id,
                idempotency_key=body.request_id,
            )
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/runs/{run_id}/permissions/{request_id}/receipt")
    def post_execution_permission_receipt(run_id: str, request_id: str, body: PermissionReceiptRequest):
        try:
            return active()["inbox_records"].record_permission_receipt(
                run_id=run_id,
                request_id=request_id,
                executed=body.executed,
                exit_code=body.exit_code,
                produced_files=body.produced_files,
                note=body.note,
            )
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/inbox/{approval_id}/decisions")
    def post_inbox_decision(approval_id: str, body: InboxDecisionRequest):
        try:
            return active()["inbox_records"].decide_inbox_item(
                approval_id=approval_id,
                decision_choice=body.decision_choice,
                reason=body.reason,
                expected_version=body.expected_version,
                expected_project_id=body.expected_project_id,
                expected_snapshot_id=body.expected_snapshot_id,
                idempotency_key=body.request_id,
            )
        except ActionError as exc:
            return _handle_action_error(exc)

    # ------------------------------------------------------------------
    # Long-term Project Research Records & Impact Propagation (T25)
    # ------------------------------------------------------------------
    @router.get("/projects/{project_id}/records")
    def list_project_records(project_id: str, q: str = Query(default=""), status: str = Query(default="all")):
        try:
            return {
                "project_id": project_id,
                "records": active()["inbox_records"].list_records(project_id, query=q, status_filter=status),
            }
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/projects/{project_id}/records")
    def create_project_record(project_id: str, body: RecordCreateRequest):
        try:
            rec = active()["inbox_records"].create_record(project_id, **body.model_dump())
            return {"ok": True, "record": rec}
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.get("/records/{record_id}/impact")
    def get_record_impact(record_id: str):
        try:
            return active()["inbox_records"].get_record_impact(record_id)
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/records/{record_id}/invalidate")
    def invalidate_record(record_id: str, body: RecordInvalidateRequest):
        try:
            return {
                "ok": True,
                "impact": active()["inbox_records"].propagate_record_invalidation(
                    record_id, reason=body.reason, new_evidence_sha256=body.new_evidence_sha256
                ),
            }
        except ActionError as exc:
            return _handle_action_error(exc)

    # ------------------------------------------------------------------
    # Safe Legacy Runtime Migration (T23)
    # ------------------------------------------------------------------
    @router.post("/migration/import-legacy")
    def post_migrate_legacy(body: LegacyMigrateRequest):
        try:
            res = migrate_legacy_runtime(
                Path(body.source_runtime_dir),
                ctx.base_paths,
                simulate_interrupt=body.simulate_interrupt,
            )
            return res
        except (FileNotFoundError, ValueError, OSError, RuntimeError) as exc:
            return JSONResponse(status_code=400, content={"ok": False, "detail": str(exc)})

    # ------------------------------------------------------------------
    # Agents: list, configure, controlled probe, contract simulation
    # ------------------------------------------------------------------
    @router.get("/agents")
    def get_agents() -> dict[str, Any]:
        return {
            "agents": active()["registry"].list_agents(),
            "replay_mode_active": True,
            "notice": "仅探测显式配置的本机程序，不自动下载、登录或消耗外部额度；模拟不计作实测在线。",
        }

    @router.put("/agents/{agent_id}/config")
    def update_agent_config(agent_id: str, body: AgentConfigUpdateRequest) -> dict[str, Any]:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        try:
            updated = active()["registry"].update_config(agent_id, updates)
            return {"ok": True, "agent": updated}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/agents/auto-discover")
    def auto_discover_agents() -> dict[str, Any]:
        discovered = active()["registry"].auto_discover_agents()
        return {
            "ok": True,
            "discovered": discovered,
            "agents": active()["registry"].list_agents(),
        }

    @router.post("/agents/{agent_id}/probe")
    def probe_agent(agent_id: str, verify_isolation: bool = Query(default=False)) -> dict[str, Any]:
        try:
            res = active()["registry"].probe_agent(agent_id, verify_isolation=verify_isolation)
            return {"ok": True, "agent": res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/agents/{agent_id}/verify-isolation")
    def verify_agent_isolation(agent_id: str) -> dict[str, Any]:
        from ..services.live_executor import LiveAgentExecutor

        try:
            res = LiveAgentExecutor(active()["db"]).verify_agent_isolation(agent_id)
            agents = {x["id"]: x for x in active()["registry"].list_agents()}
            return {"ok": bool(res.get("ok")), "verification": res, "agent": agents.get(agent_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/agents/{agent_id}/simulate")
    def simulate_agent(agent_id: str, body: AgentSimulateRequest) -> dict[str, Any]:
        try:
            res = active()["registry"].simulate_contract_scenario(
                task_id=body.task_id,
                agent_id=agent_id,
                scenario=body.scenario,
                artifact_id=body.artifact_id,
                revision_id=body.revision_id,
                prompt_text=body.prompt,
                model_id=body.model_id,
                reasoning_effort=body.reasoning_effort,
            )
            return {"ok": True, "simulation": res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # M0 Core Figure Review, Events (SSE + JSON), Revisions, Actions, Export, Import
    # ------------------------------------------------------------------
    @router.get("/tasks/{task_id}")
    def get_task(task_id: str) -> dict[str, Any]:
        state = active()["engine"].get_task_state(task_id)
        if not state:
            raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")
        return state

    @router.get("/tasks/{task_id}/events")
    async def task_events(
        task_id: str,
        request: Request,
        after: int = Query(default=0, ge=0),
        format: str = Query(default="sse"),
        once: bool = Query(default=False),
    ):
        a = active()
        state = a["engine"].get_task_state(task_id)
        if not state:
            raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")

        last_id_hdr = request.headers.get("last-event-id")
        cursor = after
        if last_id_hdr and last_id_hdr.isdigit():
            cursor = max(cursor, int(last_id_hdr))

        if format == "json":
            evts = a["engine"].list_events(task_id, after_seq=cursor)
            last_seq = evts[-1]["seq"] if evts else cursor
            return {"events": evts, "last_seq": last_seq}

        async def event_stream():
            nonlocal cursor
            batch = a["engine"].list_events(task_id, after_seq=cursor)
            for ev in batch:
                cursor = ev["seq"]
                yield f"id: {ev['seq']}\nevent: {ev['event_type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
            if once:
                return
            idle_ticks = 0
            while True:
                if await request.is_disconnected():
                    break
                await asyncio.sleep(0.7)
                new_evts = a["engine"].list_events(task_id, after_seq=cursor)
                if new_evts:
                    idle_ticks = 0
                    for ev in new_evts:
                        cursor = ev["seq"]
                        yield f"id: {ev['seq']}\nevent: {ev['event_type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                else:
                    idle_ticks += 1
                    if idle_ticks % 20 == 0:
                        yield f": keepalive cursor={cursor}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    @router.get("/revisions/{revision_id}")
    def get_revision(revision_id: str) -> dict[str, Any]:
        meta = active()["engine"].get_revision_metadata(revision_id)
        if not meta:
            raise HTTPException(status_code=404, detail=f"版本不存在: {revision_id}")
        return meta

    @router.get("/revisions/{revision_id}/content")
    def get_revision_content(revision_id: str, download: bool = Query(default=False)):
        try:
            raw_bytes, media_type, filename = active()["engine"].get_revision_content_bytes(revision_id)
        except ActionError as exc:
            return _handle_action_error(exc)
        headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return Response(content=raw_bytes, media_type=media_type, headers=headers)

    @router.post("/tasks/{task_id}/actions")
    def post_action(task_id: str, body: ActionRequest):
        try:
            return active()["engine"].execute_action(
                task_id,
                body.action_type,
                body.payload,
                request_id=body.request_id,
                expected_snapshot_id=body.expected_snapshot_id,
                target_entity_version=body.target_entity_version,
                run_id=body.run_id,
                actor_role_hint=body.actor_role,
            )
        except ActionError as exc:
            return _handle_action_error(exc)

    @router.post("/tasks/{task_id}/export")
    def post_export(task_id: str, body: ExportRequest) -> dict[str, Any]:
        if body.format not in {"markdown", "json", "presentation_note"}:
            raise HTTPException(status_code=400, detail="format 必须为 markdown | json | presentation_note")
        try:
            a = active()
            result = export_task_snapshot(a["engine"], a["paths"].exports_dir, task_id, fmt=body.format, artifact_id=body.artifact_id)
            return {"ok": True, "export": result}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/tasks/{task_id}/import-legacy")
    def post_import_legacy(task_id: str, body: ImportLegacyRequest) -> dict[str, Any]:
        try:
            imported = import_legacy_agent_sync(active()["db"], task_id, authorized_root=SYNTHETIC_DIR, relative_path=body.relative_path)
            return {"ok": True, "import": imported}
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Per-Agent Isolated Chat (legacy M0 route preserved cleanly)
    @router.get("/tasks/{task_id}/chat/{agent_id}")
    def get_agent_chat(task_id: str, agent_id: str) -> dict[str, Any]:
        with active()["db"].readonly() as conn:
            agent = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()
            if not agent:
                raise HTTPException(status_code=404, detail=f"未注册的 Agent: {agent_id}")
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE task_id = ? AND agent_profile_id = ? ORDER BY created_at ASC, rowid ASC",
                (task_id, agent_id),
            ).fetchall()
        return {
            "task_id": task_id,
            "agent_id": agent_id,
            "session_id": f"sess_chat_{task_id}_{agent_id}",
            "isolated_context_notice": "独立会话上下文：切换其他 Agent 时不会自动转发本会话全文。",
            "messages": [
                {
                    "id": r["id"],
                    "session_id": r["session_id"],
                    "run_id": r["run_id"],
                    "sender": r["sender"],
                    "artifact_id": r["artifact_id"],
                    "revision_id": r["revision_id"],
                    "content": r["content"],
                    "model_id": r["model_id"],
                    "reasoning_effort": r["reasoning_effort"],
                    "attachments": json.loads(r["attachments_json"]),
                    "outbound_scope": json.loads(r["outbound_scope_json"]),
                    "status": r["status"],
                    "is_background_late": bool(r["is_background_late"]),
                    "is_simulated": bool(r["is_simulated"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ],
        }

    @router.post("/tasks/{task_id}/chat/{agent_id}")
    def post_agent_chat(task_id: str, agent_id: str, body: ChatSendRequest) -> dict[str, Any]:
        a = active()
        content = body.content.strip()
        if not content:
            raise HTTPException(status_code=400, detail="消息内容不能为空")

        session_id = f"sess_chat_{task_id}_{agent_id}"
        user_msg_id = f"msg_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()

        try:
            sim = a["registry"].simulate_contract_scenario(
                task_id=task_id,
                agent_id=agent_id,
                scenario=body.scenario,
                artifact_id=body.artifact_id or "N2",
                revision_id=body.revision_id or "rev_n2_v1",
                prompt_text=content,
                model_id=body.model_id,
                reasoning_effort=body.reasoning_effort,
            )
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        reply_texts = []
        late_bg_texts = []
        reply_status = "delivered"
        for ev in sim["events"]:
            p = ev["payload"]
            if p.get("is_background_late"):
                late_bg_texts.append(p.get("detail") or "")
            elif ev["event_type"] == "answer":
                reply_texts.append(p.get("text") or "")
            elif ev["event_type"] in ("error", "permission"):
                reply_status = "error" if ev["event_type"] == "error" else "permission_blocked"
                reply_texts.append(p.get("message") or "")
        reply_content = "\n".join(t for t in reply_texts if t) or "【模拟回放】已完成。"

        with a["db"].transaction() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, task_id, agent_profile_id, session_id, run_id, sender,
                    artifact_id, revision_id, content, model_id, reasoning_effort,
                    attachments_json, outbound_scope_json, status, is_background_late, is_simulated, created_at
                ) VALUES (?, ?, ?, ?, ?, 'user', ?, ?, ?, ?, ?, ?, ?, 'delivered', 0, 1, ?)
                """,
                (
                    user_msg_id, task_id, agent_id, session_id, sim["run_id"],
                    body.artifact_id, body.revision_id, content, sim["model_id"], sim["reasoning_effort"],
                    json.dumps(sanitize_payload(body.attachments), ensure_ascii=False),
                    json.dumps(sanitize_payload(body.outbound_scope), ensure_ascii=False), now,
                ),
            )
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, task_id, agent_profile_id, session_id, run_id, sender,
                    artifact_id, revision_id, content, model_id, reasoning_effort,
                    attachments_json, outbound_scope_json, status, is_background_late, is_simulated, created_at
                ) VALUES (?, ?, ?, ?, ?, 'agent', ?, ?, ?, ?, ?, '[]', '{}', ?, 0, 1, ?)
                """,
                (
                    f"msg_{uuid.uuid4().hex[:10]}", task_id, agent_id, session_id, sim["run_id"],
                    body.artifact_id, body.revision_id, reply_content, sim["model_id"], sim["reasoning_effort"],
                    reply_status, utc_now_iso(),
                ),
            )
            for bg in late_bg_texts:
                conn.execute(
                    """
                    INSERT INTO chat_messages (
                        id, task_id, agent_profile_id, session_id, run_id, sender,
                        artifact_id, revision_id, content, model_id, reasoning_effort,
                        attachments_json, outbound_scope_json, status, is_background_late, is_simulated, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'system_background', ?, ?, ?, ?, ?, '[]', '{}', 'background_late', 1, 1, ?)
                    """,
                    (
                        f"msg_{uuid.uuid4().hex[:10]}", task_id, agent_id, session_id, sim["run_id"],
                        body.artifact_id, body.revision_id, bg, sim["model_id"], sim["reasoning_effort"], utc_now_iso(),
                    ),
                )

        return {
            "ok": True,
            "run_id": sim["run_id"],
            "model_id": sim["model_id"],
            "reasoning_effort": sim["reasoning_effort"],
            "is_simulated": True,
            "reply_status": reply_status,
            "chat": get_agent_chat(task_id, agent_id),
        }

    # Optional MCP Facade
    @router.get("/mcp/tools")
    def list_mcp_tools() -> dict[str, Any]:
        return {"enabled": True, "tools": active()["mcp_facade"].list_tools()}

    @router.post("/mcp/call")
    def call_mcp_tool(body: MCPCallRequest):
        try:
            return {"ok": True, "result": active()["mcp_facade"].call_tool(body.tool_name, body.arguments)}
        except ActionError as exc:
            return _handle_action_error(exc)

    return router
