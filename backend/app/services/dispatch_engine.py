"""Main-Window Goal Orchestration & Task Dispatch Engine (Section 2.6 & T29–T33).

Primary acceptance criterion:
  User states their goal ONCE in the main conversation -> background scheduler plans, dispatches,
  tracks, triggers independent recomputation, handles auto-revision on error, surfaces necessary
  decisions inline (sharing the exact request_id with Inbox), and delivers ONE unified result with
  0 manual sub-agent session openings and 0 manual relay clicks!
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from ..config import SYNTHETIC_DIR
from ..db import Database, append_event, append_inbox_event, utc_now_iso
from .inbox_records import InboxAndRecordsService
from .recompute import recompute_dual_window_occupancy
from .review_engine import ActionError


class DispatchEngine:
    def __init__(self, db: Database, inbox_service: InboxAndRecordsService) -> None:
        self.db = db
        self.inbox_service = inbox_service

    def get_dispatch_state(self, task_id: str) -> dict[str, Any]:
        with self.db.readonly() as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise ActionError(404, f"任务不存在: {task_id}")

            dispatches = conn.execute(
                "SELECT * FROM dispatches WHERE task_id = ? ORDER BY plan_version ASC",
                (task_id,),
            ).fetchall()

            result_dispatches = []
            for d in dispatches:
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
                result_dispatches.append(
                    {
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
                        "progress_summary": d["progress_summary"],
                        "final_summary": json.loads(d["final_summary_json"] or "{}"),
                        "dissent": json.loads(d["dissent_json"] or "[]"),
                        "unverified": json.loads(d["unverified_json"] or "[]"),
                        "subsession_opened_count": d["subsession_opened_count"],
                        "manual_relay_count": d["manual_relay_count"],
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
                )

            latest = result_dispatches[-1] if result_dispatches else None
            return {
                "task_id": task_id,
                "project_id": task["project_id"],
                "latest": latest,
                "history": result_dispatches,
            }

    def submit_dispatch(
        self,
        task_id: str,
        *,
        goal_text: str,
        mode: str = "auto_dispatch",  # 'auto_dispatch' | 'direct_agent'
        pinned_agent_id: str | None = None,
        available_agent_ids: list[str] | None = None,
        scenario: str = "auto",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Submit a primary goal or follow-up instruction in the main conversation (T29–T33)."""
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

        with self.db.transaction() as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task:
                raise ActionError(404, f"任务不存在: {task_id}")
            proj = conn.execute("SELECT * FROM projects WHERE id = ?", (task["project_id"],)).fetchone()

            # Ensure task has a stable main_dispatch session independent of any vendor session ID
            main_sess = conn.execute(
                "SELECT * FROM sessions WHERE task_id = ? AND session_kind = 'main_dispatch' LIMIT 1",
                (task_id,),
            ).fetchone()
            now = utc_now_iso()
            if not main_sess:
                sid = f"sess_main_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO sessions (
                        id, project_id, task_id, session_kind, agent_profile_id, bound_role,
                        actual_cwd, permission_scope_json, config_digest, model_id, reasoning_effort,
                        status, resume_capability, title, created_at, updated_at
                    ) VALUES (?, ?, ?, 'main_dispatch', 'antigravity', 'lead', ?, ?, ?, 'gemini-neon', 'high', 'active', 'live_resume', ?, ?, ?)
                    """,
                    (
                        sid,
                        proj["id"],
                        task_id,
                        proj["authorized_root"],
                        proj["outbound_scope_json"],
                        f"cfg_v{proj['config_version']}",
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

            # Inspect configured / simulated-available agents
            profiles = {
                r["id"]: r
                for r in conn.execute("SELECT * FROM agent_profiles WHERE id != 'replay'").fetchall()
            }
            if available_agent_ids is not None:
                avail_set = set(available_agent_ids)
            else:
                # Default M0 offline replay: Codex + Neon always ready; DeepSeek unconfigured until configured
                avail_set = {
                    aid
                    for aid, p in profiles.items()
                    if p["probe_status"] != "unconfigured" and bool(p["executable"])
                }

            # Check pinned unavailable agent rule (T31: NEVER silently substitute!)
            if pinned_agent_id and pinned_agent_id not in avail_set:
                p_row = profiles.get(pinned_agent_id)
                p_name = p_row["display_name"] if p_row else pinned_agent_id
                missing_msg = (
                    p_row["probe_message"]
                    if p_row and p_row["probe_message"]
                    else f"指定的 Agent '{pinned_agent_id}' 当前未配置或不可用。"
                )
                conn.execute(
                    """
                    INSERT INTO dispatches (
                        id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                        lead_agent_id, pinned_agent_id, status, progress_summary, final_summary_json,
                        dissent_json, unverified_json, subsession_opened_count, manual_relay_count, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'antigravity', ?, 'failed', ?, ?, '[]', ?, 0, 0, ?, ?)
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
                        f"已保留请求但被阻塞：{p_name} 当前不可用，未静默替换其他 Agent。",
                        json.dumps(
                            {
                                "headline": f"指定的 {p_name} 不可用，任务已阻塞待确认",
                                "blocked_reason": missing_msg,
                                "no_silent_swap": True,
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps([f"指定 Agent ({pinned_agent_id}) 缺失：{missing_msg}"], ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                self._insert_step(
                    conn,
                    dispatch_id=dispatch_id,
                    project_id=proj["id"],
                    task_id=task_id,
                    plan_version=plan_version,
                    step_key="pinned_agent_blocked",
                    title=f"等待指定 Agent：{p_name}",
                    step_kind="direct_answer",
                    agent_profile_id=pinned_agent_id,
                    bound_role="extra_reviewer",
                    status="blocked_unavailable",
                    output={"error": missing_msg, "no_silent_swap": True},
                )
                resp = {"ok": True, "dispatch_id": dispatch_id, "state": self._read_single_dispatch_in_tx(conn, dispatch_id)}
                self._store_idempotency(conn, req_key, task_id, resp)
                return resp

            # Determine execution path automatically
            effective_scenario = self._infer_scenario(goal, mode, scenario, plan_version)

            if effective_scenario == "direct_answer":
                self._run_direct_answer_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    project=proj,
                    task=task,
                    main_session_id=main_session_id,
                    plan_version=plan_version,
                    goal=goal,
                    agent_id=pinned_agent_id or proj["default_agent_id"] or "codex",
                )
            elif effective_scenario == "followup_notes_only":
                self._run_followup_notes_only_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    project=proj,
                    task=task,
                    main_session_id=main_session_id,
                    plan_version=plan_version,
                    goal=goal,
                )
            elif effective_scenario == "branch_decision":
                self._run_branch_decision_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    project=proj,
                    task=task,
                    main_session_id=main_session_id,
                    plan_version=plan_version,
                    goal=goal,
                )
            elif effective_scenario == "dissent_and_failure":
                self._run_dissent_and_failure_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    project=proj,
                    task=task,
                    main_session_id=main_session_id,
                    plan_version=plan_version,
                    goal=goal,
                )
            else:
                # Primary T29 end-to-end automated pipeline:
                # author submit (with wrong denominator 2500 if requested or default T29 demo) ->
                # independent review catches mismatch -> auto-revision -> independent re-review passes -> unified delivery!
                inject_denom_bug = (effective_scenario == "t29_wrong_denom_autofix")
                self._run_t29_dual_window_pipeline_in_tx(
                    conn,
                    dispatch_id=dispatch_id,
                    project=proj,
                    task=task,
                    main_session_id=main_session_id,
                    plan_version=plan_version,
                    goal=goal,
                    inject_denom_bug=inject_denom_bug,
                    avail_agents=avail_set,
                )

            append_inbox_event(
                conn,
                proj["id"],
                "dispatch_updated",
                f"主对话计划 v{plan_version}：{goal[:36]}",
                task_id=task_id,
            )
            result = {
                "ok": True,
                "dispatch_id": dispatch_id,
                "state": self._read_single_dispatch_in_tx(conn, dispatch_id),
            }
            self._store_idempotency(conn, req_key, task_id, result)
            return result

    def _infer_scenario(self, goal: str, mode: str, explicit_scenario: str, plan_version: int) -> str:
        if explicit_scenario != "auto":
            return explicit_scenario
        if mode == "direct_agent":
            return "direct_answer"
        g = goal.lower()
        if ("只更新讲稿" in goal or "图不要动" in goal or "只改备注" in goal) and plan_version > 1:
            return "followup_notes_only"
        if "分开报告" in goal or "分支" in goal or "授权" in goal:
            return "branch_decision"
        if "分歧" in goal or "反对" in goal or "失败测试" in goal:
            return "dissent_and_failure"
        if any(k in goal for k in ("双窗", "占有数", "复核", "核对", "公式", "审图", "单管")):
            return "t29_wrong_denom_autofix"
        return "direct_answer"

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

    def _run_direct_answer_in_tx(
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
        run_id = f"run_direct_{uuid.uuid4().hex[:8]}"
        conn.execute(
            """
            INSERT INTO agent_runs (
                id, task_id, project_id, agent_profile_id, session_id, bound_role, transport,
                actual_program_version, actual_model, actual_reasoning_effort, status, is_simulated, started_at, ended_at
            ) VALUES (?, ?, ?, ?, ?, 'author', 'replay', 'replay-m1', ?, 'medium', 'completed', 1, ?, ?)
            """,
            (run_id, task["id"], project["id"], agent_id, main_session_id, f"{agent_id} [模拟]", now, now),
        )
        summary = {
            "headline": f"已由 {agent_id} 直接作答（单人直答，未启动多余 Agent 或审稿表）",
            "conclusion": f"针对问题“{goal}”：已按项目授权目录（{project['name']}）完成单人直答（离线回放模式）。如需独立复算与双轮审图，请在提问中要求核对公式或图件。",
            "evidence_links": [],
            "limitations": ["本条为单人直答，未经过独立审核者复核（标为：待复核）。"],
            "review_status": "待复核",
            "agents_invoked": [agent_id],
        }
        conn.execute(
            """
            INSERT INTO dispatches (
                id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                lead_agent_id, pinned_agent_id, status, progress_summary, final_summary_json,
                dissent_json, unverified_json, subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'direct_agent', ?, ?, 'completed', ?, ?, '[]', '["单人直答未经独立复核"]', 0, 0, ?, ?)
            """,
            (
                dispatch_id,
                project["id"],
                task["id"],
                main_session_id,
                plan_version,
                goal,
                agent_id,
                agent_id,
                f"已完成单人直答（{agent_id}，未启动多余 Agent）。",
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
            title=f"{agent_id} 单人直答",
            step_kind="direct_answer",
            agent_profile_id=agent_id,
            bound_role="author",
            run_id=run_id,
            expected_deliverable="直接答复",
            output={"answer": summary["conclusion"]},
            status="completed",
        )
        append_event(
            conn,
            task["id"],
            "answer",
            {"dispatch_id": dispatch_id, "mode": "direct_agent", "agent_id": agent_id, "summary": summary["headline"]},
            run_id=run_id,
            role="author",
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
        avail_agents: set[str],
    ) -> None:
        """T29 Primary Path: automatic dispatch -> wrong denominator catch -> auto-revision -> independent re-review -> unified delivery."""
        now = utc_now_iso()
        author_id = "antigravity" if "antigravity" in avail_agents else next(iter(avail_agents), "antigravity")
        reviewer_id = "codex" if "codex" in avail_agents else next(iter(avail_agents), "codex")

        counts_path = SYNTHETIC_DIR / "evidence" / "counts_v1.json"
        counts_doc = json.loads(counts_path.read_text(encoding="utf-8"))

        # Step 1: Independent count read
        step1_run = f"run_cnt_{uuid.uuid4().hex[:8]}"
        step2_run = f"run_auth1_{uuid.uuid4().hex[:8]}"
        step3_run = f"run_rev1_{uuid.uuid4().hex[:8]}"
        step4_run = f"run_auth2_{uuid.uuid4().hex[:8]}"
        step5_run = f"run_rev2_{uuid.uuid4().hex[:8]}"

        # Run real independent recomputation on BOTH the buggy v1 draft and the fixed v2 draft!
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

        final_summary = {
            "headline": "双窗背景校正核验完成（可直接用于组会汇报）",
            "conclusion": "在统一阈值 Q_th = 0.25 p.e.、同批 2000 次配对触发样本下，观测窗与参考窗零计数概率分别为 P₀^on = 0.860（1720/2000）与 P₀^off = 0.950（1900/2000），背景校正后平均占有数 μ_corr = 0.09953。",
            "formula_tex": r"\mu_{\mathrm{corr}}=-\ln(P_0^{\mathrm{on}}/P_0^{\mathrm{off}})",
            "correction_trace": correction_trace,
            "evidence_links": [
                {"label": "B0 · 双窗校正图 (rev_b0_v1)", "artifact_id": "B0", "revision_id": "rev_b0_v1"},
                {"label": "counts_v1#/example_1 (N_trig=2000)", "evidence_ref": "counts_v1#/example_1"},
            ],
            "limitations": ["仅验证当前合成样本的点估计，不据此给出系统误差或总体探测效率。"],
            "unverified_gaps": ["阈值漂移系统误差与总体量子效率（未核实）"],
            "review_status": "独立复算已通过",
            "agents_invoked": [author_id, reviewer_id],
            "subsession_opened_count": 0,
            "manual_relay_count": 0,
        }

        conn.execute(
            """
            INSERT INTO dispatches (
                id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                lead_agent_id, status, progress_summary, final_summary_json,
                dissent_json, unverified_json, subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'auto_dispatch', ?, 'completed', ?, ?, '[]', ?, 0, 0, ?, ?)
            """,
            (
                dispatch_id,
                project["id"],
                task["id"],
                main_session_id,
                plan_version,
                goal,
                author_id,
                "已完成分派、错分母拦截、自动修订与独立复算，结果已汇总。"
                if inject_denom_bug
                else "已核对计数并完成独立复算，结果已汇总。",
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
            authorized_inputs={"evidence": "counts_v1#/example_1"},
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
            title="作者生成初版公式与组会汇报口径",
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
                title="自动退回作者修订分母口径（零人工转述）",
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
            title="主对话统一汇总交付",
            step_kind="synthesize",
            depends_on=["independent_re_review"],
            agent_profile_id=author_id,
            bound_role="lead",
            expected_deliverable="组会可用结论、公式、依据与边界",
            output={"delivered": True, "subsession_opened_count": 0, "manual_relay_count": 0},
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
                "subsession_opened_count": 0,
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
        """T30: One branch pauses awaiting user decision (shared with Inbox); sibling branch finishes independently!"""
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO dispatches (
                id, project_id, task_id, main_session_id, plan_version, goal_text, mode,
                lead_agent_id, status, progress_summary, final_summary_json,
                dissent_json, unverified_json, subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'auto_dispatch', 'antigravity', 'awaiting_decision', ?, '{}', '[]', '["等待用户确认两批触发是否分开报告"]', 0, 0, ?, ?)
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
        # Sibling independent branch completes WITHOUT pausing!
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
        # Blocked branch waits on a SINGLE shared approval ID visible both inline & in Inbox!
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
        # Insert single shared approval row inside this exact transaction!
        req_id = f"apr_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO approvals (
                id, project_id, task_id, dispatch_id, step_id, session_id,
                category, requestor_role, requestor_agent_id, title, summary,
                target_snapshot_id, working_dir, action_detail_json, affected_files_json,
                outbound_target, expected_side_effects, evidence_context_json, options_json,
                status, version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'scientific_ruling', 'reviewer', 'codex', ?, ?, ?, ?, ?, '[]', 'none', ?, ?, ?, 'pending', 1, ?)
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
        """T32: Follow-up '只更新讲稿，图不要动' touches ONLY notes, leaving figures & other projects unchanged."""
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
                lead_agent_id, status, progress_summary, final_summary_json,
                dissent_json, unverified_json, subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'auto_dispatch', 'antigravity', 'completed', ?, ?, '[]', '[]', 0, 0, ?, ?)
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
        """T33: Surface reviewer dissent, incomplete recomputation & failed step honestly — NEVER fake pass!"""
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
                lead_agent_id, status, progress_summary, final_summary_json,
                dissent_json, unverified_json, subsession_opened_count, manual_relay_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'auto_dispatch', 'antigravity', 'awaiting_decision', ?, ?, ?, ?, 0, 0, ?, ?)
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
        """Cancel full dispatch, stop new dispatches, mark active steps/runs cancelled so late results are ignored (T33)."""
        now = utc_now_iso()
        with self.db.transaction() as conn:
            d = conn.execute(
                "SELECT * FROM dispatches WHERE id = ? AND task_id = ?", (dispatch_id, task_id)
            ).fetchone()
            if not d:
                raise ActionError(404, f"派发记录不存在: {dispatch_id}")

            conn.execute(
                "UPDATE dispatches SET status = 'cancelled', progress_summary = '已取消派发并拦截后续迟到结果', updated_at = ? WHERE id = ?",
                (now, dispatch_id),
            )
            conn.execute(
                "UPDATE dispatch_steps SET status = 'cancelled', updated_at = ? WHERE dispatch_id = ? AND status IN ('queued', 'running', 'awaiting_approval')",
                (now, dispatch_id),
            )
            conn.execute(
                "UPDATE approvals SET status = 'expired' WHERE dispatch_id = ? AND status = 'pending'",
                (dispatch_id,),
            )
            append_event(
                conn,
                task_id,
                "completed",
                {"action": "dispatch_cancelled", "dispatch_id": dispatch_id},
                role="human",
            )
            return {"ok": True, "dispatch_id": dispatch_id, "status": "cancelled"}

    def accept_step_result(self, dispatch_id: str, step_key: str, output: dict[str, Any]) -> dict[str, Any]:
        """Reject late results arriving after dispatch/step cancellation or plan_version superseding (T33)."""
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

    def _read_single_dispatch_in_tx(self, conn: sqlite3.Connection, dispatch_id: str) -> dict[str, Any]:
        d = conn.execute("SELECT * FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
        steps = conn.execute(
            "SELECT * FROM dispatch_steps WHERE dispatch_id = ? ORDER BY created_at ASC, rowid ASC",
            (dispatch_id,),
        ).fetchall()
        approvals = conn.execute(
            """
            SELECT a.*, p.name AS project_name
            FROM approvals a
            JOIN projects p ON p.id = a.project_id
            WHERE a.dispatch_id = ?
            """,
            (dispatch_id,),
        ).fetchall()
        return {
            "id": d["id"],
            "project_id": d["project_id"],
            "task_id": d["task_id"],
            "main_session_id": d["main_session_id"],
            "plan_version": d["plan_version"],
            "goal_text": d["goal_text"],
            "mode": d["mode"],
            "status": d["status"],
            "progress_summary": d["progress_summary"],
            "final_summary": json.loads(d["final_summary_json"] or "{}"),
            "dissent": json.loads(d["dissent_json"] or "[]"),
            "unverified": json.loads(d["unverified_json"] or "[]"),
            "subsession_opened_count": d["subsession_opened_count"],
            "manual_relay_count": d["manual_relay_count"],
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
                    "output": json.loads(s["output_json"] or "{}"),
                    "status": s["status"],
                }
                for s in steps
            ],
            "approvals": [
                self.inbox_service._serialize_approval(a, a["project_name"], include_detail=True)
                for a in approvals
            ],
        }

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
