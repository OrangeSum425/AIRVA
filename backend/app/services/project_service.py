"""Multi-project management, physical path conflict detection, session isolation & cross-project refs.

Implements Round 2 Section 2.2 & T12–T16, T18–T19:
- Register existing local directories (with or without Git) without moving data or scanning large disks.
- Detect physical path conflicts: same root, parent/child nesting, symlink/Windows junction aliases.
- Project-scoped search by default; cross-project material sharing requires explicit authorized reference.
- Per-session view state (selected artifact, revision, point, unsent draft, attachments, scroll position).
- Archiving never deletes files or silently cancels active runs.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from ..db import Database, append_event, append_inbox_event, record_dispatch_telemetry, refresh_task_snapshot, utc_now_iso
from ..security import _is_link_or_junction, sanitize_payload
from .review_engine import ActionError


def _norm_real(path_str: str) -> tuple[Path, bool]:
    """Return (resolved_real_path, is_link_or_junction)."""
    p = Path(path_str)
    is_link = _is_link_or_junction(p)
    try:
        real = Path(os.path.realpath(p))
    except OSError:
        real = p.resolve(strict=False)
    return real, is_link


def detect_path_conflicts(
    conn: sqlite3.Connection,
    project_id: str,
    root_path: str,
    readonly_inputs: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Detect physical path overlaps (same root, parent-child, junction alias) against all other active projects."""
    conflicts: list[dict[str, Any]] = []
    if not root_path:
        return conflicts

    this_real, this_is_link = _norm_real(root_path)
    if this_is_link:
        conflicts.append(
            {
                "kind": "junction_alias",
                "severity": "warning",
                "other_project_id": None,
                "message": f"项目目录包含符号链接或 Windows 联接点，实际物理路径为 {this_real}",
            }
        )

    others = conn.execute(
        "SELECT id, name, authorized_root, readonly_inputs_json FROM projects WHERE id != ? AND is_archived = 0",
        (project_id,),
    ).fetchall()

    for o in others:
        other_real, _ = _norm_real(o["authorized_root"])
        if this_real == other_real:
            conflicts.append(
                {
                    "kind": "same_root",
                    "severity": "blocking_write_overlap",
                    "other_project_id": o["id"],
                    "other_project_name": o["name"],
                    "message": f"与项目“{o['name']}”共享同一物理目录（{this_real}）；同名文件写入将串行保护，仅靠目录无法实现权限隔离。",
                }
            )
            continue

        try:
            this_real.relative_to(other_real)
            conflicts.append(
                {
                    "kind": "nested_child",
                    "severity": "warning",
                    "other_project_id": o["id"],
                    "other_project_name": o["name"],
                    "message": f"当前目录位于项目“{o['name']}”目录内部（父子嵌套），两项目存在天然文件系统可达性。",
                }
            )
            continue
        except ValueError:
            pass

        try:
            other_real.relative_to(this_real)
            conflicts.append(
                {
                    "kind": "nested_parent",
                    "severity": "warning",
                    "other_project_id": o["id"],
                    "other_project_name": o["name"],
                    "message": f"当前目录包含项目“{o['name']}”的子目录（父子嵌套），请谨慎授予写权限。",
                }
            )
            continue
        except ValueError:
            pass

    # Detect shared read-only inputs (informational, explicitly permitted)
    for ro in readonly_inputs or []:
        ro_real, _ = _norm_real(ro)
        for o in others:
            other_ros = json.loads(o["readonly_inputs_json"] or "[]")
            if any(_norm_real(x)[0] == ro_real for x in other_ros):
                conflicts.append(
                    {
                        "kind": "shared_readonly",
                        "severity": "info",
                        "other_project_id": o["id"],
                        "other_project_name": o["name"],
                        "message": f"与项目“{o['name']}”显式共享只读输入目录（{ro_real}）。",
                    }
                )

    return conflicts


