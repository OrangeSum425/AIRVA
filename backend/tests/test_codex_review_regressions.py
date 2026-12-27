"""Regression tests for EVERY counterexample reported in Codex Review (CODEX_REVIEW_23b1b82).

Covers:
1. Empty real projects asking unrelated questions (e.g., DSNB background counts) NEVER get synthetic dual-window results.
2. Two real projects with different authorized local count tables produce distinct input-driven results;
   rephrasing on the same file points to the exact same evidence SHA-256.
3. Demo-only scenarios are strictly forbidden (403) inside real workspaces.
4. Zero available agents -> blocked (never claims Neon & Codex completed).
5. Single available agent (Codex only) -> author-only + pending_independent_review (NEVER self-reviews to pass).
6. Direct single-agent question in real mode without verified connection -> blocked_unavailable (never echoes prompt as completed).
7. Approval `defer` stays visible/resumable on same approval_id with full decision_history; unknown choice -> 400.
8. Post-ruling delivery: `split_report` produces non-empty version-linked final_summary + synthesis step;
   `request_more_evidence` creates follow-up step (`awaiting_evidence`, NOT completed);
   `execution_permission` separates approval (`executed=False`) from executor receipt (`executed=True`);
   expired approval -> 409 read-only.
9. Real dispatch telemetry: opening a sub-agent/direct session increments `subsession_opened_count` from 0 -> 1;
   external copy-paste is reported as `unobserved`.
10. Official Codex App Server JSON-RPC 2.0 strictness: rejects `thread/start` without `initialized` notification.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.adapters.stdio_rpc import StdioJSONRPCClient, StdioRPCError
from app.config import LOCAL_SESSION_TOKEN, RuntimePaths
from app.main import create_app


@pytest.fixture()
def real_env(tmp_path: Path):
    paths = RuntimePaths(tmp_path / "mira_real_review", workspace_mode="real")
    app = create_app(runtime_paths=paths, seed=False, initial_mode="real")
    client = TestClient(app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}
    return app, client, headers, paths, tmp_path


@pytest.fixture()
def demo_env(tmp_path: Path):
    paths = RuntimePaths(tmp_path / "mira_demo_review", workspace_mode="demo")
    app = create_app(runtime_paths=paths, seed=True, initial_mode="demo")
    client = TestClient(app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}
    return app, client, headers, paths, tmp_path


def test_codex_p0_empty_real_projects_never_get_synthetic_results(real_env):
    _, client, headers, _, tmp_path = real_env
    dir_dsnb = tmp_path / "proj_dsnb_empty"
    dir_spec = tmp_path / "proj_spectrum_empty"
    dir_dsnb.mkdir()
    dir_spec.mkdir()

    p1 = client.post("/api/projects", headers=headers, json={"name": "DSNB分析", "authorized_root": str(dir_dsnb)}).json()["project"]
    p2 = client.post("/api/projects", headers=headers, json={"name": "能谱研究", "authorized_root": str(dir_spec)}).json()["project"]
    t1 = client.post(f"/api/projects/{p1['id']}/tasks", headers=headers, json={"title": "DSNB本底"}).json()["task"]
    t2 = client.post(f"/api/projects/{p2['id']}/tasks", headers=headers, json={"title": "能谱公式"}).json()["task"]

    # Exact Codex counterexample: empty real project asking about DSNB counts with keyword "核对"
    r1 = client.post(
        f"/api/tasks/{t1['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核对DSNB本底样本的事件数"},
    )
    assert r1.status_code == 200
    st1 = r1.json()["state"]
    assert st1["status"] == "blocked_missing_input"
    assert st1["provenance_status"] == "blocked_missing_input"
    assert st1["review_status"] == "unverified"
    dumped1 = json.dumps(st1, ensure_ascii=False)
    assert "0.09953" not in dumped1
    assert "双窗背景校正" not in dumped1
    assert "独立复算已通过" not in dumped1

    # Second unrelated empty project asking about formula
    r2 = client.post(
        f"/api/tasks/{t2['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请审图并核对能谱拟合公式"},
    )
    assert r2.status_code == 200
    st2 = r2.json()["state"]
    assert st2["status"] == "blocked_missing_input"
    assert "0.09953" not in json.dumps(st2, ensure_ascii=False)

    # Demo-only scenario explicitly rejected (403) inside real workspace
    demo_attempt = client.post(
        f"/api/tasks/{t1['id']}/dispatch",
        headers=headers,
        json={"goal_text": "核对公式", "scenario": "t29_wrong_denom_autofix"},
    )
    assert demo_attempt.status_code == 403

    # Attempting to save blocked output as verified record is rejected (422)
    bad_rec = client.post(
        f"/api/projects/{p1['id']}/records",
        headers=headers,
        json={"question": "DSNB本底", "statement": "无证据结论", "status": "verified"},
    )
    assert bad_rec.status_code == 422


def test_codex_p0_real_projects_compute_from_own_inputs_and_track_version(real_env):
    _, client, headers, _, tmp_path = real_env
    dir_a = tmp_path / "real_proj_a"
    dir_b = tmp_path / "real_proj_b"
    dir_a.mkdir()
    dir_b.mkdir()

    # Two distinct local count tables in two separate projects
    (dir_a / "counts_a.json").write_text(
        json.dumps({"sample_a": {"n_on_total": 1000, "n_on_below_threshold": 800, "n_off_total": 1000, "n_off_below_threshold": 960}}),
        encoding="utf-8",
    )
    (dir_b / "counts_b.json").write_text(
        json.dumps({"sample_b": {"n_on_total": 4000, "n_on_below_threshold": 3600, "n_off_total": 4000, "n_off_below_threshold": 3800}}),
        encoding="utf-8",
    )

    pa = client.post("/api/projects", headers=headers, json={"name": "项目A", "authorized_root": str(dir_a)}).json()["project"]
    pb = client.post("/api/projects", headers=headers, json={"name": "项目B", "authorized_root": str(dir_b)}).json()["project"]
    ta = client.post(f"/api/projects/{pa['id']}/tasks", headers=headers, json={"title": "A核验"}).json()["task"]
    tb = client.post(f"/api/projects/{pb['id']}/tasks", headers=headers, json={"title": "B核验"}).json()["task"]

    # With 2 distinct agents, each computes from ITS OWN project file (different mu & SHA-256!)
    ra1 = client.post(
        f"/api/tasks/{ta['id']}/dispatch",
        headers=headers,
        json={"goal_text": "核算本项目占有数", "available_agent_ids": ["antigravity", "codex"]},
    ).json()["state"]
    rb = client.post(
        f"/api/tasks/{tb['id']}/dispatch",
        headers=headers,
        json={"goal_text": "核算本项目占有数", "available_agent_ids": ["antigravity", "codex"]},
    ).json()["state"]

    assert ra1["status"] == "completed" and rb["status"] == "completed"
    assert ra1["provenance_status"] == "verified_project_input"
    assert rb["provenance_status"] == "verified_project_input"
    # -ln(0.80/0.96) = 0.182322 vs -ln(0.90/0.95) = 0.054067
    assert ra1["final_summary"]["computed_value"] == pytest.approx(0.18232155, abs=1e-5)
    assert rb["final_summary"]["computed_value"] == pytest.approx(0.05406722, abs=1e-5)
    assert ra1["final_summary"]["evidence_sha256"] != rb["final_summary"]["evidence_sha256"]

    # Rephrasing the same question on Project A points to the EXACT same evidence SHA-256!
    ra2 = client.post(
        f"/api/tasks/{ta['id']}/dispatch",
        headers=headers,
        json={"goal_text": "换种方式再核查一次这份样本", "available_agent_ids": ["antigravity", "codex"]},
    ).json()["state"]
    assert ra2["final_summary"]["evidence_sha256"] == ra1["final_summary"]["evidence_sha256"]
    assert ra2["final_summary"]["computed_value"] == pytest.approx(ra1["final_summary"]["computed_value"], abs=1e-9)


def test_codex_p0_zero_and_single_agent_reviewer_independence(real_env, demo_env):
    _, r_client, r_headers, _, tmp_path = real_env
    _, d_client, d_headers, _, _ = demo_env

    # 1. Demo mode with 0 available agents -> blocked, ZERO agents invoked!
    d_zero = d_client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=d_headers,
        json={"goal_text": "核对公式", "available_agent_ids": []},
    ).json()["state"]
    assert d_zero["status"] == "blocked"
    assert d_zero["final_summary"]["agents_invoked"] == []
    assert d_zero["review_status"] == "unverified"

    # 2. Demo mode with ONLY Codex -> MUST NOT self-review to pass!
    d_one = d_client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=d_headers,
        json={"goal_text": "核对公式", "available_agent_ids": ["codex"]},
    ).json()["state"]
    assert d_one["status"] == "pending_independent_review"
    assert d_one["final_summary"]["independent_review_passed"] is False
    assert d_one["final_summary"]["agents_invoked"] == ["codex"]
    reviewer_steps = [s for s in d_one["steps"] if s["bound_role"] == "reviewer"]
    assert all(s["agent_profile_id"] != "codex" and s["status"] != "completed" for s in reviewer_steps)

    # 3. Real mode with own count table: 0 agents -> blocked (no fake Neon/Codex); 1 agent -> pending_independent_review
    pdir = tmp_path / "indep_proj"
    pdir.mkdir()
    (pdir / "counts.json").write_text(
        json.dumps({"n_on_total": 1000, "n_on_below_threshold": 850, "n_off_total": 1000, "n_off_below_threshold": 950}),
        encoding="utf-8",
    )
    p = r_client.post("/api/projects", headers=r_headers, json={"name": "独立性项目", "authorized_root": str(pdir)}).json()["project"]
    t = r_client.post(f"/api/projects/{p['id']}/tasks", headers=r_headers, json={"title": "审核独立性"}).json()["task"]

    r_zero = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "核算计数", "available_agent_ids": []},
    ).json()["state"]
    assert r_zero["status"] == "blocked"
    assert r_zero["final_summary"]["agents_invoked"] == []

    r_one = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "核算计数", "available_agent_ids": ["codex"]},
    ).json()["state"]
    assert r_one["status"] == "pending_independent_review"
    assert r_one["final_summary"]["independent_review_passed"] is False


def test_codex_p1_real_direct_answer_blocks_when_unconnected(real_env):
    _, client, headers, _, tmp_path = real_env
    pdir = tmp_path / "direct_real"
    pdir.mkdir()
    p = client.post("/api/projects", headers=headers, json={"name": "直答项目", "authorized_root": str(pdir)}).json()["project"]
    t = client.post(f"/api/projects/{p['id']}/tasks", headers=headers, json={"title": "单人直答"}).json()["task"]

    # Exact Codex counterexample: asking Codex "What is 23 plus 19?" when unconnected MUST NOT return completed!
    res = client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=headers,
        json={"goal_text": "What is 23 plus 19?", "mode": "direct_agent", "pinned_agent_id": "codex"},
    ).json()["state"]
    assert res["status"] == "blocked_unavailable"
    assert res["final_summary"]["live_response"] is False


def test_codex_p0_approval_defer_resume_post_ruling_delivery_and_receipt(demo_env):
    _, client, headers, _, _ = demo_env

    # 1. Start branch_decision dispatch
    d1 = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "两批触发是否分开报告？", "scenario": "branch_decision"},
    ).json()["state"]
    apr = d1["approvals"][0]
    apr_id = apr["id"]

    # Unknown decision choice MUST return 400 and leave approval untouched!
    bad_choice = client.post(
        f"/api/inbox/{apr_id}/decisions",
        headers=headers,
        json={"decision_choice": "nonexistent_option_xyz", "reason": "测试非法选项"},
    )
    assert bad_choice.status_code == 400
    assert client.get(f"/api/inbox/{apr_id}").json()["approval"]["status"] == "pending"

    # 2. Choose `defer`: stays visible in pending & deferred inbox, dispatch stays awaiting_decision, sibling branch stays completed!
    defer_res = client.post(
        f"/api/inbox/{apr_id}/decisions",
        headers=headers,
        json={"decision_choice": "defer", "reason": "待组会前再最终决定", "expected_version": apr["version"]},
    )
    assert defer_res.status_code == 200
    deferred_apr = defer_res.json()["approval"]
    assert deferred_apr["status"] == "deferred"
    assert deferred_apr["can_decide"] is True

    inbox_pending_ids = {i["id"] for i in client.get("/api/inbox?status=pending").json()["items"]}
    inbox_deferred_ids = {i["id"] for i in client.get("/api/inbox?status=deferred").json()["items"]}
    assert apr_id in inbox_pending_ids and apr_id in inbox_deferred_ids

    mid_disp = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert mid_disp["status"] == "awaiting_decision"
    assert any(s["branch_key"] == "independent_counts" and s["status"] == "completed" for s in mid_disp["steps"])

    # 3. Resume the SAME deferred approval_id and choose `split_report` -> succeeds 200 & produces NON-EMPTY final_summary!
    final_res = client.post(
        f"/api/inbox/{apr_id}/decisions",
        headers=headers,
        json={"decision_choice": "split_report", "reason": "确认两批分开报告并保留独立分母", "expected_version": deferred_apr["version"]},
    )
    assert final_res.status_code == 200
    final_apr = final_res.json()["approval"]
    assert final_apr["status"] == "approved"
    assert len(final_apr["decision_history"]) == 2
    assert [h["choice"] for h in final_apr["decision_history"]] == ["defer", "split_report"]

    done_disp = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert done_disp["status"] == "completed"
    assert done_disp["final_summary"].get("headline")
    assert "分开报告" in done_disp["final_summary"].get("conclusion", "")
    assert done_disp["final_summary"]["ruling_receipt"]["approval_id"] == apr_id
    assert any(s["step_kind"] == "synthesize" and s["status"] == "completed" for s in done_disp["steps"])

    # 4. Separate branch_decision choosing `request_more_evidence` -> NOT completed, creates concrete follow-up step!
    d2 = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "批次B过滤口径复核", "scenario": "branch_decision"},
    ).json()["state"]
    apr2 = d2["approvals"][0]
    ret_res = client.post(
        f"/api/inbox/{apr2['id']}/decisions",
        headers=headers,
        json={"decision_choice": "request_more_evidence", "reason": "请补充批次 B 高暗噪段剔除比例表"},
    )
    assert ret_res.status_code == 200
    disp2 = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert disp2["status"] == "awaiting_evidence"
    assert any(s["step_kind"] == "evidence_followup" and s["status"] == "pending_evidence" for s in disp2["steps"])

    # 5. Execution permission separates approval (`executed=False`) from separate executor receipt (`executed=True`)!
    perm = client.post(
        "/api/approvals",
        headers=headers,
        json={
            "project_id": "proj-demo-01",
            "task_id": "task-demo-01",
            "session_id": "sess_main_demo_01",
            "run_id": "run_receipt_check",
            "category": "execution_permission",
            "title": "写入隔离抽检报告",
        },
    ).json()["approval"]
    allow_res = client.post(
        f"/api/runs/run_receipt_check/permissions/{perm['id']}",
        headers=headers,
        json={"decision": "allow_once", "reason": "仅允许本次"},
    ).json()
    assert allow_res["approval"]["status"] == "approved"
    assert allow_res["execution_result"]["permission_granted"] is True
    assert allow_res["execution_result"]["executed"] is False  # Approval alone != executed!

    rec_res = client.post(
        f"/api/runs/run_receipt_check/permissions/{perm['id']}/receipt",
        headers=headers,
        json={"executed": True, "exit_code": 0, "produced_files": ["isolated_audit_tmp/out.json"], "note": "执行完成"},
    )
    assert rec_res.status_code == 200
    assert rec_res.json()["approval"]["execution_result"]["executed"] is True

    # 6. Expired approval returns 409 and becomes read-only expired
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    exp_apr = client.post(
        "/api/approvals",
        headers=headers,
        json={
            "project_id": "proj-demo-01",
            "task_id": "task-demo-01",
            "category": "scientific_ruling",
            "title": "已过期裁决",
            "expires_at": past,
        },
    ).json()["approval"]
    exp_dec = client.post(
        f"/api/inbox/{exp_apr['id']}/decisions",
        headers=headers,
        json={"decision_choice": "adopt_with_reason", "reason": "尝试批过期项"},
    )
    assert exp_dec.status_code == 409


def test_codex_c_real_dispatch_telemetry_control(demo_env):
    _, client, headers, _, _ = demo_env

    # Positive run: complete dispatch without opening any sub-agent/direct session -> 0 measured from DB
    d = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "核对双窗公式"},
    ).json()["state"]
    assert d["subsession_opened_count"] == 0
    assert d["telemetry"]["external_manual_relay_status"] == "unobserved"

    # Control test: explicitly open a direct/sub-agent session on this task -> measured counter MUST become 1!
    created_sess = client.post(
        "/api/tasks/task-demo-01/sessions",
        headers=headers,
        json={"session_kind": "sub_agent", "agent_profile_id": "codex", "title": "对照子会话"},
    )
    assert created_sess.status_code == 200
    after = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert after["subsession_opened_count"] == 1
    assert after["telemetry"]["subsession_opened_count"] == 1


def test_codex_d_strict_codex_app_server_requires_initialized_notification(tmp_path: Path):
    stub_script = Path(__file__).resolve().parent / "mock_stdio_agents.py"
    client = StdioJSONRPCClient([sys.executable, str(stub_script), "codex"], cwd=str(tmp_path))
    try:
        client.request("initialize", {"clientInfo": {"name": "MIRA", "version": "0.2.0"}})
        # Omitting `initialized` notification MUST trigger protocol error on `thread/start`!
        with pytest.raises(StdioRPCError) as exc_info:
            client.request("thread/start", {"cwd": str(tmp_path)})
        assert "initialized" in str(exc_info.value)

        # Sending official `initialized` notification unlocks `thread/start` returning nested `thread.id`!
        client.notify("initialized", {})
        thr = client.request("thread/start", {"cwd": str(tmp_path)})
        assert thr["thread"]["id"] == "thr_stub_001"
    finally:
        client.close()
