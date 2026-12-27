"""Core review state machine, audit rules, two-round confirmation, and action dispatcher.

Implements Sections 4, 5, and 7:
- Server-bound actor role & run/session identity (never trusting self-reported role in payloads).
- Author and Reviewer cannot share the same run_id or session_id.
- Deterministic review_snapshot_id & optimistic concurrency (HTTP 409 on stale snapshot).
- Idempotent mutations via request_id.
- Two consecutive unanimous confirmation rounds required to close; blocking findings or
  revisions/input/selection changes reset confirmation progress immediately.
- Separate signoff tracks: figure_approved, numeric_approved, ppt_updated.
- T04 invalidation triggers (figure replace, input table edit, sample selection edit).
- T07 sandbox policy check and T08 late-write rejection for cancelled runs.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import SYNTHETIC_DIR
from ..db import (
    Database,
    append_event,
    compute_review_snapshot_id,
    refresh_task_snapshot,
    utc_now_iso,
)
from ..security import SnapshotStore, sanitize_payload, sha256_bytes
from .recompute import recompute_dual_window_occupancy, recompute_pmt_response_point


class ActionError(Exception):
    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        code: str = "action_rejected",
        blocking_reasons: list[str] | None = None,
        current_snapshot_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code
        self.blocking_reasons = blocking_reasons or []
        self.current_snapshot_id = current_snapshot_id


VALID_STATES = {
    "DRAFT",
    "REVIEW",
    "REVISION",
    "CONFIRMING",
    "CLOSED",
    "ESCALATED",
    "PAUSED",
    "CANCELLED",
}


class ReviewEngine:
    def __init__(self, db: Database, snapshots: SnapshotStore) -> None:
        self.db = db
        self.snapshots = snapshots

    # ------------------------------------------------------------------
    # Read models
    # ------------------------------------------------------------------
    def get_task_state(self, task_id: str) -> dict[str, Any] | None:
        with self.db.readonly() as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                return None

            project = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (task["project_id"],)
            ).fetchone()

            artifacts_rows = conn.execute(
                "SELECT * FROM artifacts WHERE task_id = ? ORDER BY display_order ASC, id ASC",
                (task_id,),
            ).fetchall()

            artifacts: list[dict[str, Any]] = []
            for a in artifacts_rows:
                revs = conn.execute(
                    "SELECT * FROM revisions WHERE artifact_id = ? ORDER BY version_number DESC",
                    (a["id"],),
                ).fetchall()
                rev_list = []
                for r in revs:
                    claim_row = conn.execute(
                        "SELECT * FROM claims WHERE revision_id = ? ORDER BY version_number DESC LIMIT 1",
                        (r["id"],),
                    ).fetchone()
                    anchors_rows = conn.execute(
                        "SELECT * FROM anchors WHERE revision_id = ? ORDER BY id ASC",
                        (r["id"],),
                    ).fetchall()
                    ev_rows = conn.execute(
                        "SELECT * FROM evidence_items WHERE revision_id = ? ORDER BY evidence_key ASC",
                        (r["id"],),
                    ).fetchall()

                    claim_dict = None
                    if claim_row:
                        claim_dict = {
                            "id": claim_row["id"],
                            "artifact_id": claim_row["artifact_id"],
                            "revision_id": claim_row["revision_id"],
                            "version_number": claim_row["version_number"],
                            "statement": claim_row["statement"],
                            "plain_language_guide": claim_row["plain_language_guide"],
                            "quantity": claim_row["quantity"],
                            "unit": claim_row["unit"],
                            "variables": json.loads(claim_row["variables_json"]),
                            "formula_tex": claim_row["formula_tex"],
                            "sample_scope": claim_row["sample_scope"],
                            "error_sources": json.loads(claim_row["error_sources_json"]),
                            "limitations": json.loads(claim_row["limitations_json"]),
                            "verified_scope": json.loads(claim_row["verified_scope_json"]),
                            "unverified_gaps": json.loads(claim_row["unverified_gaps_json"]),
                            "data_rows": json.loads(claim_row["data_rows_json"]),
                            "inputs": json.loads(claim_row["inputs_json"]),
                            "reported": json.loads(claim_row["reported_json"]),
                            "evidence_refs": json.loads(claim_row["evidence_refs_json"]),
                            "created_at": claim_row["created_at"],
                        }

                    rev_list.append(
                        {
                            "id": r["id"],
                            "artifact_id": r["artifact_id"],
                            "version_number": r["version_number"],
                            "content_sha256": r["content_sha256"],
                            "media_type": r["media_type"],
                            "relative_ref": r["relative_ref"],
                            "snapshot_available": bool(r["snapshot_available"]),
                            "missing_reason": r["missing_reason"],
                            "generator_entry": r["generator_entry"],
                            "config": json.loads(r["config_json"]),
                            "input_versions": json.loads(r["input_versions_json"]),
                            "selection_config": json.loads(r["selection_config_json"]),
                            "is_synthetic": bool(r["is_synthetic"]),
                            "impact_summary": r["impact_summary"],
                            "created_by_role": r["created_by_role"],
                            "created_at": r["created_at"],
                            "claim": claim_dict,
                            "anchors": [
                                {
                                    "id": anc["id"],
                                    "artifact_id": anc["artifact_id"],
                                    "revision_id": anc["revision_id"],
                                    "object_id": anc["object_id"],
                                    "label": anc["label"],
                                    "anchor_type": anc["anchor_type"],
                                    "geometry": json.loads(anc["geometry_json"]),
                                    "claim_id": anc["claim_id"],
                                    "cross_artifact_map": json.loads(anc["cross_artifact_map_json"]),
                                    "metadata": json.loads(anc["metadata_json"]),
                                }
                                for anc in anchors_rows
                            ],
                            "evidence_items": [
                                {
                                    "id": ev["id"],
                                    "evidence_key": ev["evidence_key"],
                                    "version_label": ev["version_label"],
                                    "kind": ev["kind"],
                                    "content_sha256": ev["content_sha256"],
                                    "manifest_ref": ev["manifest_ref"],
                                    "json_pointer": ev["json_pointer"],
                                    "code_ref": ev["code_ref"],
                                    "selection_criteria": ev["selection_criteria"],
                                    "error_definition": ev["error_definition"],
                                    "missing_reason": ev["missing_reason"],
                                    "checksum_status": ev["checksum_status"],
                                    "created_at": ev["created_at"],
                                }
                                for ev in ev_rows
                            ],
                        }
                    )

                artifacts.append(
                    {
                        "id": a["id"],
                        "task_id": a["task_id"],
                        "group_name": a["group_name"],
                        "code": a["code"],
                        "title": a["title"],
                        "material_type": a["material_type"],
                        "scene_id": a["scene_id"],
                        "display_order": a["display_order"],
                        "current_revision_id": a["current_revision_id"],
                        "revisions": rev_list,
                    }
                )

            findings = [
                {
                    "id": f["id"],
                    "task_id": f["task_id"],
                    "artifact_id": f["artifact_id"],
                    "target_revision_id": f["target_revision_id"],
                    "anchor_id": f["anchor_id"],
                    "anchor_snapshot": json.loads(f["anchor_snapshot_json"]),
                    "raised_by_role": f["raised_by_role"],
                    "raised_by_run_id": f["raised_by_run_id"],
                    "severity": f["severity"],
                    "title": f["title"],
                    "body": f["body"],
                    "basis": f["basis"],
                    "revision_requirement": f["revision_requirement"],
                    "author_reply": f["author_reply"],
                    "status": f["status"],
                    "resolved_in_revision_id": f["resolved_in_revision_id"],
                    "resolved_by_role": f["resolved_by_role"],
                    "created_at": f["created_at"],
                    "updated_at": f["updated_at"],
                }
                for f in conn.execute(
                    "SELECT * FROM findings WHERE task_id = ? ORDER BY created_at DESC",
                    (task_id,),
                ).fetchall()
            ]

            checks = [
                {
                    "id": c["id"],
                    "task_id": c["task_id"],
                    "artifact_id": c["artifact_id"],
                    "revision_id": c["revision_id"],
                    "claim_id": c["claim_id"],
                    "review_snapshot_id": c["review_snapshot_id"],
                    "checklist_item_key": c["checklist_item_key"],
                    "checklist_label": c["checklist_label"],
                    "is_mandatory": bool(c["is_mandatory"]),
                    "method": c["method"],
                    "status": c["status"],
                    "actor_role": c["actor_role"],
                    "run_id": c["run_id"],
                    "evidence_ref": c["evidence_ref"],
                    "independent_steps": json.loads(c["independent_steps_json"]),
                    "computed_value": c["computed_value"],
                    "reported_value": c["reported_value"],
                    "expected_value": c["expected_value"],
                    "atol": c["atol"],
                    "diff_value": c["diff_value"],
                    "reason": c["reason"],
                    "is_stale": bool(c["is_stale"]),
                    "invalidated_reason": c["invalidated_reason"],
                    "created_at": c["created_at"],
                    "updated_at": c["updated_at"],
                }
                for c in conn.execute(
                    "SELECT * FROM checks WHERE task_id = ? ORDER BY artifact_id ASC, created_at ASC",
                    (task_id,),
                ).fetchall()
            ]

            votes = [
                {
                    "id": v["id"],
                    "task_id": v["task_id"],
                    "review_snapshot_id": v["review_snapshot_id"],
                    "confirmation_round": v["confirmation_round"],
                    "actor_role": v["actor_role"],
                    "run_id": v["run_id"],
                    "decision": v["decision"],
                    "basis": v["basis"],
                    "is_human_override": bool(v["is_human_override"]),
                    "override_reason": v["override_reason"],
                    "created_at": v["created_at"],
                }
                for v in conn.execute(
                    "SELECT * FROM votes WHERE task_id = ? ORDER BY created_at ASC",
                    (task_id,),
                ).fetchall()
            ]

            runs = [
                {
                    "id": r["id"],
                    "agent_profile_id": r["agent_profile_id"],
                    "session_id": r["session_id"],
                    "bound_role": r["bound_role"],
                    "transport": r["transport"],
                    "actual_program_version": r["actual_program_version"],
                    "actual_model": r["actual_model"],
                    "actual_reasoning_effort": r["actual_reasoning_effort"],
                    "status": r["status"],
                    "is_simulated": bool(r["is_simulated"]),
                    "started_at": r["started_at"],
                    "ended_at": r["ended_at"],
                    "cancelled_at": r["cancelled_at"],
                }
                for r in conn.execute(
                    "SELECT * FROM agent_runs WHERE task_id = ? ORDER BY started_at DESC",
                    (task_id,),
                ).fetchall()
            ]

            last_seq_row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            last_seq = int(last_seq_row["max_seq"]) if last_seq_row else 0

            blocking_summary = self._compute_blocking_reasons(conn, task_id, task["review_snapshot_id"])

            legacy_imports = [
                {
                    "id": li["id"],
                    "source_filename": li["source_filename"],
                    "source_sha256": li["source_sha256"],
                    "imported_at": li["imported_at"],
                    "parsed_records": json.loads(li["parsed_records_json"]),
                    "unparseable_segments": json.loads(li["unparseable_segments_json"]),
                }
                for li in conn.execute(
                    "SELECT * FROM legacy_imports WHERE task_id = ? ORDER BY imported_at DESC",
                    (task_id,),
                ).fetchall()
            ]

            return {
                "project": {
                    "id": project["id"],
                    "name": project["name"],
                    "research_question": project["research_question"],
                    "delivery_scope": project["delivery_scope"],
                    "participants": json.loads(project["participants_json"]),
                    "status": project["status"],
                }
                if project
                else None,
                "task": {
                    "id": task["id"],
                    "project_id": task["project_id"],
                    "title": task["title"],
                    "research_question": task["research_question"],
                    "delivery_scope": task["delivery_scope"],
                    "state": task["state"],
                    "max_review_rounds": task["max_review_rounds"],
                    "current_review_round": task["current_review_round"],
                    "confirmation_round": task["confirmation_round"],
                    "required_roles": json.loads(task["required_roles_json"]),
                    "extra_reviewer_required": bool(task["extra_reviewer_required"]),
                    "review_snapshot_id": task["review_snapshot_id"],
                    "signoff_tracks": {
                        "figure_approved": bool(task["figure_approved"]),
                        "numeric_approved": bool(task["numeric_approved"]),
                        "ppt_updated": bool(task["ppt_updated"]),
                    },
                    "budget": json.loads(task["budget_json"]),
                    "pause_reason": task["pause_reason"],
                    "escalation_reason": task["escalation_reason"],
                    "updated_at": task["updated_at"],
                },
                "artifacts": artifacts,
                "findings": findings,
                "checks": checks,
                "votes": votes,
                "runs": runs,
                "event_cursor": last_seq,
                "blocking_reasons": blocking_summary,
                "legacy_imports": legacy_imports,
                "mode_notice": "离线合成回放模式（M0 模拟环境，未连接外部模型客户端）",
            }

    def list_events(self, task_id: str, after_seq: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        with self.db.readonly() as conn:
            rows = conn.execute(
                """
                SELECT seq, event_id, task_id, run_id, role, target_revision_id, event_type, payload_json, created_at
                FROM events
                WHERE task_id = ? AND seq > ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (task_id, after_seq, limit),
            ).fetchall()
            return [
                {
                    "seq": r["seq"],
                    "event_id": r["event_id"],
                    "task_id": r["task_id"],
                    "run_id": r["run_id"],
                    "role": r["role"],
                    "target_revision_id": r["target_revision_id"],
                    "event_type": r["event_type"],
                    "payload": json.loads(r["payload_json"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def get_revision_metadata(self, revision_id: str) -> dict[str, Any] | None:
        with self.db.readonly() as conn:
            r = conn.execute("SELECT * FROM revisions WHERE id = ?", (revision_id,)).fetchone()
            if not r:
                return None
            return {
                "id": r["id"],
                "artifact_id": r["artifact_id"],
                "version_number": r["version_number"],
                "content_sha256": r["content_sha256"],
                "media_type": r["media_type"],
                "relative_ref": r["relative_ref"],
                "snapshot_available": bool(r["snapshot_available"]),
                "missing_reason": r["missing_reason"],
                "generator_entry": r["generator_entry"],
                "config": json.loads(r["config_json"]),
                "input_versions": json.loads(r["input_versions_json"]),
                "selection_config": json.loads(r["selection_config_json"]),
                "is_synthetic": bool(r["is_synthetic"]),
                "impact_summary": r["impact_summary"],
                "created_by_role": r["created_by_role"],
                "created_at": r["created_at"],
            }

    def get_revision_content_bytes(self, revision_id: str) -> tuple[bytes, str, str]:
        """Strictly return bytes matching the revision's content_sha256.

        If historical snapshot is unavailable, raise ActionError(410) '旧版不可用' —
        NEVER substitute a newer revision!
        """
        with self.db.readonly() as conn:
            r = conn.execute("SELECT * FROM revisions WHERE id = ?", (revision_id,)).fetchone()
            if not r:
                raise ActionError(404, f"版本不存在: {revision_id}", code="revision_not_found")
            if not r["snapshot_available"]:
                raise ActionError(
                    410,
                    r["missing_reason"] or "旧版不可用：原文件已被替换且缺少历史快照，系统拒绝以新版替代旧版。",
                    code="historical_snapshot_unavailable",
                )
            data = self.snapshots.get_verified_bytes(r["content_sha256"])
            if data is None:
                raise ActionError(
                    410,
                    "旧版不可用：历史快照文件缺失或内容摘要校验不通过，禁止回退到新版。",
                    code="historical_snapshot_unavailable",
                )
            filename = Path(r["relative_ref"]).name or f"{revision_id}.png"
            return data, r["media_type"], filename

    # ------------------------------------------------------------------
    # Action dispatcher (idempotent + optimistic concurrency)
    # ------------------------------------------------------------------
    def execute_action(
        self,
        task_id: str,
        action_type: str,
        payload: dict[str, Any],
        *,
        request_id: str | None = None,
        expected_snapshot_id: str | None = None,
        target_entity_version: str | None = None,
        run_id: str | None = None,
        actor_role_hint: str | None = None,
    ) -> dict[str, Any]:
        req_id = request_id or f"req_{uuid.uuid4().hex[:14]}"

        with self.db.transaction() as conn:
            # 1. Idempotency replay check
            existing = conn.execute(
                "SELECT response_status, response_json FROM idempotency_keys WHERE request_id = ?",
                (req_id,),
            ).fetchone()
            if existing:
                return json.loads(existing["response_json"])

            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise ActionError(404, f"任务不存在: {task_id}", code="task_not_found")

            # 2. Server-bound identity & cancelled-run guard (T08)
            actor_role, bound_run = self._resolve_bound_identity(conn, task_id, run_id, actor_role_hint)
            if bound_run and bound_run["status"] in ("cancelled", "disconnected"):
                append_event(
                    conn,
                    task_id,
                    "error",
                    {
                        "code": "late_write_ignored",
                        "message": f"已忽略已取消/中断运行 ({bound_run['id']}) 的迟到操作：{action_type}",
                        "action_type": action_type,
                    },
                    run_id=bound_run["id"],
                    role=actor_role,
                )
                raise ActionError(
                    409,
                    f"运行 {bound_run['id']} 已处于 {bound_run['status']} 状态，迟到写入/投票已被拒绝。",
                    code="late_write_rejected",
                    current_snapshot_id=task["review_snapshot_id"],
                )

            # 3. Optimistic snapshot concurrency check
            if expected_snapshot_id and expected_snapshot_id != task["review_snapshot_id"]:
                # Allow pause/resume/cancel/human_ruling without failing on snapshot drift,
                # but strictly reject votes/findings/revisions/checks on stale snapshots!
                if action_type not in {"pause", "resume", "cancel", "human_ruling", "cancel_run"}:
                    raise ActionError(
                        409,
                        f"快照已过期（客户端期望 {expected_snapshot_id}，当前为 {task['review_snapshot_id']}），请刷新后重试。",
                        code="snapshot_conflict",
                        current_snapshot_id=task["review_snapshot_id"],
                    )

            # 4. Dispatch handler
            handlers = {
                "post_finding": self._action_post_finding,
                "reply_finding": self._action_reply_finding,
                "resolve_finding": self._action_resolve_finding,
                "submit_revision": self._action_submit_revision,
                "update_evidence_counts": self._action_update_evidence_counts,
                "update_sample_selection": self._action_update_sample_selection,
                "run_recompute": self._action_run_recompute,
                "update_checklist": self._action_update_checklist,
                "vote": self._action_vote,
                "update_signoff_track": self._action_update_signoff_track,
                "pause": self._action_pause,
                "resume": self._action_resume,
                "cancel": self._action_cancel,
                "escalate": self._action_escalate,
                "human_ruling": self._action_human_ruling,
                "cancel_run": self._action_cancel_run,
                "test_sandbox_violation": self._action_test_sandbox_violation,
            }
            handler = handlers.get(action_type)
            if not handler:
                raise ActionError(400, f"不支持的操作类型: {action_type}", code="unsupported_action")

            result = handler(
                conn,
                task,
                payload,
                actor_role=actor_role,
                bound_run=bound_run,
                target_entity_version=target_entity_version,
            )

            # Store idempotency result inside the same transaction
            response = {
                "ok": True,
                "request_id": req_id,
                "action_type": action_type,
                "task_id": task_id,
                "review_snapshot_id": conn.execute(
                    "SELECT review_snapshot_id FROM tasks WHERE id = ?", (task_id,)
                ).fetchone()["review_snapshot_id"],
                "data": result,
            }
            conn.execute(
                """
                INSERT INTO idempotency_keys (request_id, task_id, action_type, response_status, response_json, created_at)
                VALUES (?, ?, ?, 200, ?, ?)
                """,
                (req_id, task_id, action_type, json.dumps(response, ensure_ascii=False), utc_now_iso()),
            )
            return response

    def _resolve_bound_identity(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        run_id: str | None,
        actor_role_hint: str | None,
    ) -> tuple[str, sqlite3.Row | None]:
        """Resolve role from server-bound agent_runs table (Section 5.1).

        If run_id is provided, role MUST come strictly from agent_runs.bound_role;
        any conflicting self-reported role hint is rejected with 403.
        """
        if run_id:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id = ? AND task_id = ?",
                (run_id, task_id),
            ).fetchone()
            if not row:
                raise ActionError(403, f"未注册的运行身份: {run_id}", code="unknown_run_identity")
            bound = row["bound_role"]
            if actor_role_hint and actor_role_hint != bound:
                raise ActionError(
                    403,
                    f"禁止冒用角色：运行 {run_id} 服务端绑定角色为 '{bound}'，拒绝自报角色 '{actor_role_hint}'。",
                    code="role_spoofing_denied",
                )
            return bound, row

        # Direct human / UI local session action (single-user local workbench)
        allowed_ui_roles = {"human", "author", "reviewer", "extra_reviewer"}
        role = actor_role_hint if actor_role_hint in allowed_ui_roles else "human"
        return role, None

    # ------------------------------------------------------------------
    # Action handlers
    # ------------------------------------------------------------------
    def _action_post_finding(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        artifact_id = payload.get("artifact_id")
        target_revision_id = payload.get("target_revision_id") or target_entity_version
        if not artifact_id or not target_revision_id:
            raise ActionError(400, "缺少 artifact_id 或 target_revision_id")

        rev = conn.execute(
            "SELECT id, artifact_id FROM revisions WHERE id = ? AND artifact_id = ?",
            (target_revision_id, artifact_id),
        ).fetchone()
        if not rev:
            raise ActionError(404, f"目标图件版本不存在: {artifact_id}/{target_revision_id}")

        severity = payload.get("severity", "blocking")
        if severity not in {"blocking", "major", "minor", "question"}:
            raise ActionError(400, f"非法严重级别: {severity}")

        title = str(payload.get("title") or "").strip()
        body = str(payload.get("body") or title).strip()
        if not title:
            raise ActionError(400, "审核意见标题不能为空")

        basis = str(payload.get("basis") or "").strip()
        revision_req = str(payload.get("revision_requirement") or "").strip()
        anchor_id = payload.get("anchor_id")
        anchor_snapshot = payload.get("anchor_snapshot") or {"anchor_type": "whole_figure", "label": "整张图"}

        # Normalize region box coordinates into [0, 1] strictly if region provided
        if anchor_snapshot.get("anchor_type") == "region" and isinstance(anchor_snapshot.get("geometry"), dict):
            g = anchor_snapshot["geometry"]
            anchor_snapshot["geometry"] = {
                "x": round(max(0.0, min(1.0, float(g.get("x", 0.0)))), 5),
                "y": round(max(0.0, min(1.0, float(g.get("y", 0.0)))), 5),
                "w": round(max(0.01, min(1.0, float(g.get("w", 0.1)))), 5),
                "h": round(max(0.01, min(1.0, float(g.get("h", 0.1)))), 5),
            }

        finding_id = f"fnd_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO findings (
                id, task_id, artifact_id, target_revision_id, anchor_id, anchor_snapshot_json,
                raised_by_role, raised_by_run_id, severity, title, body, basis, revision_requirement,
                author_reply, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 'open', ?, ?)
            """,
            (
                finding_id,
                task["id"],
                artifact_id,
                target_revision_id,
                anchor_id,
                json.dumps(sanitize_payload(anchor_snapshot), ensure_ascii=False),
                actor_role,
                bound_run["id"] if bound_run else None,
                severity,
                title,
                body,
                basis,
                revision_req,
                now,
                now,
            ),
        )

        # Any new blocking finding MUST revoke current confirmation progress and move to REVISION!
        if severity == "blocking":
            next_state = "REVISION" if task["state"] not in {"PAUSED", "CANCELLED"} else task["state"]
            conn.execute(
                "UPDATE tasks SET confirmation_round = 0, state = ?, updated_at = ? WHERE id = ?",
                (next_state, now, task["id"]),
            )

        evt = append_event(
            conn,
            task["id"],
            "finding",
            {
                "finding_id": finding_id,
                "artifact_id": artifact_id,
                "target_revision_id": target_revision_id,
                "severity": severity,
                "title": title,
                "anchor": anchor_snapshot,
                "confirmation_reset": severity == "blocking",
            },
            run_id=bound_run["id"] if bound_run else None,
            role=actor_role,
            target_revision_id=target_revision_id,
        )
        return {"finding_id": finding_id, "event": evt}

    def _action_reply_finding(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        if actor_role == "reviewer":
            raise ActionError(403, "审核者不得代作者答复意见")

        finding_id = payload.get("finding_id")
        reply = str(payload.get("author_reply") or "").strip()
        if not finding_id or not reply:
            raise ActionError(400, "缺少 finding_id 或 author_reply")

        f = conn.execute(
            "SELECT * FROM findings WHERE id = ? AND task_id = ?", (finding_id, task["id"])
        ).fetchone()
        if not f:
            raise ActionError(404, f"意见不存在: {finding_id}")

        now = utc_now_iso()
        # Author reply moves status to 'addressed', NEVER 'resolved' (reviewer must confirm!)
        conn.execute(
            "UPDATE findings SET author_reply = ?, status = 'addressed', updated_at = ? WHERE id = ?",
            (reply, now, finding_id),
        )
        evt = append_event(
            conn,
            task["id"],
            "finding",
            {
                "action": "author_reply",
                "finding_id": finding_id,
                "status": "addressed",
                "author_reply": reply,
            },
            run_id=bound_run["id"] if bound_run else None,
            role=actor_role,
            target_revision_id=f["target_revision_id"],
        )
        return {"finding_id": finding_id, "status": "addressed", "event": evt}

    def _action_resolve_finding(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        # Author is strictly forbidden from self-resolving a reviewer finding (Section 5.1)
        if actor_role == "author":
            raise ActionError(403, "作者禁止自行将审核意见标为已解决，必须由审核方或人类负责人复核确认。")

        finding_id = payload.get("finding_id")
        resolved_in_rev = payload.get("resolved_in_revision_id")
        resolution = payload.get("status", "resolved")
        if resolution not in {"resolved", "open"}:
            raise ActionError(400, f"非法复核状态: {resolution}")

        f = conn.execute(
            "SELECT * FROM findings WHERE id = ? AND task_id = ?", (finding_id, task["id"])
        ).fetchone()
        if not f:
            raise ActionError(404, f"意见不存在: {finding_id}")

        now = utc_now_iso()
        conn.execute(
            """
            UPDATE findings
            SET status = ?, resolved_in_revision_id = ?, resolved_by_role = ?, updated_at = ?
            WHERE id = ?
            """,
            (resolution, resolved_in_rev, actor_role, now, finding_id),
        )

        # If reopened and blocking, reset confirmation progress
        if resolution == "open" and f["severity"] == "blocking":
            conn.execute(
                "UPDATE tasks SET confirmation_round = 0, state = 'REVISION', updated_at = ? WHERE id = ?",
                (now, task["id"]),
            )

        evt = append_event(
            conn,
            task["id"],
            "finding",
            {
                "action": "reviewer_verify",
                "finding_id": finding_id,
                "status": resolution,
                "resolved_in_revision_id": resolved_in_rev,
            },
            run_id=bound_run["id"] if bound_run else None,
            role=actor_role,
            target_revision_id=resolved_in_rev or f["target_revision_id"],
        )
        return {"finding_id": finding_id, "status": resolution, "event": evt}

    def _action_submit_revision(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        # Reviewer cannot modify author's figure or publish candidate revisions (Section 5.1)
        if actor_role in {"reviewer", "extra_reviewer"}:
            raise ActionError(403, "审核角色禁止代作者修改图件或发布候选版本。")

        artifact_id = payload.get("artifact_id")
        if not artifact_id:
            raise ActionError(400, "缺少 artifact_id")

        art = conn.execute(
            "SELECT * FROM artifacts WHERE id = ? AND task_id = ?", (artifact_id, task["id"])
        ).fetchone()
        if not art:
            raise ActionError(404, f"图件不存在: {artifact_id}")

        # Enforce max review rounds (Section 5.2)
        next_round = int(task["current_review_round"]) + 1
        if next_round > int(task["max_review_rounds"]):
            now = utc_now_iso()
            conn.execute(
                "UPDATE tasks SET state = 'ESCALATED', escalation_reason = ?, updated_at = ? WHERE id = ?",
                (f"已超过最大评审轮数上限 ({task['max_review_rounds']} 轮)，已挂起交由人类负责人裁决。", now, task["id"]),
            )
            append_event(
                conn,
                task["id"],
                "error",
                {"code": "max_rounds_exceeded", "max_review_rounds": task["max_review_rounds"]},
                role=actor_role,
            )
            raise ActionError(
                409,
                f"已超过最大评审轮数上限 ({task['max_review_rounds']} 轮)，任务已升级为 ESCALATED。",
                code="max_rounds_exceeded",
            )

        prev_rev = conn.execute(
            "SELECT * FROM revisions WHERE id = ?", (art["current_revision_id"],)
        ).fetchone()
        prev_claim = conn.execute(
            "SELECT * FROM claims WHERE revision_id = ? ORDER BY version_number DESC LIMIT 1",
            (prev_rev["id"],),
        ).fetchone()
        prev_anchors = conn.execute(
            "SELECT * FROM anchors WHERE revision_id = ?", (prev_rev["id"],)
        ).fetchall()
        prev_evidences = conn.execute(
            "SELECT * FROM evidence_items WHERE revision_id = ?", (prev_rev["id"],)
        ).fetchall()

        # Determine new figure bytes (supports: synthetic v2 fixture, custom replacement bytes, or mutated same-filename figure)
        replacement_bytes: bytes | None = None
        new_relative_ref = payload.get("relative_ref") or prev_rev["relative_ref"]
        new_anchors_override = None

        if payload.get("use_synthetic_v2") and artifact_id == "N2":
            manifest = json.loads((SYNTHETIC_DIR / "manifest.json").read_text(encoding="utf-8"))
            v2_meta = manifest["figures"]["N2_v2"]
            v2_path = SYNTHETIC_DIR.parent.parent / v2_meta["file"]
            replacement_bytes = v2_path.read_bytes()
            new_anchors_override = v2_meta["anchors"]
            # Even if same filename is used (T04), content hash differs -> must create new revision!
            if payload.get("keep_same_filename"):
                new_relative_ref = prev_rev["relative_ref"]
            else:
                new_relative_ref = v2_meta["file"]
        elif payload.get("replacement_bytes_hex"):
            replacement_bytes = bytes.fromhex(payload["replacement_bytes_hex"])
        else:
            # Generate a deterministic content delta on the existing PNG bytes (PNG tEXt metadata chunk)
            # or use existing bytes if only metadata changed
            base_bytes = self.snapshots.get_verified_bytes(prev_rev["content_sha256"]) or b""
            if payload.get("simulate_new_image_bytes", True) and base_bytes:
                marker = f"\n<!-- synthetic-rev-{prev_rev['version_number'] + 1}-{utc_now_iso()} -->".encode("utf-8")
                replacement_bytes = base_bytes + marker
            else:
                replacement_bytes = base_bytes

        new_sha, snapshot_key = self.snapshots.put_bytes(replacement_bytes)
        new_ver = int(prev_rev["version_number"]) + 1
        new_rev_id = f"rev_{artifact_id.lower()}_v{new_ver}_{uuid.uuid4().hex[:5]}"
        now = utc_now_iso()

        impact_summary = str(
            payload.get("impact_summary")
            or f"修订 {artifact_id}（v{prev_rev['version_number']} → v{new_ver}）：更新归一化口径说明并补充复算证据；受影响检查项已标为待复核。"
        )
        new_selection_cfg = dict(json.loads(prev_rev["selection_config_json"]))
        if payload.get("selection_config"):
            new_selection_cfg.update(payload["selection_config"])
        new_input_versions = dict(json.loads(prev_rev["input_versions_json"]))
        if payload.get("input_versions"):
            new_input_versions.update(payload["input_versions"])

        conn.execute(
            """
            INSERT INTO revisions (
                id, artifact_id, version_number, content_sha256, media_type, relative_ref,
                snapshot_key, snapshot_available, generator_entry, config_json,
                input_versions_json, selection_config_json, is_synthetic, impact_summary,
                created_by_role, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                new_rev_id,
                artifact_id,
                new_ver,
                new_sha,
                prev_rev["media_type"],
                new_relative_ref,
                snapshot_key,
                prev_rev["generator_entry"],
                prev_rev["config_json"],
                json.dumps(new_input_versions, ensure_ascii=False),
                json.dumps(new_selection_cfg, ensure_ascii=False),
                impact_summary,
                actor_role,
                now,
            ),
        )

        # Clone & update Claim for new revision
        new_claim_id = f"claim_{artifact_id.lower()}_v{new_ver}_{uuid.uuid4().hex[:4]}"
        if prev_claim:
            statement = payload.get("statement") or (
                "合成单管相对响应随开角单调下降：在全部触发归一化口径（N_trig = 2000）下，P₁ (22.5°) 为 0.838 ± 0.015，P₂ (54.0°) 为 0.514 ± 0.013。"
                if payload.get("use_synthetic_v2") and artifact_id == "N2"
                else prev_claim["statement"]
            )
            data_rows = json.loads(prev_claim["data_rows_json"])
            if new_anchors_override:
                data_rows = [
                    {
                        "object_id": oid,
                        "label": m["label"],
                        "theta_deg": m["theta_deg"],
                        "distance_m": m["d_m"],
                        "value": m["resp"],
                        "uncertainty": m["err"],
                        "unit": "无量纲",
                        "n_triggers": 2000,
                        "verified": True,
                    }
                    for oid, m in new_anchors_override.items()
                ]
            sample_scope = payload.get("sample_scope") or (
                "合成样本 N_trig = 2000（明确采用全部触发作为归一化分母，含未过阈事例）"
                if payload.get("use_synthetic_v2") and artifact_id == "N2"
                else prev_claim["sample_scope"]
            )
            conn.execute(
                """
                INSERT INTO claims (
                    id, artifact_id, revision_id, version_number, statement, plain_language_guide,
                    quantity, unit, variables_json, formula_tex, sample_scope, error_sources_json,
                    limitations_json, verified_scope_json, unverified_gaps_json, data_rows_json,
                    inputs_json, reported_json, evidence_refs_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_claim_id,
                    artifact_id,
                    new_rev_id,
                    new_ver,
                    statement,
                    prev_claim["plain_language_guide"],
                    prev_claim["quantity"],
                    prev_claim["unit"],
                    prev_claim["variables_json"],
                    payload.get("formula_tex") or prev_claim["formula_tex"],
                    sample_scope,
                    prev_claim["error_sources_json"],
                    prev_claim["limitations_json"],
                    prev_claim["verified_scope_json"],
                    prev_claim["unverified_gaps_json"],
                    json.dumps(data_rows, ensure_ascii=False),
                    prev_claim["inputs_json"],
                    prev_claim["reported_json"],
                    prev_claim["evidence_refs_json"],
                    now,
                ),
            )

        # Clone & update Anchors for new revision (preserving stable object_ids!)
        for anc in prev_anchors:
            geom = json.loads(anc["geometry_json"])
            meta = json.loads(anc["metadata_json"])
            if new_anchors_override and anc["object_id"] in new_anchors_override:
                ov = new_anchors_override[anc["object_id"]]
                geom = ov["norm"]
                meta["response"] = ov["resp"]
                meta["err"] = ov["err"]
            conn.execute(
                """
                INSERT INTO anchors (
                    id, artifact_id, revision_id, object_id, label, anchor_type,
                    geometry_json, claim_id, cross_artifact_map_json, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"anc_{uuid.uuid4().hex[:10]}",
                    artifact_id,
                    new_rev_id,
                    anc["object_id"],
                    anc["label"],
                    anc["anchor_type"],
                    json.dumps(geom, ensure_ascii=False),
                    new_claim_id,
                    anc["cross_artifact_map_json"],
                    json.dumps(meta, ensure_ascii=False),
                ),
            )

        # Clone Evidence references to new revision
        for ev in prev_evidences:
            conn.execute(
                """
                INSERT INTO evidence_items (
                    id, task_id, artifact_id, revision_id, evidence_key, version_label, kind,
                    content_sha256, manifest_ref, json_pointer, code_ref, selection_criteria,
                    error_definition, missing_reason, checksum_status, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"ev_{uuid.uuid4().hex[:10]}",
                    task["id"],
                    artifact_id,
                    new_rev_id,
                    ev["evidence_key"],
                    ev["version_label"],
                    ev["kind"],
                    ev["content_sha256"],
                    ev["manifest_ref"],
                    ev["json_pointer"],
                    ev["code_ref"],
                    new_selection_cfg.get("criteria", ev["selection_criteria"]),
                    ev["error_definition"],
                    ev["missing_reason"],
                    ev["checksum_status"],
                    ev["payload_json"],
                    now,
                ),
            )

        # Update artifact current_revision_id; OLD revision & its findings stay intact!
        conn.execute(
            "UPDATE artifacts SET current_revision_id = ? WHERE id = ?",
            (new_rev_id, artifact_id),
        )

        # Optionally mark addressed findings if author supplied reply / addressed_finding_ids
        addressed_ids = payload.get("addressed_finding_ids") or []
        author_reply = str(payload.get("author_reply") or "").strip()
        for fid in addressed_ids:
            conn.execute(
                """
                UPDATE findings
                SET author_reply = CASE WHEN ? != '' THEN ? ELSE author_reply END,
                    status = CASE WHEN status = 'open' THEN 'addressed' ELSE status END,
                    updated_at = ?
                WHERE id = ? AND task_id = ?
                """,
                (author_reply, author_reply, now, fid, task["id"]),
            )

        # Invalidate checks for this artifact ONLY (preserve old records, mark affected stale/pending_reverify)
        invalidation_reason = f"图件 {artifact_id} 发布新版本 {new_rev_id}（摘要 {new_sha[:10]}），受影响检查待复核"
        conn.execute(
            """
            UPDATE checks
            SET is_stale = 1, status = 'pending_reverify', invalidated_reason = ?, updated_at = ?
            WHERE task_id = ? AND artifact_id = ? AND is_stale = 0
            """,
            (invalidation_reason, now, task["id"], artifact_id),
        )

        # Reset confirmation progress & advance review round
        conn.execute(
            """
            UPDATE tasks
            SET state = 'REVIEW', confirmation_round = 0, current_review_round = ?,
                figure_approved = 0, numeric_approved = 0, updated_at = ?
            WHERE id = ?
            """,
            (next_round, now, task["id"]),
        )
        new_snap = refresh_task_snapshot(conn, task["id"])

        evt = append_event(
            conn,
            task["id"],
            "artifact",
            {
                "action": "submit_revision",
                "artifact_id": artifact_id,
                "previous_revision_id": prev_rev["id"],
                "new_revision_id": new_rev_id,
                "content_sha256": new_sha,
                "same_filename": new_relative_ref == prev_rev["relative_ref"],
                "impact_summary": impact_summary,
                "new_snapshot_id": new_snap,
            },
            run_id=bound_run["id"] if bound_run else None,
            role=actor_role,
            target_revision_id=new_rev_id,
        )
        return {
            "artifact_id": artifact_id,
            "previous_revision_id": prev_rev["id"],
            "new_revision_id": new_rev_id,
            "content_sha256": new_sha,
            "review_snapshot_id": new_snap,
            "impact_summary": impact_summary,
            "event": evt,
        }

    def _action_update_evidence_counts(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        """T04 scenario 2: Modify ONLY the input count table (figure name & claim text unchanged!).

        Must invalidate existing recomputation checks and change review_snapshot_id.
        """
        artifact_id = payload.get("artifact_id", "B0")
        art = conn.execute(
            "SELECT * FROM artifacts WHERE id = ? AND task_id = ?", (artifact_id, task["id"])
        ).fetchone()
        if not art:
            raise ActionError(404, f"图件不存在: {artifact_id}")

        rev_id = art["current_revision_id"]
        ev = conn.execute(
            "SELECT * FROM evidence_items WHERE revision_id = ? ORDER BY created_at DESC LIMIT 1",
            (rev_id,),
        ).fetchone()
        if not ev:
            raise ActionError(404, "当前版本没有可更新的输入证据表")

        ev_payload = json.loads(ev["payload_json"])
        section_key = payload.get("section_key", "example_1")
        updates = payload.get("updates") or {}
        if section_key in ev_payload and isinstance(ev_payload[section_key], dict):
            ev_payload[section_key].update(updates)
        else:
            ev_payload.update(updates)

        new_payload_bytes = json.dumps(ev_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        new_sha = sha256_bytes(new_payload_bytes)
        new_version_label = f"{ev['version_label']}_mod_{new_sha[:6]}"
        now = utc_now_iso()

        conn.execute(
            """
            UPDATE evidence_items
            SET version_label = ?, content_sha256 = ?, payload_json = ?, checksum_status = 'verified'
            WHERE id = ?
            """,
            (new_version_label, new_sha, json.dumps(ev_payload, ensure_ascii=False), ev["id"]),
        )

        # Invalidate checks on this artifact even though figure & claim text didn't change!
        diff_desc = ", ".join(f"{k}={v}" for k, v in updates.items()) or "计数更新"
        reason = f"输入证据表变更（{diff_desc}，新摘要 {new_sha[:10]}），原复算结果已失效"
        conn.execute(
            """
            UPDATE checks
            SET is_stale = 1, status = 'pending_reverify', invalidated_reason = ?, updated_at = ?
            WHERE task_id = ? AND artifact_id = ?
            """,
            (reason, now, task["id"], artifact_id),
        )
        conn.execute(
            "UPDATE tasks SET confirmation_round = 0, numeric_approved = 0, state = 'REVIEW', updated_at = ? WHERE id = ?",
            (now, task["id"]),
        )
        new_snap = refresh_task_snapshot(conn, task["id"])

        evt = append_event(
            conn,
            task["id"],
            "check",
            {
                "action": "evidence_table_modified",
                "artifact_id": artifact_id,
                "revision_id": rev_id,
                "updates": updates,
                "new_evidence_sha256": new_sha,
                "invalidated_reason": reason,
                "new_snapshot_id": new_snap,
            },
            run_id=bound_run["id"] if bound_run else None,
            role=actor_role,
            target_revision_id=rev_id,
        )
        return {
            "artifact_id": artifact_id,
            "revision_id": rev_id,
            "new_evidence_sha256": new_sha,
            "invalidated_reason": reason,
            "review_snapshot_id": new_snap,
            "event": evt,
        }

    def _action_update_sample_selection(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        """T04 scenario 3: Modify ONLY sample selection criteria -> must invalidate affected checks."""
        artifact_id = payload.get("artifact_id", "B0")
        new_criteria = str(payload.get("selection_criteria") or "").strip()
        if not new_criteria:
            raise ActionError(400, "缺少新的样本选择条件 selection_criteria")

        art = conn.execute(
            "SELECT * FROM artifacts WHERE id = ? AND task_id = ?", (artifact_id, task["id"])
        ).fetchone()
        if not art:
            raise ActionError(404, f"图件不存在: {artifact_id}")

        rev_id = art["current_revision_id"]
        rev = conn.execute("SELECT * FROM revisions WHERE id = ?", (rev_id,)).fetchone()
        sel_cfg = json.loads(rev["selection_config_json"])
        old_criteria = sel_cfg.get("criteria", "")
        sel_cfg["criteria"] = new_criteria
        now = utc_now_iso()

        conn.execute(
            "UPDATE revisions SET selection_config_json = ? WHERE id = ?",
            (json.dumps(sel_cfg, ensure_ascii=False), rev_id),
        )
        conn.execute(
            "UPDATE evidence_items SET selection_criteria = ? WHERE revision_id = ?",
            (new_criteria, rev_id),
        )

        reason = f"样本选择条件变更（'{old_criteria}' → '{new_criteria}'），相关检查项已失效待复核"
        conn.execute(
            """
            UPDATE checks
            SET is_stale = 1, status = 'pending_reverify', invalidated_reason = ?, updated_at = ?
            WHERE task_id = ? AND artifact_id = ?
            """,
            (reason, now, task["id"], artifact_id),
        )
        conn.execute(
            "UPDATE tasks SET confirmation_round = 0, numeric_approved = 0, state = 'REVIEW', updated_at = ? WHERE id = ?",
            (now, task["id"]),
        )
        new_snap = refresh_task_snapshot(conn, task["id"])

        evt = append_event(
            conn,
            task["id"],
            "check",
            {
                "action": "sample_selection_modified",
                "artifact_id": artifact_id,
                "revision_id": rev_id,
                "old_criteria": old_criteria,
                "new_criteria": new_criteria,
                "invalidated_reason": reason,
                "new_snapshot_id": new_snap,
            },
            run_id=bound_run["id"] if bound_run else None,
            role=actor_role,
            target_revision_id=rev_id,
        )
        return {
            "artifact_id": artifact_id,
            "revision_id": rev_id,
            "invalidated_reason": reason,
            "review_snapshot_id": new_snap,
            "event": evt,
        }

    def _action_run_recompute(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        """Run independent numerical recomputation and record structured Check row."""
        artifact_id = payload.get("artifact_id", "B0")
        art = conn.execute(
            "SELECT * FROM artifacts WHERE id = ? AND task_id = ?", (artifact_id, task["id"])
        ).fetchone()
        if not art:
            raise ActionError(404, f"图件不存在: {artifact_id}")

        rev_id = payload.get("revision_id") or art["current_revision_id"]
        claim = conn.execute(
            "SELECT * FROM claims WHERE revision_id = ? ORDER BY version_number DESC LIMIT 1",
            (rev_id,),
        ).fetchone()
        ev = conn.execute(
            "SELECT * FROM evidence_items WHERE revision_id = ? ORDER BY created_at DESC LIMIT 1",
            (rev_id,),
        ).fetchone()
        if not claim or not ev:
            raise ActionError(404, "当前图件版本缺少关联结论或证据表")

        # Never display verified before checksum verification
        ev_payload = payload.get("override_evidence_payload") or json.loads(ev["payload_json"])
        reported = payload.get("override_reported") or json.loads(claim["reported_json"])
        expected = float(payload.get("override_expected", 0.09953 if artifact_id == "B0" else 0.842))
        atol = float(payload.get("atol", 5e-6 if artifact_id == "B0" else 1e-3))

        if artifact_id == "B0" or payload.get("mode") == "dual_window":
            pointer = payload.get("pointer") or ev["json_pointer"] or "/example_1"
            res = recompute_dual_window_occupancy(
                ev_payload,
                pointer=pointer,
                reported=reported,
                expected=expected,
                atol=atol,
                evidence_ref=f"{ev['version_label']}#{pointer}",
            )
            checklist_key = "independent_recompute"
            checklist_label = "独立复算（双窗占有数与分母一致性）"
        else:
            pointer = payload.get("pointer") or ev["json_pointer"] or "/pmt_response_v1"
            target_oid = payload.get("target_object_id") or "pmt_1"
            res = recompute_pmt_response_point(
                ev_payload,
                pointer=pointer,
                target_object_id=target_oid,
                expected_response=expected,
                atol=atol,
                evidence_ref=f"{ev['version_label']}#{pointer}",
            )
            checklist_key = "independent_recompute"
            checklist_label = f"独立复算（{target_oid} 响应读数）"

        # If dry_run / probe test mode (e.g., interactive UI test of wrong denominator), optionally persist or not
        persist = bool(payload.get("persist", True))
        check_id = f"chk_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()

        if persist:
            # Supersede previous check with same artifact + checklist_key on this revision
            existing_chk = conn.execute(
                """
                SELECT id FROM checks
                WHERE task_id = ? AND artifact_id = ? AND checklist_item_key = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (task["id"], artifact_id, checklist_key),
            ).fetchone()
            if existing_chk:
                check_id = existing_chk["id"]
                conn.execute(
                    """
                    UPDATE checks
                    SET revision_id = ?, claim_id = ?, review_snapshot_id = ?, status = ?,
                        actor_role = ?, run_id = ?, evidence_ref = ?, independent_steps_json = ?,
                        computed_value = ?, reported_value = ?, expected_value = ?, atol = ?,
                        diff_value = ?, reason = ?, is_stale = 0, invalidated_reason = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        rev_id,
                        claim["id"],
                        task["review_snapshot_id"],
                        res.status,
                        actor_role,
                        bound_run["id"] if bound_run else None,
                        res.evidence_ref,
                        json.dumps(res.independent_steps, ensure_ascii=False),
                        res.computed_value,
                        res.reported_value,
                        res.expected_value,
                        res.atol,
                        res.diff_value,
                        res.summary,
                        now,
                        check_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO checks (
                        id, task_id, artifact_id, revision_id, claim_id, review_snapshot_id,
                        checklist_item_key, checklist_label, is_mandatory, method, status,
                        actor_role, run_id, evidence_ref, independent_steps_json,
                        computed_value, reported_value, expected_value, atol, diff_value,
                        reason, is_stale, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        check_id,
                        task["id"],
                        artifact_id,
                        rev_id,
                        claim["id"],
                        task["review_snapshot_id"],
                        checklist_key,
                        checklist_label,
                        res.method,
                        res.status,
                        actor_role,
                        bound_run["id"] if bound_run else None,
                        res.evidence_ref,
                        json.dumps(res.independent_steps, ensure_ascii=False),
                        res.computed_value,
                        res.reported_value,
                        res.expected_value,
                        res.atol,
                        res.diff_value,
                        res.summary,
                        now,
                        now,
                    ),
                )

            if not res.passed:
                conn.execute(
                    "UPDATE tasks SET confirmation_round = 0, numeric_approved = 0, updated_at = ? WHERE id = ?",
                    (now, task["id"]),
                )

            append_event(
                conn,
                task["id"],
                "check",
                {
                    "check_id": check_id,
                    "artifact_id": artifact_id,
                    "revision_id": rev_id,
                    "status": res.status,
                    "passed": res.passed,
                    "computed_value": res.computed_value,
                    "expected_value": res.expected_value,
                    "diff_value": res.diff_value,
                    "summary": res.summary,
                    "failures": res.failures,
                },
                run_id=bound_run["id"] if bound_run else None,
                role=actor_role,
                target_revision_id=rev_id,
            )

        return {
            "check_id": check_id if persist else None,
            "persisted": persist,
            "passed": res.passed,
            "status": res.status,
            "evidence_ref": res.evidence_ref,
            "independent_steps": res.independent_steps,
            "computed_value": res.computed_value,
            "reported_value": res.reported_value,
            "expected_value": res.expected_value,
            "atol": res.atol,
            "diff_value": res.diff_value,
            "failures": res.failures,
            "summary": res.summary,
        }

    def _action_update_checklist(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        if actor_role == "author":
            raise ActionError(403, "作者不可直接修改审核必查项通过状态。")

        check_id = payload.get("check_id")
        status = payload.get("status")
        reason = str(payload.get("reason") or "").strip()
        if status not in {"pass", "fail", "missing_evidence", "not_applicable"}:
            raise ActionError(400, f"非法检查状态: {status}")

        chk = conn.execute(
            "SELECT * FROM checks WHERE id = ? AND task_id = ?", (check_id, task["id"])
        ).fetchone()
        if not chk:
            raise ActionError(404, f"检查项不存在: {check_id}")

        if status == "not_applicable" and not reason:
            raise ActionError(400, "标记为“不适用”时必须填写书面依据，必查项不可随意跳过。")

        now = utc_now_iso()
        conn.execute(
            """
            UPDATE checks
            SET status = ?, reason = ?, actor_role = ?, run_id = ?,
                review_snapshot_id = ?, is_stale = 0, invalidated_reason = NULL, updated_at = ?
            WHERE id = ?
            """,
            (status, reason, actor_role, bound_run["id"] if bound_run else None, task["review_snapshot_id"], now, check_id),
        )
        if status in {"fail", "missing_evidence"}:
            conn.execute(
                "UPDATE tasks SET confirmation_round = 0, updated_at = ? WHERE id = ?",
                (now, task["id"]),
            )
        evt = append_event(
            conn,
            task["id"],
            "check",
            {
                "check_id": check_id,
                "checklist_item_key": chk["checklist_item_key"],
                "status": status,
                "reason": reason,
            },
            run_id=bound_run["id"] if bound_run else None,
            role=actor_role,
            target_revision_id=chk["revision_id"],
        )
        return {"check_id": check_id, "status": status, "event": evt}

    def _compute_blocking_reasons(
        self, conn: sqlite3.Connection, task_id: str, snapshot_id: str
    ) -> list[str]:
        reasons: list[str] = []
        # 1. Unresolved blocking findings on current revisions
        open_blockers = conn.execute(
            """
            SELECT f.id, f.artifact_id, f.title, f.status
            FROM findings f
            JOIN artifacts a ON a.id = f.artifact_id
            WHERE f.task_id = ?
              AND f.severity = 'blocking'
              AND f.status != 'resolved'
            """,
            (task_id,),
        ).fetchall()
        for b in open_blockers:
            reasons.append(f"存在未解决阻断意见 [{b['artifact_id']}] {b['title']}（状态: {b['status']}）")

        # 2. Mandatory checks not passing or stale
        bad_checks = conn.execute(
            """
            SELECT id, artifact_id, checklist_label, status, is_stale, invalidated_reason
            FROM checks
            WHERE task_id = ? AND is_mandatory = 1
              AND (status NOT IN ('pass', 'not_applicable') OR is_stale = 1)
            """,
            (task_id,),
        ).fetchall()
        for c in bad_checks:
            detail = c["invalidated_reason"] or c["status"]
            reasons.append(f"必查项未就绪 [{c['artifact_id']}] {c['checklist_label']}（{detail}）")

        # 3. Evidence checksums still pending
        pending_ev = conn.execute(
            """
            SELECT e.artifact_id, e.evidence_key
            FROM evidence_items e
            JOIN artifacts a ON a.current_revision_id = e.revision_id
            WHERE e.task_id = ? AND e.checksum_status != 'verified'
            """,
            (task_id,),
        ).fetchall()
        for e in pending_ev:
            reasons.append(f"证据校验未完成 [{e['artifact_id']}] {e['evidence_key']}，不得视为已核验")

        return reasons

    def _action_vote(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        """Two consecutive unanimous confirmation rounds (Section 5.2 & T06)."""
        decision = payload.get("decision")
        if decision not in {"approve", "reject"}:
            raise ActionError(400, "投票 decision 必须为 'approve' 或 'reject'")

        basis = str(payload.get("basis") or "").strip()
        if not basis:
            raise ActionError(400, "投票必须提供依据说明 basis")

        if task["state"] in {"PAUSED", "CANCELLED"}:
            raise ActionError(409, f"任务当前处于 {task['state']} 状态，不可投票。")

        snapshot_id = task["review_snapshot_id"]
        required_roles: list[str] = json.loads(task["required_roles_json"])
        if actor_role not in required_roles and actor_role != "extra_reviewer":
            raise ActionError(403, f"角色 '{actor_role}' 不在本次投票参与列表 {required_roles} 中。")

        now = utc_now_iso()

        # Reject vote immediately resets confirmation progress and moves to REVISION
        if decision == "reject":
            vote_id = f"vote_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO votes (id, task_id, review_snapshot_id, confirmation_round, actor_role, run_id, decision, basis, created_at)
                VALUES (?, ?, ?, 0, ?, ?, 'reject', ?, ?)
                """,
                (vote_id, task["id"], snapshot_id, actor_role, bound_run["id"] if bound_run else None, basis, now),
            )
            conn.execute(
                "UPDATE tasks SET confirmation_round = 0, state = 'REVISION', updated_at = ? WHERE id = ?",
                (now, task["id"]),
            )
            evt = append_event(
                conn,
                task["id"],
                "vote",
                {"vote_id": vote_id, "decision": "reject", "snapshot_id": snapshot_id, "basis": basis},
                run_id=bound_run["id"] if bound_run else None,
                role=actor_role,
            )
            return {"vote_id": vote_id, "decision": "reject", "state": "REVISION", "confirmation_round": 0, "event": evt}

        # Approve vote: check all blocking preconditions strictly!
        blocking = self._compute_blocking_reasons(conn, task["id"], snapshot_id)
        if blocking:
            raise ActionError(
                422,
                "存在未满足的审核前置条件，已拒绝同意票。",
                code="approval_blocked",
                blocking_reasons=blocking,
                current_snapshot_id=snapshot_id,
            )

        # Ensure Author and Reviewer do not share the same run_id or session_id (Section 5.1)
        if bound_run:
            other_votes = conn.execute(
                """
                SELECT v.actor_role, r.id AS run_id, r.session_id
                FROM votes v
                JOIN agent_runs r ON r.id = v.run_id
                WHERE v.task_id = ? AND v.review_snapshot_id = ? AND v.decision = 'approve'
                  AND v.actor_role != ?
                """,
                (task["id"], snapshot_id, actor_role),
            ).fetchall()
            for ov in other_votes:
                if ov["run_id"] == bound_run["id"] or ov["session_id"] == bound_run["session_id"]:
                    raise ActionError(
                        403,
                        "作者与审核者不得共用同一次运行或同一个会话，已拒绝同意票。",
                        code="same_session_conflict",
                    )

        # Determine target confirmation round (1 or 2)
        current_conf_round = int(task["confirmation_round"])
        requested_round = payload.get("confirmation_round")
        target_round = int(requested_round) if requested_round is not None else (1 if current_conf_round == 0 else 2)

        if target_round not in (1, 2):
            raise ActionError(400, "确认轮次必须为 1 或 2")

        # Prevent jumping to round 2 before round 1 is unanimously completed
        r1_roles = {
            r["actor_role"]
            for r in conn.execute(
                """
                SELECT actor_role FROM votes
                WHERE task_id = ? AND review_snapshot_id = ? AND confirmation_round = 1 AND decision = 'approve'
                """,
                (task["id"], snapshot_id),
            ).fetchall()
        }
        if target_round == 2 and not set(required_roles).issubset(r1_roles):
            raise ActionError(
                422,
                "第 1 轮确认尚未由全部必需角色完成，禁止提前投递第 2 轮同意票。",
                code="round1_incomplete",
                blocking_reasons=[f"第 1 轮尚缺角色：{sorted(set(required_roles) - r1_roles)}"],
            )

        # Prevent duplicate vote by the same role in the same confirmation round (T06!)
        dup = conn.execute(
            """
            SELECT id FROM votes
            WHERE task_id = ? AND review_snapshot_id = ? AND confirmation_round = ?
              AND actor_role = ? AND decision = 'approve'
            """,
            (task["id"], snapshot_id, target_round, actor_role),
        ).fetchone()
        if dup:
            raise ActionError(
                409,
                f"角色 '{actor_role}' 已在第 {target_round} 轮投过同意票，重复投递不可充当第二轮确认。",
                code="duplicate_vote_in_round",
            )

        vote_id = f"vote_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO votes (id, task_id, review_snapshot_id, confirmation_round, actor_role, run_id, decision, basis, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'approve', ?, ?)
            """,
            (vote_id, task["id"], snapshot_id, target_round, actor_role, bound_run["id"] if bound_run else None, basis, now),
        )

        # Evaluate round completion
        round_roles = {
            r["actor_role"]
            for r in conn.execute(
                """
                SELECT actor_role FROM votes
                WHERE task_id = ? AND review_snapshot_id = ? AND confirmation_round = ? AND decision = 'approve'
                """,
                (task["id"], snapshot_id, target_round),
            ).fetchall()
        }
        round_complete = set(required_roles).issubset(round_roles)

        new_state = task["state"]
        new_conf_round = current_conf_round
        if target_round == 1 and round_complete:
            new_conf_round = 1
            new_state = "CONFIRMING"
        elif target_round == 2 and round_complete:
            new_conf_round = 2
            new_state = "CLOSED"

        conn.execute(
            "UPDATE tasks SET state = ?, confirmation_round = ?, updated_at = ? WHERE id = ?",
            (new_state, new_conf_round, now, task["id"]),
        )

        evt = append_event(
            conn,
            task["id"],
            "vote",
            {
                "vote_id": vote_id,
                "decision": "approve",
                "confirmation_round": target_round,
                "round_complete": round_complete,
                "snapshot_id": snapshot_id,
                "state": new_state,
                "basis": basis,
                "approved_scope": task["delivery_scope"] if new_state == "CLOSED" else None,
            },
            run_id=bound_run["id"] if bound_run else None,
            role=actor_role,
        )
        if new_state == "CLOSED":
            append_event(
                conn,
                task["id"],
                "completed",
                {
                    "snapshot_id": snapshot_id,
                    "closed_scope": task["delivery_scope"],
                    "note": "已在约定范围内完成连续两轮确认结案；图件通过、数值通过与 PPT 换图仍分别独立记录。",
                },
                role=actor_role,
            )

        return {
            "vote_id": vote_id,
            "confirmation_round": target_round,
            "completed_rounds": new_conf_round,
            "state": new_state,
            "review_snapshot_id": snapshot_id,
            "event": evt,
        }

    def _action_update_signoff_track(
        self,
        conn: sqlite3.Connection,
        task: sqlite3.Row,
        payload: dict[str, Any],
        *,
        actor_role: str,
        bound_run: sqlite3.Row | None,
        target_entity_version: str | None,
    ) -> dict[str, Any]:
        """Independently record figure_approved, numeric_approved, or ppt_updated (Section 2.1).

        Approving figure presentation NEVER auto-infers numeric_approved or ppt_updated.
        """
        if actor_role == "author":
            raise ActionError(403, "作者不可自行签署通过轨道。")

        track = payload.get("track")
        value = bool(payload.get("value", False))
        if track not in {"figure_approved", "numeric_approved", "ppt_updated"}:
            raise ActionError(400, f"非法签核轨道: {track}")

        if track == "numeric_approved" and value:
            # Must have at least one passing non-stale recomputation check!
            recomp = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM checks
                WHERE task_id = ? AND method IN ('independent_recompute', 'independent_table_lookup')
                  AND status = 'pass' AND is_stale = 0
                """,
                (task["id"],),
            ).fetchone()
            failed_recomp = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM checks
                WHERE task_id = ? AND method IN ('independent_recompute', 'independent_table_lookup')
                  AND (status != 'pass' OR is_stale = 1)
                """,
                (task["id"],),
            ).fetchone()
            if int(recomp["cnt"]) == 0 or int(failed_recomp["cnt"]) > 0:
                raise ActionError(
                    422,
                    "存在未通过或已失效的独立复算项，禁止将“数值通过”标为已通过。",
                    code="numeric_recompute_required",
                )

        conn.execute(
            f"UPDATE tasks SET {track} = ?, updated_at = ? WHERE id = ?",
            (1 if value else 0, utc_now_iso(), task["id"]),
        )
        evt = append_event(
            conn,
            task["id"],
            "check",
            {
                "action": "signoff_track_updated",
                "track": track,
                "value": value,
                "note": "三项签核轨道彼此独立，互不自动推断。",
            },
            role=actor_role,
        )
        return {"track": track, "value": value, "event": evt}

    def _action_pause(
        self, conn: sqlite3.Connection, task: sqlite3.Row, payload: dict[str, Any], *, actor_role: str, bound_run: sqlite3.Row | None, target_entity_version: str | None
    ) -> dict[str, Any]:
        reason = str(payload.get("reason") or "负责人手动暂停").strip()
        conn.execute(
            "UPDATE tasks SET state = 'PAUSED', pause_reason = ?, updated_at = ? WHERE id = ?",
            (reason, utc_now_iso(), task["id"]),
        )
        evt = append_event(conn, task["id"], "progress", {"action": "paused", "reason": reason}, role=actor_role)
        return {"state": "PAUSED", "reason": reason, "event": evt}

    def _action_resume(
        self, conn: sqlite3.Connection, task: sqlite3.Row, payload: dict[str, Any], *, actor_role: str, bound_run: sqlite3.Row | None, target_entity_version: str | None
    ) -> dict[str, Any]:
        target_state = payload.get("target_state", "REVIEW")
        if target_state not in {"DRAFT", "REVIEW", "REVISION", "CONFIRMING"}:
            target_state = "REVIEW"
        conn.execute(
            "UPDATE tasks SET state = ?, pause_reason = NULL, updated_at = ? WHERE id = ?",
            (target_state, utc_now_iso(), task["id"]),
        )
        evt = append_event(conn, task["id"], "progress", {"action": "resumed", "state": target_state}, role=actor_role)
        return {"state": target_state, "event": evt}

    def _action_cancel(
        self, conn: sqlite3.Connection, task: sqlite3.Row, payload: dict[str, Any], *, actor_role: str, bound_run: sqlite3.Row | None, target_entity_version: str | None
    ) -> dict[str, Any]:
        reason = str(payload.get("reason") or "任务已取消").strip()
        now = utc_now_iso()
        conn.execute(
            "UPDATE tasks SET state = 'CANCELLED', pause_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now, task["id"]),
        )
        conn.execute(
            "UPDATE agent_runs SET status = 'cancelled', cancelled_at = ? WHERE task_id = ? AND status = 'active'",
            (now, task["id"]),
        )
        evt = append_event(conn, task["id"], "completed", {"action": "cancelled", "reason": reason}, role=actor_role)
        return {"state": "CANCELLED", "reason": reason, "event": evt}

    def _action_escalate(
        self, conn: sqlite3.Connection, task: sqlite3.Row, payload: dict[str, Any], *, actor_role: str, bound_run: sqlite3.Row | None, target_entity_version: str | None
    ) -> dict[str, Any]:
        reason = str(payload.get("reason") or "证据不足或存在关键分歧，请求人类负责人裁决").strip()
        conn.execute(
            "UPDATE tasks SET state = 'ESCALATED', escalation_reason = ?, confirmation_round = 0, updated_at = ? WHERE id = ?",
            (reason, utc_now_iso(), task["id"]),
        )
        evt = append_event(
            conn,
            task["id"],
            "permission",
            {"kind": "escalation", "reason": reason, "requires_human_ruling": True},
            run_id=bound_run["id"] if bound_run else None,
            role=actor_role,
        )
        return {"state": "ESCALATED", "reason": reason, "event": evt}

    def _action_human_ruling(
        self, conn: sqlite3.Connection, task: sqlite3.Row, payload: dict[str, Any], *, actor_role: str, bound_run: sqlite3.Row | None, target_entity_version: str | None
    ) -> dict[str, Any]:
        if actor_role != "human":
            raise ActionError(403, "仅人类负责人可执行人工裁决。")
        override_reason = str(payload.get("override_reason") or "").strip()
        if not override_reason:
            raise ActionError(400, "人工裁决必须填写书面理由，不可留空。")
        return_state = payload.get("return_state", "REVIEW")
        if return_state not in {"DRAFT", "REVIEW", "REVISION", "CONFIRMING", "CLOSED"}:
            raise ActionError(400, f"非法返回状态: {return_state}")

        now = utc_now_iso()
        vote_id = f"ruling_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO votes (
                id, task_id, review_snapshot_id, confirmation_round, actor_role,
                decision, basis, is_human_override, override_reason, created_at
            ) VALUES (?, ?, ?, 0, 'human', 'human_ruling', ?, 1, ?, ?)
            """,
            (vote_id, task["id"], task["review_snapshot_id"], f"人工裁决返回 {return_state}", override_reason, now),
        )
        conn.execute(
            "UPDATE tasks SET state = ?, escalation_reason = NULL, updated_at = ? WHERE id = ?",
            (return_state, now, task["id"]),
        )
        evt = append_event(
            conn,
            task["id"],
            "vote",
            {
                "vote_id": vote_id,
                "is_human_override": True,
                "auto_verified": False,
                "return_state": return_state,
                "override_reason": override_reason,
                "note": "人工例外裁决（明确标识，不计作自动验证通过）",
            },
            role="human",
        )
        return {"ruling_id": vote_id, "state": return_state, "is_human_override": True, "event": evt}

    def _action_cancel_run(
        self, conn: sqlite3.Connection, task: sqlite3.Row, payload: dict[str, Any], *, actor_role: str, bound_run: sqlite3.Row | None, target_entity_version: str | None
    ) -> dict[str, Any]:
        """Mark a specific run cancelled/disconnected so late writes/votes are strictly dropped (T08)."""
        target_run_id = payload.get("target_run_id")
        new_status = payload.get("status", "cancelled")
        if new_status not in {"cancelled", "disconnected"}:
            new_status = "cancelled"
        if not target_run_id:
            raise ActionError(400, "缺少 target_run_id")

        row = conn.execute(
            "SELECT * FROM agent_runs WHERE id = ? AND task_id = ?", (target_run_id, task["id"])
        ).fetchone()
        if not row:
            raise ActionError(404, f"运行记录不存在: {target_run_id}")

        now = utc_now_iso()
        conn.execute(
            "UPDATE agent_runs SET status = ?, cancelled_at = ? WHERE id = ?",
            (new_status, now, target_run_id),
        )
        evt = append_event(
            conn,
            task["id"],
            "error",
            {
                "code": f"run_{new_status}",
                "target_run_id": target_run_id,
                "message": f"运行 {target_run_id} 状态已置为 {new_status}（状态待确认 / 迟到写入将被拦截）",
            },
            run_id=target_run_id,
            role=actor_role,
        )
        return {"target_run_id": target_run_id, "status": new_status, "event": evt}

    def _action_test_sandbox_violation(
        self, conn: sqlite3.Connection, task: sqlite3.Row, payload: dict[str, Any], *, actor_role: str, bound_run: sqlite3.Row | None, target_entity_version: str | None
    ) -> dict[str, Any]:
        """T07 policy demonstration: reject reviewer write to protected directory or simulated remote submit."""
        attempted_op = payload.get("attempted_operation", "write_protected_dir")
        if actor_role in {"reviewer", "extra_reviewer"}:
            append_event(
                conn,
                task["id"],
                "error",
                {
                    "code": "sandbox_policy_denied",
                    "attempted_operation": attempted_op,
                    "real_os_isolation_verified": False,
                    "message": f"服务端策略已拦截审核身份执行 '{attempted_op}'（M0 本机真实隔离：未验证，禁止执行真实远端操作）",
                },
                run_id=bound_run["id"] if bound_run else None,
                role=actor_role,
            )
            raise ActionError(
                403,
                f"审核身份禁止执行 '{attempted_op}'。本机真实进程/文件系统隔离状态：未验证（M0 仅启用服务端权限拦截，未执行任何真实远端操作）。",
                code="sandbox_policy_denied",
            )
        raise ActionError(400, "此策略检查仅面向审核身份调用")
