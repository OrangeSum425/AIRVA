"""Main-Window Goal Orchestration & Task Dispatch Engine (Section 2.6, T29–T33 & Codex Review Fixes).

Hard scientific integrity invariants:
1. Strict server-side isolation between Real Workspace (`workspace_mode == 'real'`) and Isolated Demo
   Workspace (`workspace_mode == 'demo'`). Real workspaces NEVER read `SYNTHETIC_DIR` and NEVER route
   by demo keywords ('核对', '公式', '审图') into synthetic dual-window results.
2. Empty real projects without verifiable local input files return `status='blocked_missing_input'`
   (NEVER `completed`, NEVER synthetic numbers, NEVER verified signoff).
3. Real projects WITH their own authorized local count tables compute strictly from THAT project's
   files + SHA-256 provenance, so distinct inputs produce distinct results and rephrased queries on
   the same file reference the identical version SHA-256.
4. Reviewer independence invariant: 0 available agents -> blocked (ZERO fake agent runs); 1 available
   agent -> author-only + `status='pending_independent_review'` (FORBIDDEN for the same agent to act
   as both author and reviewer and pass); >= 2 distinct agents -> distinct `author_id != reviewer_id`.
5. Direct single-agent answers in real mode require a verified live connection; when unverified,
   return `status='blocked_unavailable'` instead of echoing the prompt as `completed`.
6. Telemetry counters (`subsession_opened_count`, `manual_relay_count`, `necessary_decision_count`)
   are computed dynamically from `dispatch_telemetry_events` — NEVER hardcoded to zero.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from ..config import SYNTHETIC_DIR
from ..db import Database, append_event, append_inbox_event, record_dispatch_telemetry, utc_now_iso
from ..security import PathSecurityError, resolve_authorized_path, sha256_file
from .inbox_records import InboxAndRecordsService
from .live_executor import (
    LiveAgentExecutor,
    LiveTurnReceipt,
    cancel_active_dispatch_processes,
)
from .recompute import (
    RecomputationResult,
    parse_finite_float,
    parse_strict_count_int,
    recompute_dual_window_occupancy,
)
from .review_engine import ActionError

ACTIVE_DISPATCH_STATUSES = {
    "running",
    "awaiting_decision",
    "awaiting_evidence",
    "pending_independent_review",
    "awaiting_input_confirmation",
}


DEMO_ONLY_SCENARIOS = {
    "t29_wrong_denom_autofix",
    "branch_decision",
    "dissent_and_failure",
    "followup_notes_only",
}


class DispatchEngine:
    def __init__(
        self,
        db: Database,
        inbox_service: InboxAndRecordsService,
        *,
        workspace_mode: str = "real",
    ) -> None:
        self.db = db
        self.inbox_service = inbox_service
        self.workspace_mode = workspace_mode
        self._inflight_lock = threading.Lock()
        self._inflight_events: dict[str, threading.Event] = {}
        self._inflight_results: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Telemetry Queries (Real DB Events — Zero Hardcoding!)
    # ------------------------------------------------------------------
    def _compute_telemetry(self, conn: sqlite3.Connection, dispatch_id: str) -> dict[str, Any]:
        rows = conn.execute(
            "SELECT event_kind, COUNT(*) AS c FROM dispatch_telemetry_events WHERE dispatch_id = ? GROUP BY event_kind",
            (dispatch_id,),
        ).fetchall()
        counts = {r["event_kind"]: int(r["c"]) for r in rows}
        return {
            "subsession_opened_count": counts.get("subsession_opened", 0),
            "manual_relay_requested_count": counts.get("user_relay_requested", 0),
            "necessary_decision_count": counts.get("human_decision_required", 0),
            "resolved_decision_count": counts.get("human_decision_resolved", 0),
            "external_manual_relay_status": "unobserved",
            "telemetry_note": "应用内事件按实际记录统计；应用外手动复制无法自动观测，记为未测。",
        }

    def record_telemetry_event(
        self,
        task_id: str,
        dispatch_id: str,
        *,
        event_kind: str,
        session_id: str | None = None,
        actor: str = "human",
        detail: str = "",
    ) -> dict[str, Any]:
        allowed = {"subsession_opened", "user_relay_requested", "human_decision_required", "human_decision_resolved"}
        if event_kind not in allowed:
            raise ActionError(400, f"不支持的遥测事件类型: {event_kind}")
        with self.db.transaction() as conn:
            d = conn.execute(
                "SELECT id, status FROM dispatches WHERE id = ? AND task_id = ?", (dispatch_id, task_id)
            ).fetchone()
            if not d:
                raise ActionError(404, f"派发记录不存在: {dispatch_id}")
            if d["status"] not in ACTIVE_DISPATCH_STATUSES:
                raise ActionError(
                    409,
                    f"派发 {dispatch_id} 已处于终态 '{d['status']}'，禁止事后改写历史验收遥测计数。",
                    code="dispatch_already_terminal",
                )
            ev = record_dispatch_telemetry(
                conn, dispatch_id, task_id, event_kind, session_id=session_id, actor=actor, detail=detail
            )
            tel = self._compute_telemetry(conn, dispatch_id)
            conn.execute(
                "UPDATE dispatches SET subsession_opened_count = ?, manual_relay_count = ? WHERE id = ?",
                (tel["subsession_opened_count"], tel["manual_relay_requested_count"], dispatch_id),
            )
            return {"ok": True, "event": ev, "telemetry": tel}

    # ------------------------------------------------------------------
    # Read Dispatch State
    # ------------------------------------------------------------------
    def _serialize_dispatch_row(self, conn: sqlite3.Connection, d: sqlite3.Row) -> dict[str, Any]:
        steps = conn.execute(
            "SELECT * FROM dispatch_steps WHERE dispatch_id = ? ORDER BY created_at ASC, rowid ASC",
            (d["id"],),
        ).fetchall()
        approvals = conn.execute(
            """
            SELECT a.*, p.name AS project_name
            FROM approvals a
            JOIN projects p ON p.id = a.project_id
            WHERE a.dispatch_id = ?
            ORDER BY a.created_at ASC
            """,
            (d["id"],),
        ).fetchall()
        tel = self._compute_telemetry(conn, d["id"])
        prov = d["provenance_status"] if "provenance_status" in d.keys() else "unverified_legacy"
        prov_labels = {
            "verified_project_input": "项目本地输入核验",
            "live_agent_response": "实时 Agent 返回",
            "live_multi_agent_verified": "双 Agent 独立实跑复核",
            "live_stub_verified": "受控协议桩双端实跑",
            "synthetic_demo": "离线合成演示",
            "blocked_missing_input": "缺少项目输入（已阻断）",
            "awaiting_input_confirmation": "待确认具体输入样本",
            "blocked": "条件未满足（已阻断）",
            "failed_validation": "输入核验未通过",
            "unverified_legacy": "来源待核实（历史记录）",
        }
        return {
            "id": d["id"],
            "project_id": d["project_id"],
            "task_id": d["task_id"],
            "main_session_id": d["main_session_id"],
            "plan_version": d["plan_version"],
            "goal_text": d["goal_text"],
            "mode": d["mode"],
            "lead_agent_id": d["lead_agent_id"],
            "pinned_agent_id": d["pinned_agent_id"],
            "status": d["status"],
            "provenance_status": prov,
            "provenance_label": prov_labels.get(prov, prov),
            "execution_status": d["execution_status"] if "execution_status" in d.keys() else d["status"],
            "review_status": d["review_status"] if "review_status" in d.keys() else "unverified",
            "release_status": d["release_status"] if "release_status" in d.keys() else "not_requested",
            "progress_summary": d["progress_summary"],
            "final_summary": json.loads(d["final_summary_json"] or "{}"),
            "dissent": json.loads(d["dissent_json"] or "[]"),
            "unverified": json.loads(d["unverified_json"] or "[]"),
            "subsession_opened_count": tel["subsession_opened_count"],
            "manual_relay_count": tel["manual_relay_requested_count"],
            "telemetry": tel,
            "steps": [
                {
                    "id": s["id"],
                    "step_key": s["step_key"],
                    "title": s["title"],
                    "step_kind": s["step_kind"],
                    "branch_key": s["branch_key"],
                    "depends_on": json.loads(s["depends_on_json"] or "[]"),
                    "agent_profile_id": s["agent_profile_id"],
                    "bound_role": s["bound_role"],
                    "run_id": s["run_id"],
                    "authorized_inputs": json.loads(s["authorized_inputs_json"] or "{}"),
                    "expected_deliverable": s["expected_deliverable"],
                    "output": json.loads(s["output_json"] or "{}"),
                    "status": s["status"],
                    "retry_count": s["retry_count"],
                    "updated_at": s["updated_at"],
                }
                for s in steps
            ],
            "approvals": [
                self.inbox_service._serialize_approval(a, a["project_name"], include_detail=True)
                for a in approvals
            ],
            "created_at": d["created_at"],
            "updated_at": d["updated_at"],
        }

    def get_dispatch_state(self, task_id: str) -> dict[str, Any]:
        with self.db.readonly() as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise ActionError(404, f"任务不存在: {task_id}")
            dispatches = conn.execute(
                "SELECT * FROM dispatches WHERE task_id = ? ORDER BY plan_version ASC",
                (task_id,),
            ).fetchall()
            result_dispatches = [self._serialize_dispatch_row(conn, d) for d in dispatches]
            latest = result_dispatches[-1] if result_dispatches else None
            return {
                "task_id": task_id,
                "project_id": task["project_id"],
                "workspace_mode": self.workspace_mode,
                "latest": latest,
                "history": result_dispatches,
            }

    # ------------------------------------------------------------------
    # Submit Dispatch (Strict Real vs Demo Separation)
    # ------------------------------------------------------------------
    def submit_dispatch(
        self,
        task_id: str,
        *,
        goal_text: str,
        mode: str = "auto_dispatch",  # 'auto_dispatch' | 'direct_agent'
        lead_agent_id: str | None = None,
        pinned_agent_id: str | None = None,
        available_agent_ids: list[str] | None = None,
        scenario: str = "auto",
        input_files: list[str] | None = None,
        input_pointer: str | None = None,
        expected_sha256: str | None = None,
        confirm_dispatch_id: str | None = None,
        async_mode: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        goal = goal_text.strip()
        if not goal:
            raise ActionError(400, "请输入任务目标或追问内容。")

        req_key = idempotency_key or f"disp_req_{uuid.uuid4().hex[:12]}"
        with self.db.readonly() as conn:
            prev = conn.execute(
                "SELECT response_json FROM idempotency_keys WHERE request_id = ?",
                (req_key,),
            ).fetchone()
            if prev:
                return json.loads(prev["response_json"])

        # Concurrent retry deduplication (Codex L03–L05): NEVER spawn duplicate runs for the same request_id!
        wait_event: threading.Event | None = None
        is_owner = False
        with self._inflight_lock:
            existing_ev = self._inflight_events.get(req_key)
            if existing_ev is not None:
                wait_event = existing_ev
            else:
                my_ev = threading.Event()
                self._inflight_events[req_key] = my_ev
                is_owner = True

        if not is_owner and wait_event is not None:
            wait_event.wait(timeout=35.0)
            with self._inflight_lock:
                cached = self._inflight_results.get(req_key)
            if cached is not None:
                return cached
            with self.db.readonly() as conn:
                prev2 = conn.execute(
                    "SELECT response_json FROM idempotency_keys WHERE request_id = ?",
                    (req_key,),
                ).fetchone()
                if prev2:
                    return json.loads(prev2["response_json"])
            raise ActionError(409, f"请求 {req_key} 正在并发处理中，请稍后刷新状态。", code="request_in_flight")

        try:
            result = self._submit_dispatch_owned(
                task_id=task_id,
                goal=goal,
                mode=mode,
                lead_agent_id=lead_agent_id,
                pinned_agent_id=pinned_agent_id,
                available_agent_ids=available_agent_ids,
                scenario=scenario,
                input_files=input_files,
                input_pointer=input_pointer,
                expected_sha256=expected_sha256,
                confirm_dispatch_id=confirm_dispatch_id,
                async_mode=async_mode,
                req_key=req_key,
            )
            with self._inflight_lock:
                self._inflight_results[req_key] = result
            return result
        finally:
            with self._inflight_lock:
                ev = self._inflight_events.pop(req_key, None)
                if ev is not None:
                    ev.set()

    def _submit_dispatch_owned(
        self,
        *,
        task_id: str,
        goal: str,
        mode: str,
        lead_agent_id: str | None,
        pinned_agent_id: str | None,
        available_agent_ids: list[str] | None,
        scenario: str,
        input_files: list[str] | None,
        input_pointer: str | None,
        expected_sha256: str | None,
        confirm_dispatch_id: str | None,
        async_mode: bool,
        req_key: str,
    ) -> dict[str, Any]:
        # Re-check DB idempotency inside owner path in case a concurrent caller just committed
        with self.db.readonly() as conn:
            prev = conn.execute(
                "SELECT response_json FROM idempotency_keys WHERE request_id = ?",
                (req_key,),
            ).fetchone()
            if prev:
                return json.loads(prev["response_json"])

        # Phase 1: Register dispatch upfront (`status='running'`) in a short atomic transaction BEFORE any subprocess I/O!
        with self.db.transaction() as conn:
            task_row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task_row:
                raise ActionError(404, f"任务不存在: {task_id}")
            proj_row = conn.execute("SELECT * FROM projects WHERE id = ?", (task_row["project_id"],)).fetchone()
            task = dict(task_row)
            proj = dict(proj_row)
            is_demo_project = bool(proj["is_demo"]) and self.workspace_mode == "demo"

            if not is_demo_project and scenario in DEMO_ONLY_SCENARIOS:
                raise ActionError(
                    403,
                    "真实工作区禁止执行离线合成演示脚本，请切换到独立的“离线示例空间”。",
                    code="demo_scenario_forbidden_in_real_workspace",
                )

            now = utc_now_iso()
            # If confirming a prior ambiguous input prompt, supersede it cleanly so it never stays active (Codex F01–F03)!
            if confirm_dispatch_id:
                conn.execute(
                    """
                    UPDATE dispatches
                    SET status = 'superseded', execution_status = 'superseded', updated_at = ?
                    WHERE id = ? AND task_id = ? AND status = 'awaiting_input_confirmation'
                    """,
                    (now, confirm_dispatch_id, task_id),
                )
                conn.execute(
                    """
                    UPDATE dispatch_steps
                    SET status = 'completed', updated_at = ?
                    WHERE dispatch_id = ? AND step_key = 'confirm_input_target' AND status = 'awaiting_decision'
                    """,
                    (now, confirm_dispatch_id),
                )

            main_sess = conn.execute(
                "SELECT * FROM sessions WHERE task_id = ? AND session_kind = 'main_dispatch' LIMIT 1",
                (task_id,),
            ).fetchone()
            if not main_sess:
                sid = f"sess_main_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO sessions (
                        id, project_id, task_id, session_kind, agent_profile_id,
                        actual_cwd, permission_scope_json, config_digest, model_id, reasoning_effort,
                        status, resume_capability, is_simulated, title, created_at, updated_at
                    ) VALUES (?, ?, ?, 'main_dispatch', NULL, ?, ?, ?, '', '', 'active', 'live_resume', ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        proj["id"],
                        task_id,
                        proj["authorized_root"],
                        proj["outbound_scope_json"],
                        f"cfg_v{proj['config_version']}",
                        1 if is_demo_project else 0,
                        task["title"],
                        now,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO session_views (
                        session_id, project_id, task_id, active_tab, draft_text, draft_attachments_json, scroll_top, updated_at
                    ) VALUES (?, ?, ?, 'main', '', '[]', 0, ?)
                    """,
                    (sid, proj["id"], task_id, now),
                )
                main_session_id = sid
            else:
                main_session_id = main_sess["id"]

            last_ver_row = conn.execute(
                "SELECT COALESCE(MAX(plan_version), 0) AS mv FROM dispatches WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            plan_version = int(last_ver_row["mv"]) + 1
            dispatch_id = f"disp_{uuid.uuid4().hex[:10]}"

            profiles = {
                r["id"]: dict(r)
                for r in conn.execute("SELECT * FROM agent_profiles WHERE id != 'replay'").fetchall()
            }

            if is_demo_project:
                if available_agent_ids is not None:
                    avail_list = [a for a in dict.fromkeys(available_agent_ids) if a in profiles]
                else:
                    avail_list = [
                        aid
                        for aid, p in profiles.items()
                        if p["probe_status"] != "unconfigured" and bool(p["executable"])
                    ]
            else:
                server_verified = [
                    aid
                    for aid, p in profiles.items()
                    if p["probe_status"] == "verified_ready"
                    and bool(p.get("verified_isolation"))
                    and not bool(p.get("is_simulated"))
                ]
                if available_agent_ids is not None:
                    avail_list = [a for a in dict.fromkeys(available_agent_ids) if a in server_verified]
                else:
                    avail_list = server_verified

                # Upfront registration in SQLite for REAL mode so active_count, live polling, cancel & telemetry
                # work IMMEDIATELY while author/reviewer subprocesses are still executing (Codex L01–L05, W01–W02)!
                conn.execute(
                    """
                    INSERT INTO dispatches (
                        id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                        lead_agent_id, pinned_agent_id, status, provenance_status, execution_status,
                        review_status, release_status, progress_summary, final_summary_json,
                        dissent_json, unverified_json, subsession_opened_count, manual_relay_count,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, 'running', 'verified_project_input', 'running', 'unverified', 'blocked', '正在核验输入并推进派发…', '{}', '[]', '[]', 0, 0, ?, ?)
                    """,
                    (
                        dispatch_id,
                        proj["id"],
                        task_id,
                        main_session_id,
                        plan_version,
                        goal,
                        mode,
                        pinned_agent_id,
                        now,
                        now,
                    ),
                )

        avail_set = set(avail_list)

        # Phase 2: Route cleanly — REAL workspace runs outside DB write lock during subprocess I/O!
        if not is_demo_project:
            if pinned_agent_id and pinned_agent_id not in avail_set:
                with self.db.transaction() as conn:
                    p_row = profiles.get(pinned_agent_id)
                    p_name = p_row["display_name"] if p_row else pinned_agent_id
                    missing_msg = (
                        p_row["probe_message"]
                        if p_row and p_row["probe_message"]
                        else f"指定的 Agent '{pinned_agent_id}' 当前未完成实连与隔离验证。"
                    )
                    self._insert_blocked_dispatch_in_tx(
                        conn,
                        dispatch_id=dispatch_id,
                        project=proj,
                        task=task,
                        main_session_id=main_session_id,
                        plan_version=plan_version,
                        goal=goal,
                        mode=mode,
                        pinned_agent_id=pinned_agent_id,
                        status="blocked_unavailable",
                        provenance_status="blocked",
                        progress_summary=f"指定 Agent（{p_name}）当前未实连或未通过隔离验证，已阻断且未静默替换。",
                        headline=f"指定的 {p_name} 不可用，任务已阻断",
                        blocked_reason=missing_msg,
                        step_key="pinned_agent_blocked",
                        step_title=f"等待指定 Agent：{p_name}",
                        step_agent=pinned_agent_id,
                        extra_summary={"no_silent_swap": True, "live_response": False},
                    )
                    return self._finalize_real_response(
                        conn,
                        dispatch_id=dispatch_id,
                        req_key=req_key,
                        project_id=proj["id"],
                        task_id=task_id,
                        plan_version=plan_version,
                        goal=goal,
                    )

            return self._execute_real_workspace_dispatch(
                dispatch_id=dispatch_id,
                req_key=req_key,
                project=proj,
                task=task,
                main_session_id=main_session_id,
                plan_version=plan_version,
                goal=goal,
                mode=mode,
                lead_agent_id=lead_agent_id,
                pinned_agent_id=pinned_agent_id,
                avail_list=avail_list,
                profiles=profiles,
                input_files=input_files,
                input_pointer=input_pointer,
                expected_sha256=expected_sha256,
                async_mode=async_mode,
            )

        # Demo workspace path
        with self.db.transaction() as conn:
            if pinned_agent_id and pinned_agent_id not in avail_set:
                p_row = profiles.get(pinned_agent_id)
                p_name = p_row["display_name"] if p_row else pinned_agent_id
                self._insert_blocked_dispatch_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    project=proj,
                    task=task,
                    main_session_id=main_session_id,
                    plan_version=plan_version,
                    goal=goal,
                    mode=mode,
                    pinned_agent_id=pinned_agent_id,
                    status="blocked_unavailable",
                    provenance_status="blocked",
                    progress_summary=f"指定 Agent（{p_name}）当前不可用，已阻断且未静默替换。",
                    headline=f"指定的 {p_name} 不可用，任务已阻断",
                    blocked_reason=f"Agent '{pinned_agent_id}' 当前不在可用列表中。",
                    step_key="pinned_agent_blocked",
                    step_title=f"等待指定 Agent：{p_name}",
                    step_agent=pinned_agent_id,
                    extra_summary={"no_silent_swap": True, "live_response": False},
                )
            else:
                self._dispatch_demo_workspace_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    project=proj,
                    task=task,
                    main_session_id=main_session_id,
                    plan_version=plan_version,
                    goal=goal,
                    mode=mode,
                    pinned_agent_id=pinned_agent_id,
                    avail_list=avail_list,
                    scenario=scenario,
                )

            append_inbox_event(
                conn,
                proj["id"],
                "dispatch_updated",
                f"主对话计划 v{plan_version}：{goal[:36]}",
                task_id=task_id,
            )
            row_after = conn.execute("SELECT * FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
            result = {
                "ok": True,
                "dispatch_id": dispatch_id,
                "state": self._serialize_dispatch_row(conn, row_after),
            }
            self._store_idempotency(conn, req_key, task_id, result)
            return result

    # ------------------------------------------------------------------
    # REAL WORKSPACE INPUT DISCOVERY & UNAMBIGUOUS BINDING (Codex P0-1)
    # ------------------------------------------------------------------
    @staticmethod
    def _looks_like_count_node(obj: Any) -> bool:
        if not isinstance(obj, dict):
            return False
        count_keys = {
            "n_triggers",
            "n_on_below",
            "n_off_below",
            "n_on_total",
            "n_off_total",
            "n_on_below_threshold",
            "n_off_below_threshold",
        }
        return len(count_keys.intersection(obj.keys())) >= 2

    def list_project_input_candidates(
        self,
        authorized_root: str,
        explicit_files: list[str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Enumerate EVERY count-table candidate across authorized JSON files & nested sample nodes.

        Returns `(candidates, missing_explicit_files)`. Order-independent for binding!
        """
        root = Path(authorized_root)
        if not root.exists() or not root.is_dir():
            return [], list(explicit_files or [])

        root_resolved = root.resolve()
        files_to_scan: list[Path] = []
        missing_explicit: list[str] = []

        if explicit_files:
            for rel in explicit_files:
                try:
                    p = resolve_authorized_path(root, rel)
                    if p.exists() and p.is_file():
                        files_to_scan.append(p)
                    else:
                        missing_explicit.append(rel)
                except PathSecurityError:
                    missing_explicit.append(rel)
        else:
            seen_paths: set[Path] = set()
            for p in sorted(root.glob("*.json")) + sorted(root.glob("*/*.json")):
                if p.is_file() and p.stat().st_size <= 5_000_000:
                    rp = p.resolve()
                    if rp not in seen_paths:
                        seen_paths.add(rp)
                        files_to_scan.append(rp)

        candidates: list[dict[str, Any]] = []
        for p in files_to_scan:
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(doc, dict):
                continue
            rel_path = p.relative_to(root_resolved).as_posix()
            file_sha = sha256_file(p)
            filename = p.name
            stem = p.stem

            def _walk_json_nodes(obj: Any, prefix: str, depth: int) -> None:
                if depth > 4 or not isinstance(obj, dict):
                    return
                if self._looks_like_count_node(obj):
                    key_name = prefix.rsplit("/", 1)[-1] if prefix else ""
                    candidates.append(
                        {
                            "path": p,
                            "rel_path": rel_path,
                            "filename": filename,
                            "stem": stem,
                            "pointer": prefix,
                            "sample_key": key_name,
                            "evidence_ref": f"{rel_path}#{prefix}" if prefix else rel_path,
                            "sha256": file_sha,
                            "doc": doc,
                            "node": obj,
                        }
                    )
                    return
                for k, v in obj.items():
                    if isinstance(v, dict):
                        _walk_json_nodes(v, f"{prefix}/{k}", depth + 1)

            _walk_json_nodes(doc, "", 0)
        return candidates, missing_explicit

    @staticmethod
    def _token_in_goal(token: str, goal_lower: str) -> bool:
        tok = token.strip().lower()
        if not tok:
            return False
        if re.search(r"[\u4e00-\u9fff]", tok):
            return tok in goal_lower
        pattern = r"(?<![a-z0-9_])" + re.escape(tok) + r"(?![a-z0-9_])"
        return bool(re.search(pattern, goal_lower))

    @staticmethod
    def _extract_explicit_target_hints(goal: str) -> dict[str, list[str]]:
        """Extract explicit files, JSON pointers (`#/sample_b` or `/campaign/run_02/sample_b`),
        and named sample identifiers (`sample_b`, `样本乙`, etc.) from natural-language goal text.
        """
        low = goal.lower()
        file_ptr_pairs = re.findall(
            r"(?<![a-z0-9_\-.])([a-z0-9_\-./]+\.json)#(/[a-z0-9_\-./\u4e00-\u9fff]+)",
            low,
        )
        explicit_files = list(
            dict.fromkeys(
                [fp[0] for fp in file_ptr_pairs]
                + re.findall(r"(?<![a-z0-9_\-.])([a-z0-9_\-./]+\.json)(?![a-z0-9_\-.])", low)
            )
        )
        standalone_ptrs = re.findall(r"(?:^|[\s（(，,、：:#])(/[a-z0-9_\-\u4e00-\u9fff]+(?:/[a-z0-9_\-\u4e00-\u9fff]+)*)", low)
        explicit_pointers = list(dict.fromkeys([fp[1] for fp in file_ptr_pairs] + standalone_ptrs))

        ascii_samples = re.findall(
            r"(?<![a-z0-9_])((?:sample|example|dataset|batch)_[a-z0-9_-]+)(?![a-z0-9_])",
            low,
        )
        # Match explicit named Chinese samples like "样本乙", "样本甲", "样本B", "样本2" (exclude generic "样本的/样本数/样本点/样本中/样本下/样本事件")
        zh_samples_raw = re.findall(r"(样本[甲乙丙丁戊己庚辛一二三四五六七八九十]|[样]本\s*[a-z0-9_]+)", low)
        zh_samples = [re.sub(r"\s+", "", z) for z in zh_samples_raw]
        explicit_samples = list(dict.fromkeys(ascii_samples + zh_samples))
        return {
            "files": explicit_files,
            "pointers": explicit_pointers,
            "samples": explicit_samples,
        }

    @staticmethod
    def _is_dual_window_intent(goal: str) -> bool:
        low = goal.lower()
        unrelated_markers = ("dsnb", "本底样本的事件数", "本底事件数", "能谱拟合", "能谱", "spectrum", "事例重建", "暗计数率")
        if any(m in low for m in unrelated_markers):
            return False
        dw_markers = (
            "双窗",
            "占有数",
            "occupancy",
            "mu_corr",
            "μ_corr",
            "零计数",
            "未过阈",
            "触发配对",
            "计数表",
            "核算本项目",
            "核算计数",
            "核验计数",
            "这份样本",
            "本文件",
            "复核",
            "核对",
            "核查",
        )
        return any(m in low for m in dw_markers)

    def _resolve_input_target(
        self,
        authorized_root: str,
        goal: str,
        *,
        input_files: list[str] | None = None,
        input_pointer: str | None = None,
    ) -> tuple[str, list[dict[str, Any]], str]:
        """Resolve exact `(file, pointer, sha256)` target unambiguously (Codex 5cb888e §1.1).

        Strict invariants:
        1. Operation intent is validated INDEPENDENTLY of filename mentions (fixes B01 / R09:
           naming `A.json` while asking about DSNB event counts is rejected, NEVER enters dual-window!).
        2. Any explicitly written `#/pointer` or sample name (`sample_b`, `样本乙`, `/campaign/run_02/sample_b`)
           MUST hit an exact matching candidate; if absent, IMMEDIATELY returns `'missing'` (NEVER falls back to `sample_a`!).
        3. Conflict between UI selector (`input_files`/`input_pointer`) and natural-language goal text
           returns `'ambiguous'` asking the user to confirm (fixes B02!).
        """
        all_candidates, _ = self.list_project_input_candidates(authorized_root)
        hints = self._extract_explicit_target_hints(goal)

        # 0. Operation Intent Guard ALWAYS runs FIRST (even when user named a file containing a dual-window table!)
        if not self._is_dual_window_intent(goal):
            avail_desc = "、".join(c["evidence_ref"] for c in all_candidates[:6])
            extra = f"（目录中仅检测到双窗计数候选：{avail_desc}，系统拒绝将其套用于无关问题。）" if avail_desc else ""
            return (
                "missing",
                [],
                f"提问目标与双窗占有数核验口径不匹配{extra}请提供与本问题对应的样本数据或调整核验目标。",
            )

        candidates, missing_explicit = self.list_project_input_candidates(authorized_root, input_files)
        if missing_explicit:
            return (
                "missing",
                [],
                f"未在授权项目目录中找到指定的输入文件：{', '.join(missing_explicit)}。",
            )

        # 1. Explicit UI selector / API `input_files` or `input_pointer` path (check conflict with goal_text — B02!)
        if input_files or (input_pointer is not None and input_pointer.strip() != ""):
            selected = list(candidates)
            if input_pointer is not None and input_pointer.strip() != "":
                norm_ptr = input_pointer.strip()
                if not norm_ptr.startswith("/"):
                    norm_ptr = f"/{norm_ptr}"
                selected = [
                    c
                    for c in selected
                    if c["pointer"].lower() == norm_ptr.lower()
                    or c["sample_key"].lower() == norm_ptr.lstrip("/").lower()
                ]
                if not selected:
                    avail = "、".join(c["evidence_ref"] for c in candidates[:6]) or "无"
                    return "missing", [], f"在选定文件中未找到样本指针 '{norm_ptr}'（当前仅有：{avail}）。"

            if not selected:
                return "missing", [], f"指定文件 {', '.join(input_files or [])} 中未包含可核验的双窗计数结构。"

            # Detect conflict between selector and explicit target mentioned in goal_text (Codex B02)!
            if len(selected) == 1:
                sel = selected[0]
                text_conflicts: list[dict[str, Any]] = []
                for f_ref in hints["files"]:
                    if f_ref not in (sel["rel_path"].lower(), sel["filename"].lower()):
                        text_conflicts.extend(
                            [c for c in all_candidates if c["rel_path"].lower() == f_ref or c["filename"].lower() == f_ref]
                        )
                for p_ref in hints["pointers"]:
                    if p_ref != sel["pointer"].lower():
                        text_conflicts.extend([c for c in all_candidates if c["pointer"].lower() == p_ref])
                for s_ref in hints["samples"]:
                    if s_ref not in (sel["sample_key"].lower(), sel["stem"].lower()):
                        text_conflicts.extend(
                            [c for c in all_candidates if c["sample_key"].lower() == s_ref or c["stem"].lower() == s_ref]
                        )
                # Also detect single-letter file conflict like text says "样本 B" / "B.json" while selector picked A.json
                for c in all_candidates:
                    if c["evidence_ref"] != sel["evidence_ref"] and len(c["stem"]) == 1:
                        if re.search(rf"(?:样本|文件|table|sample)\s*{re.escape(c['stem'].lower())}(?![a-z0-9_])", goal.lower()):
                            text_conflicts.append(c)

                dedup_conflicts = []
                seen_refs = {sel["evidence_ref"]}
                for c in text_conflicts:
                    if c["evidence_ref"] not in seen_refs:
                        seen_refs.add(c["evidence_ref"])
                        dedup_conflicts.append(c)

                if dedup_conflicts:
                    return (
                        "ambiguous",
                        [sel, *dedup_conflicts],
                        f"选择器指定了 {sel['evidence_ref']}，但提问正文指向 {', '.join(c['evidence_ref'] for c in dedup_conflicts)}，请在下方确认最终要核验的目标。",
                    )
                return "matched", [sel], ""

            # Multiple sample nodes inside explicitly selected file -> apply explicit pointer/sample hints strictly!
            if hints["pointers"]:
                ptr_hits = [c for c in selected if c["pointer"].lower() in hints["pointers"]]
                if len(ptr_hits) == 1:
                    return "matched", ptr_hits, ""
                if len(ptr_hits) == 0:
                    avail = "、".join(c["evidence_ref"] for c in selected[:6])
                    return "missing", [], f"选定文件中不存在指定样本指针 {', '.join(hints['pointers'])}（当前仅有：{avail}）。"
                return "ambiguous", ptr_hits, "匹配到多个样本指针，请确认具体目标。"

            if hints["samples"]:
                s_hits = [c for c in selected if c["sample_key"].lower() in hints["samples"]]
                if len(s_hits) == 1:
                    return "matched", s_hits, ""
                if len(s_hits) == 0:
                    avail = "、".join(c["sample_key"] for c in selected[:6])
                    return "missing", [], f"选定文件中不存在指定样本 {', '.join(hints['samples'])}（当前仅有：{avail}）。"
                return "ambiguous", s_hits, "匹配到多个候选样本，请确认具体目标。"

            return (
                "ambiguous",
                selected,
                f"文件 {selected[0]['rel_path']} 包含多个样本节点（{', '.join(c['sample_key'] for c in selected)}），请明确指定具体样本。",
            )

        # 2. Natural-language binding from goal_text (100% order-independent, strict explicit pointer/sample hit!)
        goal_low = goal.lower()
        pool = list(candidates)

        # 2a. Explicit filename filter
        if hints["files"]:
            pool = [
                c
                for c in pool
                if c["rel_path"].lower() in hints["files"] or c["filename"].lower() in hints["files"]
            ]
            if not pool:
                return (
                    "missing",
                    [],
                    f"提问中指定了 {', '.join(hints['files'])}，但授权项目目录中不存在该文件或该文件不含双窗计数结构。",
                )

        # 2b. STRICT explicit JSON pointer enforcement (NEVER falls back to sample_a when #/sample_b is missing! — B03, B06)
        if hints["pointers"]:
            ptr_pool = [
                c
                for c in pool
                if c["pointer"].lower() in hints["pointers"]
                or (c["sample_key"] and f"/{c['sample_key'].lower()}" in hints["pointers"])
            ]
            if not ptr_pool:
                avail = "、".join(c["evidence_ref"] for c in candidates[:6]) or "无"
                return (
                    "missing",
                    [],
                    f"未找到提问中明确指定的样本指针 {', '.join(hints['pointers'])}（项目当前仅有：{avail}），系统严禁改算其他样本。",
                )
            if len(ptr_pool) == 1:
                return "matched", ptr_pool, ""
            return "ambiguous", ptr_pool, "匹配到多个候选样本节点，请在下方确认本次要核验的具体样本。"

        # 2c. STRICT explicit sample identifier enforcement (fixes B03 & B05: asking sample_b / 样本乙 when only sample_a / 样本甲 exists!)
        if hints["samples"]:
            matched_by_sample = []
            missing_samples = []
            for s_tok in hints["samples"]:
                hits = [
                    c
                    for c in pool
                    if c["sample_key"].lower() == s_tok
                    or c["stem"].lower() == s_tok
                    or c["pointer"].lower().endswith(f"/{s_tok}")
                ]
                if not hits:
                    missing_samples.append(s_tok)
                else:
                    for h in hits:
                        if h not in matched_by_sample:
                            matched_by_sample.append(h)
            if missing_samples:
                avail = "、".join(c["evidence_ref"] for c in candidates[:6]) or "无"
                return (
                    "missing",
                    [],
                    f"未在项目目录中找到指定样本 {', '.join(missing_samples)}（当前仅有：{avail}），系统严禁改算其他样本。",
                )
            if len(matched_by_sample) == 1:
                return "matched", matched_by_sample, ""
            return "ambiguous", matched_by_sample, "提问匹配到多个样本节点，请确认具体目标。"

        # If explicit file narrowed pool to 1 (and NO missing pointer/sample was requested!), bind cleanly
        if hints["files"]:
            if len(pool) == 1:
                return "matched", pool, ""
            return "ambiguous", pool, "指定文件包含多个样本节点，请在下方确认本次要核验的具体样本。"

        # 2d. Match by any remaining candidate sample_key / stem (including non-ASCII keys like 样本甲)
        key_hits = [
            c
            for c in pool
            if (c["sample_key"] and self._token_in_goal(c["sample_key"], goal_low))
            or (c["pointer"] and c["pointer"].lower() in goal_low)
        ]
        if len(key_hits) == 1:
            return "matched", key_hits, ""
        if len(key_hits) > 1:
            return "ambiguous", key_hits, "提问匹配到多个样本节点，请确认具体目标。"

        stem_hits = [
            c
            for c in pool
            if (len(c["stem"]) >= 2 and self._token_in_goal(c["stem"], goal_low))
            or (
                len(c["stem"]) == 1
                and bool(re.search(rf"(?:样本|文件|table|sample)\s*{re.escape(c['stem'].lower())}(?![a-z0-9_])", goal_low))
            )
        ]
        if len(stem_hits) == 1:
            return "matched", stem_hits, ""
        if len(stem_hits) > 1:
            return "ambiguous", stem_hits, "提问匹配到多个候选文件，请确认具体目标。"

        # 3. Generic dual-window query with no specific sample named
        if len(pool) == 0:
            return (
                "missing",
                [],
                f"在授权工作目录（{authorized_root}）中未发现可核验的双窗计数文件。请放入本项目的数据文件或指定路径。",
            )
        if len(pool) == 1:
            return "matched", pool, ""
        return (
            "ambiguous",
            pool,
            f"授权项目目录中存在 {len(pool)} 个候选样本（{'、'.join(c['evidence_ref'] for c in pool[:6])}），系统禁止默认任选第一份，请在下方点选要核验的具体样本。",
        )

    # ------------------------------------------------------------------
    # REAL WORKSPACE EXECUTION (Strict Validation + Real Stdio Executor)
    # ------------------------------------------------------------------
    def _validate_and_recompute_candidate(self, cand: dict[str, Any]) -> tuple[RecomputationResult, dict[str, Any]]:
        """Validate ALL raw count fields strictly (no float truncation, no HTTP 500 on strings) & run recompute."""
        node = cand["node"]
        ev_ref = cand["evidence_ref"]
        raw_n_trig = node.get("n_triggers")
        raw_n_on = node.get("n_on_total", raw_n_trig)
        raw_n_off = node.get("n_off_total", raw_n_trig)
        raw_on_below = node.get("n_on_below", node.get("n_on_below_threshold"))
        raw_off_below = node.get("n_off_below", node.get("n_off_below_threshold"))

        pre_errors: list[str] = []
        # Detect conflicting alias fields in the SAME JSON node (Codex V03)!
        if "n_on_below" in node and "n_on_below_threshold" in node and node["n_on_below"] != node["n_on_below_threshold"]:
            pre_errors.append(
                f"同一节点中别名字段冲突：n_on_below={node['n_on_below']!r} 与 n_on_below_threshold={node['n_on_below_threshold']!r} 不一致"
            )
        if "n_off_below" in node and "n_off_below_threshold" in node and node["n_off_below"] != node["n_off_below_threshold"]:
            pre_errors.append(
                f"同一节点中别名字段冲突：n_off_below={node['n_off_below']!r} 与 n_off_below_threshold={node['n_off_below_threshold']!r} 不一致"
            )
        n_trig_i, err_trig = (
            parse_strict_count_int(raw_n_trig, "n_triggers（总触发数）")
            if raw_n_trig is not None
            else (None, None)
        )
        if err_trig:
            pre_errors.append(err_trig)
        n_on_i, err_on_tot = parse_strict_count_int(raw_n_on, "n_on_total（观测窗总触发数）")
        if err_on_tot:
            pre_errors.append(err_on_tot)
        n_off_i, err_off_tot = parse_strict_count_int(raw_n_off, "n_off_total（参考窗总触发数）")
        if err_off_tot:
            pre_errors.append(err_off_tot)
        n_on_below_i, err_on_b = parse_strict_count_int(raw_on_below, "n_on_below（观测窗未过阈计数）")
        if err_on_b:
            pre_errors.append(err_on_b)
        n_off_below_i, err_off_b = parse_strict_count_int(raw_off_below, "n_off_below（参考窗未过阈计数）")
        if err_off_b:
            pre_errors.append(err_off_b)

        if pre_errors:
            msg = "；".join(pre_errors)
            return (
                RecomputationResult(
                    passed=False,
                    status="fail",
                    method="independent_recompute",
                    evidence_ref=ev_ref,
                    failures=pre_errors,
                    summary=msg,
                    independent_steps=[
                        {"step": "field_validation", "label": "原始计数字段严格校验", "detail": msg, "ok": False}
                    ],
                ),
                {"n_on_total": raw_n_on, "n_off_total": raw_n_off, "n_on_below": raw_on_below, "n_off_below": raw_off_below},
            )

        assert n_on_i is not None and n_off_i is not None and n_on_below_i is not None and n_off_below_i is not None
        effective_n_trig = n_trig_i if n_trig_i is not None else n_on_i

        normalized_node: dict[str, Any] = {
            "n_triggers": effective_n_trig,
            "n_on_below": n_on_below_i,
            "n_off_below": n_off_below_i,
        }
        if "trigger_ids_on" in node:
            normalized_node["trigger_ids_on"] = node["trigger_ids_on"]
        if "trigger_ids_off" in node:
            normalized_node["trigger_ids_off"] = node["trigger_ids_off"]

        p0_on = (n_on_below_i / n_on_i) if n_on_i > 0 else None
        p0_off = (n_off_below_i / n_off_i) if n_off_i > 0 else None
        expected_mu = (
            -math.log(p0_on / p0_off)
            if (p0_on is not None and p0_off is not None and p0_on > 0 and p0_off > 0)
            else 0.0
        )
        reported_payload = {
            "n_on_total": n_on_i,
            "n_off_total": n_off_i,
            "p0_on": p0_on,
            "p0_off": p0_off,
        }
        recomp = recompute_dual_window_occupancy(
            normalized_node,
            pointer="",
            reported=reported_payload,
            expected=expected_mu,
            atol=1e-5,
            evidence_ref=ev_ref,
        )
        meta = {
            "n_triggers": effective_n_trig,
            "n_on_total": n_on_i,
            "n_off_total": n_off_i,
            "n_on_below": n_on_below_i,
            "n_off_below": n_off_below_i,
            "p0_on": p0_on,
            "p0_off": p0_off,
            "normalized_node": normalized_node,
        }
        return recomp, meta

    def _update_dispatch_row_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        lead_agent_id: str,
        status: str,
        provenance_status: str,
        execution_status: str,
        review_status: str,
        release_status: str,
        progress_summary: str,
        summary: dict[str, Any],
        dissent: list[Any] | None = None,
        unverified: list[str] | None = None,
        pinned_agent_id: str | None = None,
    ) -> bool:
        """Atomically update the upfront-registered real dispatch row while preserving live telemetry
        and refusing to overwrite a cancelled dispatch back to completed!
        """
        cur = conn.execute("SELECT status FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
        if cur and cur["status"] == "cancelled" and status != "cancelled":
            return False
        now = utc_now_iso()
        conn.execute(
            """
            UPDATE dispatches
            SET lead_agent_id = ?,
                pinned_agent_id = COALESCE(?, pinned_agent_id),
                status = ?,
                provenance_status = ?,
                execution_status = ?,
                review_status = ?,
                release_status = ?,
                progress_summary = ?,
                final_summary_json = ?,
                dissent_json = ?,
                unverified_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                lead_agent_id,
                pinned_agent_id,
                status,
                provenance_status,
                execution_status,
                review_status,
                release_status,
                progress_summary,
                json.dumps(summary, ensure_ascii=False),
                json.dumps(dissent or [], ensure_ascii=False),
                json.dumps(unverified or [], ensure_ascii=False),
                now,
                dispatch_id,
            ),
        )
        return True

    def _finalize_real_response(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        req_key: str,
        project_id: str,
        task_id: str,
        plan_version: int,
        goal: str,
    ) -> dict[str, Any]:
        append_inbox_event(
            conn,
            project_id,
            "dispatch_updated",
            f"主对话计划 v{plan_version}：{goal[:36]}",
            task_id=task_id,
        )
        row_after = conn.execute("SELECT * FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
        result = {
            "ok": True,
            "dispatch_id": dispatch_id,
            "state": self._serialize_dispatch_row(conn, row_after),
        }
        self._store_idempotency(conn, req_key, task_id, result)
        return result

    def _scan_workspace_manifest(self, authorized_root: str, *, limit: int = 60) -> list[str]:
        """Collect relative file paths inside `authorized_root` (read-only, skips .git/node_modules/.venv)."""
        root = Path(authorized_root)
        if not root.exists() or not root.is_dir():
            return []
        skip_dirs = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", "dist", "build"}
        found: list[str] = []
        try:
            for item in sorted(root.rglob("*")):
                if len(found) >= limit:
                    break
                if any(part in skip_dirs for part in item.relative_to(root).parts):
                    continue
                if item.is_file():
                    found.append(str(item.relative_to(root)).replace("\\", "/"))
        except OSError:
            pass
        return found

    @staticmethod
    def _parse_general_review_verdict(text: str) -> str:
        """Conservatively parse independent cross-review verdict: 'pass' | 'revise' | 'dissent'."""
        raw = (text or "").strip()
        if not raw:
            return "dissent"
        # Structured JSON support
        try:
            start, end = raw.find("{"), raw.rfind("}")
            if start != -1 and end > start:
                obj = json.loads(raw[start : end + 1])
                if isinstance(obj, dict):
                    v = str(obj.get("verdict") or "").strip().lower()
                    if v in ("pass", "approved"):
                        return "pass"
                    if v in ("revise", "needs_revision"):
                        return "revise"
                    if v in ("dissent", "fail", "reject", "rejected"):
                        return "dissent"
                    if obj.get("passed") is True:
                        return "pass"
                    if obj.get("passed") is False:
                        return "dissent"
        except Exception:
            pass
        head = "\n".join(raw.splitlines()[:6]).upper()
        if re.search(r"VERDICT\s*[:：]\s*PASS\b", head):
            return "pass"
        if re.search(r"VERDICT\s*[:：]\s*REVISE\b", head):
            return "revise"
        if re.search(r"VERDICT\s*[:：]\s*(DISSENT|FAIL|REJECT)\b", head):
            return "dissent"
        if re.search(r"VERDICT\s*[:：]\s*PASS\b", raw.upper()):
            return "pass"
        return "dissent"

    def _execute_general_research_dispatch(
        self,
        *,
        dispatch_id: str,
        req_key: str,
        project: dict[str, Any],
        task: dict[str, Any],
        main_session_id: str,
        plan_version: int,
        goal: str,
        lead_agent_id: str | None,
        avail_list: list[str],
        profiles: dict[str, dict[str, Any]],
        workspace_files: list[str],
        async_mode: bool,
    ) -> dict[str, Any]:
        """General real-workspace multi-agent workflow: Lead Agent (e.g. Neon) + Async Independent Cross-Check (e.g. Codex)."""
        distinct_agents = list(dict.fromkeys(avail_list))

        # 0 verified agents -> honest actionable guidance (never misleading dual-window error!)
        if len(distinct_agents) == 0:
            with self.db.transaction() as conn:
                self._insert_blocked_dispatch_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    project=project,
                    task=task,
                    main_session_id=main_session_id,
                    plan_version=plan_version,
                    goal=goal,
                    mode="auto_dispatch",
                    pinned_agent_id=lead_agent_id,
                    status="blocked_unavailable",
                    provenance_status="blocked",
                    progress_summary="当前尚未连接已通过隔离抽检的本地 Agent，无法唤起主 Agent 与异步核对。",
                    headline="尚未连接已就绪的本地 Agent（请先在设置中完成探测与隔离抽检）",
                    blocked_reason=(
                        f"已检测到授权目录内共 {len(workspace_files)} 个本地项目文件，但当前尚无通过「隔离抽检」的本地 Agent。"
                        "请前往「设置 → 本地 Agent」点击「自动检测本机 CLI」，对主 Agent（如 Neon / Antigravity）与核对 Agent（如 Codex）执行「隔离抽检」；"
                        "完成后主对话将自动唤起主 Agent 分析项目并由第二 Agent 异步独立核对。"
                    ),
                    step_key="agents_unavailable",
                    step_title="等待已通过隔离抽检的主 Agent 与核对 Agent",
                    step_agent=None,
                    extra_summary={
                        "agents_invoked": [],
                        "independent_review_passed": False,
                        "workspace_file_count": len(workspace_files),
                        "review_status": "未连接就绪 Agent",
                    },
                )
                return self._finalize_real_response(
                    conn,
                    dispatch_id=dispatch_id,
                    req_key=req_key,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    goal=goal,
                )

        # Pick Lead Agent (prefer user choice -> antigravity/Neon -> first verified)
        if lead_agent_id and lead_agent_id in distinct_agents:
            lead_id = lead_agent_id
        elif "antigravity" in distinct_agents:
            lead_id = "antigravity"
        else:
            lead_id = distinct_agents[0]

        # Pick Independent Async Reviewer (prefer codex when distinct from lead)
        reviewer_id: str | None = None
        if len(distinct_agents) >= 2:
            if lead_id != "codex" and "codex" in distinct_agents:
                reviewer_id = "codex"
            else:
                reviewer_id = next((a for a in distinct_agents if a != lead_id), None)

        lead_name = profiles.get(lead_id, {}).get("display_name") or lead_id
        reviewer_name = (profiles.get(reviewer_id, {}).get("display_name") or reviewer_id) if reviewer_id else ""
        author_sess = f"sess_lead_{dispatch_id}"
        reviewer_sess = f"sess_reviewer_{dispatch_id}"

        manifest_preview = "\n".join(f"- {p}" for p in workspace_files[:40])
        if len(workspace_files) > 40:
            manifest_preview += f"\n... (共 {len(workspace_files)} 个文件)"

        # Register running dispatch + upfront steps immediately!
        with self.db.transaction() as conn:
            init_summary = {
                "headline": f"正在由主 Agent（{lead_name}）分析项目目录…",
                "conclusion": (
                    f"已唤起主 Agent {lead_name} 读取授权目录内的真实文件并起草分析结论"
                    + (f"，完成后将由 {reviewer_name} 在独立会话中异步交叉核对。" if reviewer_id else "。")
                ),
                "lead_agent_id": lead_id,
                "reviewer_agent_id": reviewer_id,
                "agents_invoked": [lead_id],
                "independent_review_passed": False,
                "review_status": "主 Agent 分析中",
                "workspace_file_count": len(workspace_files),
                "async_cross_check": bool(reviewer_id),
            }
            self._update_dispatch_row_in_tx(
                conn,
                dispatch_id=dispatch_id,
                lead_agent_id=lead_id,
                status="running",
                provenance_status="live_agent_response",
                execution_status="lead_running",
                review_status="in_progress",
                release_status="blocked",
                progress_summary=(
                    f"已唤起主 Agent（{lead_name}）分析项目"
                    + (f"，随后将由 {reviewer_name} 异步独立核对…" if reviewer_id else "…")
                ),
                summary=init_summary,
                unverified=["主 Agent 正在运行中"],
            )
            self._insert_step(
                conn,
                dispatch_id=dispatch_id,
                project_id=project["id"],
                task_id=task["id"],
                plan_version=plan_version,
                step_key="lead_analysis",
                title=f"主 Agent（{lead_name}）读取项目并给出初版结论",
                step_kind="author_draft",
                branch_key="lead",
                agent_profile_id=lead_id,
                bound_role="author",
                authorized_inputs={"authorized_root": project["authorized_root"], "file_count": len(workspace_files)},
                expected_deliverable="基于项目真实文件的分析结论、关键依据、假设与待核验边界",
                output={"status": "running"},
                status="running",
            )
            if reviewer_id:
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="async_cross_review",
                    title=f"异步独立核对（{reviewer_name}）：交叉检验依据与边界",
                    step_kind="independent_review",
                    branch_key="cross_review",
                    depends_on=["lead_analysis"],
                    agent_profile_id=reviewer_id,
                    bound_role="reviewer",
                    authorized_inputs={"authorized_root": project["authorized_root"]},
                    expected_deliverable="独立只读核查结论（VERDICT: PASS / REVISE / DISSENT）与具体证据核对",
                    output={"status": "queued"},
                    status="queued",
                )
            else:
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="independent_review_blocked",
                    title="独立审核挂起：缺少第二就绪 Agent（禁止自审通过）",
                    step_kind="independent_review",
                    branch_key="cross_review",
                    depends_on=["lead_analysis"],
                    agent_profile_id=None,
                    bound_role="reviewer",
                    output={"summary": f"当前仅 {lead_name} 通过隔离抽检，完成初稿后将挂起等待第二审核方。"},
                    status="blocked_unavailable",
                )
            initial_resp = self._finalize_real_response(
                conn,
                dispatch_id=dispatch_id,
                req_key=req_key,
                project_id=project["id"],
                task_id=task["id"],
                plan_version=plan_version,
                goal=goal,
            )

        executor = LiveAgentExecutor(self.db)

        def _is_cancelled() -> bool:
            with self.db.readonly() as conn:
                r = conn.execute("SELECT status FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
                return bool(r and r["status"] == "cancelled")

        def _run_pipeline() -> dict[str, Any]:
            # --- Stage 1: Lead Agent inspects authorized project directory ---
            lead_prompt = (
                f"你是 AIRVA 科研协作工作台的主研究员（Lead Agent: {lead_name}）。\n"
                f"用户问题：{goal}\n\n"
                f"当前授权项目目录（只读核查，不要修改任何项目文件）：{project['authorized_root']}\n"
                f"目录文件索引（节选）：\n{manifest_preview}\n\n"
                "要求：\n"
                "1. 直接使用只读文件读取工具（如 read_file）查阅上述相关文件，不要执行终端/Shell 命令，也不要修改任何文件。\n"
                "2. 结合本项目目录中的真实代码、配置、数据或文档回答问题，明确给出引用的相对文件路径与关键数值/参数。\n"
                "3. 如目录中缺少支撑该结论的原始数据或实验结果，请明确指出缺失项与建议补充的检查，严禁编造数据。\n"
                "4. 保持冷静、客观、简洁的结构：结论摘要 → 依据文件与细节 → 前提假设与待核验边界。"
            )
            lead_receipt = executor.execute_stdio_turn(
                project_id=project["id"],
                task_id=task["id"],
                session_id=author_sess,
                agent_id=lead_id,
                bound_role="author",
                cwd=project["authorized_root"],
                prompt=lead_prompt,
                dispatch_id=dispatch_id,
                permission_decision="deny",
                timeout_s=180.0,
            )
            if lead_receipt.status == "cancelled" or _is_cancelled():
                with self.db.transaction() as conn:
                    summary = {
                        "headline": "任务已取消，未继续异步核对",
                        "conclusion": "主 Agent 运行已被用户取消，迟到输出未采纳，异步核对未启动。",
                        "lead_agent_id": lead_id,
                        "reviewer_agent_id": reviewer_id,
                        "author_run_id": lead_receipt.run_id,
                        "reviewer_run_id": None,
                        "agents_invoked": [lead_id],
                        "independent_review_passed": False,
                        "review_status": "已取消",
                    }
                    self._update_dispatch_row_in_tx(
                        conn,
                        dispatch_id=dispatch_id,
                        lead_agent_id=lead_id,
                        status="cancelled",
                        provenance_status="live_stub_verified" if lead_receipt.is_test_stub else "live_agent_response",
                        execution_status="cancelled",
                        review_status="unverified",
                        release_status="blocked",
                        progress_summary="任务已取消，已拦截后续核对步骤。",
                        summary=summary,
                    )
                    conn.execute(
                        "UPDATE dispatch_steps SET status = 'cancelled', updated_at = ? WHERE dispatch_id = ? AND status IN ('running', 'queued')",
                        (utc_now_iso(), dispatch_id),
                    )
                    return self._finalize_real_response(
                        conn,
                        dispatch_id=dispatch_id,
                        req_key=req_key,
                        project_id=project["id"],
                        task_id=task["id"],
                        plan_version=plan_version,
                        goal=goal,
                    )

            if not lead_receipt.ok or not lead_receipt.answer_text:
                with self.db.transaction() as conn:
                    err_msg = lead_receipt.error or f"主 Agent 返回异常状态（{lead_receipt.status}）"
                    summary = {
                        "headline": f"主 Agent（{lead_name}）执行失败",
                        "conclusion": f"未能完成初版分析：{err_msg}",
                        "lead_agent_id": lead_id,
                        "reviewer_agent_id": reviewer_id,
                        "author_run_id": lead_receipt.run_id,
                        "reviewer_run_id": None,
                        "agents_invoked": [lead_id],
                        "independent_review_passed": False,
                        "is_test_stub": lead_receipt.is_test_stub,
                        "review_status": "主 Agent 执行失败",
                    }
                    self._update_dispatch_row_in_tx(
                        conn,
                        dispatch_id=dispatch_id,
                        lead_agent_id=lead_id,
                        status="failed",
                        provenance_status="live_stub_verified" if lead_receipt.is_test_stub else "live_agent_response",
                        execution_status="failed",
                        review_status="failed",
                        release_status="blocked",
                        progress_summary=f"主 Agent（{lead_name}）执行失败：{err_msg}",
                        summary=summary,
                        unverified=[err_msg],
                    )
                    conn.execute(
                        "UPDATE dispatch_steps SET status = 'failed', run_id = ?, output_json = ?, updated_at = ? WHERE dispatch_id = ? AND step_key = 'lead_analysis'",
                        (
                            lead_receipt.run_id,
                            json.dumps({"run_id": lead_receipt.run_id, "error": err_msg}, ensure_ascii=False),
                            utc_now_iso(),
                            dispatch_id,
                        ),
                    )
                    conn.execute(
                        "UPDATE dispatch_steps SET status = 'cancelled', updated_at = ? WHERE dispatch_id = ? AND step_key = 'async_cross_review'",
                        (utc_now_iso(), dispatch_id),
                    )
                    return self._finalize_real_response(
                        conn,
                        dispatch_id=dispatch_id,
                        req_key=req_key,
                        project_id=project["id"],
                        task_id=task["id"],
                        plan_version=plan_version,
                        goal=goal,
                    )

            # Lead Agent succeeded! Immediately publish Lead's draft so user can read it while Reviewer runs!
            now_mid = utc_now_iso()
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE dispatch_steps SET status = 'completed', run_id = ?, output_json = ?, updated_at = ? WHERE dispatch_id = ? AND step_key = 'lead_analysis'",
                    (
                        lead_receipt.run_id,
                        json.dumps(
                            {
                                "run_id": lead_receipt.run_id,
                                "output_sha256": lead_receipt.output_sha256,
                                "answer": lead_receipt.answer_text,
                                "model": lead_receipt.model_id,
                                "summary": lead_receipt.answer_text[:260],
                            },
                            ensure_ascii=False,
                        ),
                        now_mid,
                        dispatch_id,
                    ),
                )

                if reviewer_id is None:
                    sole_summary = {
                        "headline": f"已完成主 Agent（{lead_name}）分析 · 待第二 Agent 独立核对",
                        "conclusion": lead_receipt.answer_text,
                        "lead_answer": lead_receipt.answer_text,
                        "lead_agent_id": lead_id,
                        "reviewer_agent_id": None,
                        "author_run_id": lead_receipt.run_id,
                        "author_session_id": author_sess,
                        "reviewer_run_id": None,
                        "agents_invoked": [lead_id],
                        "is_test_stub": lead_receipt.is_test_stub,
                        "independent_review_passed": False,
                        "review_status": "待独立复核（缺少第二审核方）",
                        "limitations": [f"当前仅 {lead_name} 已通过隔离抽检，禁止单方自审；在设置中完成第二 Agent（如 Codex）隔离抽检后即可自动异步交叉核对。"],
                    }
                    self._update_dispatch_row_in_tx(
                        conn,
                        dispatch_id=dispatch_id,
                        lead_agent_id=lead_id,
                        status="pending_independent_review",
                        provenance_status="live_stub_verified" if lead_receipt.is_test_stub else "live_agent_response",
                        execution_status="author_submitted",
                        review_status="pending_independent_review",
                        release_status="blocked",
                        progress_summary=f"主 Agent（{lead_name}）已完成分析（run_id={lead_receipt.run_id}），等待第二 Agent 独立核对。",
                        summary=sole_summary,
                        unverified=["缺少独立第二审核方，未完成交叉核对"],
                    )
                    return self._finalize_real_response(
                        conn,
                        dispatch_id=dispatch_id,
                        req_key=req_key,
                        project_id=project["id"],
                        task_id=task["id"],
                        plan_version=plan_version,
                        goal=goal,
                    )

                # Publish intermediate draft while launching async independent reviewer!
                mid_summary = {
                    "headline": f"{lead_name} 已给出初版结论 · 正在由 {reviewer_name} 异步独立核对…",
                    "conclusion": lead_receipt.answer_text,
                    "lead_answer": lead_receipt.answer_text,
                    "lead_draft_ready": True,
                    "lead_agent_id": lead_id,
                    "reviewer_agent_id": reviewer_id,
                    "author_run_id": lead_receipt.run_id,
                    "author_session_id": author_sess,
                    "reviewer_run_id": None,
                    "agents_invoked": [lead_id, reviewer_id],
                    "is_test_stub": lead_receipt.is_test_stub,
                    "independent_review_passed": False,
                    "review_status": f"{reviewer_name} 异步核对中…",
                    "limitations": [f"以上为主 Agent（{lead_name}）初版分析，{reviewer_name} 正在独立会话中交叉核验，结果尚未定稿。"],
                }
                self._update_dispatch_row_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    lead_agent_id=lead_id,
                    status="running",
                    provenance_status="live_stub_verified" if lead_receipt.is_test_stub else "live_multi_agent_verified",
                    execution_status="cross_checking",
                    review_status="in_progress",
                    release_status="blocked",
                    progress_summary=f"主 Agent（{lead_name}）已完成初稿，正在由 {reviewer_name} 异步独立核对…",
                    summary=mid_summary,
                    unverified=[f"等待 {reviewer_name} 完成异步独立核对"],
                )
                conn.execute(
                    "UPDATE dispatch_steps SET status = 'running', output_json = ?, updated_at = ? WHERE dispatch_id = ? AND step_key = 'async_cross_review'",
                    (json.dumps({"status": "running", "lead_run_id": lead_receipt.run_id}, ensure_ascii=False), now_mid, dispatch_id),
                )

            # --- Stage 2: Async Independent Reviewer cross-checks against workspace ---
            if _is_cancelled():
                with self.db.readonly() as conn:
                    return self._finalize_real_response(
                        conn,
                        dispatch_id=dispatch_id,
                        req_key=req_key,
                        project_id=project["id"],
                        task_id=task["id"],
                        plan_version=plan_version,
                        goal=goal,
                    )

            # Collect bounded read-only text excerpts from authorized_root so independent reviewer
            # can ALWAYS verify primary files verbatim even when shell execution is denied!
            text_exts = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".cfg", ".ini", ".py", ".csv", ".tex", ".c", ".cpp", ".h", ".sh", ".ps1"}
            excerpt_parts: list[str] = []
            budget_chars = 14000
            root_path = Path(project["authorized_root"])
            for rel in workspace_files[:25]:
                if budget_chars <= 0:
                    break
                fp = root_path / rel
                if fp.suffix.lower() not in text_exts:
                    continue
                try:
                    raw_txt = fp.read_text(encoding="utf-8", errors="replace")
                    f_sha = sha256_file(fp)[:12]
                    chunk = raw_txt[: min(len(raw_txt), budget_chars, 4000)]
                    budget_chars -= len(chunk)
                    excerpt_parts.append(f"=== 文件: {rel} (sha256: {f_sha}) ===\n{chunk}")
                except OSError:
                    continue
            excerpts_block = "\n\n".join(excerpt_parts) if excerpt_parts else "（目录中无可读文本/配置/数据文件摘录）"

            rev_prompt = (
                f"你是 AIRVA 科研协作工作台的独立审核员（Independent Reviewer: {reviewer_name}）。\n"
                f"用户原始问题：{goal}\n\n"
                f"授权目录原始文件只读摘录（服务端直接读取并附带 SHA-256，无需尝试启动浏览器或外部工具）：\n"
                f"{excerpts_block}\n\n"
                f"主 Agent（{lead_name}，run_id={lead_receipt.run_id}）给出的初版结论如下：\n"
                f"---\n{lead_receipt.answer_text}\n---\n\n"
                "请基于上述授权目录原始文件独立复核主 Agent 的结论、数值/阈值依据与前提假设是否准确、无编造、无遗漏。\n"
                "要求：\n"
                "1. 第一行必须严格以以下三种裁决标签之一开头：`VERDICT: PASS`、`VERDICT: REVISE` 或 `VERDICT: DISSENT`。\n"
                "2. 随后简洁分点说明：独立核查确认一致之处、发现的偏差/风险/缺失依据，以及是否需要研究者进一步确认。"
            )
            rev_receipt = executor.execute_stdio_turn(
                project_id=project["id"],
                task_id=task["id"],
                session_id=reviewer_sess,
                agent_id=reviewer_id,
                bound_role="reviewer",
                cwd=project["authorized_root"],
                prompt=rev_prompt,
                dispatch_id=dispatch_id,
                permission_decision="deny",
                timeout_s=180.0,
            )

            if rev_receipt.status == "cancelled" or _is_cancelled():
                with self.db.transaction() as conn:
                    summary = {
                        "headline": "异步核对已取消（仅保留主 Agent 初稿，未通过复核）",
                        "conclusion": lead_receipt.answer_text,
                        "lead_answer": lead_receipt.answer_text,
                        "lead_agent_id": lead_id,
                        "reviewer_agent_id": reviewer_id,
                        "author_run_id": lead_receipt.run_id,
                        "reviewer_run_id": rev_receipt.run_id,
                        "agents_invoked": [lead_id, reviewer_id],
                        "independent_review_passed": False,
                        "review_status": "已取消",
                    }
                    self._update_dispatch_row_in_tx(
                        conn,
                        dispatch_id=dispatch_id,
                        lead_agent_id=lead_id,
                        status="cancelled",
                        provenance_status="live_stub_verified" if (lead_receipt.is_test_stub or rev_receipt.is_test_stub) else "live_agent_response",
                        execution_status="cancelled",
                        review_status="unverified",
                        release_status="blocked",
                        progress_summary="异步核对已取消，迟到结果未采纳。",
                        summary=summary,
                    )
                    conn.execute(
                        "UPDATE dispatch_steps SET status = 'cancelled', run_id = ?, updated_at = ? WHERE dispatch_id = ? AND step_key = 'async_cross_review'",
                        (rev_receipt.run_id, utc_now_iso(), dispatch_id),
                    )
                    return self._finalize_real_response(
                        conn,
                        dispatch_id=dispatch_id,
                        req_key=req_key,
                        project_id=project["id"],
                        task_id=task["id"],
                        plan_version=plan_version,
                        goal=goal,
                    )

            is_stub = bool(lead_receipt.is_test_stub or rev_receipt.is_test_stub)
            prov_st = "live_stub_verified" if is_stub else "live_multi_agent_verified"

            if not rev_receipt.ok or not rev_receipt.answer_text:
                rev_err = rev_receipt.error or f"独立核对运行失败（{rev_receipt.status}）"
                with self.db.transaction() as conn:
                    summary = {
                        "headline": f"{lead_name} 已给出初稿，但 {reviewer_name} 异步核对失败（未通过复核）",
                        "conclusion": lead_receipt.answer_text,
                        "lead_answer": lead_receipt.answer_text,
                        "reviewer_notes": f"独立审核执行失败：{rev_err}",
                        "lead_agent_id": lead_id,
                        "reviewer_agent_id": reviewer_id,
                        "author_run_id": lead_receipt.run_id,
                        "author_session_id": author_sess,
                        "reviewer_run_id": rev_receipt.run_id,
                        "reviewer_session_id": reviewer_sess,
                        "agents_invoked": [lead_id, reviewer_id],
                        "is_test_stub": is_stub,
                        "independent_review_passed": False,
                        "review_status": "独立核对失败",
                        "limitations": [f"独立核对未能完成（{rev_err}），禁止标为已核验通过。"],
                    }
                    self._update_dispatch_row_in_tx(
                        conn,
                        dispatch_id=dispatch_id,
                        lead_agent_id=lead_id,
                        status="failed",
                        provenance_status=prov_st,
                        execution_status="review_failed",
                        review_status="failed",
                        release_status="blocked",
                        progress_summary=f"主 Agent 已完成初稿，但 {reviewer_name} 异步核对失败。",
                        summary=summary,
                        unverified=[rev_err],
                    )
                    conn.execute(
                        "UPDATE dispatch_steps SET status = 'failed', run_id = ?, output_json = ?, updated_at = ? WHERE dispatch_id = ? AND step_key = 'async_cross_review'",
                        (rev_receipt.run_id, json.dumps({"run_id": rev_receipt.run_id, "error": rev_err}, ensure_ascii=False), utc_now_iso(), dispatch_id),
                    )
                    return self._finalize_real_response(
                        conn,
                        dispatch_id=dispatch_id,
                        req_key=req_key,
                        project_id=project["id"],
                        task_id=task["id"],
                        plan_version=plan_version,
                        goal=goal,
                    )

            verdict = self._parse_general_review_verdict(rev_receipt.answer_text)
            passed = verdict == "pass"
            now_end = utc_now_iso()
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE dispatch_steps SET status = ?, run_id = ?, output_json = ?, updated_at = ? WHERE dispatch_id = ? AND step_key = 'async_cross_review'",
                    (
                        "completed" if passed else "rejected_revision",
                        rev_receipt.run_id,
                        json.dumps(
                            {
                                "run_id": rev_receipt.run_id,
                                "verdict": verdict,
                                "passed": passed,
                                "output_sha256": rev_receipt.output_sha256,
                                "review_text": rev_receipt.answer_text,
                                "summary": rev_receipt.answer_text[:280],
                            },
                            ensure_ascii=False,
                        ),
                        now_end,
                        dispatch_id,
                    ),
                )
                if passed:
                    final_summary = {
                        "headline": f"已完成 {lead_name} 分析与 {reviewer_name} 异步独立核对（一致通过）",
                        "conclusion": lead_receipt.answer_text,
                        "lead_answer": lead_receipt.answer_text,
                        "reviewer_notes": rev_receipt.answer_text,
                        "correction_trace": f"主 Agent {lead_name}（{lead_receipt.run_id}）起草 → 独立审核方 {reviewer_name}（{rev_receipt.run_id}）在独立只读会话中异步核查通过（VERDICT: PASS）。",
                        "lead_agent_id": lead_id,
                        "reviewer_agent_id": reviewer_id,
                        "author_run_id": lead_receipt.run_id,
                        "author_session_id": author_sess,
                        "reviewer_run_id": rev_receipt.run_id,
                        "reviewer_session_id": reviewer_sess,
                        "agents_invoked": [lead_id, reviewer_id],
                        "is_test_stub": is_stub,
                        "independent_review_passed": True,
                        "review_status": "双 Agent 异步独立核对通过",
                        "limitations": (
                            ["受控协议测试桩双端运行验证（非商用外部模型），禁止直接标为已核实科研结论。"]
                            if is_stub
                            else ["以上结论已经主 Agent 与独立审核 Agent 交叉核查，关键物理参数与正式发布仍以研究者最终确认为准。"]
                        ),
                    }
                    self._update_dispatch_row_in_tx(
                        conn,
                        dispatch_id=dispatch_id,
                        lead_agent_id=lead_id,
                        status="completed",
                        provenance_status=prov_st,
                        execution_status="completed",
                        review_status="independent_review_passed",
                        release_status="not_requested",
                        progress_summary=f"主 Agent（{lead_name}）与独立审核方（{reviewer_name}）已完成异步交叉核对并一致通过。",
                        summary=final_summary,
                        unverified=[],
                    )
                else:
                    dissent_items = [
                        {
                            "agent_id": reviewer_id,
                            "role": "reviewer",
                            "verdict": verdict,
                            "summary": rev_receipt.answer_text,
                        }
                    ]
                    final_summary = {
                        "headline": f"{reviewer_name} 异步核对提出异议/修订建议（未自动通过）",
                        "conclusion": lead_receipt.answer_text,
                        "lead_answer": lead_receipt.answer_text,
                        "reviewer_notes": rev_receipt.answer_text,
                        "lead_agent_id": lead_id,
                        "reviewer_agent_id": reviewer_id,
                        "author_run_id": lead_receipt.run_id,
                        "author_session_id": author_sess,
                        "reviewer_run_id": rev_receipt.run_id,
                        "reviewer_session_id": reviewer_sess,
                        "agents_invoked": [lead_id, reviewer_id],
                        "is_test_stub": is_stub,
                        "independent_review_passed": False,
                        "fake_pass_blocked": True,
                        "review_status": f"存在核对异议（{verdict.upper()}）",
                        "limitations": [f"{reviewer_name} 未签发通过（{verdict.upper()}），请对照下方双方意见进一步补充依据或人工裁决。"],
                    }
                    self._update_dispatch_row_in_tx(
                        conn,
                        dispatch_id=dispatch_id,
                        lead_agent_id=lead_id,
                        status="awaiting_decision",
                        provenance_status=prov_st,
                        execution_status="review_dissent",
                        review_status="dissent_unresolved",
                        release_status="blocked",
                        progress_summary=f"{reviewer_name} 异步核对提出异议（{verdict.upper()}），已阻止自动通过，等待研究者确认。",
                        summary=final_summary,
                        dissent=dissent_items,
                        unverified=[f"独立审核方（{reviewer_name}）提出异议：{verdict.upper()}"],
                    )
                return self._finalize_real_response(
                    conn,
                    dispatch_id=dispatch_id,
                    req_key=req_key,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    goal=goal,
                )

        if async_mode:
            t = threading.Thread(target=_run_pipeline, name=f"airva-dispatch-{dispatch_id}", daemon=True)
            t.start()
            initial_resp["async_started"] = True
            return initial_resp

        return _run_pipeline()

    def _execute_real_workspace_dispatch(
        self,
        *,
        dispatch_id: str,
        req_key: str,
        project: dict[str, Any],
        task: dict[str, Any],
        main_session_id: str,
        plan_version: int,
        goal: str,
        mode: str,
        lead_agent_id: str | None = None,
        pinned_agent_id: str | None = None,
        avail_list: list[str] = [],
        profiles: dict[str, dict[str, Any]] = {},
        input_files: list[str] | None = None,
        input_pointer: str | None = None,
        expected_sha256: str | None = None,
        async_mode: bool = False,
    ) -> dict[str, Any]:
        executor = LiveAgentExecutor(self.db)

        def _is_dispatch_cancelled() -> bool:
            with self.db.readonly() as conn:
                r = conn.execute("SELECT status FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
                return bool(r and r["status"] == "cancelled")

        # ------------------------------------------------------------------
        # 1. DIRECT SINGLE-AGENT MODE (Real Stdio Execution OR Honest Block)
        # ------------------------------------------------------------------
        if mode == "direct_agent":
            target_id = pinned_agent_id or project.get("default_agent_id") or "codex"
            p_row = profiles.get(target_id)
            p_name = p_row["display_name"] if p_row else target_id
            if target_id not in avail_list or not p_row:
                with self.db.transaction() as conn:
                    self._insert_blocked_dispatch_in_tx(
                        conn,
                        dispatch_id=dispatch_id,
                        project=project,
                        task=task,
                        main_session_id=main_session_id,
                        plan_version=plan_version,
                        goal=goal,
                        mode=mode,
                        pinned_agent_id=target_id,
                        status="blocked_unavailable",
                        provenance_status="blocked",
                        progress_summary=f"{p_name} 当前未完成实连与隔离验证，无法在真实工作区返回回答。",
                        headline=f"{p_name} 尚未实连，未返回虚拟回答",
                        blocked_reason=(
                            f"Agent '{target_id}' 当前探测状态为 '{p_row['probe_status'] if p_row else 'unknown'}'，"
                            "未通过真实连接与只读隔离核验。系统禁止以离线复述充当真实模型答复。"
                        ),
                        step_key="direct_agent_unconnected",
                        step_title=f"检查 {p_name} 真实连接状态",
                        step_agent=target_id,
                        extra_summary={"live_response": False},
                    )
                    return self._finalize_real_response(
                        conn,
                        dispatch_id=dispatch_id,
                        req_key=req_key,
                        project_id=project["id"],
                        task_id=task["id"],
                        plan_version=plan_version,
                        goal=goal,
                    )

            receipt = executor.execute_stdio_turn(
                project_id=project["id"],
                task_id=task["id"],
                session_id=main_session_id,
                agent_id=target_id,
                bound_role="author",
                cwd=project["authorized_root"],
                prompt=goal,
                dispatch_id=dispatch_id,
                permission_decision="deny",
            )
            was_cancelled = receipt.status == "cancelled" or _is_dispatch_cancelled()
            ok = (not was_cancelled) and receipt.ok and bool(receipt.answer_text)
            with self.db.transaction() as conn:
                summary = {
                    "headline": (
                        f"{p_name} 直答已取消"
                        if was_cancelled
                        else (f"{p_name} 已返回实时答复" if ok else f"{p_name} 执行失败")
                    ),
                    "answer": receipt.answer_text if ok else "",
                    "conclusion": (
                        "任务已取消，迟到输出未采纳。"
                        if was_cancelled
                        else (receipt.answer_text if ok else f"调用失败：{receipt.error or receipt.status}")
                    ),
                    "live_response": ok,
                    "is_test_stub": receipt.is_test_stub,
                    "run_id": receipt.run_id,
                    "provider_session_ref": receipt.provider_session_ref,
                    "provider_turn_ref": receipt.provider_turn_ref,
                    "program_version": receipt.program_version,
                    "output_sha256": receipt.output_sha256,
                    "agents_invoked": [target_id],
                    "independent_review_passed": False,
                    "review_status": "已取消" if was_cancelled else "单人直答（未经独立复核）",
                    "limitations": [
                        "单 Agent 直接答复，未经第二审核方独立复核。"
                        + ("（当前后端连接的是受控协议测试桩，非线上商用模型）" if receipt.is_test_stub else "")
                    ],
                }
                self._update_dispatch_row_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    lead_agent_id=target_id,
                    pinned_agent_id=target_id,
                    status="cancelled" if was_cancelled else ("completed" if ok else "failed"),
                    provenance_status="live_stub_verified" if receipt.is_test_stub else "live_agent_response",
                    execution_status="cancelled" if was_cancelled else ("completed" if ok else "failed"),
                    review_status="unverified",
                    release_status="blocked" if was_cancelled else "not_requested",
                    progress_summary=(
                        "任务已取消，迟到结果已拦截。"
                        if was_cancelled
                        else (f"{p_name} 实时会话返回完成（run_id={receipt.run_id}）。" if ok else f"{p_name} 执行异常：{receipt.error}")
                    ),
                    summary=summary,
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="direct_live_turn",
                    title=f"{p_name} 实时单人直答",
                    step_kind="direct_answer",
                    agent_profile_id=target_id,
                    bound_role="author",
                    run_id=receipt.run_id,
                    output={
                        "run_id": receipt.run_id,
                        "answer": receipt.answer_text if ok else "",
                        "output_sha256": receipt.output_sha256,
                        "is_test_stub": receipt.is_test_stub,
                        "error": receipt.error,
                    },
                    status="cancelled" if was_cancelled else ("completed" if ok else "failed"),
                )
                return self._finalize_real_response(
                    conn,
                    dispatch_id=dispatch_id,
                    req_key=req_key,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    goal=goal,
                )

        # ------------------------------------------------------------------
        # 1.5 ROUTE GENERAL REAL RESEARCH TASKS -> LEAD AGENT + ASYNC CROSS-CHECK
        # (While keeping 100% strict dual-window & empty/DSNB scientific guards!)
        # ------------------------------------------------------------------
        hints = self._extract_explicit_target_hints(goal)
        is_dw_intent = self._is_dual_window_intent(goal)
        has_explicit_dw_selector = bool(input_files) or bool(input_pointer and input_pointer.strip())
        has_explicit_target_hint = bool(hints["files"] or hints["pointers"] or hints["samples"])
        workspace_files = self._scan_workspace_manifest(project["authorized_root"], limit=60)
        is_unrelated_dsnb_guard = "dsnb" in goal.lower()

        should_use_dual_window_track = (
            is_dw_intent
            or has_explicit_dw_selector
            or has_explicit_target_hint
            or is_unrelated_dsnb_guard
            or len(workspace_files) == 0
        )
        if not should_use_dual_window_track:
            return self._execute_general_research_dispatch(
                dispatch_id=dispatch_id,
                req_key=req_key,
                project=project,
                task=task,
                main_session_id=main_session_id,
                plan_version=plan_version,
                goal=goal,
                lead_agent_id=lead_agent_id,
                avail_list=avail_list,
                profiles=profiles,
                workspace_files=workspace_files,
                async_mode=async_mode,
            )

        # ------------------------------------------------------------------
        # 2. UNAMBIGUOUS INPUT & SAMPLE TARGET RESOLUTION (Codex P0-1)
        # ------------------------------------------------------------------
        outcome, matched_cands, res_msg = self._resolve_input_target(
            project["authorized_root"],
            goal,
            input_files=input_files,
            input_pointer=input_pointer,
        )

        if outcome == "missing":
            with self.db.transaction() as conn:
                self._insert_blocked_dispatch_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    project=project,
                    task=task,
                    main_session_id=main_session_id,
                    plan_version=plan_version,
                    goal=goal,
                    mode=mode,
                    pinned_agent_id=pinned_agent_id,
                    status="blocked_missing_input",
                    provenance_status="blocked_missing_input",
                    progress_summary="未匹配到可核验的项目输入样本，已阻断（不自动套用无关文件或内置示例）。",
                    headline="缺少匹配的项目数据输入，无法生成核验结论",
                    blocked_reason=res_msg,
                    step_key="check_project_inputs",
                    step_title="核查项目授权目录中的匹配输入",
                    step_agent=None,
                    extra_summary={
                        "source_verified": False,
                        "input_files_checked": [],
                        "review_status": "缺少输入·未核验",
                    },
                )
                return self._finalize_real_response(
                    conn,
                    dispatch_id=dispatch_id,
                    req_key=req_key,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    goal=goal,
                )

        if outcome == "ambiguous":
            cand_payload = [
                {
                    "rel_path": c["rel_path"],
                    "pointer": c["pointer"],
                    "sample_key": c["sample_key"],
                    "evidence_ref": c["evidence_ref"],
                    "sha256": c["sha256"],
                }
                for c in matched_cands
            ]
            with self.db.transaction() as conn:
                summary = {
                    "headline": "检测到多个候选或冲突输入目标，请先确认具体文件与节点",
                    "conclusion": res_msg,
                    "candidate_inputs": cand_payload,
                    "agents_invoked": [],
                    "independent_review_passed": False,
                    "review_status": "待确认输入目标",
                    "limitations": ["在未确认具体文件与样本节点前，系统禁止默认选取排序第一份数据。"],
                }
                self._update_dispatch_row_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    lead_agent_id="",
                    status="awaiting_input_confirmation",
                    provenance_status="awaiting_input_confirmation",
                    execution_status="awaiting_input_confirmation",
                    review_status="unverified",
                    release_status="blocked",
                    progress_summary="存在多个候选或冲突样本，请在下方点选要核验的具体文件或节点。",
                    summary=summary,
                    unverified=["待确认具体输入样本"],
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="confirm_input_target",
                    title="等待确认具体输入文件与样本节点",
                    step_kind="input_confirmation",
                    agent_profile_id=None,
                    bound_role="human",
                    output={"candidate_inputs": cand_payload},
                    status="awaiting_decision",
                )
                return self._finalize_real_response(
                    conn,
                    dispatch_id=dispatch_id,
                    req_key=req_key,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    goal=goal,
                )

        # ------------------------------------------------------------------
        # 2.5 VERSION DRIFT CHECK ON CONFIRMATION (Codex F01–F03!)
        # ------------------------------------------------------------------
        cand = matched_cands[0]
        rel_ref = cand["rel_path"]
        pointer = cand["pointer"]
        file_sha = sha256_file(cand["path"])
        ev_ref = cand["evidence_ref"]
        if expected_sha256 and expected_sha256.strip() and file_sha != expected_sha256.strip():
            updated_cand = [
                {
                    "rel_path": rel_ref,
                    "pointer": pointer,
                    "sample_key": cand["sample_key"],
                    "evidence_ref": ev_ref,
                    "sha256": file_sha,
                    "previous_sha256": expected_sha256.strip(),
                }
            ]
            drift_msg = (
                f"文件 {ev_ref} 在确认前内容已变化（原摘要 {expected_sha256.strip()[:12]}… → "
                f"现摘要 {file_sha[:12]}…）。系统已停止计算，请重新确认是否按最新版本核验。"
            )
            with self.db.transaction() as conn:
                summary = {
                    "headline": f"输入文件版本已变化，请重新确认（{ev_ref}）",
                    "conclusion": drift_msg,
                    "version_changed": True,
                    "expected_sha256": expected_sha256.strip(),
                    "actual_sha256": file_sha,
                    "candidate_inputs": updated_cand,
                    "agents_invoked": [],
                    "independent_review_passed": False,
                    "review_status": "文件版本已变化 · 待重新确认",
                    "limitations": ["确认前文件内容已变更，禁止静默按新内容继续计算。"],
                }
                self._update_dispatch_row_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    lead_agent_id="",
                    status="awaiting_input_confirmation",
                    provenance_status="awaiting_input_confirmation",
                    execution_status="awaiting_input_confirmation",
                    review_status="unverified",
                    release_status="blocked",
                    progress_summary=f"文件 {ev_ref} 在确认前发生变化，等待重新确认。",
                    summary=summary,
                    unverified=["文件摘要变化，待重新确认"],
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="confirm_input_target",
                    title=f"文件版本变化，等待重新确认：{ev_ref}",
                    step_kind="input_confirmation",
                    agent_profile_id=None,
                    bound_role="human",
                    output={"candidate_inputs": updated_cand, "version_changed": True},
                    status="awaiting_decision",
                )
                return self._finalize_real_response(
                    conn,
                    dispatch_id=dispatch_id,
                    req_key=req_key,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    goal=goal,
                )

        # ------------------------------------------------------------------
        # 3. STRICT INPUT VALIDATION & FAILURE-FIRST GATE (Codex P0-3)
        # ------------------------------------------------------------------
        recomp, meta = self._validate_and_recompute_candidate(cand)

        if not recomp.passed:
            primary_err = recomp.failures[0] if recomp.failures else recomp.summary
            with self.db.transaction() as conn:
                summary = {
                    "headline": f"输入核验未通过（{ev_ref}）：{primary_err}",
                    "conclusion": (
                        f"核验失败，未生成有效占有数估计（文件 {ev_ref}，SHA-256: {file_sha[:12]}…）。"
                        f"失败原因：{recomp.summary}。请修正输入数据后重新提交。"
                    ),
                    "computed_value": None,
                    "evidence_ref": ev_ref,
                    "evidence_sha256": file_sha,
                    "evidence_links": [{"label": f"{ev_ref} ({file_sha[:12]})", "evidence_ref": ev_ref}],
                    "validation_failures": recomp.failures,
                    "local_arithmetic_check": {
                        "passed": False,
                        "status": recomp.status,
                        "failures": recomp.failures,
                        "evidence_ref": ev_ref,
                        "evidence_sha256": file_sha,
                    },
                    "diagnostic": {
                        "note": "输入未通过前置口径、分母或触发配对校验，系统已中止占有数计算并禁止输出无效数值。",
                        "remediation": "请核对两窗触发编号是否完全配对、无重复、无布尔值、总触发数一致且所有计数字段为精确整数，修改原文件后重新核验。",
                    },
                    "agents_invoked": [],
                    "independent_review_passed": False,
                    "review_status": "输入核验失败",
                    "limitations": recomp.failures,
                }
                self._update_dispatch_row_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    lead_agent_id="",
                    status="failed",
                    provenance_status="failed_validation",
                    execution_status="input_validation_failed",
                    review_status="failed",
                    release_status="blocked",
                    progress_summary=f"输入核验失败（{ev_ref}）：{primary_err}",
                    summary=summary,
                    dissent=recomp.failures,
                    unverified=recomp.failures,
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="local_input_validation",
                    title=f"输入口径与配对校验失败：{ev_ref}",
                    step_kind="inspect_counts",
                    agent_profile_id=None,
                    bound_role="system",
                    authorized_inputs={"evidence_ref": ev_ref, "evidence_sha256": file_sha},
                    output={
                        "passed": False,
                        "failures": recomp.failures,
                        "summary": recomp.summary,
                        "steps": recomp.independent_steps,
                    },
                    status="failed",
                )
                return self._finalize_real_response(
                    conn,
                    dispatch_id=dispatch_id,
                    req_key=req_key,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    goal=goal,
                )

        local_check = {
            "passed": True,
            "computed_value": recomp.computed_value,
            "evidence_ref": ev_ref,
            "evidence_sha256": file_sha,
            "n_triggers": meta["n_triggers"],
            "n_on_total": meta["n_on_total"],
            "n_off_total": meta["n_off_total"],
            "p0_on": meta["p0_on"],
            "p0_off": meta["p0_off"],
        }

        # ------------------------------------------------------------------
        # 4. SERVER-VERIFIED REAL EXECUTION (0 / 1 / >=2 DISTINCT AGENTS)
        # ------------------------------------------------------------------
        distinct_agents = list(dict.fromkeys(avail_list))

        if len(distinct_agents) == 0:
            with self.db.transaction() as conn:
                summary = {
                    "headline": f"仅完成本地确定性算术核验（{ev_ref}，无已实连 Agent，待独立复核）",
                    "conclusion": (
                        f"已读取本项目输入 {ev_ref}（SHA-256: {file_sha[:12]}…，N_on={meta['n_on_total']}, N_off={meta['n_off_total']}），"
                        f"本地确定性算术值 μ_corr = {recomp.computed_value:.6f}。"
                        "当前无已通过实连与隔离核验的外部 Agent，未执行作者与独立审核运行，不可标为已复核通过。"
                    ),
                    "computed_value": recomp.computed_value,
                    "local_arithmetic_check": local_check,
                    "evidence_ref": ev_ref,
                    "evidence_sha256": file_sha,
                    "evidence_links": [{"label": f"{ev_ref} ({file_sha[:12]})", "evidence_ref": ev_ref}],
                    "agents_invoked": [],
                    "independent_review_passed": False,
                    "review_status": "未实连 Agent · 仅本地算术核验",
                    "limitations": ["当前无已实连外部 Agent 运行回执，仅完成本地确定性计算，不得替代独立复审或直接发布。"],
                }
                self._update_dispatch_row_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    lead_agent_id="",
                    status="blocked",
                    provenance_status="verified_project_input",
                    execution_status="local_recompute_only",
                    review_status="unverified",
                    release_status="blocked",
                    progress_summary=f"已基于 {ev_ref} 完成本地算术核验；因无已实连 Agent，已阻断结案。",
                    summary=summary,
                    unverified=["无已实连外部 Agent，缺少作者与独立审核运行回执"],
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="local_input_recompute",
                    title=f"本地确定性算术核验：{ev_ref}",
                    step_kind="inspect_counts",
                    agent_profile_id=None,
                    bound_role="system",
                    authorized_inputs={"evidence_ref": ev_ref, "evidence_sha256": file_sha},
                    output={"computed_value": recomp.computed_value, "passed": True, "summary": recomp.summary},
                    status="completed",
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="agents_unavailable",
                    title="等待已实连并完成隔离验证的 Agent（当前可用数为 0）",
                    step_kind="independent_review",
                    depends_on=["local_input_recompute"],
                    agent_profile_id=None,
                    bound_role="reviewer",
                    output={"error": "no_verified_agents", "agents_invoked": []},
                    status="blocked_unavailable",
                )
                return self._finalize_real_response(
                    conn,
                    dispatch_id=dispatch_id,
                    req_key=req_key,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    goal=goal,
                )

        if len(distinct_agents) == 1:
            sole_agent = distinct_agents[0]
            author_sess = f"sess_author_{dispatch_id}"
            author_prompt = json.dumps(
                {
                    "airva_task": "author_dual_window",
                    "rel_path": rel_ref,
                    "pointer": pointer,
                    "evidence_sha256": file_sha,
                    "round": 1,
                    "goal": goal,
                },
                ensure_ascii=False,
            )
            a_receipt = executor.execute_stdio_turn(
                project_id=project["id"],
                task_id=task["id"],
                session_id=author_sess,
                agent_id=sole_agent,
                bound_role="author",
                cwd=project["authorized_root"],
                prompt=author_prompt,
                dispatch_id=dispatch_id,
                permission_decision="deny",
            )
            was_cancelled = a_receipt.status == "cancelled" or _is_dispatch_cancelled()
            author_ok = (not was_cancelled) and a_receipt.ok
            with self.db.transaction() as conn:
                summary = {
                    "headline": (
                        "任务已取消，未继续复核"
                        if was_cancelled
                        else (
                            f"已完成 {sole_agent} 实跑初算，缺少独立审核方（禁止自审通过）"
                            if author_ok
                            else f"{sole_agent} 初算运行失败"
                        )
                    ),
                    "conclusion": (
                        "运行已被取消，迟到结果未采纳。"
                        if was_cancelled
                        else (
                            f"已由 {sole_agent}（run_id={a_receipt.run_id}）基于本项目输入 {ev_ref}（SHA-256: {file_sha[:12]}…）完成初算。"
                            f"本地算术核验值 μ_corr = {recomp.computed_value:.6f}。"
                            f"因当前仅有 1 个已实连 Agent，禁止同一 Agent 兼任作者与审核者，任务挂起为“待独立复核”。"
                            if author_ok
                            else f"作者运行失败：{a_receipt.error or a_receipt.status}"
                        )
                    ),
                    "computed_value": recomp.computed_value if author_ok else None,
                    "local_arithmetic_check": local_check,
                    "evidence_ref": ev_ref,
                    "evidence_sha256": file_sha,
                    "evidence_links": [{"label": f"{ev_ref} ({file_sha[:12]})", "evidence_ref": ev_ref}],
                    "agents_invoked": [sole_agent],
                    "author_run_id": a_receipt.run_id,
                    "author_session_id": author_sess,
                    "author_output": a_receipt.parsed_payload or a_receipt.answer_text,
                    "reviewer_run_id": None,
                    "is_test_stub": a_receipt.is_test_stub,
                    "independent_review_passed": False,
                    "review_status": "已取消" if was_cancelled else ("待独立复核（缺少第二审核方）" if author_ok else "作者运行失败"),
                    "limitations": [f"当前仅 {sole_agent} 已实连，缺少独立第二审核方运行回执，禁止标为审核通过。"],
                }
                self._update_dispatch_row_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    lead_agent_id=sole_agent,
                    status="cancelled" if was_cancelled else ("pending_independent_review" if author_ok else "failed"),
                    provenance_status="live_stub_verified" if a_receipt.is_test_stub else "verified_project_input",
                    execution_status="cancelled" if was_cancelled else ("author_submitted" if author_ok else "failed"),
                    review_status="unverified" if was_cancelled else ("pending_independent_review" if author_ok else "failed"),
                    release_status="blocked",
                    progress_summary=(
                        "任务已取消，迟到结果已拦截。"
                        if was_cancelled
                        else f"已完成 {sole_agent} 单方实跑初算（run_id={a_receipt.run_id}），待独立第二审核方复核。"
                    ),
                    summary=summary,
                    unverified=["缺少独立第二审核方，未完成交叉复核"],
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="author_compute",
                    title=f"作者实跑初算：{ev_ref}",
                    step_kind="author_draft",
                    agent_profile_id=sole_agent,
                    bound_role="author",
                    run_id=a_receipt.run_id,
                    authorized_inputs={"evidence_ref": ev_ref, "evidence_sha256": file_sha},
                    output={
                        "run_id": a_receipt.run_id,
                        "output_sha256": a_receipt.output_sha256,
                        "payload": a_receipt.parsed_payload,
                        "text": a_receipt.answer_text,
                    },
                    status="cancelled" if was_cancelled else ("completed" if author_ok else "failed"),
                )
                if not was_cancelled:
                    self._insert_step(
                        conn,
                        dispatch_id=dispatch_id,
                        project_id=project["id"],
                        task_id=task["id"],
                        plan_version=plan_version,
                        step_key="independent_review_blocked",
                        title="独立审核挂起：禁止同一 Agent 兼任作者与审核者",
                        step_kind="independent_review",
                        depends_on=["author_compute"],
                        agent_profile_id=None,
                        bound_role="reviewer",
                        output={"summary": f"当前仅 {sole_agent} 可用，必须接入独立第二 Agent 实跑复核。"},
                        status="blocked_unavailable",
                    )
                return self._finalize_real_response(
                    conn,
                    dispatch_id=dispatch_id,
                    req_key=req_key,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    goal=goal,
                )

        # >= 2 DISTINCT server-verified live agents: execute REAL Author -> Independent Reviewer (-> Revision -> Re-review) chain!
        author_id = "antigravity" if "antigravity" in distinct_agents else distinct_agents[0]
        reviewer_id = next(a for a in distinct_agents if a != author_id)
        assert author_id != reviewer_id

        author_sess = f"sess_author_{dispatch_id}"
        reviewer_sess = f"sess_reviewer_{dispatch_id}"

        def _run_author(round_num: int, feedback: str = "") -> LiveTurnReceipt:
            prompt = json.dumps(
                {
                    "airva_task": "author_dual_window",
                    "rel_path": rel_ref,
                    "pointer": pointer,
                    "evidence_sha256": file_sha,
                    "round": round_num,
                    "feedback": feedback,
                    "goal": goal,
                },
                ensure_ascii=False,
            )
            return executor.execute_stdio_turn(
                project_id=project["id"],
                task_id=task["id"],
                session_id=author_sess,
                agent_id=author_id,
                bound_role="author",
                cwd=project["authorized_root"],
                prompt=prompt,
                dispatch_id=dispatch_id,
                permission_decision="deny",
            )

        def _run_reviewer(round_num: int, author_rec: LiveTurnReceipt) -> LiveTurnReceipt:
            prompt = json.dumps(
                {
                    "airva_task": "review_dual_window",
                    "rel_path": rel_ref,
                    "pointer": pointer,
                    "evidence_sha256": file_sha,
                    "round": round_num,
                    "author_output": author_rec.parsed_payload or {"raw_text": author_rec.answer_text},
                },
                ensure_ascii=False,
            )
            return executor.execute_stdio_turn(
                project_id=project["id"],
                task_id=task["id"],
                session_id=reviewer_sess,
                agent_id=reviewer_id,
                bound_role="reviewer",
                cwd=project["authorized_root"],
                prompt=prompt,
                dispatch_id=dispatch_id,
                permission_decision="deny",
            )

        def _check_review_pass(
            a_rec: LiveTurnReceipt, r_rec: LiveTurnReceipt, round_num: int
        ) -> tuple[bool, str, str]:
            """Strict Server-Side Independent Verification of BOTH Author AND Reviewer Receipts (Codex 5cb888e §1.2)!

            NEVER trusts `{"passed": true, "computed_value": ...}` alone:
            - Independently validates Author's actual SHA-256, denominators, probabilities & final value via `recompute_dual_window_occupancy`
              (catches ratio-invariant wrong denominators 2500 vs 2000 even if Reviewer rubber-stamps!).
            - Requires Reviewer's receipt to include exact `evidence_sha256`, `n_triggers` (or `n_on_total`/`n_off_total`),
              `p0_on`, `p0_off`, and finite `computed_value` matching raw evidence!
            - Handles `"N/A"`, `NaN`, `Inf`, missing fields structurally (ZERO HTTP 500 ValueError!).
            """
            if a_rec.status == "cancelled" or r_rec.status == "cancelled" or _is_dispatch_cancelled():
                return False, "cancelled", "运行已被取消，停止签核"
            if not a_rec.ok:
                return False, "fail", f"作者运行未成功（status={a_rec.status}, error={a_rec.error}）"
            if not r_rec.ok:
                return False, "fail", f"审核者运行未成功（status={r_rec.status}, error={r_rec.error}）"
            if a_rec.run_id == r_rec.run_id or a_rec.session_id == r_rec.session_id or a_rec.agent_id == r_rec.agent_id:
                return False, "fail", "作者与审核者不满足独立运行与独立会话要求"

            # 1. Verify Reviewer's own explicit rejection FIRST
            rp = r_rec.parsed_payload
            if not isinstance(rp, dict):
                return False, "fail", "审核者未返回结构化 JSON 核验回执"
            verdict = str(rp.get("verdict") or ("pass" if rp.get("passed") is True else "fail")).lower()
            r_reason = str(rp.get("reason") or r_rec.answer_text or "审核未通过")
            if verdict == "revise":
                return False, "revise", r_reason
            if verdict != "pass" or rp.get("passed") is not True:
                return False, "fail", r_reason

            # 2. Verify Author's ACTUAL submitted payload against raw evidence (blocks R03/R04/R05!)
            ap = a_rec.parsed_payload
            if not isinstance(ap, dict):
                return False, "fail", "作者未返回结构化 JSON 核验输出"
            a_sha = str(ap.get("evidence_sha256") or "").strip()
            if not a_sha or a_sha != file_sha:
                return (
                    False,
                    "revise" if round_num == 1 else "fail",
                    f"作者回执证据哈希（{a_sha[:12] or '缺失'}）与目标文件哈希（{file_sha[:12]}）不一致",
                )
            a_val, err_aval = parse_finite_float(ap.get("computed_value"), "作者计算值 computed_value")
            if err_aval or a_val is None:
                return False, "revise" if round_num == 1 else "fail", f"作者回执格式错误：{err_aval}"

            author_recomp = recompute_dual_window_occupancy(
                meta["normalized_node"],
                pointer="",
                reported={
                    "n_on_total": ap.get("n_on_total"),
                    "n_off_total": ap.get("n_off_total"),
                    "p0_on": ap.get("p0_on"),
                    "p0_off": ap.get("p0_off"),
                },
                expected=a_val,
                atol=1e-5,
                evidence_ref=ev_ref,
            )
            if not author_recomp.passed:
                return (
                    False,
                    "revise" if round_num == 1 else "fail",
                    f"服务端复核驳回作者中间量/分母口径：{author_recomp.summary}",
                )

            # 3. Verify Reviewer's OWN independent intermediate fields & hash (blocks rubber-stamp R03/R04 & N/A R06!)
            r_sha = str(rp.get("evidence_sha256") or "").strip()
            if not r_sha or r_sha != file_sha:
                return (
                    False,
                    "fail",
                    f"审核回执缺少或错误匹配 evidence_sha256（收到 {r_sha[:12] or '缺失'}，期望 {file_sha[:12]}）",
                )
            if rp.get("round") is not None:
                r_rnd, err_rr = parse_strict_count_int(rp.get("round"), "审核轮次 round")
                if err_rr or r_rnd != round_num:
                    return False, "fail", f"审核回执轮次不匹配（收到 {rp.get('round')!r}，期望 {round_num}）"

            r_ntrig_raw = rp.get("n_triggers", rp.get("n_on_total"))
            r_ntrig, err_rnt = parse_strict_count_int(r_ntrig_raw, "审核回执总触发数 n_triggers")
            expected_ntrig = meta["n_triggers"]
            if err_rnt or r_ntrig != expected_ntrig:
                detail = err_rnt or f"{r_ntrig} != {expected_ntrig}"
                return False, "fail", f"审核回执缺少或错误匹配总触发数 n_triggers（{detail}）"
            if rp.get("n_off_total") is not None:
                r_noff, err_rnoff = parse_strict_count_int(rp.get("n_off_total"), "审核回执 n_off_total")
                if err_rnoff or r_noff != meta["n_triggers"]:
                    return False, "fail", f"审核回执参考窗分母不匹配（{err_rnoff or r_noff}）"

            r_p0_on, err_rpon = parse_finite_float(rp.get("p0_on"), "审核回执观测窗概率 p0_on")
            r_p0_off, err_rpoff = parse_finite_float(rp.get("p0_off"), "审核回执参考窗概率 p0_off")
            r_val, err_rval = parse_finite_float(rp.get("computed_value"), "审核回执最终值 computed_value")
            if err_rpon or err_rpoff or err_rval or r_p0_on is None or r_p0_off is None or r_val is None:
                errs = "；".join(e for e in (err_rpon, err_rpoff, err_rval) if e)
                return False, "fail", f"审核回执缺少必需中间量或数值格式非法：{errs}"

            if not math.isclose(r_p0_on, float(meta["p0_on"]), abs_tol=1e-6) or not math.isclose(
                r_p0_off, float(meta["p0_off"]), abs_tol=1e-6
            ):
                return (
                    False,
                    "fail",
                    f"审核回执两窗概率 ({r_p0_on:.6f}, {r_p0_off:.6f}) 与原始证据 ({meta['p0_on']:.6f}, {meta['p0_off']:.6f}) 不一致",
                )
            if not math.isclose(r_val, float(recomp.computed_value or 0.0), abs_tol=1e-5):
                return (
                    False,
                    "fail",
                    f"审核回执最终值 {r_val:.6f} 与本地确定性复算 {recomp.computed_value:.6f} 偏差超容差",
                )

            return True, "pass", r_reason

        step_records: list[dict[str, Any]] = []
        a1 = _run_author(1)
        cancelled_mid = a1.status == "cancelled" or _is_dispatch_cancelled()
        step_records.append(
            {
                "step_key": "author_r1",
                "title": f"作者（{author_id}）实跑提交初算：{ev_ref}",
                "step_kind": "author_draft",
                "agent_profile_id": author_id,
                "bound_role": "author",
                "run_id": a1.run_id,
                "output": {"run_id": a1.run_id, "payload": a1.parsed_payload, "text": a1.answer_text, "output_sha256": a1.output_sha256},
                "status": "cancelled" if cancelled_mid else ("completed" if a1.ok else "failed"),
            }
        )

        final_a = a1
        final_r: LiveTurnReceipt | None = None
        revision_trace = ""

        if cancelled_mid:
            passed_all, final_reason = False, "作者运行已取消，已拦截后续审核派发与迟到结果"
        elif a1.ok:
            r1 = _run_reviewer(1, a1)
            final_r = r1
            if r1.status == "cancelled" or _is_dispatch_cancelled():
                cancelled_mid = True
                ok1, verdict1, reason1 = False, "cancelled", "审核运行已取消，迟到结果未采纳"
            else:
                ok1, verdict1, reason1 = _check_review_pass(a1, r1, 1)
            step_records.append(
                {
                    "step_key": "reviewer_r1",
                    "title": f"独立审核方（{reviewer_id}）第 1 轮复核",
                    "step_kind": "independent_review",
                    "depends_on": ["author_r1"],
                    "agent_profile_id": reviewer_id,
                    "bound_role": "reviewer",
                    "run_id": r1.run_id,
                    "output": {"run_id": r1.run_id, "passed": ok1, "verdict": verdict1, "reason": reason1, "payload": r1.parsed_payload},
                    "status": (
                        "cancelled"
                        if verdict1 == "cancelled"
                        else ("completed" if ok1 else ("rejected_revision" if verdict1 == "revise" else "failed"))
                    ),
                }
            )
            if not cancelled_mid and not ok1 and verdict1 == "revise":
                a2 = _run_author(2, feedback=reason1)
                final_a = a2
                if a2.status == "cancelled" or _is_dispatch_cancelled():
                    cancelled_mid = True
                step_records.append(
                    {
                        "step_key": "author_r2",
                        "title": f"作者（{author_id}）按审核意见自动修订（第 2 轮）",
                        "step_kind": "auto_revision",
                        "depends_on": ["reviewer_r1"],
                        "agent_profile_id": author_id,
                        "bound_role": "author",
                        "run_id": a2.run_id,
                        "output": {"run_id": a2.run_id, "payload": a2.parsed_payload, "text": a2.answer_text},
                        "status": "cancelled" if cancelled_mid else ("completed" if a2.ok else "failed"),
                    }
                )
                if cancelled_mid:
                    passed_all, final_reason = False, "第 2 轮修订已取消"
                elif a2.ok:
                    r2 = _run_reviewer(2, a2)
                    final_r = r2
                    if r2.status == "cancelled" or _is_dispatch_cancelled():
                        cancelled_mid = True
                        ok2, verdict2, reason2 = False, "cancelled", "第 2 轮复核已取消"
                    else:
                        ok2, verdict2, reason2 = _check_review_pass(a2, r2, 2)
                    step_records.append(
                        {
                            "step_key": "reviewer_r2",
                            "title": f"独立审核方（{reviewer_id}）第 2 轮复核",
                            "step_kind": "independent_review",
                            "depends_on": ["author_r2"],
                            "agent_profile_id": reviewer_id,
                            "bound_role": "reviewer",
                            "run_id": r2.run_id,
                            "output": {"run_id": r2.run_id, "passed": ok2, "verdict": verdict2, "reason": reason2, "payload": r2.parsed_payload},
                            "status": "cancelled" if verdict2 == "cancelled" else ("completed" if ok2 else "failed"),
                        }
                    )
                    passed_all, final_reason = ok2, reason2
                    revision_trace = f"第 1 轮拦截：{reason1}；第 2 轮修订后复核结果：{reason2}"
                else:
                    passed_all, final_reason = False, f"第 2 轮作者修订运行失败：{a2.error or a2.status}"
            else:
                passed_all, final_reason = ok1, reason1
        else:
            passed_all, final_reason = False, f"作者运行失败：{a1.error or a1.status}"

        # Final race-check against cancel before persisting signoff!
        if _is_dispatch_cancelled():
            cancelled_mid = True
            passed_all = False
            final_reason = "任务已取消，迟到结果未签核"

        any_stub = bool(final_a.is_test_stub or (final_r and final_r.is_test_stub))
        final_status = "cancelled" if cancelled_mid else ("completed" if passed_all else "failed")
        review_st = (
            "unverified"
            if cancelled_mid
            else ("independent_review_passed" if passed_all else "independent_review_failed")
        )
        prov_st = "live_stub_verified" if any_stub else "live_multi_agent_verified"

        with self.db.transaction() as conn:
            summary = {
                "headline": (
                    f"派发已取消（{ev_ref}）"
                    if cancelled_mid
                    else (
                        f"项目输入独立复算通过（{ev_ref}）"
                        if passed_all
                        else f"独立复核未通过（{ev_ref}）：{final_reason}"
                    )
                ),
                "conclusion": (
                    f"本次派发已取消（{ev_ref}），未启动后续审核且已拦截迟到结果。"
                    if cancelled_mid
                    else (
                        f"已严格读取本项目文件 {ev_ref}（SHA-256: {file_sha[:12]}…，N_on={meta['n_on_total']}, N_off={meta['n_off_total']}），"
                        f"经 {author_id}（run_id={final_a.run_id}）与独立审核方 {reviewer_id}（run_id={final_r.run_id if final_r else 'none'}）各自独立实跑核验，得 μ_corr = {recomp.computed_value:.6f}。"
                        if passed_all
                        else f"项目文件 {ev_ref} 未通过独立复核，未签核发布。原因：{final_reason}"
                    )
                ),
                "formula_tex": r"\mu_{\mathrm{corr}}=-\ln(P_0^{\mathrm{on}}/P_0^{\mathrm{off}})" if passed_all else "",
                "correction_trace": revision_trace,
                "computed_value": recomp.computed_value if passed_all else None,
                "local_arithmetic_check": local_check,
                "evidence_ref": ev_ref,
                "evidence_sha256": file_sha,
                "evidence_links": [{"label": f"{ev_ref} (SHA-256 {file_sha[:12]})", "evidence_ref": ev_ref}],
                "agents_invoked": [author_id, reviewer_id] if final_r else [author_id],
                "author_run_id": final_a.run_id,
                "author_session_id": author_sess,
                "author_output": final_a.parsed_payload or final_a.answer_text,
                "reviewer_run_id": final_r.run_id if final_r else None,
                "reviewer_session_id": reviewer_sess if final_r else None,
                "reviewer_output": (final_r.parsed_payload or final_r.answer_text) if final_r else None,
                "is_test_stub": any_stub,
                "independent_review_passed": passed_all,
                "review_status": "已取消" if cancelled_mid else ("独立复算已通过" if passed_all else "独立复核未通过"),
                "limitations": [
                    "仅验证当前项目文件对应样本的点估计，发布前仍需研究者显式确认。"
                    + ("（本次双端实跑由受控 stdio 协议桩执行，不代表外部商用模型实测，保存为科研记录时须保持“待验证”）" if any_stub else "")
                ],
            }
            self._update_dispatch_row_in_tx(
                conn,
                dispatch_id=dispatch_id,
                lead_agent_id=author_id,
                status=final_status,
                provenance_status=prov_st,
                execution_status="cancelled" if cancelled_mid else ("completed" if passed_all else "failed"),
                review_status=review_st,
                release_status="pending_human_release" if passed_all else "blocked",
                progress_summary=(
                    f"派发已取消（{ev_ref}），迟到输出未采纳。"
                    if cancelled_mid
                    else (
                        f"已基于 {ev_ref} 完成 {author_id} 与 {reviewer_id} 双端独立实跑复核。"
                        if passed_all
                        else f"独立复核未通过（{ev_ref}）：{final_reason}"
                    )
                ),
                summary=summary,
                dissent=[] if (passed_all or cancelled_mid) else [final_reason],
            )
            for st in step_records:
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key=st["step_key"],
                    title=st["title"],
                    step_kind=st["step_kind"],
                    depends_on=st.get("depends_on"),
                    agent_profile_id=st["agent_profile_id"],
                    bound_role=st["bound_role"],
                    run_id=st.get("run_id"),
                    authorized_inputs={"evidence_ref": ev_ref, "evidence_sha256": file_sha},
                    output=st["output"],
                    status=st["status"],
                )
            return self._finalize_real_response(
                conn,
                dispatch_id=dispatch_id,
                req_key=req_key,
                project_id=project["id"],
                task_id=task["id"],
                plan_version=plan_version,
                goal=goal,
            )

    # ------------------------------------------------------------------
    # ISOLATED DEMO WORKSPACE DISPATCH (Synthetic Examples Only!)
    # ------------------------------------------------------------------
    def _dispatch_demo_workspace_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        project: sqlite3.Row,
        task: sqlite3.Row,
        main_session_id: str,
        plan_version: int,
        goal: str,
        mode: str,
        pinned_agent_id: str | None,
        avail_list: list[str],
        scenario: str,
    ) -> None:
        # Even in Demo mode, enforce honest 0-agent and 1-agent guardrails!
        if len(avail_list) == 0:
            self._insert_blocked_dispatch_in_tx(
                conn,
                dispatch_id=dispatch_id,
                project=project,
                task=task,
                main_session_id=main_session_id,
                plan_version=plan_version,
                goal=goal,
                mode=mode,
                pinned_agent_id=pinned_agent_id,
                status="blocked",
                provenance_status="blocked",
                progress_summary="当前可用 Agent 数量为 0，已阻断（未生成任何虚拟协作完成记录）。",
                headline="无可用 Agent，任务已阻断",
                blocked_reason="可用 Agent 列表为空，系统拒绝伪造已完成协作记录。",
                step_key="no_agents_blocked",
                step_title="检查可用 Agent（当前为 0）",
                step_agent=None,
                extra_summary={"agents_invoked": [], "independent_review_passed": False},
            )
            return

        effective_scenario = self._infer_demo_scenario(goal, mode, scenario, plan_version)

        if effective_scenario == "direct_answer":
            self._run_demo_direct_answer_in_tx(
                conn,
                dispatch_id=dispatch_id,
                project=project,
                task=task,
                main_session_id=main_session_id,
                plan_version=plan_version,
                goal=goal,
                agent_id=pinned_agent_id or avail_list[0],
            )
        elif effective_scenario == "followup_notes_only":
            self._run_followup_notes_only_in_tx(
                conn,
                dispatch_id=dispatch_id,
                project=project,
                task=task,
                main_session_id=main_session_id,
                plan_version=plan_version,
                goal=goal,
            )
        elif effective_scenario == "branch_decision":
            self._run_branch_decision_in_tx(
                conn,
                dispatch_id=dispatch_id,
                project=project,
                task=task,
                main_session_id=main_session_id,
                plan_version=plan_version,
                goal=goal,
            )
        elif effective_scenario == "dissent_and_failure":
            self._run_dissent_and_failure_in_tx(
                conn,
                dispatch_id=dispatch_id,
                project=project,
                task=task,
                main_session_id=main_session_id,
                plan_version=plan_version,
                goal=goal,
            )
        else:
            # Dual-agent review pipeline: enforce >= 2 distinct agents (NO self-review!)
            distinct_agents = list(dict.fromkeys(avail_list))
            if len(distinct_agents) < 2:
                sole_agent = distinct_agents[0]
                now = utc_now_iso()
                summary = {
                    "headline": f"仅 {sole_agent} 可用，缺少独立审核方（已挂起待复核）",
                    "conclusion": f"当前仅有 {sole_agent} 处于可用状态；系统禁止同一 Agent 同时担任作者与审核者，因此不会标记为独立复算通过。",
                    "agents_invoked": [sole_agent],
                    "independent_review_passed": False,
                    "review_status": "待独立复核",
                }
                conn.execute(
                    """
                    INSERT INTO dispatches (
                        id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                        lead_agent_id, status, provenance_status, execution_status, review_status, release_status,
                        progress_summary, final_summary_json, dissent_json, unverified_json,
                        subsession_opened_count, manual_relay_count, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'auto_dispatch', ?, 'pending_independent_review', 'synthetic_demo', 'author_submitted', 'pending_independent_review', 'blocked', ?, ?, '[]', ?, 0, 0, ?, ?)
                    """,
                    (
                        dispatch_id,
                        project["id"],
                        task["id"],
                        main_session_id,
                        plan_version,
                        goal,
                        sole_agent,
                        f"仅 {sole_agent} 可用，缺少独立审核方，已挂起待复核。",
                        json.dumps(summary, ensure_ascii=False),
                        json.dumps(["缺少独立第二审核方，禁止自审通过"], ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="author_draft_only",
                    title="作者生成初版草稿",
                    step_kind="author_draft",
                    agent_profile_id=sole_agent,
                    bound_role="author",
                    output={"summary": "初稿已提交，等待独立审核方"},
                    status="completed",
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=project["id"],
                    task_id=task["id"],
                    plan_version=plan_version,
                    step_key="independent_review_blocked",
                    title="独立审核挂起：禁止同身份自审",
                    step_kind="independent_review",
                    depends_on=["author_draft_only"],
                    agent_profile_id=None,
                    bound_role="reviewer",
                    output={"error": "independent_reviewer_required"},
                    status="blocked_unavailable",
                )
                return

            inject_denom_bug = effective_scenario == "t29_wrong_denom_autofix"
            self._run_t29_dual_window_pipeline_in_tx(
                conn,
                dispatch_id=dispatch_id,
                project=project,
                task=task,
                main_session_id=main_session_id,
                plan_version=plan_version,
                goal=goal,
                inject_denom_bug=inject_denom_bug,
                avail_agents=distinct_agents,
            )

    def _infer_demo_scenario(self, goal: str, mode: str, explicit_scenario: str, plan_version: int) -> str:
        if explicit_scenario != "auto":
            return explicit_scenario
        if mode == "direct_agent":
            return "direct_answer"
        if ("只更新讲稿" in goal or "图不要动" in goal or "只改备注" in goal) and plan_version > 1:
            return "followup_notes_only"
        if "分开报告" in goal or "分支" in goal or "授权" in goal:
            return "branch_decision"
        if "分歧" in goal or "反对" in goal or "失败测试" in goal:
            return "dissent_and_failure"
        if any(k in goal for k in ("双窗", "占有数", "复核", "核对", "公式", "审图", "单管")):
            return "t29_wrong_denom_autofix"
        return "direct_answer"

    def _insert_blocked_dispatch_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        project: sqlite3.Row,
        task: sqlite3.Row,
        main_session_id: str,
        plan_version: int,
        goal: str,
        mode: str,
        pinned_agent_id: str | None,
        status: str,
        provenance_status: str,
        progress_summary: str,
        headline: str,
        blocked_reason: str,
        step_key: str,
        step_title: str,
        step_agent: str | None,
        extra_summary: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now_iso()
        summary = {
            "headline": headline,
            "blocked_reason": blocked_reason,
            **(extra_summary or {}),
        }
        existing = conn.execute("SELECT id FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
        if existing:
            self._update_dispatch_row_in_tx(
                conn,
                dispatch_id=dispatch_id,
                lead_agent_id="",
                pinned_agent_id=pinned_agent_id,
                status=status,
                provenance_status=provenance_status,
                execution_status="blocked",
                review_status="unverified",
                release_status="blocked",
                progress_summary=progress_summary,
                summary=summary,
                unverified=[blocked_reason],
            )
        else:
            conn.execute(
                """
                INSERT INTO dispatches (
                    id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                    lead_agent_id, pinned_agent_id, status, provenance_status, execution_status,
                    review_status, release_status, progress_summary, final_summary_json,
                    dissent_json, unverified_json, subsession_opened_count, manual_relay_count,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, 'blocked', 'unverified', 'blocked', ?, ?, '[]', ?, 0, 0, ?, ?)
                """,
                (
                    dispatch_id,
                    project["id"],
                    task["id"],
                    main_session_id,
                    plan_version,
                    goal,
                    mode,
                    pinned_agent_id,
                    status,
                    provenance_status,
                    progress_summary,
                    json.dumps(summary, ensure_ascii=False),
                    json.dumps([blocked_reason], ensure_ascii=False),
                    now,
                    now,
                ),
            )
        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key=step_key,
            title=step_title,
            step_kind="guard_check",
            agent_profile_id=step_agent,
            bound_role="system",
            output={"error": blocked_reason},
            status=status,
        )

    def _insert_step(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        project_id: str,
        task_id: str,
        plan_version: int,
        step_key: str,
        title: str,
        step_kind: str,
        branch_key: str = "main",
        depends_on: list[str] | None = None,
        agent_profile_id: str | None = None,
        bound_role: str = "author",
        run_id: str | None = None,
        authorized_inputs: dict[str, Any] | None = None,
        expected_deliverable: str = "",
        output: dict[str, Any] | None = None,
        status: str = "completed",
    ) -> str:
        step_id = f"stp_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO dispatch_steps (
                id, dispatch_id, project_id, task_id, plan_version, step_key, title, step_kind,
                branch_key, depends_on_json, agent_profile_id, bound_role, run_id,
                authorized_inputs_json, expected_deliverable, output_json, status, retry_count,
                idempotency_key, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                step_id,
                dispatch_id,
                project_id,
                task_id,
                plan_version,
                step_key,
                title,
                step_kind,
                branch_key,
                json.dumps(depends_on or [], ensure_ascii=False),
                agent_profile_id,
                bound_role,
                run_id,
                json.dumps(authorized_inputs or {}, ensure_ascii=False),
                expected_deliverable,
                json.dumps(output or {}, ensure_ascii=False),
                status,
                f"{task_id}:{plan_version}:{step_key}",
                now,
                now,
            ),
        )
        return step_id

    def _run_demo_direct_answer_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        project: sqlite3.Row,
        task: sqlite3.Row,
        main_session_id: str,
        plan_version: int,
        goal: str,
        agent_id: str,
    ) -> None:
        now = utc_now_iso()
        summary = {
            "headline": f"【离线演示】单 Agent 直答（{agent_id}，未拉起多余审核角色）",
            "conclusion": f"【离线示例回放 · 非实连】已由 {agent_id} 单独响应提问“{goal}”，未启动额外审稿队列。",
            "agents_invoked": [agent_id],
            "is_simulated": True,
        }
        conn.execute(
            """
            INSERT INTO dispatches (
                id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                lead_agent_id, status, provenance_status, execution_status, review_status, release_status,
                progress_summary, final_summary_json, dissent_json, unverified_json,
                subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'direct_agent', ?, 'completed', 'synthetic_demo', 'completed', 'not_applicable', 'not_requested', ?, ?, '[]', '["离线回放答复，非真实在线模型返回"]', 0, 0, ?, ?)
            """,
            (
                dispatch_id,
                project["id"],
                task["id"],
                main_session_id,
                plan_version,
                goal,
                agent_id,
                f"【离线示例】已由 {agent_id} 单人直答。",
                json.dumps(summary, ensure_ascii=False),
                now,
                now,
            ),
        )
        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="direct_answer",
            title=f"离线演示单人直答：{agent_id}",
            step_kind="direct_answer",
            agent_profile_id=agent_id,
            bound_role="author",
            output={"answer": summary["conclusion"], "is_simulated": True},
            status="completed",
        )

    def _run_t29_dual_window_pipeline_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        project: sqlite3.Row,
        task: sqlite3.Row,
        main_session_id: str,
        plan_version: int,
        goal: str,
        inject_denom_bug: bool,
        avail_agents: list[str],
    ) -> None:
        """T29 Demo Path: strictly inside isolated Demo Workspace with 2 distinct agents."""
        now = utc_now_iso()
        author_id = "antigravity" if "antigravity" in avail_agents else avail_agents[0]
        reviewer_id = "codex" if ("codex" in avail_agents and author_id != "codex") else next(a for a in avail_agents if a != author_id)
        assert author_id != reviewer_id

        counts_path = SYNTHETIC_DIR / "evidence" / "counts_v1.json"
        counts_doc = json.loads(counts_path.read_text(encoding="utf-8"))
        counts_sha = sha256_file(counts_path)

        step1_run = f"run_cnt_{uuid.uuid4().hex[:8]}"
        step2_run = f"run_auth1_{uuid.uuid4().hex[:8]}"
        step3_run = f"run_rev1_{uuid.uuid4().hex[:8]}"
        step4_run = f"run_auth2_{uuid.uuid4().hex[:8]}"
        step5_run = f"run_rev2_{uuid.uuid4().hex[:8]}"

        buggy_check = recompute_dual_window_occupancy(
            counts_doc,
            pointer="/example_1",
            reported={"n_on_total": 2500, "n_off_total": 2500, "p0_on": 0.688, "p0_off": 0.76},
            expected=0.09953,
            atol=5e-6,
            evidence_ref="counts_v1#/example_1",
        )
        fixed_check = recompute_dual_window_occupancy(
            counts_doc,
            pointer="/example_1",
            reported={"n_on_total": 2000, "n_off_total": 2000, "p0_on": 0.86, "p0_off": 0.95},
            expected=0.09953,
            atol=5e-6,
            evidence_ref="counts_v1#/example_1",
        )

        correction_trace = (
            f"第 1 轮审核拦截：{buggy_check.summary} → 自动退回作者修订分母为 2000 → 第 2 轮独立复算通过（μ_corr = {fixed_check.computed_value:.6f}，偏差 {fixed_check.diff_value:.2e} ≤ 5.0e-6）。"
            if inject_denom_bug
            else f"独立复算一次通过（μ_corr = {fixed_check.computed_value:.6f}，分母 2000 与两窗概率一致）。"
        )

        # Calm factual headline — NO unverified guarantee like "可直接用于组会汇报" (Codex Review §4!)
        final_summary = {
            "headline": "双窗背景校正复算已通过（合成演示点估计）",
            "conclusion": "在统一阈值 Q_th = 0.25 p.e.、同批 2000 次配对触发合成样本下，观测窗与参考窗零计数概率分别为 P₀^on = 0.860（1720/2000）与 P₀^off = 0.950（1900/2000），背景校正后平均占有数 μ_corr = 0.09953。",
            "formula_tex": r"\mu_{\mathrm{corr}}=-\ln(P_0^{\mathrm{on}}/P_0^{\mathrm{off}})",
            "correction_trace": correction_trace,
            "evidence_sha256": counts_sha,
            "evidence_links": [
                {"label": "B0 · 双窗校正图 (rev_b0_v1)", "artifact_id": "B0", "revision_id": "rev_b0_v1"},
                {"label": "counts_v1#/example_1 (N_trig=2000)", "evidence_ref": "counts_v1#/example_1"},
            ],
            "limitations": ["仅验证当前合成样本点估计，不包含系统误差或总体探测效率；用于正式汇报前需核对适用范围。"],
            "unverified_gaps": ["阈值漂移系统误差与总体量子效率（未核实）"],
            "review_status": "独立复算已通过",
            "agents_invoked": [author_id, reviewer_id],
        }

        conn.execute(
            """
            INSERT INTO dispatches (
                id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                lead_agent_id, status, provenance_status, execution_status, review_status, release_status,
                progress_summary, final_summary_json, dissent_json, unverified_json,
                subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'auto_dispatch', ?, 'completed', 'synthetic_demo', 'completed', 'independent_review_passed', 'pending_human_release', ?, ?, '[]', ?, 0, 0, ?, ?)
            """,
            (
                dispatch_id,
                project["id"],
                task["id"],
                main_session_id,
                plan_version,
                goal,
                author_id,
                "已完成分派、错分母自动修订与独立复算"
                if inject_denom_bug
                else "已核对计数并完成独立复算",
                json.dumps(final_summary, ensure_ascii=False),
                json.dumps(final_summary["unverified_gaps"], ensure_ascii=False),
                now,
                now,
            ),
        )

        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="inspect_counts",
            title="独立读取 counts_v1 双窗配对计数",
            step_kind="inspect_counts",
            agent_profile_id=reviewer_id,
            bound_role="reviewer",
            run_id=step1_run,
            authorized_inputs={"evidence": "counts_v1#/example_1", "evidence_sha256": counts_sha},
            expected_deliverable="双窗原始计数与触发配对校验",
            output={"n_triggers": 2000, "n_on_below": 1720, "n_off_below": 1900, "paired": True},
            status="completed",
        )
        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="author_draft_v1",
            title="作者生成初版公式与汇报口径",
            step_kind="author_draft",
            depends_on=["inspect_counts"],
            agent_profile_id=author_id,
            bound_role="author",
            run_id=step2_run,
            expected_deliverable="初版结论、公式与分母报告",
            output={
                "reported_denominators": 2500 if inject_denom_bug else 2000,
                "p0_on": 0.688 if inject_denom_bug else 0.86,
                "p0_off": 0.76 if inject_denom_bug else 0.95,
            },
            status="completed",
        )
        if inject_denom_bug:
            self._insert_step(
                conn,
                dispatch_id=dispatch_id,
                project_id=project["id"],
                task_id=task["id"],
                plan_version=plan_version,
                step_key="independent_review_r1",
                title="审核独立复算（不预见目标值）— 拦截错误分母",
                step_kind="independent_review",
                branch_key="revision_loop",
                depends_on=["author_draft_v1"],
                agent_profile_id=reviewer_id,
                bound_role="reviewer",
                run_id=step3_run,
                expected_deliverable="独立复算报告",
                output={"passed": False, "failures": buggy_check.failures, "summary": buggy_check.summary},
                status="rejected_revision",
            )
            self._insert_step(
                conn,
                dispatch_id=dispatch_id,
                project_id=project["id"],
                task_id=task["id"],
                plan_version=plan_version,
                step_key="auto_revision_v2",
                title="自动退回作者修订分母口径",
                step_kind="author_revision",
                branch_key="revision_loop",
                depends_on=["independent_review_r1"],
                agent_profile_id=author_id,
                bound_role="author",
                run_id=step4_run,
                expected_deliverable="修正后分母 2000 与概率 0.860 / 0.950",
                output={"reported_denominators": 2000, "p0_on": 0.86, "p0_off": 0.95},
                status="completed",
            )
        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="independent_re_review",
            title="审核独立复算复核 — 通过",
            step_kind="re_review",
            depends_on=["auto_revision_v2" if inject_denom_bug else "author_draft_v1"],
            agent_profile_id=reviewer_id,
            bound_role="reviewer",
            run_id=step5_run,
            expected_deliverable="最终复算核验结论",
            output={
                "passed": fixed_check.passed,
                "computed_value": fixed_check.computed_value,
                "diff_value": fixed_check.diff_value,
                "summary": fixed_check.summary,
            },
            status="completed",
        )
        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="synthesize_delivery",
            title="主对话汇总交付",
            step_kind="synthesize",
            depends_on=["independent_re_review"],
            agent_profile_id=author_id,
            bound_role="lead",
            expected_deliverable="结论、公式、依据与边界",
            output={"delivered": True},
            status="completed",
        )

        append_event(
            conn,
            task["id"],
            "completed",
            {
                "dispatch_id": dispatch_id,
                "plan_version": plan_version,
                "headline": final_summary["headline"],
                "correction_trace": correction_trace,
            },
            role="lead",
        )

    def _run_branch_decision_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        project: sqlite3.Row,
        task: sqlite3.Row,
        main_session_id: str,
        plan_version: int,
        goal: str,
    ) -> None:
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO dispatches (
                id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                lead_agent_id, status, provenance_status, execution_status, review_status, release_status,
                progress_summary, final_summary_json, dissent_json, unverified_json,
                subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'auto_dispatch', 'antigravity', 'awaiting_decision', 'synthetic_demo', 'partial_completed', 'awaiting_human_ruling', 'not_requested', ?, '{}', '[]', '["等待用户确认两批触发是否分开报告"]', 0, 0, ?, ?)
            """,
            (
                dispatch_id,
                project["id"],
                task["id"],
                main_session_id,
                plan_version,
                goal,
                "独立核验分支已完成；报告口径分支等待你的决定。",
                now,
                now,
            ),
        )
        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="branch_counts_verify",
            title="独立分支：核对计数表摘要与配对触发",
            step_kind="inspect_counts",
            branch_key="independent_counts",
            agent_profile_id="codex",
            bound_role="reviewer",
            output={"paired": True, "n_triggers": 2000, "note": "独立分支不受另一分支等待审批影响，已完成。"},
            status="completed",
        )
        blocked_step_id = self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="branch_trigger_split_ruling",
            title="口径分支：两批触发选择条件不同，等待裁决是否分开报告",
            step_kind="independent_review",
            branch_key="reporting_policy",
            agent_profile_id="codex",
            bound_role="reviewer",
            output={"waiting": True},
            status="awaiting_approval",
        )
        req_id = f"apr_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO approvals (
                id, project_id, task_id, dispatch_id, step_id, session_id,
                category, requestor_role, requestor_agent_id, title, summary,
                target_snapshot_id, working_dir, action_detail_json, affected_files_json,
                outbound_target, expected_side_effects, evidence_context_json, options_json,
                status, decision_history_json, version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'scientific_ruling', 'reviewer', 'codex', ?, ?, ?, ?, ?, '[]', 'none', ?, ?, ?, 'pending', '[]', 1, ?)
            """,
            (
                req_id,
                project["id"],
                task["id"],
                dispatch_id,
                blocked_step_id,
                main_session_id,
                "两批触发的选择条件不同，是否分开报告？",
                "批次 A 采用全部触发（2000），批次 B 过滤了高暗噪段；合并报告可能稀释统计对比。",
                task["review_snapshot_id"],
                project["authorized_root"],
                json.dumps({"branch": "reporting_policy", "step_id": blocked_step_id}, ensure_ascii=False),
                "决定后仅继续报告口径分支，已完成的独立计数分支不受影响。",
                json.dumps(
                    {
                        "option_a": "分开报告（保留两批独立分母与不确定度）",
                        "option_b": "退回补证（要求作者核查批次 B 过滤比例）",
                        "common_facts": ["两批均使用统一阈值 0.25 p.e."],
                    },
                    ensure_ascii=False,
                ),
                json.dumps(["split_report", "request_more_evidence", "defer"]),
                now,
            ),
        )
        record_dispatch_telemetry(
            conn,
            dispatch_id,
            task["id"],
            "human_decision_required",
            session_id=main_session_id,
            actor="codex",
            detail=f"approval:{req_id}:scientific_ruling",
        )
        append_inbox_event(
            conn,
            project["id"],
            "approval_created",
            "需要决定：两批触发的选择条件不同，是否分开报告？",
            task_id=task["id"],
            approval_id=req_id,
        )

    def _run_followup_notes_only_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        project: sqlite3.Row,
        task: sqlite3.Row,
        main_session_id: str,
        plan_version: int,
        goal: str,
    ) -> None:
        now = utc_now_iso()
        summary = {
            "headline": "已仅更新组会讲稿备注（沿用原图版本，未重绘任何图件）",
            "conclusion": "已根据既有已核验结论（μ_corr = 0.09953）更新组会口头讲稿与限制说明；B0 / N1 / N2 原图版本与摘要保持零改动。",
            "touched_scope": ["meeting_notes_only"],
            "untouched_artifacts": ["N1", "N2", "B0"],
            "limitations": ["仅更新文字讲稿，未重新运行绘图脚本。"],
            "review_status": "沿用已核验图件版本",
        }
        conn.execute(
            """
            INSERT INTO dispatches (
                id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                lead_agent_id, status, provenance_status, execution_status, review_status, release_status,
                progress_summary, final_summary_json, dissent_json, unverified_json,
                subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'auto_dispatch', 'antigravity', 'completed', 'synthetic_demo', 'completed', 'reused_verified_artifacts', 'not_requested', ?, ?, '[]', '[]', 0, 0, ?, ?)
            """,
            (
                dispatch_id,
                project["id"],
                task["id"],
                main_session_id,
                plan_version,
                goal,
                "已仅派发讲稿更新步骤，原图与其他项目保持不变。",
                json.dumps(summary, ensure_ascii=False),
                now,
                now,
            ),
        )
        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="update_meeting_notes_only",
            title="仅更新组会讲稿备注（锁定原图版本不动）",
            step_kind="update_notes",
            agent_profile_id="antigravity",
            bound_role="author",
            authorized_inputs={"locked_artifacts": ["N1", "N2", "B0"]},
            expected_deliverable="更新后的组会讲稿备注",
            output={"figures_modified": False, "notes_updated": True},
            status="completed",
        )

    def _run_dissent_and_failure_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        dispatch_id: str,
        project: sqlite3.Row,
        task: sqlite3.Row,
        main_session_id: str,
        plan_version: int,
        goal: str,
    ) -> None:
        now = utc_now_iso()
        dissent = [
            {
                "agent_id": "codex",
                "role": "reviewer",
                "summary": "反对直接采纳当前系统误差估计：参考窗独立性假设尚缺时间窗滑移检验。",
            }
        ]
        unverified = [
            "独立复算未完成：子任务 step_sys_err_check 执行失败（缺少系统误差输入表）",
            "存在审核者明确反对意见，禁止标记为自动通过",
        ]
        summary = {
            "headline": "存在未解决分歧与失败子任务（未通过，待你裁决或退回补证）",
            "conclusion": "当前仅完成点估计初检，但系统误差子任务失败且审核方保留反对意见，结果不可标记为通过。",
            "review_status": "未通过 · 存在分歧",
            "fake_pass_blocked": True,
        }
        conn.execute(
            """
            INSERT INTO dispatches (
                id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                lead_agent_id, status, provenance_status, execution_status, review_status, release_status,
                progress_summary, final_summary_json, dissent_json, unverified_json,
                subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'auto_dispatch', 'antigravity', 'awaiting_decision', 'synthetic_demo', 'failed_partial', 'dissent_unresolved', 'blocked', ?, ?, ?, ?, 0, 0, ?, ?)
            """,
            (
                dispatch_id,
                project["id"],
                task["id"],
                main_session_id,
                plan_version,
                goal,
                "存在审核反对意见且系统误差复算子任务失败，等待你退回补证或人工裁决。",
                json.dumps(summary, ensure_ascii=False),
                json.dumps(dissent, ensure_ascii=False),
                json.dumps(unverified, ensure_ascii=False),
                now,
                now,
            ),
        )
        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="reviewer_dissent",
            title="审核方提出反对意见（参考窗假设待补证）",
            step_kind="independent_review",
            branch_key="dissent_review",
            agent_profile_id="codex",
            bound_role="reviewer",
            output={"dissent": dissent[0]["summary"]},
            status="rejected_revision",
        )
        self._insert_step(
            conn,
            dispatch_id=dispatch_id,
            project_id=project["id"],
            task_id=task["id"],
            plan_version=plan_version,
            step_key="sys_err_recompute_failed",
            title="系统误差独立复算子任务失败（缺输入表）",
            step_kind="independent_review",
            branch_key="sys_err_recompute",
            agent_profile_id="codex",
            bound_role="reviewer",
            output={"error": "missing_evidence: systematic uncertainty table not found"},
            status="failed",
        )

    def cancel_dispatch(self, task_id: str, dispatch_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        terminated_runs = cancel_active_dispatch_processes(dispatch_id)
        with self.db.transaction() as conn:
            d = conn.execute(
                "SELECT * FROM dispatches WHERE id = ? AND task_id = ?", (dispatch_id, task_id)
            ).fetchone()
            if not d:
                raise ActionError(404, f"派发记录不存在: {dispatch_id}")

            conn.execute(
                "UPDATE dispatches SET status = 'cancelled', execution_status = 'cancelled', review_status = 'unverified', release_status = 'blocked', progress_summary = '已取消派发并拦截后续迟到结果', updated_at = ? WHERE id = ?",
                (now, dispatch_id),
            )
            conn.execute(
                "UPDATE dispatch_steps SET status = 'cancelled', updated_at = ? WHERE dispatch_id = ? AND status IN ('queued', 'running', 'awaiting_approval', 'awaiting_decision')",
                (now, dispatch_id),
            )
            # Mark any running agent_runs for this dispatch's author/reviewer sessions as cancelled
            conn.execute(
                """
                UPDATE agent_runs
                SET status = 'cancelled', cancelled_at = COALESCE(cancelled_at, ?), ended_at = COALESCE(ended_at, ?)
                WHERE task_id = ? AND status = 'running'
                  AND (session_id LIKE ? OR session_id LIKE ? OR id IN (SELECT run_id FROM dispatch_steps WHERE dispatch_id = ? AND run_id IS NOT NULL))
                """,
                (now, now, task_id, f"sess_author_{dispatch_id}", f"sess_reviewer_{dispatch_id}", dispatch_id),
            )
            conn.execute(
                "UPDATE approvals SET status = 'expired' WHERE dispatch_id = ? AND status IN ('pending', 'deferred')",
                (dispatch_id,),
            )
            append_event(
                conn,
                task_id,
                "completed",
                {"action": "dispatch_cancelled", "dispatch_id": dispatch_id, "terminated_runs": terminated_runs},
                role="human",
            )
            return {
                "ok": True,
                "dispatch_id": dispatch_id,
                "status": "cancelled",
                "terminated_runs": terminated_runs,
            }

    def accept_step_result(self, dispatch_id: str, step_key: str, output: dict[str, Any]) -> dict[str, Any]:
        with self.db.transaction() as conn:
            d = conn.execute("SELECT * FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
            if not d:
                raise ActionError(404, f"派发记录不存在: {dispatch_id}")
            if d["status"] == "cancelled":
                append_event(
                    conn,
                    d["task_id"],
                    "error",
                    {"code": "late_dispatch_result_ignored", "dispatch_id": dispatch_id, "step_key": step_key},
                )
                raise ActionError(409, "主任务派发已取消，已拒绝接收过期迟到结果。", code="late_result_rejected")

            latest = conn.execute(
                "SELECT MAX(plan_version) AS mv FROM dispatches WHERE task_id = ?", (d["task_id"],)
            ).fetchone()["mv"]
            if int(d["plan_version"]) < int(latest):
                raise ActionError(409, "旧计划版本的迟到结果不得覆盖新版本。", code="stale_plan_version")

            conn.execute(
                "UPDATE dispatch_steps SET output_json = ?, status = 'completed', updated_at = ? WHERE dispatch_id = ? AND step_key = ?",
                (json.dumps(output, ensure_ascii=False), utc_now_iso(), dispatch_id, step_key),
            )
            return {"ok": True, "dispatch_id": dispatch_id, "step_key": step_key}

    def _store_idempotency(
        self, conn: sqlite3.Connection, req_key: str, task_id: str, resp: dict[str, Any]
    ) -> None:
        conn.execute(
            """
            INSERT OR IGNORE INTO idempotency_keys (request_id, task_id, action_type, response_status, response_json, created_at)
            VALUES (?, ?, 'dispatch', 200, ?, ?)
            """,
            (req_key, task_id, json.dumps(resp, ensure_ascii=False), utc_now_iso()),
        )
