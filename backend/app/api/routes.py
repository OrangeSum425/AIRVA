"""REST + SSE HTTP routes (Section 7)."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..adapters.registry import AgentRegistry
from ..config import LOCAL_SESSION_TOKEN, RuntimePaths, SYNTHETIC_DIR
from ..db import Database, append_event, utc_now_iso
from ..mcp.tools import MCPToolFacade
from ..security import sanitize_payload
from ..services.import_export import export_task_snapshot, import_legacy_agent_sync
from ..services.review_engine import ActionError, ReviewEngine


class ActionRequest(BaseModel):
    action_type: str
    request_id: str | None = None
    expected_snapshot_id: str | None = None
    target_entity_version: str | None = None
    run_id: str | None = None
    actor_role: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class ExportRequest(BaseModel):
    format: str = "markdown"  # 'markdown' | 'json' | 'presentation_note'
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
    scenario: str = "normal"  # normal | permission_denied | no_vision | missing_auth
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


def build_router(
    db: Database,
    engine: ReviewEngine,
    registry: AgentRegistry,
    mcp_facade: MCPToolFacade,
    paths: RuntimePaths,
) -> APIRouter:
    router = APIRouter(prefix="/api")

    # ------------------------------------------------------------------
    # Bootstrap & Persisted UI State
    # ------------------------------------------------------------------
    @router.get("/bootstrap")
    def bootstrap(response: Response) -> dict[str, Any]:
        """Issue local session token cookie + return persisted UI state and available tasks."""
        response.set_cookie(
            key="workbench_session",
            value=LOCAL_SESSION_TOKEN,
            httponly=True,
            samesite="strict",
            path="/",
        )
        with db.readonly() as conn:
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
        return {
            "session_token": LOCAL_SESSION_TOKEN,
            "mode": "offline_replay_m0",
            "mode_label": "模拟",
            "ui_state": json.loads(ui_row["value_json"]) if ui_row else {},
            "tasks": tasks,
        }

    @router.get("/ui-state")
    def get_ui_state() -> dict[str, Any]:
        with db.readonly() as conn:
            row = conn.execute("SELECT value_json FROM ui_state WHERE key = 'workspace_view'").fetchone()
        return {"ui_state": json.loads(row["value_json"]) if row else {}}

    @router.put("/ui-state")
    def save_ui_state(body: dict[str, Any]) -> dict[str, Any]:
        clean = sanitize_payload(body)
        with db.transaction() as conn:
            existing = conn.execute("SELECT value_json FROM ui_state WHERE key = 'workspace_view'").fetchone()
            merged = json.loads(existing["value_json"]) if existing else {}
            merged.update(clean)
            conn.execute(
                "INSERT OR REPLACE INTO ui_state (key, value_json, updated_at) VALUES ('workspace_view', ?, ?)",
                (json.dumps(merged, ensure_ascii=False), utc_now_iso()),
            )
        return {"ok": True, "ui_state": merged}

    # ------------------------------------------------------------------
    # Agents: list, configure, controlled probe, contract simulation
    # ------------------------------------------------------------------
    @router.get("/agents")
    def get_agents() -> dict[str, Any]:
        return {
            "agents": registry.list_agents(),
            "replay_mode_active": True,
            "notice": "M0 离线回放模式：仅探测显式配置的本机程序，不自动下载、登录或消耗外部额度。",
        }

    @router.put("/agents/{agent_id}/config")
    def update_agent_config(agent_id: str, body: AgentConfigUpdateRequest) -> dict[str, Any]:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        try:
            updated = registry.update_config(agent_id, updates)
            return {"ok": True, "agent": updated}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/agents/{agent_id}/probe")
    def probe_agent(agent_id: str) -> dict[str, Any]:
        try:
            res = registry.probe_agent(agent_id)
            return {"ok": True, "agent": res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/agents/{agent_id}/simulate")
    def simulate_agent(agent_id: str, body: AgentSimulateRequest) -> dict[str, Any]:
        try:
            res = registry.simulate_contract_scenario(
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
    # Tasks, Events (SSE + JSON), Revisions, Actions, Export, Import
    # ------------------------------------------------------------------
    @router.get("/tasks/{task_id}")
    def get_task(task_id: str) -> dict[str, Any]:
        state = engine.get_task_state(task_id)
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
        state = engine.get_task_state(task_id)
        if not state:
            raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")

        # Respect standard SSE Last-Event-ID header for seamless disconnect resume
        last_id_hdr = request.headers.get("last-event-id")
        cursor = after
        if last_id_hdr and last_id_hdr.isdigit():
            cursor = max(cursor, int(last_id_hdr))

        if format == "json":
            evts = engine.list_events(task_id, after_seq=cursor)
            last_seq = evts[-1]["seq"] if evts else cursor
            return {"events": evts, "last_seq": last_seq}

        async def event_stream():
            nonlocal cursor
            # Initial catch-up batch
            batch = engine.list_events(task_id, after_seq=cursor)
            for ev in batch:
                cursor = ev["seq"]
                yield f"id: {ev['seq']}\nevent: {ev['event_type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
            if once:
                return
            # Live incremental loop with keepalive ping
            idle_ticks = 0
            while True:
                if await request.is_disconnected():
                    break
                await asyncio.sleep(0.7)
                new_evts = engine.list_events(task_id, after_seq=cursor)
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
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/revisions/{revision_id}")
    def get_revision(revision_id: str) -> dict[str, Any]:
        meta = engine.get_revision_metadata(revision_id)
        if not meta:
            raise HTTPException(status_code=404, detail=f"版本不存在: {revision_id}")
        return meta

    @router.get("/revisions/{revision_id}/content")
    def get_revision_content(revision_id: str, download: bool = Query(default=False)):
        try:
            raw_bytes, media_type, filename = engine.get_revision_content_bytes(revision_id)
        except ActionError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "code": exc.code, "detail": exc.message},
            )
        headers = {
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        }
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return Response(content=raw_bytes, media_type=media_type, headers=headers)

    @router.post("/tasks/{task_id}/actions")
    def post_action(task_id: str, body: ActionRequest):
        try:
            return engine.execute_action(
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

    @router.post("/tasks/{task_id}/export")
    def post_export(task_id: str, body: ExportRequest) -> dict[str, Any]:
        if body.format not in {"markdown", "json", "presentation_note"}:
            raise HTTPException(status_code=400, detail="format 必须为 markdown | json | presentation_note")
        try:
            result = export_task_snapshot(
                engine,
                paths.exports_dir,
                task_id,
                fmt=body.format,
                artifact_id=body.artifact_id,
            )
            return {"ok": True, "export": result}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/tasks/{task_id}/import-legacy")
    def post_import_legacy(task_id: str, body: ImportLegacyRequest) -> dict[str, Any]:
        try:
            imported = import_legacy_agent_sync(
                db,
                task_id,
                authorized_root=SYNTHETIC_DIR,
                relative_path=body.relative_path,
            )
            return {"ok": True, "import": imported}
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Per-Agent Isolated Chat (Section 2.1: NEVER cross-forwards transcripts)
    # ------------------------------------------------------------------
    @router.get("/tasks/{task_id}/chat/{agent_id}")
    def get_agent_chat(task_id: str, agent_id: str) -> dict[str, Any]:
        with db.readonly() as conn:
            agent = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()
            if not agent:
                raise HTTPException(status_code=404, detail=f"未注册的 Agent: {agent_id}")
            rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE task_id = ? AND agent_profile_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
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
        content = body.content.strip()
        if not content:
            raise HTTPException(status_code=400, detail="消息内容不能为空")

        session_id = f"sess_chat_{task_id}_{agent_id}"
        user_msg_id = f"msg_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()

        # Run deterministic replay contract scenario for this agent (offline M0)
        try:
            sim = registry.simulate_contract_scenario(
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

        # Extract visible reply text from normalized replay events (never touching formal claims!)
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

        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, task_id, agent_profile_id, session_id, run_id, sender,
                    artifact_id, revision_id, content, model_id, reasoning_effort,
                    attachments_json, outbound_scope_json,
                    status, is_background_late, is_simulated, created_at
                ) VALUES (?, ?, ?, ?, ?, 'user', ?, ?, ?, ?, ?, ?, ?, 'delivered', 0, 1, ?)
                """,
                (
                    user_msg_id,
                    task_id,
                    agent_id,
                    session_id,
                    sim["run_id"],
                    body.artifact_id,
                    body.revision_id,
                    content,
                    sim["model_id"],
                    sim["reasoning_effort"],
                    json.dumps(sanitize_payload(body.attachments), ensure_ascii=False),
                    json.dumps(sanitize_payload(body.outbound_scope), ensure_ascii=False),
                    now,
                ),
            )
            reply_msg_id = f"msg_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, task_id, agent_profile_id, session_id, run_id, sender,
                    artifact_id, revision_id, content, model_id, reasoning_effort,
                    attachments_json, outbound_scope_json,
                    status, is_background_late, is_simulated, created_at
                ) VALUES (?, ?, ?, ?, ?, 'agent', ?, ?, ?, ?, ?, '[]', '{}', ?, 0, 1, ?)
                """,
                (
                    reply_msg_id,
                    task_id,
                    agent_id,
                    session_id,
                    sim["run_id"],
                    body.artifact_id,
                    body.revision_id,
                    reply_content,
                    sim["model_id"],
                    sim["reasoning_effort"],
                    reply_status,
                    utc_now_iso(),
                ),
            )
            for bg in late_bg_texts:
                conn.execute(
                    """
                    INSERT INTO chat_messages (
                        id, task_id, agent_profile_id, session_id, run_id, sender,
                        artifact_id, revision_id, content, model_id, reasoning_effort,
                        attachments_json, outbound_scope_json,
                        status, is_background_late, is_simulated, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'system_background', ?, ?, ?, ?, ?, '[]', '{}', 'background_late', 1, 1, ?)
                    """,
                    (
                        f"msg_{uuid.uuid4().hex[:10]}",
                        task_id,
                        agent_id,
                        session_id,
                        sim["run_id"],
                        body.artifact_id,
                        body.revision_id,
                        bg,
                        sim["model_id"],
                        sim["reasoning_effort"],
                        utc_now_iso(),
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

    # ------------------------------------------------------------------
    # Optional MCP Facade (reuses ReviewEngine directly)
    # ------------------------------------------------------------------
    @router.get("/mcp/tools")
    def list_mcp_tools() -> dict[str, Any]:
        return {"enabled": True, "tools": mcp_facade.list_tools()}

    @router.post("/mcp/call")
    def call_mcp_tool(body: MCPCallRequest):
        try:
            return {"ok": True, "result": mcp_facade.call_tool(body.tool_name, body.arguments)}
        except ActionError as exc:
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

    return router
