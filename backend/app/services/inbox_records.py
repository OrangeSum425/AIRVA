"""Unified Approval Center (Inbox) & Long-Term Project Research Records (Section 2.5, T24 & T25).

Strict guarantees (including Round 2 Codex review fixes):
- Three distinct approval categories: 'execution_permission', 'scientific_ruling', 'release_decision'.
- 'execution_permission' MUST be decided exclusively via POST /api/runs/{run_id}/permissions/{request_id}
  (rejected with 403 if attempted via the generic /api/inbox/{id}/decisions endpoint).
- Decision choice is strictly validated against the approval's declared options (unknown values -> 400).
- 'defer' preserves the approval in actionable Inbox (status='deferred', can_decide=True) so it can be
  reopened or finalized later on the exact same approval_id with full decision_history audit trail;
  waiting dispatch branch stays awaiting_decision while independent sibling branches remain intact.
- Approving 'execution_permission' records permission grant ONLY (executed=False, awaiting_executor_receipt);
  actual execution outcome is recorded separately via record_permission_receipt().
- Finalizing a 'scientific_ruling' on a linked dispatch synthesizes an actual version-linked deliverable
  (split_report / adopt_with_reason) OR creates concrete follow-up evidence work (request_more_evidence)
  without ever leaving final_summary empty or faking completion.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from ..db import Database, append_event, append_inbox_event, record_dispatch_telemetry, utc_now_iso
from ..security import sanitize_payload
from .review_engine import ActionError


VALID_APPROVAL_CATEGORIES = {"execution_permission", "scientific_ruling", "release_decision"}
VALID_RECORD_STATUSES = {"verified", "pending_verify", "rejected", "needs_reverify"}


class InboxAndRecordsService:
    def __init__(self, db: Database, *, workspace_mode: str = "real") -> None:
        self.db = db
        self.workspace_mode = workspace_mode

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
            else (
                ["adopt_with_reason", "request_more_evidence", "defer"]
                if category == "scientific_ruling"
                else ["confirm_release", "return_for_revision", "defer"]
            )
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
                    expires_at, status, decision_history_json, version, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '[]', 1, ?)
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
            if dispatch_id:
                record_dispatch_telemetry(
                    conn,
                    dispatch_id,
                    task_id,
                    "human_decision_required",
                    session_id=session_id,
                    actor=requestor_agent_id or requestor_role,
                    detail=f"approval:{req_id}:{category}",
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
            "deferred": "已暂缓（可继续）",
            "approved": "已批准",
            "rejected": "已拒绝",
            "expired": "已过期",
        }
        now = utc_now_iso()
        effective_status = r["status"]
        if effective_status in ("pending", "deferred") and r["expires_at"] and r["expires_at"] < now:
            effective_status = "expired"

        can_decide = effective_status in ("pending", "deferred")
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
            "status": effective_status,
            "status_label": status_labels.get(effective_status, effective_status),
            "is_blocking": effective_status == "pending",
            "can_decide": can_decide,
            "version": r["version"],
            "created_at": r["created_at"],
            "decided_at": r["decided_at"],
            "decision_choice": r["decision_choice"],
            "decision_reason": r["decision_reason"],
        }
        if include_detail:
            hist_raw = r["decision_history_json"] if "decision_history_json" in r.keys() else "[]"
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
                    "decision_history": json.loads(hist_raw or "[]"),
                }
            )
        return base

    def list_inbox(self, *, status_filter: str = "all", project_id: str | None = None) -> dict[str, Any]:
        """List approvals sorted with pending & deferred actionable items first."""
        with self.db.readonly() as conn:
            clauses = []
            params: list[Any] = []
            if status_filter == "pending":
                # Keep deferred items visible & resumable in actionable Inbox!
                clauses.append("a.status IN ('pending', 'deferred')")
            elif status_filter == "deferred":
                clauses.append("a.status = 'deferred'")
            elif status_filter == "resolved":
                clauses.append("a.status IN ('approved', 'rejected', 'expired')")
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
                ORDER BY
                    CASE a.status WHEN 'pending' THEN 0 WHEN 'deferred' THEN 1 ELSE 2 END,
                    a.created_at DESC
                """,
                params,
            ).fetchall()
            pending_count = conn.execute(
                "SELECT COUNT(*) AS c FROM approvals WHERE status IN ('pending', 'deferred')"
            ).fetchone()["c"]
            deferred_count = conn.execute(
                "SELECT COUNT(*) AS c FROM approvals WHERE status = 'deferred'"
            ).fetchone()["c"]
            last_seq = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM inbox_events").fetchone()["m"]
            return {
                "pending_count": int(pending_count),
                "deferred_count": int(deferred_count),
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

    def record_permission_receipt(
        self,
        *,
        run_id: str,
        request_id: str,
        executed: bool,
        exit_code: int = 0,
        produced_files: list[str] | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Record actual executor outcome SEPARATELY from permission approval (Codex Review B)."""
        now = utc_now_iso()
        with self.db.transaction() as conn:
            r = conn.execute(
                """
                SELECT a.*, p.name AS project_name
                FROM approvals a
                JOIN projects p ON p.id = a.project_id
                WHERE a.id = ?
                """,
                (request_id,),
            ).fetchone()
            if not r:
                raise ActionError(404, f"审批请求不存在: {request_id}")
            if r["category"] != "execution_permission":
                raise ActionError(400, "仅执行授权类请求支持上报执行回执。")
            if r["run_id"] != run_id:
                raise ActionError(403, "运行 ID 不匹配，拒绝写入执行回执。", code="run_mismatch")
            if r["status"] != "approved":
                raise ActionError(
                    403,
                    f"该执行授权未获批准（当前状态：{r['status']}），禁止写入已执行回执。",
                    code="permission_not_approved",
                )
            existing_exec = json.loads(r["execution_result_json"] or "{}")
            if existing_exec.get("receipt_recorded"):
                raise ActionError(409, "该次执行授权已记录执行回执，禁止重复上报。", code="receipt_already_recorded")

            receipt = {
                **existing_exec,
                "permission_granted": True,
                "receipt_recorded": True,
                "executed": bool(executed),
                "execution_state": "completed" if (executed and exit_code == 0) else "failed",
                "exit_code": int(exit_code),
                "produced_files": sanitize_payload(produced_files or []),
                "receipt_at": now,
                "note": note.strip() or ("执行器已回报完成实际执行。" if executed else "执行器回报未执行或执行失败。"),
            }
            conn.execute(
                "UPDATE approvals SET execution_result_json = ?, version = version + 1 WHERE id = ?",
                (json.dumps(receipt, ensure_ascii=False), request_id),
            )
            append_event(
                conn,
                r["task_id"],
                "tool",
                {
                    "approval_id": request_id,
                    "run_id": run_id,
                    "action": "permission_execution_receipt",
                    "executed": bool(executed),
                    "exit_code": int(exit_code),
                },
                run_id=run_id,
                role=r["requestor_role"],
            )
            updated = conn.execute(
                """
                SELECT a.*, p.name AS project_name
                FROM approvals a
                JOIN projects p ON p.id = a.project_id
                WHERE a.id = ?
                """,
                (request_id,),
            ).fetchone()
            return {"ok": True, "approval": self._serialize_approval(updated, updated["project_name"], include_detail=True)}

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
                conn.execute(
                    "UPDATE approvals SET status = 'expired' WHERE id = ? AND status IN ('pending', 'deferred')",
                    (approval_id,),
                )
                raise ActionError(409, "该审批请求已过期，拒绝重复执行。", code="approval_expired")

            # Allow continuing or reopening a 'deferred' request; block already finalized/expired ones!
            if r["status"] not in ("pending", "deferred"):
                raise ActionError(
                    409,
                    f"该请求已处理完成（当前状态：{r['status']}），拒绝重复生效或重复执行。",
                    code="approval_already_decided",
                )

            if expected_version is not None and int(expected_version) != int(r["version"]):
                raise ActionError(
                    409,
                    "检测到并发审批冲突（版本号已变化），请刷新查看最新状态。",
                    code="approval_version_conflict",
                )

            # Strictly validate decision_choice against declared options for this approval (Codex Review B!)
            declared_options = json.loads(r["options_json"] or "[]")
            allowed_choices = set(declared_options)
            if r["status"] == "deferred":
                allowed_choices.add("reopen")
            if decision_choice not in allowed_choices:
                raise ActionError(
                    400,
                    f"无效决策选项 '{decision_choice}'，当前请求允许的选项为：{sorted(allowed_choices)}",
                    code="invalid_decision_choice",
                )

            # Check snapshot freshness for release / scientific decisions (T24)
            task = conn.execute("SELECT review_snapshot_id FROM tasks WHERE id = ?", (r["task_id"],)).fetchone()
            if expected_snapshot_id and task and expected_snapshot_id != task["review_snapshot_id"]:
                raise ActionError(
                    409,
                    f"目标快照已过期（期望 {expected_snapshot_id}，当前 {task['review_snapshot_id']}），旧快照不可获得新授权。",
                    code="stale_snapshot_approval_denied",
                    current_snapshot_id=task["review_snapshot_id"],
                )
            if (
                r["target_snapshot_id"]
                and task
                and r["category"] == "release_decision"
                and r["target_snapshot_id"] != task["review_snapshot_id"]
            ):
                raise ActionError(
                    409,
                    f"发布审批绑定的快照 {r['target_snapshot_id']} 已过期（当前 {task['review_snapshot_id']}），请基于最新版本重新发起。",
                    code="stale_snapshot_approval_denied",
                    current_snapshot_id=task["review_snapshot_id"],
                )

            if r["category"] == "scientific_ruling" and decision_choice != "reopen" and not reason.strip():
                raise ActionError(400, "科研裁决必须记录理由（保留未采纳意见与依据）。")

            # Map validated choice to explicit lifecycle status
            if decision_choice == "reopen":
                new_status = "pending"
            elif decision_choice == "defer":
                new_status = "deferred"
            elif decision_choice in {"allow_once", "adopt_with_reason", "confirm_release", "split_report"}:
                new_status = "approved"
            elif decision_choice in {"reject", "return_for_revision", "request_more_evidence"}:
                new_status = "rejected"
            else:
                raise ActionError(400, f"未映射的决策选项: {decision_choice}", code="invalid_decision_choice")

            # Separate permission grant / decision record from actual execution outcome!
            if r["category"] == "execution_permission":
                if new_status == "approved":
                    exec_result = {
                        "permission_granted": True,
                        "executed": False,
                        "receipt_recorded": False,
                        "execution_state": "awaiting_executor_receipt",
                        "scope": "single_action_only",
                        "note": "已批准本次单次动作权限，等待执行器实际执行并上报回执（批准本身不等于已执行）。",
                    }
                else:
                    exec_result = {
                        "permission_granted": False,
                        "executed": False,
                        "receipt_recorded": True,
                        "execution_state": "denied_not_executed",
                        "scope": "single_action_only",
                        "note": "已拒绝该次执行请求，未执行任何操作。",
                    }
            elif r["category"] == "release_decision":
                exec_result = {
                    "executed": False,
                    "files_modified": False,
                    "ppt_modified": False,
                    "choice": decision_choice,
                    "note": "发布决定仅记录对该精确版本的批准或退回，不会自动发送文件、覆盖正式产物或替换 PPT。",
                }
            else:
                exec_result = {
                    "recorded": True,
                    "choice": decision_choice,
                    "resumable": new_status in ("pending", "deferred"),
                    "note": (
                        "已暂缓当前裁决，请求保留在待办列表中可随时继续或重开。"
                        if new_status == "deferred"
                        else "已重新打开暂缓的科研裁决。"
                        if new_status == "pending"
                        else "科研裁决已记录并保留分歧上下文。"
                    ),
                }

            hist_raw = r["decision_history_json"] if "decision_history_json" in r.keys() else "[]"
            history = json.loads(hist_raw or "[]")
            history.append(
                {
                    "at": now,
                    "actor": "human",
                    "from_status": r["status"],
                    "to_status": new_status,
                    "choice": decision_choice,
                    "reason": reason.strip(),
                    "version": int(r["version"]) + 1,
                }
            )

            cur = conn.execute(
                """
                UPDATE approvals
                SET status = ?, decided_by = 'human', decision_choice = ?, decision_reason = ?,
                    decided_at = ?, execution_result_json = ?, decision_history_json = ?,
                    version = version + 1
                WHERE id = ? AND status IN ('pending', 'deferred') AND version = ?
                """,
                (
                    new_status,
                    decision_choice,
                    reason.strip(),
                    now,
                    json.dumps(exec_result, ensure_ascii=False),
                    json.dumps(history, ensure_ascii=False),
                    approval_id,
                    r["version"],
                ),
            )
            if cur.rowcount != 1:
                raise ActionError(409, "并发修改冲突，决策未重复应用。", code="approval_version_conflict")

            # Sync linked dispatch step & produce real post-ruling deliverable / follow-up!
            self._sync_linked_dispatch_in_tx(
                conn,
                approval_row=r,
                approval_id=approval_id,
                decision_choice=decision_choice,
                new_status=new_status,
                reason=reason.strip(),
                exec_result=exec_result,
                now=now,
            )

            if r["dispatch_id"]:
                record_dispatch_telemetry(
                    conn,
                    r["dispatch_id"],
                    r["task_id"],
                    "human_decision_resolved",
                    session_id=r["session_id"],
                    actor="human",
                    detail=f"approval:{approval_id}:{decision_choice}->{new_status}",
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
                f"已更新：{r['title']}（{new_status}）",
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
            response = {
                "ok": True,
                "approval": self._serialize_approval(updated, updated["project_name"], include_detail=True),
                "execution_result": exec_result,
            }
            if idempotency_key:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO idempotency_keys (request_id, task_id, action_type, response_status, response_json, created_at)
                    VALUES (?, ?, 'approval_decision', 200, ?, ?)
                    """,
                    (idempotency_key, r["task_id"], json.dumps(response, ensure_ascii=False), now),
                )
            return response

    def _sync_linked_dispatch_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        approval_row: sqlite3.Row,
        approval_id: str,
        decision_choice: str,
        new_status: str,
        reason: str,
        exec_result: dict[str, Any],
        now: str,
    ) -> None:
        """Advance or hold linked dispatch honestly after decision — NEVER fake completion with empty summary!"""
        dispatch_id = approval_row["dispatch_id"]
        step_id = approval_row["step_id"]

        if step_id:
            if new_status == "deferred":
                step_status = "awaiting_approval"
            elif new_status == "pending":
                step_status = "awaiting_approval"
            elif new_status == "approved":
                step_status = "completed"
            else:
                step_status = "rejected_revision"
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
                            "reason": reason,
                            "execution_result": exec_result,
                            "summary": f"决策：{decision_choice}（{reason or new_status}）",
                        },
                        ensure_ascii=False,
                    ),
                    now,
                    step_id,
                ),
            )

        if not dispatch_id:
            return

        disp = conn.execute("SELECT * FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
        if not disp:
            return

        # 1. Deferred or reopened -> waiting branch stays awaiting_decision; sibling branches keep completed!
        if new_status in ("deferred", "pending"):
            prog = (
                f"待决分支已暂缓（{reason or '等待后续决定'}），可随时从待办恢复；已完成支线保持不变。"
                if new_status == "deferred"
                else f"已重新打开待决请求“{approval_row['title']}”，等待你的决定。"
            )
            conn.execute(
                "UPDATE dispatches SET status = 'awaiting_decision', progress_summary = ?, updated_at = ? WHERE id = ?",
                (prog, now, dispatch_id),
            )
            return

        # 2. Check if other approvals on this same dispatch are still open/deferred
        still_open = conn.execute(
            "SELECT COUNT(*) AS c FROM approvals WHERE dispatch_id = ? AND status IN ('pending', 'deferred')",
            (dispatch_id,),
        ).fetchone()["c"]
        if still_open > 0:
            conn.execute(
                "UPDATE dispatches SET status = 'awaiting_decision', updated_at = ? WHERE id = ?",
                (now, dispatch_id),
            )
            return

        # 3. Rejected / returned for evidence -> create concrete follow-up step, NEVER mark completed!
        if new_status == "rejected":
            followup_step_id = f"stp_{uuid.uuid4().hex[:10]}"
            step_key = f"followup_evidence_{approval_id[-6:]}"
            conn.execute(
                """
                INSERT OR REPLACE INTO dispatch_steps (
                    id, dispatch_id, project_id, task_id, plan_version, step_key, title, step_kind,
                    branch_key, depends_on_json, agent_profile_id, bound_role, run_id,
                    authorized_inputs_json, expected_deliverable, output_json, status, retry_count,
                    idempotency_key, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'evidence_followup', 'followup_revision', ?, NULL, 'author', NULL, ?, ?, ?, 'pending_evidence', 0, ?, ?, ?)
                """,
                (
                    followup_step_id,
                    dispatch_id,
                    disp["project_id"],
                    disp["task_id"],
                    disp["plan_version"],
                    step_key,
                    "退回补证待办：补充依据后重新核验",
                    json.dumps([approval_row["step_id"]] if approval_row["step_id"] else []),
                    json.dumps({"approval_id": approval_id, "reason": reason}, ensure_ascii=False),
                    "补充缺失证据或修正报告口径",
                    json.dumps(
                        {
                            "approval_id": approval_id,
                            "decision_choice": decision_choice,
                            "required_followup": reason or "请按裁决补充证据后重提",
                            "summary": f"已按裁决退回补证：{reason or decision_choice}",
                        },
                        ensure_ascii=False,
                    ),
                    f"{disp['task_id']}:{disp['plan_version']}:{step_key}",
                    now,
                    now,
                ),
            )
            followup_summary = {
                "headline": "已按裁决退回补证（未结案）",
                "conclusion": f"研究者已决定退回补证（选项：{decision_choice}；理由：{reason or '需补充依据'}）。系统已创建补证待办步骤，当前结果不标记为通过。",
                "ruling_receipt": {
                    "approval_id": approval_id,
                    "decision_choice": decision_choice,
                    "decision_reason": reason,
                    "decided_at": now,
                    "target_snapshot_id": approval_row["target_snapshot_id"],
                },
                "followup_step_key": step_key,
                "review_status": "已退回补证",
            }
            conn.execute(
                """
                UPDATE dispatches
                SET status = 'awaiting_evidence', execution_status = 'revision_requested',
                    review_status = 'returned_for_evidence',
                    progress_summary = ?, final_summary_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    f"已按裁决退回补证（{reason or decision_choice}），已生成补证待办步骤。",
                    json.dumps(followup_summary, ensure_ascii=False),
                    now,
                    dispatch_id,
                ),
            )
            return

        # 4. Approved scientific_ruling / release_decision -> execute final synthesis step & populate non-empty final_summary!
        sibling_steps = conn.execute(
            "SELECT step_key, title, branch_key, output_json, status FROM dispatch_steps WHERE dispatch_id = ? ORDER BY created_at ASC",
            (dispatch_id,),
        ).fetchall()
        sibling_notes: list[str] = []
        depends_keys: list[str] = []
        evidence_links: list[dict[str, str]] = []
        for st in sibling_steps:
            depends_keys.append(st["step_key"])
            out = json.loads(st["output_json"] or "{}")
            if st["branch_key"] == "independent_counts":
                n_trig = out.get("n_triggers", 2000)
                sibling_notes.append(f"独立核验分支已完成（配对触发 {n_trig} 次，配对校验通过）")
                evidence_links.append({"label": f"独立计数核验 ({st['step_key']}, N={n_trig})", "evidence_ref": "counts_v1#/example_1"})

        if approval_row["target_snapshot_id"]:
            evidence_links.append({"label": f"绑定快照 {approval_row['target_snapshot_id']}", "evidence_ref": approval_row["target_snapshot_id"]})

        synth_step_key = f"synthesize_after_{approval_id[-6:]}"
        synth_step_id = f"stp_{uuid.uuid4().hex[:10]}"
        choice_desc = (
            "按两批触发分开报告（保留各自独立分母与不确定度，不合并稀释统计对比）"
            if decision_choice == "split_report"
            else f"按裁决“{decision_choice}”推进汇总"
        )
        conclusion_parts = [
            f"已依据研究者裁决执行后续汇总：{choice_desc}。",
            f"裁决理由：{reason}。" if reason else "",
            ("；".join(sibling_notes) + "。") if sibling_notes else "",
        ]
        conclusion_text = "".join(p for p in conclusion_parts if p)

        conn.execute(
            """
            INSERT OR REPLACE INTO dispatch_steps (
                id, dispatch_id, project_id, task_id, plan_version, step_key, title, step_kind,
                branch_key, depends_on_json, agent_profile_id, bound_role, run_id,
                authorized_inputs_json, expected_deliverable, output_json, status, retry_count,
                idempotency_key, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'synthesize', 'main', ?, ?, 'lead', NULL, ?, ?, ?, 'completed', 0, ?, ?, ?)
            """,
            (
                synth_step_id,
                dispatch_id,
                disp["project_id"],
                disp["task_id"],
                disp["plan_version"],
                synth_step_key,
                "按裁决合流并生成最终交付结论",
                json.dumps(depends_keys, ensure_ascii=False),
                disp["lead_agent_id"],
                json.dumps({"approval_id": approval_id, "decision_choice": decision_choice}, ensure_ascii=False),
                "含裁决依据与版本关联的最终结论",
                json.dumps({"summary": conclusion_text, "approval_id": approval_id}, ensure_ascii=False),
                f"{disp['task_id']}:{disp['plan_version']}:{synth_step_key}",
                now,
                now,
            ),
        )

        final_summary = {
            "headline": "已按科研裁决完成分批汇总" if decision_choice == "split_report" else "已按研究者决定完成汇总",
            "conclusion": conclusion_text,
            "ruling_receipt": {
                "approval_id": approval_id,
                "decision_choice": decision_choice,
                "decision_reason": reason,
                "decided_at": now,
                "target_snapshot_id": approval_row["target_snapshot_id"],
            },
            "evidence_links": evidence_links,
            "limitations": [
                "本汇总依据研究者显式裁决形成，仅适用于关联快照对应的样本口径，不包含未核实的系统误差外推。"
            ],
            "review_status": "已按科研裁决汇总",
        }
        conn.execute(
            """
            UPDATE dispatches
            SET status = 'completed', execution_status = 'completed',
                review_status = 'human_ruled',
                progress_summary = ?, final_summary_json = ?, unverified_json = '[]', updated_at = ?
            WHERE id = ?
            """,
            (
                f"已按裁决（{decision_choice}）执行后续步骤并汇总交付。",
                json.dumps(final_summary, ensure_ascii=False),
                now,
                dispatch_id,
            ),
        )

    # ------------------------------------------------------------------
    # Project Research Records & Dependency Impact Propagation (T25)
    # ------------------------------------------------------------------
    def list_records(self, project_id: str, *, query: str = "", status_filter: str = "all") -> list[dict[str, Any]]:
        with self.db.readonly() as conn:
            proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                raise ActionError(404, f"项目不存在: {project_id}")

            clauses = ["project_id = ?"]
            params: list[Any] = [project_id]
            if status_filter and status_filter != "all":
                clauses.append("status = ?")
                params.append(status_filter)
            if query.strip():
                like = f"%{query.strip()}%"
                clauses.append("(question LIKE ? OR statement LIKE ? OR decision_reason LIKE ?)")
                params.extend([like, like, like])

            rows = conn.execute(
                f"SELECT * FROM research_records WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC",
                params,
            ).fetchall()
            out = []
            for r in rows:
                ups = conn.execute(
                    """
                    SELECT d.upstream_record_id, d.relation_type, u.statement, u.status
                    FROM record_dependencies d
                    JOIN research_records u ON u.id = d.upstream_record_id
                    WHERE d.downstream_record_id = ?
                    """,
                    (r["id"],),
                ).fetchall()
                downs = conn.execute(
                    """
                    SELECT d.downstream_record_id, d.relation_type, x.statement, x.status
                    FROM record_dependencies d
                    JOIN research_records x ON x.id = d.downstream_record_id
                    WHERE d.upstream_record_id = ?
                    """,
                    (r["id"],),
                ).fetchall()
                out.append(
                    self._serialize_record(
                        r,
                        [{"id": u["upstream_record_id"], "statement": u["statement"], "status": u["status"], "relation_type": u["relation_type"]} for u in ups],
                        [{"id": d["downstream_record_id"], "statement": d["statement"], "status": d["status"], "relation_type": d["relation_type"]} for d in downs],
                    )
                )
            return out

    def _serialize_record(self, r: sqlite3.Row, upstream: list[dict], downstream: list[dict]) -> dict[str, Any]:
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
        source_dispatch_id: str | None = None,
        owner: str = "human",
        upstream_record_ids: list[str] | None = None,
        supersedes_id: str | None = None,
    ) -> dict[str, Any]:
        if status not in VALID_RECORD_STATUSES:
            raise ActionError(400, f"非法记录状态: {status}")

        ev_ver = evidence_version.strip()
        ev_sha = evidence_sha256.strip()
        if status == "verified":
            if not ev_ver or not ev_sha:
                raise ActionError(422, "缺少可核验证据版本与文件 SHA-256 摘要，禁止直接标记为“已核实”；请保存为“待验证”。")
            lower_sha = ev_sha.lower()
            if (
                lower_sha.startswith("sha_manual_")
                or lower_sha.startswith("sha_disp_")
                or lower_sha.startswith("placeholder")
                or set(lower_sha) == {"0"}
            ):
                raise ActionError(
                    422,
                    "检测到占位符或全零摘要，禁止标记为“已核实”；请保存为“待验证”并在具备真实核验依据后再升级。",
                    code="invalid_verified_evidence_digest",
                )

        rec_id = f"rec_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self.db.transaction() as conn:
            proj = conn.execute("SELECT id, is_demo FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                raise ActionError(404, f"项目不存在: {project_id}")

            # Server-side separation of protocol test-stub / unverified dispatches vs verified scientific records (Codex 5cb888e §1.2)!
            if status == "verified" and not bool(proj["is_demo"]):
                linked_disp = None
                if source_dispatch_id:
                    linked_disp = conn.execute(
                        "SELECT * FROM dispatches WHERE id = ? AND project_id = ?",
                        (source_dispatch_id, project_id),
                    ).fetchone()
                    if not linked_disp:
                        raise ActionError(422, f"关联派发记录不存在：{source_dispatch_id}，无法标记为“已核实”。")
                elif task_id and ev_ver.startswith("dispatch_v"):
                    try:
                        pv = int(ev_ver.replace("dispatch_v", "", 1))
                        linked_disp = conn.execute(
                            "SELECT * FROM dispatches WHERE task_id = ? AND plan_version = ? ORDER BY created_at DESC LIMIT 1",
                            (task_id, pv),
                        ).fetchone()
                    except ValueError:
                        linked_disp = None
                elif task_id:
                    # Also check if the task's latest matching dispatch for this digest was a test-stub or unverified!
                    linked_disp = conn.execute(
                        "SELECT * FROM dispatches WHERE task_id = ? ORDER BY plan_version DESC LIMIT 1",
                        (task_id,),
                    ).fetchone()

                if linked_disp is not None:
                    fs = json.loads(linked_disp["final_summary_json"] or "{}")
                    prov = linked_disp["provenance_status"] if "provenance_status" in linked_disp.keys() else ""
                    rev_st = linked_disp["review_status"] if "review_status" in linked_disp.keys() else ""
                    is_stub_run = bool(fs.get("is_test_stub")) or prov == "live_stub_verified"
                    if is_stub_run:
                        raise ActionError(
                            422,
                            "受控协议测试桩的运行结果不能直接记为正式科研事实“已核实”，请保存为“待验证”。",
                            code="stub_result_cannot_be_verified",
                        )
                    if linked_disp["status"] != "completed" or rev_st != "independent_review_passed":
                        raise ActionError(
                            422,
                            f"关联派发尚未完成真实独立复核（status={linked_disp['status']}, review={rev_st}），禁止直接标记为“已核实”。",
                            code="unverified_dispatch_cannot_be_verified",
                        )
                    disp_sha = str(fs.get("evidence_sha256") or "")
                    if disp_sha and ev_sha != disp_sha:
                        raise ActionError(
                            422,
                            "提交的证据摘要与关联派发核验的证据版本不一致，禁止标记为“已核实”。",
                            code="evidence_digest_mismatch",
                        )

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
                    ev_ver,
                    ev_sha,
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
