"""Unified Approval Center (Inbox) & Long-Term Project Research Records (Section 2.5, T24 & T25).

Strict guarantees:
- Three distinct approval categories: 'execution_permission', 'scientific_ruling', 'release_decision'.
- 'execution_permission' MUST be decided exclusively via POST /api/runs/{run_id}/permissions/{request_id}
  (rejected with 403 if attempted via the generic /api/inbox/{id}/decisions endpoint!).
- Optimistic version lock + status check ensures two windows racing on the same approval only succeed ONCE (409 on conflict).
- Approval record and actual execution result are recorded separately; viewing details NEVER auto-approves.
- Research records preserve provenance, dependencies, and impact propagation: changing an upstream input/evidence
  flags dependent downstream claims and notes as 'needs_reverify' while unrelated records remain untouched.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import Database, append_event, append_inbox_event, utc_now_iso
from ..security import sanitize_payload
from .review_engine import ActionError


VALID_APPROVAL_CATEGORIES = {"execution_permission", "scientific_ruling", "release_decision"}
VALID_RECORD_STATUSES = {"verified", "pending_verify", "rejected", "needs_reverify"}


class InboxAndRecordsService:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Approvals / Unified Inbox (Section 2.5 & T24)
    # ------------------------------------------------------------------
    def create_approval(
        self,
        *,
        project_id: str,
        task_id: str,
        category: str,
        title: str,
        summary: str = "",
        requestor_role: str = "reviewer",
        requestor_agent_id: str | None = None,
        dispatch_id: str | None = None,
        step_id: str | None = None,
        session_id: str | None = None,
        run_id: str | None = None,
        target_snapshot_id: str = "",
        working_dir: str = "",
        action_detail: dict[str, Any] | None = None,
        affected_files: list[str] | None = None,
        outbound_target: str = "none",
        expected_side_effects: str = "",
        evidence_context: dict[str, Any] | None = None,
        options: list[str] | None = None,
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        if category not in VALID_APPROVAL_CATEGORIES:
            raise ActionError(400, f"非法审批类别: {category}")
        if category == "execution_permission" and (not run_id or not session_id):
            raise ActionError(400, "执行授权类请求必须绑定 session_id 与 run_id。")

        req_id = f"apr_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        default_opts = (
            ["allow_once", "reject"]
            if category == "execution_permission"
            else (["adopt_with_reason", "request_more_evidence", "defer"] if category == "scientific_ruling" else ["confirm_release", "return_for_revision", "defer"])
        )
        with self.db.transaction() as conn:
            proj = conn.execute("SELECT id, authorized_root FROM projects WHERE id = ?", (project_id,)).fetchone()
            task = conn.execute("SELECT id, project_id, review_snapshot_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not proj or not task or task["project_id"] != project_id:
                raise ActionError(403, "任务与项目归属不匹配，拒绝创建跨项目审批请求。")

            snap = target_snapshot_id or task["review_snapshot_id"]
            wdir = working_dir or proj["authorized_root"]
            conn.execute(
                """
                INSERT INTO approvals (
                    id, project_id, task_id, dispatch_id, step_id, session_id, run_id,
                    category, requestor_role, requestor_agent_id, title, summary,
                    target_snapshot_id, working_dir, action_detail_json, affected_files_json,
                    outbound_target, expected_side_effects, evidence_context_json, options_json,
                    expires_at, status, version, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 1, ?)
                """,
                (
                    req_id,
                    project_id,
                    task_id,
                    dispatch_id,
                    step_id,
                    session_id,
                    run_id,
                    category,
                    requestor_role,
                    requestor_agent_id,
                    title.strip(),
                    summary.strip(),
                    snap,
                    wdir,
                    json.dumps(sanitize_payload(action_detail or {}), ensure_ascii=False),
                    json.dumps(sanitize_payload(affected_files or []), ensure_ascii=False),
                    outbound_target,
                    expected_side_effects,
                    json.dumps(sanitize_payload(evidence_context or {}), ensure_ascii=False),
                    json.dumps(options or default_opts, ensure_ascii=False),
                    expires_at,
                    now,
                ),
            )
            append_event(
                conn,
                task_id,
                "permission",
                {
                    "approval_id": req_id,
                    "category": category,
                    "title": title.strip(),
                    "project_id": project_id,
                },
                run_id=run_id,
                role=requestor_role,
            )
            append_inbox_event(
                conn,
                project_id,
                "approval_created",
                f"待处理：{title.strip()}",
                task_id=task_id,
                approval_id=req_id,
            )
        return self.get_approval(req_id)

    def _serialize_approval(self, r: sqlite3.Row, project_name: str = "", include_detail: bool = True) -> dict[str, Any]:
        cat_labels = {
            "execution_permission": "执行授权",
            "scientific_ruling": "科研裁决",
            "release_decision": "结果发布",
        }
        status_labels = {
            "pending": "等待你决定",
            "approved": "已批准",
            "rejected": "已拒绝",
            "deferred": "已暂缓",
            "expired": "已过期",
        }
        base: dict[str, Any] = {
            "id": r["id"],
            "project_id": r["project_id"],
            "project_name": project_name,
            "task_id": r["task_id"],
            "dispatch_id": r["dispatch_id"],
            "step_id": r["step_id"],
            "session_id": r["session_id"],
            "run_id": r["run_id"],
            "category": r["category"],
            "category_label": cat_labels.get(r["category"], r["category"]),
            "requestor_role": r["requestor_role"],
            "requestor_agent_id": r["requestor_agent_id"],
            "title": r["title"],
            "summary": r["summary"],
            "status": r["status"],
            "status_label": status_labels.get(r["status"], r["status"]),
            "is_blocking": r["status"] == "pending",
            "version": r["version"],
            "created_at": r["created_at"],
            "decided_at": r["decided_at"],
            "decision_choice": r["decision_choice"],
            "decision_reason": r["decision_reason"],
        }
        if include_detail:
            base.update(
                {
                    "target_snapshot_id": r["target_snapshot_id"],
                    "working_dir": r["working_dir"],
                    "action_detail": json.loads(r["action_detail_json"] or "{}"),
                    "affected_files": json.loads(r["affected_files_json"] or "[]"),
                    "outbound_target": r["outbound_target"],
                    "expected_side_effects": r["expected_side_effects"],
                    "evidence_context": json.loads(r["evidence_context_json"] or "{}"),
                    "options": json.loads(r["options_json"] or "[]"),
                    "expires_at": r["expires_at"],
                    "decided_by": r["decided_by"],
                    "execution_result": json.loads(r["execution_result_json"] or "{}"),
                }
            )
        return base

    def list_inbox(self, *, status_filter: str = "all", project_id: str | None = None) -> dict[str, Any]:
        """List approvals sorted with blocking pending items first. Global list omits heavy bodies."""
        with self.db.readonly() as conn:
            clauses = []
            params: list[Any] = []
            if status_filter == "pending":
                clauses.append("a.status = 'pending'")
            elif status_filter == "resolved":
                clauses.append("a.status != 'pending'")
            if project_id:
                clauses.append("a.project_id = ?")
                params.append(project_id)
            where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                f"""
                SELECT a.*, p.name AS project_name
                FROM approvals a
                JOIN projects p ON p.id = a.project_id
                {where}
                ORDER BY CASE WHEN a.status = 'pending' THEN 0 ELSE 1 END, a.created_at DESC
                """,
                params,
            ).fetchall()
            pending_count = conn.execute("SELECT COUNT(*) AS c FROM approvals WHERE status = 'pending'").fetchone()["c"]
            last_seq = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM inbox_events").fetchone()["m"]
            return {
                "pending_count": int(pending_count),
                "event_cursor": int(last_seq),
                "items": [self._serialize_approval(r, r["project_name"], include_detail=False) for r in rows],
            }

    def list_inbox_events(self, after_seq: int = 0) -> dict[str, Any]:
        with self.db.readonly() as conn:
            rows = conn.execute(
                "SELECT * FROM inbox_events WHERE seq > ? ORDER BY seq ASC LIMIT 100",
                (after_seq,),
            ).fetchall()
            evts = [dict(r) for r in rows]
            last_seq = evts[-1]["seq"] if evts else after_seq
            return {"events": evts, "last_seq": int(last_seq)}

    def get_approval(self, approval_id: str) -> dict[str, Any]:
        with self.db.readonly() as conn:
            r = conn.execute(
                """
                SELECT a.*, p.name AS project_name
                FROM approvals a
                JOIN projects p ON p.id = a.project_id
                WHERE a.id = ?
                """,
                (approval_id,),
            ).fetchone()
            if not r:
                raise ActionError(404, f"审批请求不存在: {approval_id}")
            return self._serialize_approval(r, r["project_name"], include_detail=True)

    def decide_execution_permission(
        self,
        *,
        run_id: str,
        request_id: str,
        decision: str,
        reason: str = "",
        expected_version: int | None = None,
        expected_project_id: str | None = None,
        expected_session_id: str | None = None,
        expected_snapshot_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Dedicated permission endpoint: binds project, session, run, original action, expiry & version (T13/T24)."""
        if decision not in {"allow_once", "reject"}:
            raise ActionError(400, "执行授权仅允许 'allow_once'（仅允许本次）或 'reject'（拒绝），禁止授予全局权限。")
        return self._apply_decision(
            approval_id=request_id,
            allowed_categories={"execution_permission"},
            decision_choice=decision,
            reason=reason,
            expected_version=expected_version,
            expected_run_id=run_id,
            expected_project_id=expected_project_id,
            expected_session_id=expected_session_id,
            expected_snapshot_id=expected_snapshot_id,
            idempotency_key=idempotency_key,
        )

    def decide_inbox_item(
        self,
        *,
        approval_id: str,
        decision_choice: str,
        reason: str = "",
        expected_version: int | None = None,
        expected_project_id: str | None = None,
        expected_snapshot_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Generic decision endpoint for scientific_ruling & release_decision ONLY (blocks execution_permission!)."""
        return self._apply_decision(
            approval_id=approval_id,
            allowed_categories={"scientific_ruling", "release_decision"},
            decision_choice=decision_choice,
            reason=reason,
            expected_version=expected_version,
            expected_project_id=expected_project_id,
            expected_snapshot_id=expected_snapshot_id,
            idempotency_key=idempotency_key,
        )

    def _apply_decision(
        self,
        *,
        approval_id: str,
        allowed_categories: set[str],
        decision_choice: str,
        reason: str,
        expected_version: int | None = None,
        expected_run_id: str | None = None,
        expected_project_id: str | None = None,
        expected_session_id: str | None = None,
        expected_snapshot_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            if idempotency_key:
                prev = conn.execute(
                    "SELECT response_json FROM idempotency_keys WHERE request_id = ?",
                    (idempotency_key,),
                ).fetchone()
                if prev:
                    return json.loads(prev["response_json"])

            r = conn.execute(
                """
                SELECT a.*, p.name AS project_name
                FROM approvals a
                JOIN projects p ON p.id = a.project_id
                WHERE a.id = ?
                """,
                (approval_id,),
            ).fetchone()
            if not r:
                raise ActionError(404, f"审批请求不存在: {approval_id}")

            if r["category"] not in allowed_categories:
                raise ActionError(
                    403,
                    "执行授权类请求必须通过专用接口 /api/runs/{run_id}/permissions/{request_id} 处理，禁止经通用审批接口绕过。",
                    code="permission_route_required",
                )

            if expected_project_id and expected_project_id != r["project_id"]:
                raise ActionError(403, "禁止在当前可见项目代批其他项目的请求。", code="cross_project_approval_denied")

            if expected_run_id and r["run_id"] != expected_run_id:
                raise ActionError(403, "请求绑定的运行 ID 不匹配，拒绝跨运行授权。", code="run_mismatch")

            if expected_session_id and r["session_id"] != expected_session_id:
                raise ActionError(403, "请求绑定的会话 ID 不匹配，拒绝跨会话授权。", code="session_mismatch")

            # Check expiry
            if r["expires_at"] and r["expires_at"] < now:
                conn.execute("UPDATE approvals SET status = 'expired' WHERE id = ? AND status = 'pending'", (approval_id,))
                raise ActionError(409, "该审批请求已过期，拒绝重复执行。", code="approval_expired")

            # Check already decided or optimistic concurrency conflict (2-window conflict test T24!)
            if r["status"] != "pending":
                raise ActionError(
                    409,
                    f"该请求已处理（当前状态：{r['status']}），拒绝重复生效或重复执行。",
                    code="approval_already_decided",
                )
            if expected_version is not None and int(expected_version) != int(r["version"]):
                raise ActionError(
                    409,
                    "检测到并发审批冲突（版本号已变化），请刷新查看最新状态。",
                    code="approval_version_conflict",
                )

            # Check snapshot freshness for release / scientific decisions (T24: stale snapshot cannot get new approval!)
            task = conn.execute("SELECT review_snapshot_id FROM tasks WHERE id = ?", (r["task_id"],)).fetchone()
            if expected_snapshot_id and task and expected_snapshot_id != task["review_snapshot_id"]:
                raise ActionError(
                    409,
                    f"目标快照已过期（期望 {expected_snapshot_id}，当前 {task['review_snapshot_id']}），旧快照不可获得新授权。",
                    code="stale_snapshot_approval_denied",
                    current_snapshot_id=task["review_snapshot_id"],
                )
            if r["target_snapshot_id"] and task and r["category"] == "release_decision" and r["target_snapshot_id"] != task["review_snapshot_id"]:
                raise ActionError(
                    409,
                    f"发布审批绑定的快照 {r['target_snapshot_id']} 已过期（当前 {task['review_snapshot_id']}），请基于最新版本重新发起。",
                    code="stale_snapshot_approval_denied",
                    current_snapshot_id=task["review_snapshot_id"],
                )

            # Map choice to status & separate execution_result record (release decision NEVER overwrites files or PPT!)
            if decision_choice in {"allow_once", "adopt_with_reason", "confirm_release", "split_report"}:
                new_status = "approved"
            elif decision_choice in {"reject", "return_for_revision", "request_more_evidence"}:
                new_status = "rejected"
            elif decision_choice == "defer":
                new_status = "deferred"
            else:
                new_status = "approved"

            if r["category"] == "scientific_ruling" and not reason.strip():
                raise ActionError(400, "科研裁决必须记录理由（保留未采纳意见与依据）。")

            if r["category"] == "execution_permission":
                exec_result = {
                    "executed": new_status == "approved",
                    "scope": "single_action_only",
                    "note": "仅本次动作获准在受控目录执行，未授予全局权限。"
                    if new_status == "approved"
                    else "已拒绝该次执行请求，原运行安全中止。",
                }
            elif r["category"] == "release_decision":
                exec_result = {
                    "executed": False,
                    "files_modified": False,
                    "ppt_modified": False,
                    "note": "发布确认仅记录对该精确版本的批准，不会自动发送文件、覆盖正式产物或替换 PPT。",
                }
            else:
                exec_result = {
                    "recorded": True,
                    "choice": decision_choice,
                    "note": "科研裁决已记录并保留分歧上下文。",
                }

            cur = conn.execute(
                """
                UPDATE approvals
                SET status = ?, decided_by = 'human', decision_choice = ?, decision_reason = ?,
                    decided_at = ?, execution_result_json = ?, version = version + 1
                WHERE id = ? AND status = 'pending' AND version = ?
                """,
                (
                    new_status,
                    decision_choice,
                    reason.strip(),
                    now,
                    json.dumps(exec_result, ensure_ascii=False),
                    approval_id,
                    r["version"],
                ),
            )
            if cur.rowcount != 1:
                raise ActionError(409, "并发修改冲突，决策未重复应用。", code="approval_version_conflict")

            # Sync linked dispatch step status if attached to a main dispatch branch (T30!)
            if r["step_id"]:
                step_status = "completed" if new_status == "approved" else ("queued" if new_status == "deferred" else "rejected_revision")
                conn.execute(
                    """
                    UPDATE dispatch_steps
                    SET status = ?, output_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        step_status,
                        json.dumps(
                            {
                                "approval_id": approval_id,
                                "decision": decision_choice,
                                "status": new_status,
                                "reason": reason.strip(),
                                "execution_result": exec_result,
                            },
                            ensure_ascii=False,
                        ),
                        now,
                        r["step_id"],
                    ),
                )
            if r["dispatch_id"]:
                still_waiting = conn.execute(
                    "SELECT COUNT(*) AS c FROM approvals WHERE dispatch_id = ? AND status = 'pending'",
                    (r["dispatch_id"],),
                ).fetchone()["c"]
                if still_waiting == 0:
                    next_disp_status = "completed" if new_status == "approved" else "running"
                    next_summary = (
                        f"已处理决策“{r['title']}”（{decision_choice}），相关分支已完成继续汇总。"
                        if new_status == "approved"
                        else f"已处理决策“{r['title']}”（{decision_choice}），已按裁决退回调整。"
                    )
                    conn.execute(
                        "UPDATE dispatches SET status = ?, progress_summary = ?, updated_at = ? WHERE id = ?",
                        (next_disp_status, next_summary, now, r["dispatch_id"]),
                    )

            append_event(
                conn,
                r["task_id"],
                "permission",
                {
                    "approval_id": approval_id,
                    "category": r["category"],
                    "decision": decision_choice,
                    "status": new_status,
                    "reason": reason.strip(),
                    "execution_result": exec_result,
                },
                run_id=r["run_id"],
                role="human",
            )
            append_inbox_event(
                conn,
                r["project_id"],
                "approval_decided",
                f"已处理：{r['title']}（{new_status}）",
                task_id=r["task_id"],
                approval_id=approval_id,
            )

            updated = conn.execute(
                """
                SELECT a.*, p.name AS project_name
                FROM approvals a
                JOIN projects p ON p.id = a.project_id
                WHERE a.id = ?
                """,
                (approval_id,),
            ).fetchone()
            response = {"ok": True, "approval": self._serialize_approval(updated, updated["project_name"], include_detail=True)}
            if idempotency_key:
                conn.execute(
                    """
                    INSERT INTO idempotency_keys (request_id, task_id, action_type, response_status, response_json, created_at)
                    VALUES (?, ?, 'approval_decision', 200, ?, ?)
                    """,
                    (idempotency_key, r["task_id"], json.dumps(response, ensure_ascii=False), now),
                )
            return response

    # ------------------------------------------------------------------
    # Long-term Project Research Records & Dependency Impact (Section 2.5 & T25)
    # ------------------------------------------------------------------
    def list_records(self, project_id: str, *, query: str = "", status_filter: str = "all") -> list[dict[str, Any]]:
        q = query.strip().lower()
        with self.db.readonly() as conn:
            proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                raise ActionError(404, f"项目不存在: {project_id}")
            rows = conn.execute(
                "SELECT * FROM research_records WHERE project_id = ? ORDER BY updated_at DESC",
                (project_id,),
            ).fetchall()
            out = []
            for r in rows:
                if status_filter != "all" and r["status"] != status_filter:
                    continue
                if q and q not in (r["question"] + " " + r["statement"] + " " + r["decision_reason"]).lower():
                    continue
                up_deps = conn.execute(
                    "SELECT upstream_record_id, relation_type FROM record_dependencies WHERE downstream_record_id = ?",
                    (r["id"],),
                ).fetchall()
                down_deps = conn.execute(
                    "SELECT downstream_record_id, relation_type FROM record_dependencies WHERE upstream_record_id = ?",
                    (r["id"],),
                ).fetchall()
                out.append(self._serialize_record(r, [dict(x) for x in up_deps], [dict(x) for x in down_deps]))
            return out

    def _serialize_record(
        self, r: sqlite3.Row, upstream: list[dict[str, Any]], downstream: list[dict[str, Any]]
    ) -> dict[str, Any]:
        status_map = {
            "verified": "已核实",
            "pending_verify": "待验证",
            "rejected": "已否决",
            "needs_reverify": "待复核",
        }
        return {
            "id": r["id"],
            "project_id": r["project_id"],
            "task_id": r["task_id"],
            "source_session_id": r["source_session_id"],
            "record_type": r["record_type"],
            "question": r["question"],
            "statement": r["statement"],
            "assumptions": json.loads(r["assumptions_json"] or "[]"),
            "limitations": json.loads(r["limitations_json"] or "[]"),
            "decision_reason": r["decision_reason"],
            "status": r["status"],
            "status_label": status_map.get(r["status"], r["status"]),
            "evidence_version": r["evidence_version"],
            "evidence_sha256": r["evidence_sha256"],
            "artifact_id": r["artifact_id"],
            "revision_id": r["revision_id"],
            "owner": r["owner"],
            "supersedes_id": r["supersedes_id"],
            "needs_reverify_reason": r["needs_reverify_reason"],
            "upstream": upstream,
            "downstream": downstream,
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def create_record(
        self,
        project_id: str,
        *,
        question: str,
        statement: str,
        record_type: str = "conclusion",
        status: str = "pending_verify",
        assumptions: list[str] | None = None,
        limitations: list[str] | None = None,
        decision_reason: str = "",
        evidence_version: str = "",
        evidence_sha256: str = "",
        artifact_id: str | None = None,
        revision_id: str | None = None,
        task_id: str | None = None,
        source_session_id: str | None = None,
        owner: str = "human",
        upstream_record_ids: list[str] | None = None,
        supersedes_id: str | None = None,
    ) -> dict[str, Any]:
        if status not in VALID_RECORD_STATUSES:
            raise ActionError(400, f"非法记录状态: {status}")
        # Rule: chat summary without verified evidence cannot auto-upgrade to 'verified'
        if status == "verified" and not evidence_version and not evidence_sha256:
            raise ActionError(422, "缺少可核验证据版本或摘要，禁止直接标记为“已核实”；请保存为“待验证”。")

        rec_id = f"rec_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self.db.transaction() as conn:
            proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                raise ActionError(404, f"项目不存在: {project_id}")

            conn.execute(
                """
                INSERT INTO research_records (
                    id, project_id, task_id, source_session_id, record_type, question, statement,
                    assumptions_json, limitations_json, decision_reason, status, evidence_version,
                    evidence_sha256, artifact_id, revision_id, owner, supersedes_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec_id,
                    project_id,
                    task_id,
                    source_session_id,
                    record_type,
                    question.strip(),
                    statement.strip(),
                    json.dumps(assumptions or [], ensure_ascii=False),
                    json.dumps(limitations or [], ensure_ascii=False),
                    decision_reason.strip(),
                    status,
                    evidence_version.strip(),
                    evidence_sha256.strip(),
                    artifact_id,
                    revision_id,
                    owner,
                    supersedes_id,
                    now,
                    now,
                ),
            )
            for up_id in upstream_record_ids or []:
                up_row = conn.execute("SELECT id, project_id FROM research_records WHERE id = ?", (up_id,)).fetchone()
                if up_row and up_row["project_id"] == project_id:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO record_dependencies (id, upstream_record_id, downstream_record_id, relation_type, created_at)
                        VALUES (?, ?, ?, 'derived_from', ?)
                        """,
                        (f"dep_{uuid.uuid4().hex[:10]}", up_id, rec_id, now),
                    )
        records = self.list_records(project_id)
        return next(x for x in records if x["id"] == rec_id)

    def get_record_impact(self, record_id: str) -> dict[str, Any]:
        """Compute full transitive downstream impact graph for a research record (Section 2.5 & T25)."""
        with self.db.readonly() as conn:
            root = conn.execute("SELECT * FROM research_records WHERE id = ?", (record_id,)).fetchone()
            if not root:
                raise ActionError(404, f"科研记录不存在: {record_id}")

            visited: set[str] = set()
            queue: list[tuple[str, int]] = [(record_id, 0)]
            affected: list[dict[str, Any]] = []

            while queue:
                curr_id, depth = queue.pop(0)
                edges = conn.execute(
                    "SELECT downstream_record_id, relation_type FROM record_dependencies WHERE upstream_record_id = ?",
                    (curr_id,),
                ).fetchall()
                for e in edges:
                    did = e["downstream_record_id"]
                    if did in visited:
                        continue
                    visited.add(did)
                    drow = conn.execute("SELECT * FROM research_records WHERE id = ?", (did,)).fetchone()
                    if drow:
                        affected.append(
                            {
                                "id": drow["id"],
                                "project_id": drow["project_id"],
                                "record_type": drow["record_type"],
                                "question": drow["question"],
                                "statement": drow["statement"],
                                "decision_reason": drow["decision_reason"],
                                "status": drow["status"],
                                "needs_reverify_reason": drow["needs_reverify_reason"],
                                "depth": depth + 1,
                                "relation_type": e["relation_type"],
                            }
                        )
                        queue.append((did, depth + 1))

            # Also find authorized cross-project citations referencing this record
            xrefs = conn.execute(
                "SELECT * FROM cross_project_refs WHERE source_record_id = ? AND status != 'revoked'",
                (record_id,),
            ).fetchall()

            return {
                "record": self._serialize_record(root, [], []),
                "downstream_affected": affected,
                "cross_project_citations": [dict(x) for x in xrefs],
            }

    def propagate_record_invalidation(
        self, record_id: str, *, reason: str, new_evidence_sha256: str | None = None
    ) -> dict[str, Any]:
        """Mark upstream record & all transitive downstream dependents as 'needs_reverify', leaving unrelated records intact (T25)."""
        now = utc_now_iso()
        impact = self.get_record_impact(record_id)
        affected_ids = [record_id, *[d["id"] for d in impact["downstream_affected"]]]
        with self.db.transaction() as conn:
            for rid in affected_ids:
                if rid == record_id and new_evidence_sha256:
                    conn.execute(
                        """
                        UPDATE research_records
                        SET status = 'needs_reverify', needs_reverify_reason = ?, evidence_sha256 = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (reason, new_evidence_sha256, now, rid),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE research_records
                        SET status = 'needs_reverify', needs_reverify_reason = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (f"上游依据变更：{reason}", now, rid),
                    )
            # Flag active cross-project references as source_updated
            conn.execute(
                "UPDATE cross_project_refs SET status = 'source_updated' WHERE source_record_id = ? AND status = 'active'",
                (record_id,),
            )
            root_proj = impact["record"]["project_id"]
            append_inbox_event(
                conn,
                root_proj,
                "record_impact",
                f"上游证据变动影响 {len(affected_ids)} 条科研记录，已标为待复核",
            )
        return self.get_record_impact(record_id)
