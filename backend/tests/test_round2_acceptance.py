"""Comprehensive Round 2 (v0.3.1) Acceptance Tests covering T01, T12–T19, T23–T25, T28–T33."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.adapters.stdio_rpc import run_acp_lifecycle, run_codex_app_server_lifecycle
from app.config import LOCAL_SESSION_TOKEN, RuntimePaths
from app.main import create_app


@pytest.fixture()
def real_env(tmp_path: Path):
    """Normal clean start: Real workspace starts with ZERO fake projects."""
    paths = RuntimePaths(tmp_path / "airva_data", workspace_mode="real")
    app = create_app(runtime_paths=paths, seed=False, initial_mode="real")
    client = TestClient(app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}
    return app, client, headers, paths, tmp_path


@pytest.fixture()
def demo_env(tmp_path: Path):
    """Isolated offline demo workspace with 2 synthetic projects."""
    paths = RuntimePaths(tmp_path / "airva_demo_data", workspace_mode="demo")
    app = create_app(runtime_paths=paths, seed=True, initial_mode="demo")
    client = TestClient(app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}
    return app, client, headers, paths, tmp_path


def test_t01_real_workspace_clean_and_isolated_demo_mode(real_env):
    _, client, headers, _, _ = real_env
    boot = client.get("/api/bootstrap").json()
    assert boot["workspace_mode"] == "real"
    assert boot["projects"] == []  # NO fake projects on normal start!

    # Enter offline demo workspace -> 2 synthetic demo projects appear
    sw = client.post("/api/workspace/mode", headers=headers, json={"mode": "demo"})
    assert sw.status_code == 200
    assert sw.json()["workspace_mode"] == "demo"
    demo_names = [p["name"] for p in sw.json()["projects"]]
    assert "响应研究" in demo_names and "独立核验" in demo_names

    # Switch back to real workspace -> still completely empty (zero contamination)
    sw_back = client.post("/api/workspace/mode", headers=headers, json={"mode": "real"})
    assert sw_back.status_code == 200
    assert sw_back.json()["projects"] == []


def test_t12_multi_project_same_names_and_per_session_views(real_env):
    _, client, headers, paths, tmp_path = real_env
    dir_a = tmp_path / "proj_a"
    dir_b = tmp_path / "proj_b"
    dir_a.mkdir()
    dir_b.mkdir()

    # Create two projects with the EXACT SAME display name and task title
    pa = client.post("/api/projects", headers=headers, json={"name": "光响应分析", "authorized_root": str(dir_a)}).json()["project"]
    pb = client.post("/api/projects", headers=headers, json={"name": "光响应分析", "authorized_root": str(dir_b)}).json()["project"]
    assert pa["id"] != pb["id"]

    ta = client.post(f"/api/projects/{pa['id']}/tasks", headers=headers, json={"title": "fig1核验"}).json()
    tb = client.post(f"/api/projects/{pb['id']}/tasks", headers=headers, json={"title": "fig1核验"}).json()
    sa_id = ta["session"]["id"]
    sb_id = tb["session"]["id"]

    # Save distinct unsent drafts, scroll positions & revisions per session
    client.put(f"/api/sessions/{sa_id}/view", headers=headers, json={"draft_text": "项目A草稿", "artifact_id": "fig1", "scroll_top": 120})
    client.put(f"/api/sessions/{sb_id}/view", headers=headers, json={"draft_text": "项目B草稿", "artifact_id": "fig1", "scroll_top": 460})

    # Reopen brand-new app instance on same data dir -> drafts & view state strictly restored per session
    app2 = create_app(runtime_paths=paths, seed=False, initial_mode="real")
    c2 = TestClient(app2)
    va = c2.get(f"/api/sessions/{sa_id}").json()["view"]
    vb = c2.get(f"/api/sessions/{sb_id}").json()["view"]
    assert va["draft_text"] == "项目A草稿" and va["scroll_top"] == 120
    assert vb["draft_text"] == "项目B草稿" and vb["scroll_top"] == 460


def test_t13_t14_background_approval_and_single_run_cancel(real_env):
    import sys

    _, client, headers, _, tmp_path = real_env
    stub = str(Path(__file__).resolve().parent / "mock_stdio_agents.py")
    # Configure & verify real stdio runtime for codex before executing real-workspace direct turns
    client.put("/api/agents/codex/config", headers=headers, json={"executable": sys.executable, "args": [stub, "codex"]})
    ver = client.post("/api/agents/codex/verify-isolation", headers=headers).json()
    assert ver["ok"] is True and ver["verification"]["verified_ready"] is True

    da, db = tmp_path / "pa", tmp_path / "pb"
    da.mkdir()
    db.mkdir()
    pa = client.post("/api/projects", headers=headers, json={"name": "A项目", "authorized_root": str(da)}).json()["project"]
    pb = client.post("/api/projects", headers=headers, json={"name": "B项目", "authorized_root": str(db)}).json()["project"]
    ta = client.post(f"/api/projects/{pa['id']}/tasks", headers=headers, json={"title": "任务A", "session_kind": "direct_agent", "agent_profile_id": "codex"}).json()
    tb = client.post(f"/api/projects/{pb['id']}/tasks", headers=headers, json={"title": "任务B", "session_kind": "direct_agent", "agent_profile_id": "codex"}).json()

    # Run independent real stdio turns on same provider 'codex' in both projects
    turn_a = client.post(f"/api/sessions/{ta['session']['id']}/turns", headers=headers, json={"content": "分析A"}).json()
    turn_b = client.post(f"/api/sessions/{tb['session']['id']}/turns", headers=headers, json={"content": "分析B"}).json()
    assert turn_a["run_id"] != turn_b["run_id"]
    assert turn_a["is_simulated"] is False and turn_b["is_simulated"] is False

    # Create execution permission approval for A
    apr = client.post(
        "/api/approvals",
        headers=headers,
        json={
            "project_id": pa["id"],
            "task_id": ta["task"]["id"],
            "category": "execution_permission",
            "title": "A项目写入临时结果",
            "session_id": ta["session"]["id"],
            "run_id": turn_a["run_id"],
        },
    ).json()["approval"]

    # Attempting to approve A from Project B context -> 403!
    cross = client.post(
        f"/api/runs/{turn_a['run_id']}/permissions/{apr['id']}",
        headers=headers,
        json={"decision": "allow_once", "expected_project_id": pb["id"]},
    )
    assert cross.status_code == 403

    # Rejecting A from A's context succeeds; re-approving same request returns 409!
    ok = client.post(
        f"/api/runs/{turn_a['run_id']}/permissions/{apr['id']}",
        headers=headers,
        json={"decision": "reject", "expected_project_id": pa["id"], "expected_version": 1},
    )
    assert ok.status_code == 200
    dup = client.post(
        f"/api/runs/{turn_a['run_id']}/permissions/{apr['id']}",
        headers=headers,
        json={"decision": "allow_once", "expected_project_id": pa["id"]},
    )
    assert dup.status_code == 409

    # Cancelling A's run leaves B's session/messages untouched
    c_res = client.post(f"/api/runs/{turn_a['run_id']}/cancel", headers=headers)
    assert c_res.status_code == 200
    sb_msgs = client.get(f"/api/sessions/{tb['session']['id']}").json()["messages"]
    assert len(sb_msgs) == 2 and "分析B" in sb_msgs[0]["content"]


def test_t15_project_scoped_search_and_cross_project_reference(real_env):
    _, client, headers, _, tmp_path = real_env
    da, db = tmp_path / "src_p", tmp_path / "dst_p"
    da.mkdir()
    db.mkdir()
    pa = client.post("/api/projects", headers=headers, json={"name": "来源项目", "authorized_root": str(da)}).json()["project"]
    pb = client.post("/api/projects", headers=headers, json={"name": "目标项目", "authorized_root": str(db)}).json()["project"]
    tb = client.post(f"/api/projects/{pb['id']}/tasks", headers=headers, json={"title": "引用验证"}).json()

    rec_a = client.post(
        f"/api/projects/{pa['id']}/records",
        headers=headers,
        json={
            "question": "核心常量",
            "statement": "UNIQUE_ALPHA_SIGNAL = 0.09953",
            "status": "verified",
            "evidence_version": "ev_v1",
            "evidence_sha256": "abc123",
        },
    ).json()["record"]

    # Project B search MUST NOT return Project A's record!
    srch_b = client.get(f"/api/projects/{pb['id']}/search?q=UNIQUE_ALPHA_SIGNAL").json()
    assert len(srch_b["records"]) == 0

    # Unauthorized cross-project ref (wrong source_project_id) -> 403
    bad_ref = client.post(
        f"/api/tasks/{tb['task']['id']}/references",
        headers=headers,
        json={"source_project_id": pb["id"], "source_record_id": rec_a["id"]},
    )
    assert bad_ref.status_code == 403

    # Authorized cross-project ref succeeds, detects upstream update, and stops reading when revoked
    good_ref = client.post(
        f"/api/tasks/{tb['task']['id']}/references",
        headers=headers,
        json={"source_project_id": pa["id"], "source_record_id": rec_a["id"], "recipient_agent_id": "codex"},
    ).json()["reference"]
    assert good_ref["status"] == "active"

    client.post(f"/api/records/{rec_a['id']}/invalidate", headers=headers, json={"reason": "分母更新", "new_evidence_sha256": "def456"})
    refs_after_upd = client.get(f"/api/tasks/{tb['task']['id']}/references").json()["references"]
    assert refs_after_upd[0]["source_changed"] is True

    rev = client.post(f"/api/references/{good_ref['id']}/revoke", headers=headers)
    assert rev.status_code == 200
    refs_after_rev = client.get(f"/api/tasks/{tb['task']['id']}/references").json()["references"]
    assert refs_after_rev[0]["status"] == "revoked"
    assert "已撤销" in refs_after_rev[0]["visible_summary"]


def test_t16_path_conflicts_non_git_and_archive_protection(real_env):
    _, client, headers, _, tmp_path = real_env
    parent_dir = tmp_path / "lab_root"
    child_dir = parent_dir / "sub_analysis"
    child_dir.mkdir(parents=True)

    p1 = client.post("/api/projects", headers=headers, json={"name": "父目录分析", "authorized_root": str(parent_dir)}).json()["project"]
    assert p1["has_git"] is False  # Non-Git local folder supported cleanly

    p2 = client.post("/api/projects", headers=headers, json={"name": "子目录分析", "authorized_root": str(child_dir)}).json()["project"]
    assert any(c["kind"] == "nested_child" for c in p2["path_conflicts"])

    p3 = client.post("/api/projects", headers=headers, json={"name": "同根目录", "authorized_root": str(parent_dir)}).json()["project"]
    assert any(c["kind"] == "same_root" for c in p3["path_conflicts"])

    # Archive project with an active pending approval -> blocked 409; files untouched
    t1 = client.post(f"/api/projects/{p1['id']}/tasks", headers=headers, json={"title": "活动任务"}).json()
    client.post(
        "/api/approvals",
        headers=headers,
        json={
            "project_id": p1["id"],
            "task_id": t1["task"]["id"],
            "category": "scientific_ruling",
            "title": "待确认口径",
            "summary": "归档保护测试",
        },
    )
    arch_blocked = client.patch(f"/api/projects/{p1['id']}", headers=headers, json={"is_archived": True})
    assert arch_blocked.status_code == 409
    assert parent_dir.exists()


def test_t18_t19_direct_session_and_three_resume_modes(real_env):
    _, client, headers, _, tmp_path = real_env
    d = tmp_path / "direct_proj"
    d.mkdir()
    p = client.post("/api/projects", headers=headers, json={"name": "直连测试", "authorized_root": str(d)}).json()["project"]
    t = client.post(f"/api/projects/{p['id']}/tasks", headers=headers, json={"title": "普通提问", "create_session": False}).json()

    s_live = client.post(f"/api/tasks/{t['task']['id']}/sessions", headers=headers, json={"agent_profile_id": "codex", "resume_capability": "live_resume"}).json()["session"]
    s_hist = client.post(f"/api/tasks/{t['task']['id']}/sessions", headers=headers, json={"agent_profile_id": "deepseek", "resume_capability": "history_only"}).json()["session"]
    s_hand = client.post(f"/api/tasks/{t['task']['id']}/sessions", headers=headers, json={"agent_profile_id": "antigravity", "resume_capability": "manual_handoff"}).json()["session"]

    # Before live agent verification & real vendor_session_id, live_resume MUST honestly report resumed_native_context=False!
    r1_unconn = client.post(f"/api/sessions/{s_live['id']}/resume", headers=headers).json()
    r2 = client.post(f"/api/sessions/{s_hist['id']}/resume", headers=headers).json()
    r3 = client.post(f"/api/sessions/{s_hand['id']}/resume", headers=headers).json()
    assert r1_unconn["mode"] == "live_resume" and r1_unconn["resumed_native_context"] is False
    assert r2["mode"] == "history_only" and r2["resumed_native_context"] is False
    assert r3["mode"] == "manual_handoff" and "交接摘要" in r3["handoff_preview"]

    # After verifying live Codex stdio process & executing a real turn (recording vendor_session_id), live_resume succeeds!
    stub_script = str(Path(__file__).resolve().parent / "mock_stdio_agents.py")
    assert client.put(
        "/api/agents/codex/config",
        headers=headers,
        json={"executable": sys.executable, "args": [stub_script, "codex"]},
    ).status_code == 200
    assert client.post("/api/agents/codex/verify-isolation", headers=headers).json()["ok"] is True
    turn_resp = client.post(
        f"/api/sessions/{s_live['id']}/turns",
        headers=headers,
        json={"content": "What is 23 plus 19?"},
    )
    assert turn_resp.status_code == 200 and turn_resp.json()["answer"] == "42"
    r1_conn = client.post(f"/api/sessions/{s_live['id']}/resume", headers=headers).json()
    assert r1_conn["mode"] == "live_resume" and r1_conn["resumed_native_context"] is True
    assert r1_conn["session"]["vendor_session_id"] == "thr_stub_001"


def test_t23_legacy_migration_backup_isolation_and_idempotency(tmp_path: Path):
    # Create an old M0 runtime DB containing synthetic demo project
    old_rt = RuntimePaths(tmp_path / "old_m0_runtime", workspace_mode="demo")
    old_app = create_app(runtime_paths=old_rt, seed=True, initial_mode="demo")
    # Put DB at legacy flat path old_m0_runtime/workbench.db
    legacy_flat_dir = tmp_path / "legacy_flat"
    legacy_flat_dir.mkdir()
    legacy_db = legacy_flat_dir / "workbench.db"
    legacy_db.write_bytes(old_rt.db_path.read_bytes())
    orig_bytes = legacy_db.read_bytes()

    new_paths = RuntimePaths(tmp_path / "new_airva_appdata", workspace_mode="real")
    new_app = create_app(runtime_paths=new_paths, seed=False, initial_mode="real")
    c = TestClient(new_app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}

    # 1. Interrupted upgrade leaves original intact & creates backup
    interrupted = c.post(
        "/api/migration/import-legacy",
        headers=headers,
        json={"source_runtime_dir": str(legacy_flat_dir), "simulate_interrupt": True},
    )
    assert interrupted.status_code == 400
    assert legacy_db.read_bytes() == orig_bytes

    # 2. Normal migration routes legacy demo strictly to demo DB (real workspace stays clean!)
    ok1 = c.post(
        "/api/migration/import-legacy",
        headers=headers,
        json={"source_runtime_dir": str(legacy_flat_dir)},
    )
    assert ok1.status_code == 200
    assert ok1.json()["migrated"]["demo_projects"] >= 1
    assert ok1.json()["migrated"]["real_projects"] == 0
    assert c.get("/api/projects").json()["projects"] == []

    # 3. Repeated import is strictly idempotent (zero duplicate rows!)
    ok2 = c.post(
        "/api/migration/import-legacy",
        headers=headers,
        json={"source_runtime_dir": str(legacy_flat_dir)},
    )
    assert ok2.status_code == 200
    assert ok2.json()["migrated"]["demo_projects"] == 0
    assert legacy_db.read_bytes() == orig_bytes


def test_t24_three_approval_categories_and_two_window_conflict(demo_env):
    _, client, headers, _, _ = demo_env
    # 1. Execution permission MUST NOT be bypassable via generic /api/inbox/{id}/decisions -> 403!
    bypass = client.post(
        "/api/inbox/apr_demo_proj2_perm/decisions",
        headers=headers,
        json={"decision_choice": "allow_once"},
    )
    assert bypass.status_code == 403
    assert bypass.json()["code"] == "permission_route_required"

    # 2. Create scientific ruling & release decision; test 2-window optimistic version race -> 409!
    snap = client.get("/api/tasks/task-demo-01").json()["task"]["review_snapshot_id"]
    rel_apr = client.post(
        "/api/approvals",
        headers=headers,
        json={
            "project_id": "proj-demo-01",
            "task_id": "task-demo-01",
            "category": "release_decision",
            "title": "确认发布 B0 合成样例版本",
            "target_snapshot_id": snap,
        },
    ).json()["approval"]

    # Window 1 succeeds
    w1 = client.post(
        f"/api/inbox/{rel_apr['id']}/decisions",
        headers=headers,
        json={"decision_choice": "confirm_release", "expected_version": 1, "expected_snapshot_id": snap},
    )
    assert w1.status_code == 200
    exec_res = w1.json()["approval"]["execution_result"]
    assert exec_res["files_modified"] is False and exec_res["ppt_modified"] is False

    # Window 2 racing on same request -> 409!
    w2 = client.post(
        f"/api/inbox/{rel_apr['id']}/decisions",
        headers=headers,
        json={"decision_choice": "confirm_release", "expected_version": 1, "expected_snapshot_id": snap},
    )
    assert w2.status_code == 409


def test_t25_research_records_dependency_impact_propagation(demo_env):
    _, client, headers, _, _ = demo_env
    # Verify initial 4 records are verified
    recs_before = {r["id"]: r for r in client.get("/api/projects/proj-demo-01/records").json()["records"]}
    assert recs_before["rec_counts_v1"]["status"] == "verified"
    assert recs_before["rec_occupancy_v1"]["status"] == "verified"
    assert recs_before["rec_meeting_note_v1"]["status"] == "verified"
    assert recs_before["rec_geom_n1"]["status"] == "verified"

    # Invalidate upstream counts record (denominator changed)
    inv = client.post(
        "/api/records/rec_counts_v1/invalidate",
        headers=headers,
        json={"reason": "参考窗计数由 1900 调整为 1880", "new_evidence_sha256": "new_sha_1880"},
    )
    assert inv.status_code == 200
    affected_ids = {d["id"] for d in inv.json()["impact"]["downstream_affected"]}
    assert affected_ids == {"rec_occupancy_v1", "rec_meeting_note_v1"}

    # Dependent conclusion & meeting note flip to needs_reverify; unrelated geometry stays verified!
    recs_after = {r["id"]: r for r in client.get("/api/projects/proj-demo-01/records").json()["records"]}
    assert recs_after["rec_occupancy_v1"]["status"] == "needs_reverify"
    assert recs_after["rec_meeting_note_v1"]["status"] == "needs_reverify"
    assert recs_after["rec_geom_n1"]["status"] == "verified"


def test_t28_real_stdio_codex_and_acp_protocol_lifecycles(tmp_path: Path):
    stub_script = Path(__file__).resolve().parent / "mock_stdio_agents.py"

    codex_trace = run_codex_app_server_lifecycle(
        [sys.executable, str(stub_script), "codex"],
        cwd=str(tmp_path),
        prompt="核对双窗计数",
        permission_decision="deny",
    )
    assert codex_trace["handshake"]["serverInfo"]["name"] == "mock-codex"
    assert codex_trace["initialized_sent"] is True
    assert codex_trace["thread_id"] == "thr_stub_001"
    assert codex_trace["turn_completed_event"]["params"]["permission_decision"] == "deny"
    assert codex_trace["resumed"]["resumed"] is True
    assert codex_trace["cancel"]["cancelled"] is True
    # Verify CoT keys were stripped completely!
    dumped_codex = json.dumps(codex_trace)
    assert "INTERNAL_SECRET_COT_MUST_BE_SCRUBBED" not in dumped_codex
    assert "ANOTHER_COT_MUST_BE_SCRUBBED" not in dumped_codex

    acp_trace = run_acp_lifecycle(
        [sys.executable, str(stub_script), "acp"],
        cwd=str(tmp_path),
        prompt="核对双窗计数",
        permission_decision="allow",
    )
    assert acp_trace["handshake"]["serverInfo"]["name"] == "mock-acp"
    assert acp_trace["turn"]["permission_decision"] == "allow"
    assert acp_trace["resumed"]["resumed"] is True
    assert acp_trace["cancel"]["cancelled"] is True
    assert "INTERNAL_SECRET_COT_MUST_BE_SCRUBBED" not in json.dumps(acp_trace)


def test_t29_to_t33_main_window_dispatch_suite(demo_env):
    app, client, headers, paths, _ = demo_env

    # T29: Single user goal in main window -> catches wrong denom 2500 -> auto-revises -> independent re-review passes -> 0 subsession opens!
    d29 = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "核对双窗校正，给我组会能用的公式和结论"},
    )
    assert d29.status_code == 200
    st29 = d29.json()["state"]
    assert st29["status"] == "completed"
    assert st29["subsession_opened_count"] == 0
    assert st29["manual_relay_count"] == 0
    assert "2500" in st29["final_summary"]["correction_trace"]
    assert "0.09953" in st29["final_summary"]["conclusion"]
    assert any(s["status"] == "rejected_revision" for s in st29["steps"])
    assert any(s["step_kind"] == "re_review" and s["status"] == "completed" for s in st29["steps"])

    # T30: Branch-scoped decision — sibling branch completes while waiting branch shares 1 approval ID with Inbox!
    d30 = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "两批触发的选择条件不同，是否分开报告？", "scenario": "branch_decision"},
    ).json()["state"]
    assert d30["status"] == "awaiting_decision"
    assert any(s["branch_key"] == "independent_counts" and s["status"] == "completed" for s in d30["steps"])
    assert any(s["branch_key"] == "reporting_policy" and s["status"] == "awaiting_approval" for s in d30["steps"])
    shared_apr = d30["approvals"][0]
    inbox_ids = {i["id"] for i in client.get("/api/inbox?status=pending").json()["items"]}
    assert shared_apr["id"] in inbox_ids

    # Resolve inline -> updates both dispatch & inbox atomically
    dec = client.post(
        f"/api/inbox/{shared_apr['id']}/decisions",
        headers=headers,
        json={"decision_choice": "split_report", "reason": "两批样本分开报告，保留独立分母"},
    )
    assert dec.status_code == 200
    after_d30 = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert after_d30["status"] == "completed"

    # T31: Works with only 2 agents; pinned unavailable agent blocks honestly without swap; simple question uses 1 agent!
    d31_two = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "核对双窗公式", "available_agent_ids": ["codex", "antigravity"]},
    ).json()["state"]
    assert d31_two["status"] == "completed"

    d31_unavail = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "请 DeepSeek 复核", "pinned_agent_id": "deepseek"},
    ).json()["state"]
    assert d31_unavail["status"] == "blocked_unavailable"
    assert d31_unavail["final_summary"]["no_silent_swap"] is True

    d31_direct = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "泊松零计数公式为什么取负对数？", "mode": "direct_agent", "pinned_agent_id": "codex"},
    ).json()["state"]
    assert d31_direct["status"] == "completed"
    assert d31_direct["final_summary"]["agents_invoked"] == ["codex"]

    # T32: Restart recovery + follow-up "只更新讲稿，图不要动" leaves figures untouched
    revs_before = {a["id"]: a["current_revision_id"] for a in client.get("/api/tasks/task-demo-01").json()["artifacts"]}
    app2 = create_app(runtime_paths=paths, seed=True, initial_mode="demo")
    c2 = TestClient(app2)
    hist_count_before = len(c2.get("/api/tasks/task-demo-01/dispatch").json()["history"])
    assert hist_count_before >= 5

    d32 = c2.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "只更新讲稿，图不要动"},
    ).json()["state"]
    assert d32["status"] == "completed"
    assert d32["steps"][0]["output"]["figures_modified"] is False
    revs_after = {a["id"]: a["current_revision_id"] for a in c2.get("/api/tasks/task-demo-01").json()["artifacts"]}
    assert revs_after == revs_before

    # T33: Dissent & failed subtask surfaced honestly + cancelled dispatch rejects late results!
    d33 = c2.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "检查系统误差分歧与失败测试", "scenario": "dissent_and_failure"},
    ).json()["state"]
    assert d33["status"] == "awaiting_decision"
    assert d33["final_summary"]["fake_pass_blocked"] is True
    assert len(d33["dissent"]) == 1
    assert any(s["status"] == "failed" for s in d33["steps"])

    # Cancel dispatch and verify late step result is rejected (409)
    canc = c2.post(f"/api/tasks/task-demo-01/dispatch/{d33['id']}/cancel", headers=headers)
    assert canc.status_code == 200
    from app.services.review_engine import ActionError
    with pytest.raises(ActionError) as ei:
        app2.state.ctx.active["dispatch"].accept_step_result(d33["id"], "sys_err_recompute_failed", {"passed": True})
    assert ei.value.status_code == 409