class ProjectService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_projects(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        with self.db.readonly() as conn:
            where = "" if include_archived else "WHERE is_archived = 0"
            rows = conn.execute(
                f"SELECT * FROM projects {where} ORDER BY is_pinned DESC, updated_at DESC"
            ).fetchall()
            result = []
            for p in rows:
                tasks = conn.execute(
                    "SELECT id, title, state, updated_at FROM tasks WHERE project_id = ? ORDER BY updated_at DESC",
                    (p["id"],),
                ).fetchall()
                pending_approvals = conn.execute(
                    "SELECT COUNT(*) AS c FROM approvals WHERE project_id = ? AND status = 'pending'",
                    (p["id"],),
                ).fetchone()["c"]
                active_runs = conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM agent_runs r
                    JOIN tasks t ON t.id = r.task_id
                    WHERE t.project_id = ? AND r.status = 'active'
                    """,
                    (p["id"],),
                ).fetchone()["c"]
                active_dispatches = conn.execute(
                    "SELECT COUNT(*) AS c FROM dispatches WHERE project_id = ? AND status IN ('running', 'awaiting_decision')",
                    (p["id"],),
                ).fetchone()["c"]
                record_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM research_records WHERE project_id = ?",
                    (p["id"],),
                ).fetchone()["c"]

                # Human-readable Chinese status (Section 2.3)
                if pending_approvals > 0:
                    display_status = f"待处理 {pending_approvals}"
                elif active_dispatches > 0:
                    display_status = "运行中"
                elif any(t["state"] == "ESCALATED" for t in tasks):
                    display_status = "待裁决"
                elif any(t["state"] == "PAUSED" for t in tasks):
                    display_status = "已暂停"
                else:
                    display_status = "空闲"

                ro_inputs = json.loads(p["readonly_inputs_json"] or "[]")
                conflicts = detect_path_conflicts(conn, p["id"], p["authorized_root"], ro_inputs)

                result.append(
                    {
                        "id": p["id"],
                        "name": p["name"],
                        "research_question": p["research_question"],
                        "authorized_root": p["authorized_root"],
                        "has_git": (Path(p["authorized_root"]) / ".git").exists()
                        if p["authorized_root"]
                        else False,
                        "delivery_scope": p["delivery_scope"],
                        "status": p["status"],
                        "display_status": display_status,
                        "status_label": display_status,
                        "is_pinned": bool(p["is_pinned"]),
                        "is_archived": bool(p["is_archived"]),
                        "is_demo": bool(p["is_demo"]),
                        "readonly_inputs": ro_inputs,
                        "output_dir": p["output_dir"],
                        "instruction_source": p["instruction_source"],
                        "default_agent_id": p["default_agent_id"],
                        "model_prefs": json.loads(p["model_prefs_json"] or "{}"),
                        "allowed_tools": json.loads(p["allowed_tools_json"] or "[]"),
                        "outbound_scope": json.loads(p["outbound_scope_json"] or "{}"),
                        "config_version": p["config_version"],
                        "last_task_id": p["last_task_id"],
                        "last_session_id": p["last_session_id"],
                        "pending_approvals": int(pending_approvals),
                        "active_runs": int(active_runs),
                        "active_dispatches": int(active_dispatches),
                        "running_count": int(active_dispatches),
                        "task_count": len(tasks),
                        "record_count": int(record_count),
                        "path_conflicts": conflicts,
                        "isolation_enforced": False,
                        "isolation_notice": "仅凭工作目录不同无法强制隔离进程权限（本机系统级只读沙箱：未验证）。",
                        "tasks": [
                            {
                                "id": t["id"],
                                "title": t["title"],
                                "state": t["state"],
                                "updated_at": t["updated_at"],
                            }
                            for t in tasks
                        ],
                        "updated_at": p["updated_at"],
                    }
                )
            return result

    def create_project(
        self,
        *,
        name: str,
        authorized_root: str,
        research_question: str = "",
        readonly_inputs: list[str] | None = None,
        output_dir: str = "",
        default_agent_id: str = "codex",
        is_demo: bool = False,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ActionError(400, "项目名称不能为空")
        if not authorized_root.strip():
            raise ActionError(400, "必须提供本地项目目录")

        root_path = Path(authorized_root.strip())
        if not root_path.exists() or not root_path.is_dir():
            raise ActionError(400, f"目录不存在或不是文件夹：{authorized_root}")

        project_id = f"proj_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        ro_list = [str(Path(x).resolve()) for x in (readonly_inputs or []) if str(x).strip()]

        with self.db.transaction() as conn:
            conflicts = detect_path_conflicts(conn, project_id, str(root_path), ro_list)
            conn.execute(
                """
                INSERT INTO projects (
                    id, name, research_question, authorized_root, delivery_scope,
                    participants_json, checklist_template_json, budget_json, status,
                    is_pinned, is_archived, is_demo, readonly_inputs_json, output_dir,
                    instruction_source, default_agent_id, model_prefs_json, allowed_tools_json,
                    outbound_scope_json, config_version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '[]', '{}', '{"max_review_rounds":6}', 'active', 0, 0, ?, ?, ?, ?, ?, '{}', '["read_evidence","independent_recompute"]', '{"allow_external_send":false,"allowed_materials":["local_only"]}', 1, ?, ?)
                """,
                (
                    project_id,
                    clean_name,
                    research_question.strip() or f"{clean_name} 研究任务",
                    str(root_path.resolve()),
                    "按任务实际目标确定交付范围",
                    1 if is_demo else 0,
                    json.dumps(ro_list, ensure_ascii=False),
                    output_dir.strip() or str(root_path.resolve()),
                    "项目本地配置",
                    default_agent_id,
                    now,
                    now,
                ),
            )
        projects = self.list_projects(include_archived=True)
        created = next(p for p in projects if p["id"] == project_id)
        created["path_conflicts"] = conflicts
        return created

    def update_project(self, project_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not row:
                raise ActionError(404, f"项目不存在: {project_id}")

            # Archive protection: never archive silently if active dispatches exist unless forced
            if updates.get("is_archived") is True and not updates.get("confirm_with_active"):
                active = conn.execute(
                    "SELECT id, goal_text FROM dispatches WHERE project_id = ? AND status IN ('running', 'awaiting_decision', 'pending_independent_review', 'awaiting_evidence')",
                    (project_id,),
                ).fetchall()
                pending_aprs = conn.execute(
                    "SELECT id, title FROM approvals WHERE project_id = ? AND status IN ('pending', 'deferred')",
                    (project_id,),
                ).fetchall()
                if active or pending_aprs:
                    reasons = [f"{a['id']}: {a['goal_text']}" for a in active] + [
                        f"{p['id']}: {p['title']}" for p in pending_aprs
                    ]
                    raise ActionError(
                        409,
                        f"项目存在 {len(reasons)} 个进行中任务或待处理审批，请先确认处理方式再归档（归档不会删除任何本地文件或强杀运行）。",
                        code="archive_has_active_tasks",
                        blocking_reasons=reasons,
                    )

            name = str(updates.get("name", row["name"])).strip() or row["name"]
            rq = str(updates.get("research_question", row["research_question"]))
            is_pinned = 1 if updates.get("is_pinned", bool(row["is_pinned"])) else 0
            is_archived = 1 if updates.get("is_archived", bool(row["is_archived"])) else 0
            ro_inputs = updates.get("readonly_inputs", json.loads(row["readonly_inputs_json"] or "[]"))
            output_dir = str(updates.get("output_dir", row["output_dir"]))
            instruction_source = str(updates.get("instruction_source", row["instruction_source"]))
            default_agent_id = str(updates.get("default_agent_id", row["default_agent_id"]))
            model_prefs = updates.get("model_prefs", json.loads(row["model_prefs_json"] or "{}"))
            allowed_tools = updates.get("allowed_tools", json.loads(row["allowed_tools_json"] or "[]"))
            outbound_scope = updates.get("outbound_scope", json.loads(row["outbound_scope_json"] or "{}"))
            last_task_id = updates.get("last_task_id", row["last_task_id"])
            last_session_id = updates.get("last_session_id", row["last_session_id"])

            conn.execute(
                """
                UPDATE projects
                SET name = ?, research_question = ?, is_pinned = ?, is_archived = ?,
                    readonly_inputs_json = ?, output_dir = ?, instruction_source = ?,
                    default_agent_id = ?, model_prefs_json = ?, allowed_tools_json = ?,
                    outbound_scope_json = ?, config_version = config_version + 1,
                    last_task_id = ?, last_session_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name,
                    rq,
                    is_pinned,
                    is_archived,
                    json.dumps(ro_inputs, ensure_ascii=False),
                    output_dir,
                    instruction_source,
                    default_agent_id,
                    json.dumps(model_prefs, ensure_ascii=False),
                    json.dumps(allowed_tools, ensure_ascii=False),
                    json.dumps(outbound_scope, ensure_ascii=False),
                    last_task_id,
                    last_session_id,
                    utc_now_iso(),
                    project_id,
                ),
            )
        projects = self.list_projects(include_archived=True)
        return next(p for p in projects if p["id"] == project_id)

    def list_project_tasks(self, project_id: str) -> list[dict[str, Any]]:
        with self.db.readonly() as conn:
            proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                raise ActionError(404, f"项目不存在: {project_id}")
            tasks = conn.execute(
                "SELECT * FROM tasks WHERE project_id = ? ORDER BY updated_at DESC",
                (project_id,),
            ).fetchall()
            out = []
            for t in tasks:
                sessions = conn.execute(
                    "SELECT * FROM sessions WHERE task_id = ? ORDER BY created_at ASC",
                    (t["id"],),
                ).fetchall()
                dispatch = conn.execute(
                    "SELECT id, plan_version, status, progress_summary, goal_text FROM dispatches WHERE task_id = ? ORDER BY plan_version DESC LIMIT 1",
                    (t["id"],),
                ).fetchone()
                art_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM artifacts WHERE task_id = ?", (t["id"],)
                ).fetchone()["c"]
                out.append(
                    {
                        "id": t["id"],
                        "project_id": t["project_id"],
                        "title": t["title"],
                        "research_question": t["research_question"],
                        "state": t["state"],
                        "review_snapshot_id": t["review_snapshot_id"],
                        "artifact_count": int(art_count),
                        "latest_dispatch": dict(dispatch) if dispatch else None,
                        "sessions": [
                            {
                                "id": s["id"],
                                "session_kind": s["session_kind"],
                                "agent_profile_id": s["agent_profile_id"],
                                "model_id": s["model_id"],
                                "reasoning_effort": s["reasoning_effort"],
                                "status": s["status"],
                                "resume_capability": s["resume_capability"],
                                "title": s["title"],
                                "updated_at": s["updated_at"],
                            }
                            for s in sessions
                        ],
                        "updated_at": t["updated_at"],
                    }
                )
            return out

    def create_task(
        self,
        project_id: str,
        *,
        title: str,
        research_question: str = "",
        create_session: bool = True,
        session_kind: str = "main_dispatch",
        agent_profile_id: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                raise ActionError(404, f"项目不存在: {project_id}")

            task_id = f"task_{uuid.uuid4().hex[:10]}"
            now = utc_now_iso()
            clean_title = title.strip() or "新研究任务"
            conn.execute(
                """
                INSERT INTO tasks (
                    id, project_id, title, research_question, delivery_scope, state,
                    max_review_rounds, current_review_round, confirmation_round,
                    required_roles_json, extra_reviewer_required, review_snapshot_id,
                    figure_approved, numeric_approved, ppt_updated, budget_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'DRAFT', 6, 1, 0, '["author","reviewer"]', 0, '', 0, 0, 0, '{"max_review_rounds":6}', ?, ?)
                """,
                (
                    task_id,
                    project_id,
                    clean_title,
                    research_question.strip() or clean_title,
                    "按任务主对话目标与授权范围交付",
                    now,
                    now,
                ),
            )
            snap_id = refresh_task_snapshot(conn, task_id)

            session_dict = None
            if create_session:
                session_dict = self._create_session_in_tx(
                    conn,
                    project=proj,
                    task_id=task_id,
                    session_kind=session_kind,
                    agent_profile_id=agent_profile_id or proj["default_agent_id"] or "codex",
                    title=clean_title,
                )
                conn.execute(
                    "UPDATE projects SET last_task_id = ?, last_session_id = ?, updated_at = ? WHERE id = ?",
                    (task_id, session_dict["id"], now, project_id),
                )

            return {
                "task": {
                    "id": task_id,
                    "project_id": project_id,
                    "title": clean_title,
                    "research_question": research_question.strip() or clean_title,
                    "state": "DRAFT",
                    "review_snapshot_id": snap_id,
                },
                "session": session_dict,
            }

    def _create_session_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        project: sqlite3.Row,
        task_id: str,
        session_kind: str = "direct_agent",
        agent_profile_id: str = "codex",
        title: str = "",
        resume_capability: str | None = None,
    ) -> dict[str, Any]:
        prof = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_profile_id,)).fetchone()
        model_id = prof["model_id"] if prof else ""
        effort = prof["reasoning_effort"] if prof else "medium"
        role = prof["role_default"] if prof else "author"

        if resume_capability is None:
            if agent_profile_id == "antigravity":
                resume_capability = "manual_handoff"  # Official ACP cannot directly resume App/IDE chats
            elif agent_profile_id == "deepseek":
                resume_capability = "history_only"
            else:
                resume_capability = "live_resume"

        sid = f"sess_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO sessions (
                id, project_id, task_id, session_kind, agent_profile_id, bound_role,
                actual_cwd, permission_scope_json, config_digest, model_id, reasoning_effort,
                status, resume_capability, title, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
            """,
            (
                sid,
                project["id"],
                task_id,
                session_kind,
                agent_profile_id if prof else None,
                role,
                project["authorized_root"],
                project["outbound_scope_json"],
                f"cfg_v{project['config_version']}",
                model_id,
                effort,
                resume_capability,
                title or f"{agent_profile_id} 会话",
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO session_views (
                session_id, project_id, task_id, active_tab, draft_text, draft_attachments_json, scroll_top, updated_at
            ) VALUES (?, ?, ?, ?, '', '[]', 0, ?)
            """,
            (sid, project["id"], task_id, "main" if session_kind == "main_dispatch" else "direct", now),
        )
        # Scoped T29 telemetry (Codex Review §2): ONLY bind to an ACTIVE (non-terminal) dispatch!
        # Creating a session AFTER a historical dispatch already completed MUST NOT retroactively alter its acceptance count.
        if session_kind in ("sub_agent", "direct_agent"):
            self._record_active_dispatch_subsession_in_tx(
                conn,
                task_id=task_id,
                session_id=sid,
                event_kind="subsession_opened",
                actor="human",
                detail=f"action=create,session_kind={session_kind},agent={agent_profile_id}",
            )
        return {
            "id": sid,
            "project_id": project["id"],
            "task_id": task_id,
            "session_kind": session_kind,
            "agent_profile_id": agent_profile_id,
            "model_id": model_id,
            "reasoning_effort": effort,
            "actual_cwd": project["authorized_root"],
            "status": "active",
            "resume_capability": resume_capability,
            "title": title or f"{agent_profile_id} 会话",
        }

    def create_session(
        self,
        task_id: str,
        *,
        session_kind: str = "direct_agent",
        agent_profile_id: str = "codex",
        title: str = "",
        resume_capability: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise ActionError(404, f"任务不存在: {task_id}")
            proj = conn.execute("SELECT * FROM projects WHERE id = ?", (task["project_id"],)).fetchone()
            return self._create_session_in_tx(
                conn,
                project=proj,
                task_id=task_id,
                session_kind=session_kind,
                agent_profile_id=agent_profile_id,
                title=title,
                resume_capability=resume_capability,
            )

    @staticmethod
    def _record_active_dispatch_subsession_in_tx(
        conn: sqlite3.Connection,
        *,
        task_id: str,
        session_id: str,
        event_kind: str,
        actor: str = "human",
        detail: str = "",
    ) -> str | None:
        """Record sub-session interaction strictly on an active (non-terminal) dispatch."""
        active_disp = conn.execute(
            """
            SELECT id FROM dispatches
            WHERE task_id = ?
              AND status IN ('running', 'awaiting_decision', 'awaiting_evidence', 'pending_independent_review', 'awaiting_input_confirmation')
            ORDER BY plan_version DESC LIMIT 1
            """,
            (task_id,),
        ).fetchone()
        if not active_disp:
            return None
        did = active_disp["id"]
        record_dispatch_telemetry(
            conn,
            did,
            task_id,
            event_kind,
            session_id=session_id,
            actor=actor,
            detail=detail,
        )
        if event_kind == "subsession_opened":
            cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM dispatch_telemetry_events WHERE dispatch_id = ? AND event_kind = 'subsession_opened'",
                (did,),
            ).fetchone()["c"]
            conn.execute(
                "UPDATE dispatches SET subsession_opened_count = ? WHERE id = ?",
                (int(cnt), did),
            )
        return did

    def get_session(self, session_id: str, *, user_opened: bool = False) -> dict[str, Any]:
        if user_opened:
            with self.db.transaction() as conn:
                s_chk = conn.execute("SELECT task_id, session_kind, agent_profile_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
                if s_chk and s_chk["session_kind"] in ("sub_agent", "direct_agent"):
                    self._record_active_dispatch_subsession_in_tx(
                        conn,
                        task_id=s_chk["task_id"],
                        session_id=session_id,
                        event_kind="subsession_opened",
                        actor="human",
                        detail=f"action=open_existing,agent={s_chk['agent_profile_id']}",
                    )
        with self.db.readonly() as conn:
            s = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if not s:
                raise ActionError(404, f"会话不存在: {session_id}")
            view = conn.execute("SELECT * FROM session_views WHERE session_id = ?", (session_id,)).fetchone()
            msgs = conn.execute(
                "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY created_at ASC, rowid ASC",
                (session_id,),
            ).fetchall()
            proj = conn.execute("SELECT authorized_root, config_version FROM projects WHERE id = ?", (s["project_id"],)).fetchone()
            # Check session binding drift (directory moved or changed -> suspend live resume per Section 6.3!)
            binding_ok = bool(proj and _norm_real(proj["authorized_root"])[0] == _norm_real(s["actual_cwd"])[0])
            handoff_summary = (
                f"交接摘要（需在原端新开会话，非恢复原生上下文）：项目={s['project_id']}，任务={s['task_id']}，"
                f"目录={s['actual_cwd']}，消息数={len(msgs)}。"
            )
            return {
                "session": {
                    "id": s["id"],
                    "project_id": s["project_id"],
                    "task_id": s["task_id"],
                    "session_kind": s["session_kind"],
                    "agent_profile_id": s["agent_profile_id"],
                    "vendor_session_id": s["vendor_session_id"],
                    "bound_role": s["bound_role"],
                    "actual_cwd": s["actual_cwd"],
                    "model_id": s["model_id"],
                    "reasoning_effort": s["reasoning_effort"],
                    "status": s["status"] if binding_ok else "binding_conflict",
                    "resume_capability": s["resume_capability"],
                    "binding_valid": binding_ok,
                    "handoff_preview": handoff_summary,
                    "title": s["title"],
                    "updated_at": s["updated_at"],
                },
                "view": {
                    "active_tab": view["active_tab"],
                    "artifact_id": view["artifact_id"],
                    "revision_id": view["revision_id"],
                    "selected_object_id": view["selected_object_id"],
                    "draft_text": view["draft_text"],
                    "draft_attachments": json.loads(view["draft_attachments_json"] or "[]"),
                    "scroll_top": view["scroll_top"],
                    "updated_at": view["updated_at"],
                }
                if view
                else {},
                "messages": [
                    {
                        "id": m["id"],
                        "session_id": m["session_id"],
                        "run_id": m["run_id"],
                        "sender": m["sender"],
                        "artifact_id": m["artifact_id"],
                        "revision_id": m["revision_id"],
                        "content": m["content"],
                        "model_id": m["model_id"],
                        "reasoning_effort": m["reasoning_effort"],
                        "attachments": json.loads(m["attachments_json"] or "[]"),
                        "status": m["status"],
                        "is_background_late": bool(m["is_background_late"]),
                        "is_simulated": bool(m["is_simulated"]),
                        "created_at": m["created_at"],
                    }
                    for m in msgs
                ],
            }

    def save_session_view(self, session_id: str, view_patch: dict[str, Any]) -> dict[str, Any]:
        clean = sanitize_payload(view_patch)
        with self.db.transaction() as conn:
            s = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if not s:
                raise ActionError(404, f"会话不存在: {session_id}")
            cur = conn.execute("SELECT * FROM session_views WHERE session_id = ?", (session_id,)).fetchone()
            now = utc_now_iso()
            active_tab = clean.get("active_tab", cur["active_tab"] if cur else "main")
            artifact_id = clean.get("artifact_id", cur["artifact_id"] if cur else None)
            revision_id = clean.get("revision_id", cur["revision_id"] if cur else None)
            selected_object_id = clean.get("selected_object_id", cur["selected_object_id"] if cur else None)
            draft_text = clean.get("draft_text", cur["draft_text"] if cur else "")
            draft_att = clean.get(
                "draft_attachments",
                json.loads(cur["draft_attachments_json"]) if cur else [],
            )
            scroll_top = int(clean.get("scroll_top", cur["scroll_top"] if cur else 0))

            conn.execute(
                """
                INSERT OR REPLACE INTO session_views (
                    session_id, project_id, task_id, active_tab, artifact_id, revision_id,
                    selected_object_id, draft_text, draft_attachments_json, scroll_top, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    s["project_id"],
                    s["task_id"],
                    active_tab,
                    artifact_id,
                    revision_id,
                    selected_object_id,
                    str(draft_text or ""),
                    json.dumps(draft_att, ensure_ascii=False),
                    scroll_top,
                    now,
                ),
            )
            conn.execute(
                "UPDATE projects SET last_task_id = ?, last_session_id = ?, updated_at = ? WHERE id = ?",
                (s["task_id"], session_id, now, s["project_id"]),
            )
            return {
                "session_id": session_id,
                "project_id": s["project_id"],
                "task_id": s["task_id"],
                "active_tab": active_tab,
                "artifact_id": artifact_id,
                "revision_id": revision_id,
                "selected_object_id": selected_object_id,
                "draft_text": draft_text,
                "draft_attachments": draft_att,
                "scroll_top": scroll_top,
                "updated_at": now,
            }

    def resume_session(self, session_id: str, *, actor: str = "human") -> dict[str, Any]:
        """Explicit resume handler distinguishing live_resume / history_only / manual_handoff (T19).

        Records user-initiated open vs background recovery separately on any active dispatch (T29).
        """
        detail = self.get_session(session_id)
        sess = detail["session"]
        if not sess["binding_valid"]:
            raise ActionError(
                409,
                "项目目录或会话绑定已变更，已停用原线程续接并保留本地记录，防止跨目录串用上下文。",
                code="session_binding_conflict",
            )
        if sess["session_kind"] in ("sub_agent", "direct_agent"):
            ev_kind = "background_session_resumed" if actor == "background" else "subsession_opened"
            with self.db.transaction() as conn:
                self._record_active_dispatch_subsession_in_tx(
                    conn,
                    task_id=sess["task_id"],
                    session_id=session_id,
                    event_kind=ev_kind,
                    actor=actor,
                    detail=f"action=resume,mode={sess['resume_capability']},actor={actor}",
                )
        cap = sess["resume_capability"]
        if cap == "live_resume":
            # In REAL mode, do NOT falsely claim native context was resumed when runtime is not verified_ready!
            with self.db.readonly() as conn:
                proj_row = conn.execute("SELECT is_demo FROM projects WHERE id = ?", (sess["project_id"],)).fetchone()
                prof_row = (
                    conn.execute(
                        "SELECT probe_status, verified_isolation, is_simulated FROM agent_profiles WHERE id = ?",
                        (sess["agent_profile_id"],),
                    ).fetchone()
                    if sess.get("agent_profile_id")
                    else None
                )
            is_demo_proj = bool(proj_row and proj_row["is_demo"])
            runtime_ready = bool(
                prof_row
                and prof_row["probe_status"] == "verified_ready"
                and bool(prof_row["verified_isolation"])
                and not bool(prof_row["is_simulated"])
            )
            has_vendor_handle = bool(sess.get("vendor_session_id"))
            if not is_demo_proj and (not runtime_ready or not has_vendor_handle):
                return {
                    "ok": True,
                    "mode": "live_resume",
                    "resumed_native_context": False,
                    "message": "当前 Agent 尚未实连或该会话无原生远端线程句柄，仅加载本地历史记录（未恢复原生上下文）。",
                    "session": sess,
                }
            return {
                "ok": True,
                "mode": "live_resume",
                "resumed_native_context": True,
                "message": (
                    "已按本地演示状态恢复上下文（演示模式）。"
                    if is_demo_proj
                    else f"已按原生远端会话句柄（{sess.get('vendor_session_id')}）恢复上下文。"
                ),
                "session": sess,
            }
        if cap == "history_only":
            return {
                "ok": True,
                "mode": "history_only",
                "resumed_native_context": False,
                "message": "仅可读取本地历史记录，不能直接恢复远端活动线程；后续提问将基于授权摘要开启新运行。",
                "session": sess,
            }
        return {
            "ok": True,
            "mode": "manual_handoff",
            "resumed_native_context": False,
            "message": "该客户端不支持直接恢复原桌面会话；请预览并复制交接摘要在原端另开会话（绝不标为已恢复完整上下文）。",
            "handoff_preview": sess["handoff_preview"],
            "session": sess,
        }

    def search_project(self, project_id: str, query: str) -> dict[str, Any]:
        """Strictly project-scoped search (Section 2.2 & T15): NEVER leaks results from other projects."""
        q = query.strip().lower()
        with self.db.readonly() as conn:
            proj = conn.execute("SELECT id, name FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                raise ActionError(404, f"项目不存在: {project_id}")

            tasks = conn.execute(
                "SELECT id, title, research_question FROM tasks WHERE project_id = ?", (project_id,)
            ).fetchall()
            records = conn.execute(
                "SELECT id, question, statement, status FROM research_records WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            artifacts = conn.execute(
                """
                SELECT a.id, a.code, a.title, a.task_id, a.current_revision_id
                FROM artifacts a
                JOIN tasks t ON t.id = a.task_id
                WHERE t.project_id = ?
                """,
                (project_id,),
            ).fetchall()

            hits_tasks = [
                dict(t) for t in tasks if not q or q in (t["title"] + " " + t["research_question"]).lower()
            ]
            hits_records = [
                dict(r) for r in records if not q or q in (r["question"] + " " + r["statement"]).lower()
            ]
            hits_artifacts = [
                dict(a) for a in artifacts if not q or q in (a["code"] + " " + a["title"]).lower()
            ]
            return {
                "project_id": project_id,
                "project_name": proj["name"],
                "scope": "project_only",
                "query": query,
                "tasks": hits_tasks,
                "records": hits_records,
                "artifacts": hits_artifacts,
            }

    def add_cross_project_reference(
        self,
        target_task_id: str,
        *,
        source_project_id: str,
        source_record_id: str | None = None,
        source_artifact_id: str | None = None,
        source_revision_id: str | None = None,
        recipient_agent_id: str | None = None,
        visible_summary: str = "",
        authorized_by: str = "human",
    ) -> dict[str, Any]:
        """Explicitly authorize read-only cross-project citation of a pinned version (Section 2.2 & T15)."""
        with self.db.transaction() as conn:
            target_task = conn.execute("SELECT * FROM tasks WHERE id = ?", (target_task_id,)).fetchone()
            if not target_task:
                raise ActionError(404, f"目标任务不存在: {target_task_id}")
            src_proj = conn.execute("SELECT * FROM projects WHERE id = ?", (source_project_id,)).fetchone()
            if not src_proj:
                raise ActionError(404, f"来源项目不存在: {source_project_id}")

            sha = ""
            summary = visible_summary.strip()
            if source_record_id:
                rec = conn.execute(
                    "SELECT * FROM research_records WHERE id = ? AND project_id = ?",
                    (source_record_id, source_project_id),
                ).fetchone()
                if not rec:
                    raise ActionError(403, "来源科研记录不属于声明的来源项目，已拒绝跨项目引用。")
                sha = rec["evidence_sha256"]
                summary = summary or rec["statement"]
            elif source_revision_id:
                rev = conn.execute(
                    """
                    SELECT r.*, a.task_id, t.project_id
                    FROM revisions r
                    JOIN artifacts a ON a.id = r.artifact_id
                    JOIN tasks t ON t.id = a.task_id
                    WHERE r.id = ? AND t.project_id = ?
                    """,
                    (source_revision_id, source_project_id),
                ).fetchone()
                if not rev:
                    raise ActionError(403, "来源图件版本不属于声明的来源项目，已拒绝跨项目引用。")
                sha = rev["content_sha256"]
                source_artifact_id = rev["artifact_id"]
                summary = summary or f"图件 {rev['artifact_id']} 版本 {rev['id']}"
            else:
                raise ActionError(400, "必须指定明确的 source_record_id 或 source_revision_id")

            ref_id = f"xref_{uuid.uuid4().hex[:10]}"
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO cross_project_refs (
                    id, source_project_id, source_record_id, source_artifact_id, source_revision_id,
                    source_sha256, target_project_id, target_task_id, recipient_agent_id,
                    visible_summary, status, authorized_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (
                    ref_id,
                    source_project_id,
                    source_record_id,
                    source_artifact_id,
                    source_revision_id,
                    sha,
                    target_task["project_id"],
                    target_task_id,
                    recipient_agent_id,
                    summary,
                    authorized_by,
                    now,
                ),
            )
            append_event(
                conn,
                target_task_id,
                "artifact",
                {
                    "action": "cross_project_reference_authorized",
                    "ref_id": ref_id,
                    "source_project_id": source_project_id,
                    "source_record_id": source_record_id,
                    "source_revision_id": source_revision_id,
                    "recipient_agent_id": recipient_agent_id,
                },
                role="human",
            )
            return {
                "id": ref_id,
                "source_project_id": source_project_id,
                "source_record_id": source_record_id,
                "source_artifact_id": source_artifact_id,
                "source_revision_id": source_revision_id,
                "source_sha256": sha,
                "target_project_id": target_task["project_id"],
                "target_task_id": target_task_id,
                "recipient_agent_id": recipient_agent_id,
                "visible_summary": summary,
                "status": "active",
                "created_at": now,
            }

    def list_task_references(self, target_task_id: str) -> list[dict[str, Any]]:
        with self.db.readonly() as conn:
            rows = conn.execute(
                "SELECT * FROM cross_project_refs WHERE target_task_id = ? ORDER BY created_at DESC",
                (target_task_id,),
            ).fetchall()
            out = []
            for r in rows:
                source_changed = r["status"] == "source_updated"
                if r["status"] in ("active", "source_updated") and r["source_record_id"]:
                    rec = conn.execute(
                        "SELECT evidence_sha256, status FROM research_records WHERE id = ?",
                        (r["source_record_id"],),
                    ).fetchone()
                    if rec and (rec["evidence_sha256"] != r["source_sha256"] or rec["status"] == "needs_reverify"):
                        source_changed = True
                out.append(
                    {
                        "id": r["id"],
                        "source_project_id": r["source_project_id"],
                        "source_record_id": r["source_record_id"],
                        "source_artifact_id": r["source_artifact_id"],
                        "source_revision_id": r["source_revision_id"],
                        "source_sha256": r["source_sha256"],
                        "target_project_id": r["target_project_id"],
                        "target_task_id": r["target_task_id"],
                        "recipient_agent_id": r["recipient_agent_id"],
                        "visible_summary": r["visible_summary"] if r["status"] != "revoked" else "（跨项目共享已撤销，停止后续读取）",
                        "status": "source_updated" if (source_changed and r["status"] != "revoked") else r["status"],
                        "source_changed": source_changed and r["status"] != "revoked",
                        "authorized_by": r["authorized_by"],
                        "created_at": r["created_at"],
                        "revoked_at": r["revoked_at"],
                    }
                )
            return out

    def revoke_cross_project_reference(self, ref_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM cross_project_refs WHERE id = ?", (ref_id,)).fetchone()
            if not row:
                raise ActionError(404, f"跨项目引用不存在: {ref_id}")
            conn.execute(
                "UPDATE cross_project_refs SET status = 'revoked', revoked_at = ? WHERE id = ?",
                (now, ref_id),
            )
            # Mark any downstream records in target project that depended on this reference as needs_reverify
            conn.execute(
                """
                UPDATE research_records
                SET status = 'needs_reverify', needs_reverify_reason = ?, updated_at = ?
                WHERE project_id = ? AND task_id = ? AND status = 'verified'
                """,
                (f"所依赖的跨项目共享引用 {ref_id} 已被撤销，停止读取原项目材料。", now, row["target_project_id"], row["target_task_id"]),
            )
            append_inbox_event(
                conn,
                row["target_project_id"],
                "reference_revoked",
                f"跨项目引用已撤销（{ref_id}）",
                task_id=row["target_task_id"],
            )
            return {"id": ref_id, "status": "revoked", "revoked_at": now}
