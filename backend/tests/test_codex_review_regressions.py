"""Comprehensive Regression Tests for ALL Counterexamples in CODEX_REVIEW_23b1b82 & CODEX_REVIEW_6ad844b.

Covers EVERY P0/P1 finding:
- Round 2 Review (23b1b82):
  1. Empty real projects asking unrelated questions NEVER get synthetic dual-window results.
  2. Demo-only scenarios strictly rejected (403) in real workspaces.
  3. Approval defer/resume, invalid choice (400), post-ruling non-empty delivery, request_more_evidence,
     separate execution receipt (`executed=False` until `/receipt`), and expired 409 read-only.
  4. Official Codex App Server JSON-RPC 2.0 strictness (rejects `thread/start` without `initialized`).
- Round 2 Revision Review (6ad844b):
  5. P0-1 Target Binding & Order Independence:
     * A.json + B.json -> asking "请只复核 B.json 的双窗占有数" binds strictly to B.json (0.054067), NEVER A.json!
     * Swapping filename alphabetical order yields identical sample binding.
     * Single counts.json with nested sample_a + sample_b -> asking sample_b binds strictly to counts.json#/sample_b;
       swapping JSON key order yields identical binding.
     * Ambiguous request when multiple candidates exist returns `awaiting_input_confirmation` (never picks first!).
     * Unrelated DSNB query when A.json/B.json sit in folder returns `blocked_missing_input` (never runs dual-window!).
  6. P0-2 Server-Verified Execution & Real Stdio Multi-Agent Chain (M1):
     * Offline real workspace passing `available_agent_ids=["antigravity","codex"]` STILL returns `blocked` with
       `agents_invoked=[]`, `independent_review_passed=False` (client names CANNOT forge execution or signoff!).
     * Direct session turn `/api/sessions/{id}/turns` in real mode when unconnected returns `409` (NEVER Demo N2!).
     * Live verified single agent (Codex): direct question "What is 23 plus 19?" returns real answer `"42"` with real `run_id`
       (both Main Dispatch and Direct Session), and auto-dispatch hangs as `pending_independent_review` (forbids self-review).
     * Live verified dual agents (Antigravity bad-author-first + Codex independent reviewer): executes real round-1 author ->
       reviewer catches & rejects (`rejected_revision`) -> round-2 author revises -> reviewer passes with distinct `author_run_id != reviewer_run_id`
       and matching `evidence_sha256`!
     * Reviewer rejection (`--reject-review`) blocks signoff (`status="failed"`, `independent_review_passed=False`).
  7. P0-3 Failure-First Input Validation & Strict Integer Parsing:
     * Unpaired trigger IDs (`[1,2,3,4]` vs `[4,5,6,7]`) -> `status="failed"`, `computed_value=None`, failure reason FIRST,
       `0.405465` NOT leaked into formal headline or conclusion!
     * Mismatched totals (`n_on_total=4, n_off_total=3`) -> `status="failed"`, `computed_value=None`.
     * Float counts (`2.5`, `800.5`) -> rejected cleanly with field error (NO silent truncation, even with 2 live agents!).
     * String `"N/A"` -> HTTP 200 structured `failed` with readable field error (NEVER HTTP 500!).
     * Out-of-range (`n_on_below > n_triggers`) -> `status="failed"`, `computed_value=None`.
  8. T29 Scoped Telemetry:
     * Opening/creating sessions AFTER a completed dispatch does NOT retroactively mutate its historical count.
     * During an active dispatch, opening an existing direct session increments `subsession_opened_count`; background recovery does NOT.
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

STUB_SCRIPT = str(Path(__file__).resolve().parent / "mock_stdio_agents.py")


@pytest.fixture()
def real_env(tmp_path: Path):
    paths = RuntimePaths(tmp_path / "airva_real_review", workspace_mode="real")
    app = create_app(runtime_paths=paths, seed=False, initial_mode="real")
    client = TestClient(app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}
    return app, client, headers, paths, tmp_path


@pytest.fixture()
def demo_env(tmp_path: Path):
    paths = RuntimePaths(tmp_path / "airva_demo_review", workspace_mode="demo")
    app = create_app(runtime_paths=paths, seed=True, initial_mode="demo")
    client = TestClient(app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}
    return app, client, headers, paths, tmp_path


def _configure_and_verify_stub(client: TestClient, headers: dict, agent_id: str, extra_args: list[str]) -> None:
    upd = client.put(
        f"/api/agents/{agent_id}/config",
        headers=headers,
        json={"executable": sys.executable, "args": [STUB_SCRIPT, *extra_args]},
    )
    assert upd.status_code == 200
    ver = client.post(f"/api/agents/{agent_id}/verify-isolation", headers=headers)
    assert ver.status_code == 200
    body = ver.json()
    assert body["ok"] is True and body["verification"]["verified_ready"] is True
    assert body["agent"]["can_dispatch_real_task"] is True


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

    r2 = client.post(
        f"/api/tasks/{t2['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请审图并核对能谱拟合公式"},
    )
    assert r2.status_code == 200
    assert r2.json()["state"]["status"] == "blocked_missing_input"

    # Demo-only scenario strictly forbidden (403) in real workspace
    demo_attempt = client.post(
        f"/api/tasks/{t1['id']}/dispatch",
        headers=headers,
        json={"goal_text": "核对公式", "scenario": "t29_wrong_denom_autofix"},
    )
    assert demo_attempt.status_code == 403

    # Saving unverified conclusion as verified record is rejected (422)
    bad_rec = client.post(
        f"/api/projects/{p1['id']}/records",
        headers=headers,
        json={"question": "DSNB本底", "statement": "无证据结论", "status": "verified"},
    )
    assert bad_rec.status_code == 422


def test_codex_6ad_p0_1_target_binding_order_independence_and_intent_guard(real_env):
    _, client, headers, _, tmp_path = real_env

    # 1. Project with BOTH A.json (0.182322) and B.json (0.054067)
    d1 = tmp_path / "proj_ab"
    d1.mkdir()
    (d1 / "A.json").write_text(json.dumps({"n_triggers": 1000, "n_on_below": 800, "n_off_below": 960}), encoding="utf-8")
    (d1 / "B.json").write_text(json.dumps({"n_triggers": 4000, "n_on_below": 3600, "n_off_below": 3800}), encoding="utf-8")

    p1 = client.post("/api/projects", headers=headers, json={"name": "双文件项目", "authorized_root": str(d1)}).json()["project"]
    t1 = client.post(f"/api/projects/{p1['id']}/tasks", headers=headers, json={"title": "样本选择"}).json()["task"]

    # Exact Codex P0-1 payload (NO input_files!): MUST bind strictly to B.json (0.054067), NEVER A.json!
    r_b = client.post(
        f"/api/tasks/{t1['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请只复核 B.json 的双窗占有数", "mode": "auto_dispatch", "pinned_agent_id": None, "scenario": "auto"},
    ).json()["state"]
    assert r_b["status"] == "blocked"  # 0 verified live agents -> blocked, never forged signoff!
    assert r_b["final_summary"]["agents_invoked"] == []
    assert r_b["final_summary"]["evidence_ref"] == "B.json"
    assert r_b["final_summary"]["local_arithmetic_check"]["computed_value"] == pytest.approx(0.05406722, abs=1e-5)

    # Ambiguous request ("核算双窗占有数" without specifying A or B) MUST ask for confirmation, NEVER pick A.json!
    r_amb = client.post(
        f"/api/tasks/{t1['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核算双窗占有数"},
    ).json()["state"]
    assert r_amb["status"] == "awaiting_input_confirmation"
    refs = {c["evidence_ref"] for c in r_amb["final_summary"]["candidate_inputs"]}
    assert refs == {"A.json", "B.json"}

    # Unrelated DSNB question when A.json & B.json sit in folder MUST NOT run dual-window calculation!
    r_dsnb = client.post(
        f"/api/tasks/{t1['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核对DSNB本底样本的事件数"},
    ).json()["state"]
    assert r_dsnb["status"] == "blocked_missing_input"
    assert "0.182322" not in json.dumps(r_dsnb, ensure_ascii=False)
    assert "0.054067" not in json.dumps(r_dsnb, ensure_ascii=False)

    # 2. Swapped alphabetical filenames (Z_sample.json = A, A_sample.json = B): asking Z_sample.json binds Z_sample.json!
    d2 = tmp_path / "proj_swapped"
    d2.mkdir()
    (d2 / "Z_sample.json").write_text(json.dumps({"n_triggers": 1000, "n_on_below": 800, "n_off_below": 960}), encoding="utf-8")
    (d2 / "A_sample.json").write_text(json.dumps({"n_triggers": 4000, "n_on_below": 3600, "n_off_below": 3800}), encoding="utf-8")
    p2 = client.post("/api/projects", headers=headers, json={"name": "反序文件名", "authorized_root": str(d2)}).json()["project"]
    t2 = client.post(f"/api/projects/{p2['id']}/tasks", headers=headers, json={"title": "反序测试"}).json()["task"]
    r_z = client.post(
        f"/api/tasks/{t2['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请复核 Z_sample.json 的双窗占有数"},
    ).json()["state"]
    assert r_z["final_summary"]["evidence_ref"] == "Z_sample.json"
    assert r_z["final_summary"]["local_arithmetic_check"]["computed_value"] == pytest.approx(0.18232155, abs=1e-5)

    # 3. Single counts.json with nested sample_a + sample_b (and swapped key order!)
    d3 = tmp_path / "proj_nested"
    d3.mkdir()
    (d3 / "counts.json").write_text(
        json.dumps({
            "sample_a": {"n_triggers": 1000, "n_on_below": 800, "n_off_below": 960},
            "sample_b": {"n_triggers": 4000, "n_on_below": 3600, "n_off_below": 3800},
        }),
        encoding="utf-8",
    )
    p3 = client.post("/api/projects", headers=headers, json={"name": "嵌套样本", "authorized_root": str(d3)}).json()["project"]
    t3 = client.post(f"/api/projects/{p3['id']}/tasks", headers=headers, json={"title": "指针绑定"}).json()["task"]

    # Querying sample_b MUST pick counts.json#/sample_b, NOT sample_a!
    r_sb = client.post(
        f"/api/tasks/{t3['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请只复核 sample_b 的双窗占有数"},
    ).json()["state"]
    assert r_sb["final_summary"]["evidence_ref"] == "counts.json#/sample_b"
    assert r_sb["final_summary"]["local_arithmetic_check"]["computed_value"] == pytest.approx(0.05406722, abs=1e-5)

    # Rephrasing on sample_b points to identical SHA-256!
    r_sb2 = client.post(
        f"/api/tasks/{t3['id']}/dispatch",
        headers=headers,
        json={"goal_text": "换种方式再核查 sample_b", "input_files": ["counts.json"], "input_pointer": "/sample_b"},
    ).json()["state"]
    assert r_sb2["final_summary"]["evidence_sha256"] == r_sb["final_summary"]["evidence_sha256"]

    # Swap JSON key order (sample_b first, sample_a second) -> querying sample_a STILL picks sample_a!
    (d3 / "counts.json").write_text(
        json.dumps({
            "sample_b": {"n_triggers": 4000, "n_on_below": 3600, "n_off_below": 3800},
            "sample_a": {"n_triggers": 1000, "n_on_below": 800, "n_off_below": 960},
        }),
        encoding="utf-8",
    )
    r_sa = client.post(
        f"/api/tasks/{t3['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请只复核 sample_a 的双窗占有数"},
    ).json()["state"]
    assert r_sa["final_summary"]["evidence_ref"] == "counts.json#/sample_a"
    assert r_sa["final_summary"]["local_arithmetic_check"]["computed_value"] == pytest.approx(0.18232155, abs=1e-5)

    # Project inputs listing API exposes both nodes cleanly for UI evidence selector
    inp_list = client.get(f"/api/projects/{p3['id']}/inputs").json()["inputs"]
    assert {i["evidence_ref"] for i in inp_list} == {"counts.json#/sample_a", "counts.json#/sample_b"}


def test_codex_6ad_p0_2_offline_names_cannot_forge_review_and_real_stdio_chain_works(real_env, demo_env):
    r_app, r_client, r_headers, _, tmp_path = real_env
    _, d_client, d_headers, _, _ = demo_env

    # Demo workspace still respects 0-agent and 1-agent guardrails
    d_zero = d_client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=d_headers,
        json={"goal_text": "核对公式", "available_agent_ids": []},
    ).json()["state"]
    assert d_zero["status"] == "blocked" and d_zero["final_summary"]["agents_invoked"] == []

    d_one = d_client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=d_headers,
        json={"goal_text": "核对公式", "available_agent_ids": ["codex"]},
    ).json()["state"]
    assert d_one["status"] == "pending_independent_review" and d_one["final_summary"]["independent_review_passed"] is False

    # Real workspace with B.json and ZERO verified agents
    pdir = tmp_path / "p02_live"
    pdir.mkdir()
    (pdir / "B.json").write_text(json.dumps({"n_triggers": 4000, "n_on_below": 3600, "n_off_below": 3800}), encoding="utf-8")
    p = r_client.post("/api/projects", headers=r_headers, json={"name": "实连验证", "authorized_root": str(pdir)}).json()["project"]
    t = r_client.post(f"/api/projects/{p['id']}/tasks", headers=r_headers, json={"title": "实跑链路"}).json()["task"]

    # 1. Passing ["antigravity", "codex"] while offline MUST STILL BLOCK — NEVER forge independent review!
    forged_two = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "请只复核 B.json 的双窗占有数", "available_agent_ids": ["antigravity", "codex"]},
    ).json()["state"]
    assert forged_two["status"] == "blocked"
    assert forged_two["final_summary"]["agents_invoked"] == []
    assert forged_two["final_summary"]["independent_review_passed"] is False
    assert forged_two["final_summary"]["local_arithmetic_check"]["computed_value"] == pytest.approx(0.05406722, abs=1e-5)

    forged_one = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "请只复核 B.json 的双窗占有数", "available_agent_ids": ["codex"]},
    ).json()["state"]
    assert forged_one["status"] == "blocked"
    assert forged_one["final_summary"]["agents_invoked"] == []

    # 2. Direct session turn in REAL mode BEFORE verification MUST block with 409 (NEVER return Demo N2!)
    dsess = r_client.post(
        f"/api/tasks/{t['id']}/sessions",
        headers=r_headers,
        json={"session_kind": "direct_agent", "agent_profile_id": "codex", "title": "直连测试"},
    ).json()["session"]
    unconn_turn = r_client.post(
        f"/api/sessions/{dsess['id']}/turns",
        headers=r_headers,
        json={"content": "What is 23 plus 19?"},
    )
    assert unconn_turn.status_code == 409
    assert unconn_turn.json()["code"] == "agent_not_verified_ready"
    assert "N2" not in json.dumps(unconn_turn.json(), ensure_ascii=False)

    # Main dispatch direct_agent when unconnected -> blocked_unavailable
    unconn_main = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "What is 23 plus 19?", "mode": "direct_agent", "pinned_agent_id": "codex"},
    ).json()["state"]
    assert unconn_main["status"] == "blocked_unavailable" and unconn_main["final_summary"]["live_response"] is False

    # 3. Verify ONLY Codex stdio process -> live direct answer works ("42"!), single-agent auto-dispatch hangs pending_independent_review!
    _configure_and_verify_stub(r_client, r_headers, "codex", ["codex"])

    live_main = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "What is 23 plus 19?", "mode": "direct_agent", "pinned_agent_id": "codex"},
    ).json()["state"]
    assert live_main["status"] == "completed"
    assert live_main["final_summary"]["live_response"] is True
    assert live_main["final_summary"]["answer"] == "42"
    assert live_main["final_summary"]["run_id"].startswith("run_live_codex_")
    assert live_main["final_summary"]["is_test_stub"] is True

    live_sess = r_client.post(
        f"/api/sessions/{dsess['id']}/turns",
        headers=r_headers,
        json={"content": "What is 23 plus 19?"},
    )
    assert live_sess.status_code == 200
    assert live_sess.json()["is_simulated"] is False
    assert live_sess.json()["answer"] == "42"

    sole_live = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "请只复核 B.json 的双窗占有数"},
    ).json()["state"]
    assert sole_live["status"] == "pending_independent_review"
    assert sole_live["final_summary"]["independent_review_passed"] is False
    assert sole_live["final_summary"]["author_run_id"].startswith("run_live_codex_")
    assert sole_live["final_summary"]["reviewer_run_id"] is None

    # 4. Verify SECOND distinct agent (Antigravity with --bad-author-first) -> REAL round-1 reject -> round-2 revise -> pass!
    _configure_and_verify_stub(r_client, r_headers, "antigravity", ["acp", "--bad-author-first"])
    dual_live = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "请只复核 B.json 的双窗占有数"},
    ).json()["state"]
    assert dual_live["status"] == "completed"
    assert dual_live["final_summary"]["independent_review_passed"] is True
    assert dual_live["final_summary"]["computed_value"] == pytest.approx(0.05406722, abs=1e-5)
    assert dual_live["final_summary"]["author_run_id"] != dual_live["final_summary"]["reviewer_run_id"]
    assert dual_live["final_summary"]["author_session_id"] != dual_live["final_summary"]["reviewer_session_id"]
    assert dual_live["final_summary"]["is_test_stub"] is True
    # Confirm round-1 rejection & round-2 revision actually happened!
    step_statuses = {s["step_key"]: s["status"] for s in dual_live["steps"]}
    assert step_statuses["reviewer_r1"] == "rejected_revision"
    assert step_statuses["author_r2"] == "completed"
    assert step_statuses["reviewer_r2"] == "completed"
    # Verify actual persisted non-simulated agent_runs rows exist for BOTH author & reviewer!
    a_rid = dual_live["final_summary"]["author_run_id"]
    r_rid = dual_live["final_summary"]["reviewer_run_id"]
    with r_app.state.db.readonly() as conn:
        runs = {
            row["id"]: dict(row)
            for row in conn.execute("SELECT * FROM agent_runs WHERE id IN (?, ?)", (a_rid, r_rid)).fetchall()
        }
    assert set(runs.keys()) == {a_rid, r_rid}
    assert runs[a_rid]["is_simulated"] == 0 and runs[r_rid]["is_simulated"] == 0
    assert runs[a_rid]["status"] == "completed" and runs[r_rid]["status"] == "completed"
    assert runs[a_rid]["agent_profile_id"] != runs[r_rid]["agent_profile_id"]
    assert runs[a_rid]["session_id"] != runs[r_rid]["session_id"]

    # 5. Narrowing filter: passing available_agent_ids=["codex"] narrows 2 verified agents down to 1 -> pending_independent_review!
    narrowed = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "请只复核 B.json 的双窗占有数", "available_agent_ids": ["codex"]},
    ).json()["state"]
    assert narrowed["status"] == "pending_independent_review"

    # 6. Reviewer rejection (`--reject-review`) MUST fail signoff honestly!
    _configure_and_verify_stub(r_client, r_headers, "codex", ["codex", "--reject-review"])
    rejected = r_client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=r_headers,
        json={"goal_text": "请只复核 B.json 的双窗占有数"},
    ).json()["state"]
    assert rejected["status"] == "failed"
    assert rejected["final_summary"]["independent_review_passed"] is False
    assert rejected["final_summary"]["computed_value"] is None
    assert "拒绝通过" in rejected["final_summary"]["conclusion"]


def test_codex_6ad_p0_3_validation_failures_never_leak_arithmetic_and_reject_floats_or_strings(real_env):
    _, client, headers, _, tmp_path = real_env

    # Helper to test one counts.json payload cleanly
    def _run_case(name: str, payload: dict) -> dict:
        d = tmp_path / name
        d.mkdir()
        (d / "counts.json").write_text(json.dumps(payload), encoding="utf-8")
        p = client.post("/api/projects", headers=headers, json={"name": name, "authorized_root": str(d)}).json()["project"]
        t = client.post(f"/api/projects/{p['id']}/tasks", headers=headers, json={"title": name}).json()["task"]
        res = client.post(
            f"/api/tasks/{t['id']}/dispatch",
            headers=headers,
            json={"goal_text": "请核对 counts.json 的双窗占有数"},
        )
        assert res.status_code == 200  # NEVER HTTP 500!
        return res.json()["state"]

    # Case 1: Unpaired trigger IDs -> MUST fail, MUST show pairing failure, MUST NOT show 0.405465 in formal summary!
    s_unpaired = _run_case(
        "case_unpaired",
        {"n_triggers": 4, "n_on_below": 2, "n_off_below": 3, "trigger_ids_on": [1, 2, 3, 4], "trigger_ids_off": [4, 5, 6, 7]},
    )
    assert s_unpaired["status"] == "failed"
    assert s_unpaired["final_summary"]["computed_value"] is None
    assert "未配对" in s_unpaired["final_summary"]["headline"]
    assert "未配对" in s_unpaired["final_summary"]["conclusion"]
    assert "0.405465" not in s_unpaired["final_summary"]["headline"]
    assert "0.405465" not in s_unpaired["final_summary"]["conclusion"]

    # Case 2: Mismatched window totals (n_on_total=4, n_off_total=3) -> failed, computed_value is None!
    s_mismatch = _run_case(
        "case_mismatch_totals",
        {"n_triggers": 4, "n_on_total": 4, "n_off_total": 3, "n_on_below": 2, "n_off_below": 3},
    )
    assert s_mismatch["status"] == "failed"
    assert s_mismatch["final_summary"]["computed_value"] is None
    assert "不符" in s_mismatch["final_summary"]["conclusion"]

    # Case 3: Float count 2.5 -> rejected cleanly, NEVER truncated to 2!
    s_float1 = _run_case("case_float_2_5", {"n_triggers": 4, "n_on_below": 2.5, "n_off_below": 3})
    assert s_float1["status"] == "failed"
    assert s_float1["final_summary"]["computed_value"] is None
    assert "禁止静默截断" in s_float1["final_summary"]["conclusion"]

    # Case 4: Float count 800.5 & Unpaired triggers even WITH 2 verified live agents -> STILL rejected cleanly!
    _configure_and_verify_stub(client, headers, "codex", ["codex"])
    _configure_and_verify_stub(client, headers, "antigravity", ["acp"])
    s_float2 = _run_case("case_float_800_5", {"n_triggers": 1000, "n_on_below": 800.5, "n_off_below": 960})
    assert s_float2["status"] == "failed"
    assert s_float2["final_summary"]["independent_review_passed"] is False
    assert s_float2["final_summary"]["computed_value"] is None

    s_unpaired_live = _run_case(
        "case_unpaired_with_live_agents",
        {"n_triggers": 4, "n_on_below": 2, "n_off_below": 3, "trigger_ids_on": [1, 2, 3, 4], "trigger_ids_off": [4, 5, 6, 7]},
    )
    assert s_unpaired_live["status"] == "failed"
    assert s_unpaired_live["final_summary"]["independent_review_passed"] is False
    assert s_unpaired_live["final_summary"]["computed_value"] is None
    assert "未配对" in s_unpaired_live["final_summary"]["headline"]
    assert "0.405465" not in s_unpaired_live["final_summary"]["conclusion"]

    # Case 5: String "N/A" -> HTTP 200 structured field error (NEVER HTTP 500!)
    s_na = _run_case("case_string_na", {"n_triggers": 4, "n_on_below": "N/A", "n_off_below": 3})
    assert s_na["status"] == "failed"
    assert s_na["final_summary"]["computed_value"] is None
    assert "有效整数" in s_na["final_summary"]["conclusion"]

    # Case 6: Out-of-range (n_on_below=5 > n_triggers=4) -> failed, computed_value is None
    s_oor = _run_case("case_out_of_range", {"n_triggers": 4, "n_on_below": 5, "n_off_below": 3})
    assert s_oor["status"] == "failed"
    assert s_oor["final_summary"]["computed_value"] is None


def test_codex_p0_approval_defer_resume_post_ruling_delivery_and_receipt(demo_env):
    _, client, headers, _, _ = demo_env

    d1 = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "两批触发是否分开报告？", "scenario": "branch_decision"},
    ).json()["state"]
    apr = d1["approvals"][0]
    apr_id = apr["id"]

    # Unknown choice -> 400 leaving state untouched
    bad_choice = client.post(
        f"/api/inbox/{apr_id}/decisions",
        headers=headers,
        json={"decision_choice": "nonexistent_option_xyz", "reason": "测试非法选项"},
    )
    assert bad_choice.status_code == 400
    assert client.get(f"/api/inbox/{apr_id}").json()["approval"]["status"] == "pending"

    # Defer -> visible & resumable on same approval_id, dispatch stays awaiting_decision, sibling branch stays completed
    defer_res = client.post(
        f"/api/inbox/{apr_id}/decisions",
        headers=headers,
        json={"decision_choice": "defer", "reason": "待组会前再最终决定", "expected_version": apr["version"]},
    )
    assert defer_res.status_code == 200
    deferred_apr = defer_res.json()["approval"]
    assert deferred_apr["status"] == "deferred" and deferred_apr["can_decide"] is True

    inbox_pending_ids = {i["id"] for i in client.get("/api/inbox?status=pending").json()["items"]}
    inbox_deferred_ids = {i["id"] for i in client.get("/api/inbox?status=deferred").json()["items"]}
    assert apr_id in inbox_pending_ids and apr_id in inbox_deferred_ids

    mid_disp = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert mid_disp["status"] == "awaiting_decision"
    assert any(s["branch_key"] == "independent_counts" and s["status"] == "completed" for s in mid_disp["steps"])

    # Resume same deferred approval_id -> split_report -> non-empty final_summary & synthesis step
    final_res = client.post(
        f"/api/inbox/{apr_id}/decisions",
        headers=headers,
        json={"decision_choice": "split_report", "reason": "确认两批分开报告", "expected_version": deferred_apr["version"]},
    )
    assert final_res.status_code == 200
    assert [h["choice"] for h in final_res.json()["approval"]["decision_history"]] == ["defer", "split_report"]

    done_disp = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert done_disp["status"] == "completed"
    assert "分开报告" in done_disp["final_summary"].get("conclusion", "")
    assert done_disp["final_summary"]["ruling_receipt"]["approval_id"] == apr_id
    assert any(s["step_kind"] == "synthesize" and s["status"] == "completed" for s in done_disp["steps"])

    # request_more_evidence -> awaiting_evidence + follow-up step
    d2 = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "批次B过滤口径复核", "scenario": "branch_decision"},
    ).json()["state"]
    apr2 = d2["approvals"][0]
    assert client.post(
        f"/api/inbox/{apr2['id']}/decisions",
        headers=headers,
        json={"decision_choice": "request_more_evidence", "reason": "请补充批次 B 高暗噪段剔除比例表"},
    ).status_code == 200
    disp2 = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert disp2["status"] == "awaiting_evidence"
    assert any(s["step_kind"] == "evidence_followup" and s["status"] == "pending_evidence" for s in disp2["steps"])

    # Execution permission separates approval (executed=False) from separate receipt (executed=True, duplicate 409)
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
    assert allow_res["execution_result"]["executed"] is False

    rec1 = client.post(
        f"/api/runs/run_receipt_check/permissions/{perm['id']}/receipt",
        headers=headers,
        json={"executed": True, "exit_code": 0, "produced_files": ["isolated_audit_tmp/out.json"], "note": "执行完成"},
    )
    assert rec1.status_code == 200 and rec1.json()["approval"]["execution_result"]["executed"] is True
    rec2 = client.post(
        f"/api/runs/run_receipt_check/permissions/{perm['id']}/receipt",
        headers=headers,
        json={"executed": True, "exit_code": 0, "note": "重复回执"},
    )
    assert rec2.status_code == 409

    # Expired approval -> 409 read-only
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    exp_apr = client.post(
        "/api/approvals",
        headers=headers,
        json={"project_id": "proj-demo-01", "task_id": "task-demo-01", "category": "scientific_ruling", "title": "已过期裁决", "expires_at": past},
    ).json()["approval"]
    assert client.post(
        f"/api/inbox/{exp_apr['id']}/decisions",
        headers=headers,
        json={"decision_choice": "adopt_with_reason", "reason": "过期尝试"},
    ).status_code == 409


def test_codex_6ad_t29_scoped_telemetry_existing_open_vs_post_completion(demo_env):
    _, client, headers, _, _ = demo_env

    # Pre-create an existing direct session BEFORE any dispatch
    pre_sess = client.post(
        "/api/tasks/task-demo-01/sessions",
        headers=headers,
        json={"session_kind": "direct_agent", "agent_profile_id": "codex", "title": "预先存在会话"},
    ).json()["session"]

    # 1. Completed dispatch: positive run = 0; creating a NEW session AFTER completion MUST NOT mutate historical count!
    d_done = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "核对双窗公式"},
    ).json()["state"]
    assert d_done["status"] == "completed"
    assert d_done["subsession_opened_count"] == 0
    assert d_done["telemetry"]["external_manual_relay_status"] == "unobserved"

    client.post(
        "/api/tasks/task-demo-01/sessions",
        headers=headers,
        json={"session_kind": "sub_agent", "agent_profile_id": "codex", "title": "结案后新建会话"},
    )
    after_done = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert after_done["id"] == d_done["id"]
    assert after_done["subsession_opened_count"] == 0  # Historical completed dispatch untouched!

    # 2. Active (in-progress / awaiting_decision) dispatch:
    d_active = client.post(
        "/api/tasks/task-demo-01/dispatch",
        headers=headers,
        json={"goal_text": "两批触发是否分开报告？", "scenario": "branch_decision"},
    ).json()["state"]
    assert d_active["status"] == "awaiting_decision"
    assert d_active["subsession_opened_count"] == 0

    # User opens ALREADY-EXISTING direct session during active dispatch -> count increments 0 -> 1!
    assert client.get(f"/api/sessions/{pre_sess['id']}?user_opened=true").status_code == 200
    mid1 = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert mid1["subsession_opened_count"] == 1

    # Background recovery resume does NOT inflate human count (stays 1!)
    assert client.post(f"/api/sessions/{pre_sess['id']}/resume", headers=headers, json={"actor": "background"}).status_code == 200
    mid2 = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert mid2["subsession_opened_count"] == 1

    # Explicit human resume increments count 1 -> 2!
    assert client.post(f"/api/sessions/{pre_sess['id']}/resume", headers=headers, json={"actor": "human"}).status_code == 200
    mid3 = client.get("/api/tasks/task-demo-01/dispatch").json()["latest"]
    assert mid3["subsession_opened_count"] == 2


def test_codex_d_strict_codex_app_server_requires_initialized_notification(tmp_path: Path):
    client = StdioJSONRPCClient([sys.executable, STUB_SCRIPT, "codex"], cwd=str(tmp_path))
    try:
        client.request("initialize", {"clientInfo": {"name": "AIRVA", "version": "0.2.0"}})
        with pytest.raises(StdioRPCError) as exc_info:
            client.request("thread/start", {"cwd": str(tmp_path)})
        assert "initialized" in str(exc_info.value)

        client.notify("initialized", {})
        thr = client.request("thread/start", {"cwd": str(tmp_path)})
        assert thr["thread"]["id"] == "thr_stub_001"
    finally:
        client.close()


# ==============================================================================
# CODEX_REVIEW_5cb888e Counterexample Regressions (P0 §1.1, §1.2, §1.3 & §2)
# ==============================================================================


def test_codex_5cb_p0_1_sample_binding_missing_pointer_conflict_nested_and_version_drift(real_env):
    app, client, headers, _, tmp_path = real_env

    # --- B03: counts.json ONLY has sample_a; asking counts.json#/sample_b MUST block (NEVER fall back to sample_a!) ---
    d_b03 = tmp_path / "proj_b03"
    d_b03.mkdir()
    (d_b03 / "counts.json").write_text(
        json.dumps({"sample_a": {"n_triggers": 1000, "n_on_below": 800, "n_off_below": 960}}),
        encoding="utf-8",
    )
    p_b03 = client.post("/api/projects", headers=headers, json={"name": "B03样本缺失", "authorized_root": str(d_b03)}).json()["project"]
    t_b03 = client.post(f"/api/projects/{p_b03['id']}/tasks", headers=headers, json={"title": "B03"}).json()["task"]

    # Offline test
    r_b03_off = client.post(
        f"/api/tasks/{t_b03['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请只复核 counts.json#/sample_b 的双窗占有数"},
    ).json()["state"]
    assert r_b03_off["status"] == "blocked_missing_input"
    assert "0.182322" not in json.dumps(r_b03_off, ensure_ascii=False)
    assert r_b03_off["final_summary"].get("evidence_ref") != "counts.json#/sample_a"

    # Also test bare sample name without counts.json#/ prefix
    r_b03_bare = client.post(
        f"/api/tasks/{t_b03['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请只复核 sample_b 的双窗占有数"},
    ).json()["state"]
    assert r_b03_bare["status"] == "blocked_missing_input"

    # With 2 verified live stubs -> STILL blocked_missing_input (NEVER falls back to sample_a or passes review!)
    _configure_and_verify_stub(client, headers, "codex", ["codex"])
    _configure_and_verify_stub(client, headers, "antigravity", ["acp"])
    r_b03_live = client.post(
        f"/api/tasks/{t_b03['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请只复核 counts.json#/sample_b 的双窗占有数"},
    ).json()["state"]
    assert r_b03_live["status"] == "blocked_missing_input"
    assert r_b03_live["final_summary"].get("independent_review_passed", False) is False
    assert "0.182322" not in json.dumps(r_b03_live, ensure_ascii=False)

    # --- B01 / R09: Naming A.json while asking unrelated DSNB question MUST NOT enter dual-window math ---
    d_ab = tmp_path / "proj_ab_5cb"
    d_ab.mkdir()
    (d_ab / "A.json").write_text(json.dumps({"n_triggers": 1000, "n_on_below": 800, "n_off_below": 960}), encoding="utf-8")
    (d_ab / "B.json").write_text(json.dumps({"n_triggers": 4000, "n_on_below": 3600, "n_off_below": 3800}), encoding="utf-8")
    p_ab = client.post("/api/projects", headers=headers, json={"name": "AB项目5cb", "authorized_root": str(d_ab)}).json()["project"]
    t_ab = client.post(f"/api/projects/{p_ab['id']}/tasks", headers=headers, json={"title": "意图与冲突"}).json()["task"]

    r_b01 = client.post(
        f"/api/tasks/{t_ab['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核对 A.json 中 DSNB 本底样本的事件数"},
    ).json()["state"]
    assert r_b01["status"] == "blocked_missing_input"
    assert "0.182322" not in json.dumps(r_b01, ensure_ascii=False)

    # --- B02: Conflict between selector input_files=["A.json"] and prompt text mentioning B.json ---
    r_b02 = client.post(
        f"/api/tasks/{t_ab['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请只复核 B.json 的双窗占有数", "input_files": ["A.json"]},
    ).json()["state"]
    assert r_b02["status"] == "awaiting_input_confirmation"
    b02_refs = {c["evidence_ref"] for c in r_b02["final_summary"]["candidate_inputs"]}
    assert b02_refs == {"A.json", "B.json"}

    # --- B05: Chinese named sample missing (only 样本甲 exists, user asks 样本乙) ---
    d_cn = tmp_path / "proj_cn_b05"
    d_cn.mkdir()
    (d_cn / "counts_cn.json").write_text(
        json.dumps({"样本甲": {"n_triggers": 1000, "n_on_below": 800, "n_off_below": 960}}, ensure_ascii=False),
        encoding="utf-8",
    )
    p_cn = client.post("/api/projects", headers=headers, json={"name": "中文样本", "authorized_root": str(d_cn)}).json()["project"]
    t_cn = client.post(f"/api/projects/{p_cn['id']}/tasks", headers=headers, json={"title": "B05"}).json()["task"]
    r_b05 = client.post(
        f"/api/tasks/{t_cn['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请复核 样本乙 的双窗占有数"},
    ).json()["state"]
    assert r_b05["status"] == "blocked_missing_input"
    assert "0.182322" not in json.dumps(r_b05, ensure_ascii=False)

    # --- B06: Deep nested /campaign/run_02/sample_b alongside shallow sample_a ---
    d_deep = tmp_path / "proj_deep_b06"
    d_deep.mkdir()
    (d_deep / "deep.json").write_text(
        json.dumps({
            "sample_a": {"n_triggers": 1000, "n_on_below": 800, "n_off_below": 960},
            "campaign": {"run_02": {"sample_b": {"n_triggers": 4000, "n_on_below": 3600, "n_off_below": 3800}}},
        }),
        encoding="utf-8",
    )
    p_deep = client.post("/api/projects", headers=headers, json={"name": "深层嵌套", "authorized_root": str(d_deep)}).json()["project"]
    t_deep = client.post(f"/api/projects/{p_deep['id']}/tasks", headers=headers, json={"title": "B06"}).json()["task"]
    r_b06 = client.post(
        f"/api/tasks/{t_deep['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请只复核 deep.json#/campaign/run_02/sample_b 的双窗占有数"},
    ).json()["state"]
    assert r_b06["status"] == "completed"
    assert r_b06["final_summary"]["evidence_ref"] == "deep.json#/campaign/run_02/sample_b"
    assert r_b06["final_summary"]["computed_value"] == pytest.approx(0.05406722, abs=1e-5)

    # --- F01-F03: File drifts between awaiting_input_confirmation and user Confirm -> supersede old & re-confirm! ---
    d_wait = client.post(
        f"/api/tasks/{t_ab['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核对双窗占有数"},
    ).json()["state"]
    assert d_wait["status"] == "awaiting_input_confirmation"
    cand_b = next(c for c in d_wait["final_summary"]["candidate_inputs"] if c["evidence_ref"] == "B.json")
    old_sha = cand_b["sha256"]

    # Mutate B.json before user clicks confirm!
    (d_ab / "B.json").write_text(json.dumps({"n_triggers": 4000, "n_on_below": 3400, "n_off_below": 3800}), encoding="utf-8")

    d_drift = client.post(
        f"/api/tasks/{t_ab['id']}/dispatch",
        headers=headers,
        json={
            "goal_text": "请核对双窗占有数",
            "input_files": ["B.json"],
            "expected_sha256": old_sha,
            "confirm_dispatch_id": d_wait["id"],
        },
    ).json()["state"]
    assert d_drift["status"] == "awaiting_input_confirmation"
    assert d_drift["final_summary"]["version_changed"] is True
    new_sha = d_drift["final_summary"]["actual_sha256"]
    assert new_sha and new_sha != old_sha
    # Old waiting dispatch MUST have been marked superseded!
    with app.state.db.readonly() as conn:
        old_row = conn.execute("SELECT status FROM dispatches WHERE id = ?", (d_wait["id"],)).fetchone()
    assert old_row["status"] == "superseded"

    # Re-confirm with updated SHA-256 -> succeeds on new values (ln(3800/3400) ≈ 0.1112256)
    d_confirmed = client.post(
        f"/api/tasks/{t_ab['id']}/dispatch",
        headers=headers,
        json={
            "goal_text": "请核对双窗占有数",
            "input_files": ["B.json"],
            "expected_sha256": new_sha,
            "confirm_dispatch_id": d_drift["id"],
        },
    ).json()["state"]
    assert d_confirmed["status"] == "completed"
    assert d_confirmed["final_summary"]["evidence_sha256"] == new_sha
    assert d_confirmed["final_summary"]["computed_value"] == pytest.approx(0.11122563, abs=1e-5)


def test_codex_5cb_p0_2_server_blocks_rubber_stamp_bad_author_bad_sha_na_and_stub_verified_records(real_env):
    _, client, headers, _, tmp_path = real_env
    d = tmp_path / "proj_r03_r06"
    d.mkdir()
    (d / "counts_v1.json").write_text(
        json.dumps({"n_triggers": 2000, "n_on_below": 1720, "n_off_below": 1900}),
        encoding="utf-8",
    )
    p = client.post("/api/projects", headers=headers, json={"name": "独立复核严格校验", "authorized_root": str(d)}).json()["project"]
    t = client.post(f"/api/projects/{p['id']}/tasks", headers=headers, json={"title": "R03-R06"}).json()["task"]

    # 1. R03 & R04: Author always uses wrong denominator 2500 (ratio-invariant mu=0.09953) + Rubber-stamp reviewer
    _configure_and_verify_stub(client, headers, "antigravity", ["acp", "--bad-author-always"])
    _configure_and_verify_stub(client, headers, "codex", ["codex", "--rubber-stamp-reviewer"])
    r03 = client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核对 counts_v1.json 的双窗占有数"},
    ).json()["state"]
    assert r03["status"] == "failed"
    assert r03["final_summary"]["independent_review_passed"] is False
    assert r03["final_summary"]["computed_value"] is None
    assert "2500" in r03["final_summary"]["conclusion"] or "分母" in r03["final_summary"]["conclusion"]

    # 2. R04 alone: Good author + rubber-stamp reviewer omitting evidence_sha256 & intermediate values -> MUST fail!
    _configure_and_verify_stub(client, headers, "antigravity", ["acp"])
    _configure_and_verify_stub(client, headers, "codex", ["codex", "--rubber-stamp-reviewer"])
    r04 = client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核对 counts_v1.json 的双窗占有数"},
    ).json()["state"]
    assert r04["status"] == "failed"
    assert r04["final_summary"]["independent_review_passed"] is False
    assert r04["final_summary"]["computed_value"] is None

    # 3. R05: Author submits all-zero 64-char evidence_sha256 + normal reviewer -> MUST fail!
    _configure_and_verify_stub(client, headers, "antigravity", ["acp", "--bad-author-sha"])
    _configure_and_verify_stub(client, headers, "codex", ["codex"])
    r05 = client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核对 counts_v1.json 的双窗占有数"},
    ).json()["state"]
    assert r05["status"] == "failed"
    assert r05["final_summary"]["independent_review_passed"] is False

    # 4. R06: Reviewer returns "computed_value": "N/A" -> HTTP 200 structured failure (NEVER HTTP 500!)
    _configure_and_verify_stub(client, headers, "antigravity", ["acp"])
    _configure_and_verify_stub(client, headers, "codex", ["codex", "--reviewer-na-value"])
    resp_r06 = client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核对 counts_v1.json 的双窗占有数"},
    )
    assert resp_r06.status_code == 200
    r06 = resp_r06.json()["state"]
    assert r06["status"] == "failed"
    assert r06["final_summary"]["independent_review_passed"] is False

    # 5. Stub & Manual Record Verification Separation (server-enforced 422!)
    _configure_and_verify_stub(client, headers, "antigravity", ["acp"])
    _configure_and_verify_stub(client, headers, "codex", ["codex"])
    d_stub = client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=headers,
        json={"goal_text": "请核对 counts_v1.json 的双窗占有数"},
    ).json()["state"]
    assert d_stub["status"] == "completed"
    assert d_stub["provenance_status"] == "live_stub_verified"
    assert d_stub["final_summary"]["is_test_stub"] is True
    real_sha = d_stub["final_summary"]["evidence_sha256"]

    # Trying to save test-stub dispatch as verified -> 422!
    rec_stub_ver = client.post(
        f"/api/projects/{p['id']}/records",
        headers=headers,
        json={
            "task_id": t["id"],
            "source_dispatch_id": d_stub["id"],
            "question": "counts_v1 双窗占有数",
            "statement": "mu_corr = 0.099530",
            "status": "verified",
            "evidence_version": f"dispatch_v{d_stub['plan_version']}",
            "evidence_sha256": real_sha,
        },
    )
    assert rec_stub_ver.status_code == 422
    assert rec_stub_ver.json()["code"] == "stub_result_cannot_be_verified"

    # Trying to forge placeholder or all-zero digest as verified -> 422!
    for bad_sha in ("sha_manual_1798000000", "sha_disp_abc", "0" * 64):
        rec_fake = client.post(
            f"/api/projects/{p['id']}/records",
            headers=headers,
            json={
                "question": "手工记录",
                "statement": "伪造摘要",
                "status": "verified",
                "evidence_version": "manual_v1",
                "evidence_sha256": bad_sha,
            },
        )
        assert rec_fake.status_code == 422
        assert rec_fake.json()["code"] == "invalid_verified_evidence_digest"

    # Saving the stub dispatch as pending_verify -> 200 OK!
    rec_pend = client.post(
        f"/api/projects/{p['id']}/records",
        headers=headers,
        json={
            "task_id": t["id"],
            "source_dispatch_id": d_stub["id"],
            "question": "counts_v1 双窗占有数",
            "statement": "mu_corr = 0.099530",
            "status": "pending_verify",
            "evidence_version": f"dispatch_v{d_stub['plan_version']}",
            "evidence_sha256": real_sha,
        },
    )
    assert rec_pend.status_code == 200
    assert rec_pend.json()["record"]["status"] == "pending_verify"


def test_codex_5cb_p0_3_true_cancel_late_result_rejection_concurrency_dedup_and_live_telemetry(real_env):
    import threading
    import time

    app, client, headers, _, tmp_path = real_env
    d = tmp_path / "proj_l01_l05"
    d.mkdir()
    (d / "counts.json").write_text(
        json.dumps({"n_triggers": 2000, "n_on_below": 1720, "n_off_below": 1900}),
        encoding="utf-8",
    )
    p = client.post("/api/projects", headers=headers, json={"name": "取消与并发", "authorized_root": str(d)}).json()["project"]
    t = client.post(f"/api/projects/{p['id']}/tasks", headers=headers, json={"title": "L01-L05"}).json()["task"]
    pre_sess = client.post(
        f"/api/tasks/{t['id']}/sessions",
        headers=headers,
        json={"session_kind": "direct_agent", "agent_profile_id": "codex", "title": "运行期打开测试会话"},
    ).json()["session"]

    # --- Part A (L01-L02 & W01-W03): Upfront running visibility, live telemetry, true run cancel, NO late overwrite! ---
    _configure_and_verify_stub(client, headers, "antigravity", ["acp", "--delay-ms=1800"])
    _configure_and_verify_stub(client, headers, "codex", ["codex"])

    worker_out: dict = {}

    def _run_slow_dispatch():
        c_bg = TestClient(app)
        resp = c_bg.post(
            f"/api/tasks/{t['id']}/dispatch",
            headers=headers,
            json={"goal_text": "请核对 counts.json 的双窗占有数", "request_id": "req_cancel_test_01"},
        )
        worker_out["status_code"] = resp.status_code
        worker_out["body"] = resp.json()

    th = threading.Thread(target=_run_slow_dispatch, daemon=True)
    th.start()

    # Wait until BOTH upfront running dispatch AND running agent_run exist in DB
    running_disp_id = None
    running_run_id = None
    saw_lifecycle_active = False
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        disp_view = client.get(f"/api/tasks/{t['id']}/dispatch").json()["latest"]
        if disp_view and disp_view["status"] == "running":
            running_disp_id = disp_view["id"]
            lc = client.get("/api/desktop/lifecycle-status").json()
            if lc["active_count"] >= 1:
                saw_lifecycle_active = True
            with app.state.db.readonly() as conn:
                rrow = conn.execute(
                    "SELECT id FROM agent_runs WHERE task_id = ? AND status = 'running' ORDER BY started_at DESC LIMIT 1",
                    (t["id"],),
                ).fetchone()
            if rrow:
                running_run_id = rrow["id"]
                break
        time.sleep(0.05)

    assert running_disp_id is not None, "W01 failed: running dispatch was never visible before subprocess exit"
    assert saw_lifecycle_active is True, "W02 failed: /api/desktop/lifecycle-status did not report active_count >= 1"
    assert running_run_id is not None, "L01 failed: running agent_run was never visible"

    # W02/T29: Opening an existing session WHILE running MUST increment live subsession_opened_count!
    assert client.get(f"/api/sessions/{pre_sess['id']}?user_opened=true").status_code == 200

    # L01: Cancel the live author run via /api/runs/{run_id}/cancel!
    canc_resp = client.post(f"/api/runs/{running_run_id}/cancel", headers=headers)
    assert canc_resp.status_code == 200
    assert canc_resp.json()["status"] == "cancelled"

    th.join(timeout=6.0)
    assert not th.is_alive()
    assert worker_out["status_code"] == 200
    final_st = worker_out["body"]["state"]
    assert final_st["status"] == "cancelled"
    assert final_st["subsession_opened_count"] >= 1
    assert final_st["final_summary"]["independent_review_passed"] is False
    assert final_st["final_summary"]["reviewer_run_id"] is None

    # L02: Verify SQLite agent_runs stayed 'cancelled' (NEVER overwritten to 'completed') and ZERO reviewer run started!
    with app.state.db.readonly() as conn:
        all_runs = [
            dict(r)
            for r in conn.execute("SELECT id, bound_role, status FROM agent_runs WHERE task_id = ?", (t["id"],)).fetchall()
        ]
    assert len(all_runs) == 1
    assert all_runs[0]["id"] == running_run_id
    assert all_runs[0]["status"] == "cancelled"

    # W03: Posting manual telemetry to an already-terminal (cancelled) dispatch MUST be rejected (409)!
    telem_409 = client.post(
        f"/api/tasks/{t['id']}/dispatch/{running_disp_id}/telemetry",
        headers=headers,
        json={"event_kind": "user_relay_requested"},
    )
    assert telem_409.status_code == 409
    assert telem_409.json()["code"] == "dispatch_already_terminal"

    # --- Part B (L03-L05): Concurrent retries with identical request_id -> 1 dispatch, 0 HTTP 500, 2 runs (not 4!) ---
    _configure_and_verify_stub(client, headers, "antigravity", ["acp", "--delay-ms=700"])
    _configure_and_verify_stub(client, headers, "codex", ["codex"])

    t_conc = client.post(f"/api/projects/{p['id']}/tasks", headers=headers, json={"title": "并发幂等"}).json()["task"]
    results: list[dict] = []
    res_lock = threading.Lock()

    def _fire_same_req(idx: int):
        c_i = TestClient(app)
        resp = c_i.post(
            f"/api/tasks/{t_conc['id']}/dispatch",
            headers=headers,
            json={"goal_text": "请核对 counts.json 的双窗占有数", "request_id": "req_same_concurrent_01"},
        )
        with res_lock:
            results.append({"idx": idx, "status_code": resp.status_code, "body": resp.json()})

    t1 = threading.Thread(target=_fire_same_req, args=(1,), daemon=True)
    t2 = threading.Thread(target=_fire_same_req, args=(2,), daemon=True)
    t1.start()
    time.sleep(0.12)  # Ensure t1 enters inflight execution before t2 retries!
    t2.start()
    t1.join(timeout=10.0)
    t2.join(timeout=10.0)

    assert len(results) == 2
    assert all(r["status_code"] == 200 for r in results)
    ids = {r["body"]["state"]["id"] for r in results}
    assert len(ids) == 1, f"Expected single deduplicated dispatch_id, got {ids}"
    assert all(r["body"]["state"]["status"] == "completed" for r in results)

    with app.state.db.readonly() as conn:
        disp_cnt = conn.execute("SELECT COUNT(*) AS c FROM dispatches WHERE task_id = ?", (t_conc["id"],)).fetchone()["c"]
        run_cnt = conn.execute("SELECT COUNT(*) AS c FROM agent_runs WHERE task_id = ?", (t_conc["id"],)).fetchone()["c"]
    assert disp_cnt == 1
    assert run_cnt == 2  # Exactly 1 author + 1 reviewer (NEVER 4!)


def test_codex_5cb_s2_c10_v01_v03_s03_isolation_fail_and_s05_real_rpc_timeout(real_env):
    import time

    _, client, headers, _, tmp_path = real_env

    def _run_val_case(name: str, payload: dict) -> dict:
        d = tmp_path / name
        d.mkdir()
        (d / "counts.json").write_text(json.dumps(payload), encoding="utf-8")
        p = client.post("/api/projects", headers=headers, json={"name": name, "authorized_root": str(d)}).json()["project"]
        t = client.post(f"/api/projects/{p['id']}/tasks", headers=headers, json={"title": name}).json()["task"]
        res = client.post(
            f"/api/tasks/{t['id']}/dispatch",
            headers=headers,
            json={"goal_text": "请核对 counts.json 的双窗占有数"},
        )
        assert res.status_code == 200
        return res.json()["state"]

    # C10: Mismatched n_on_total vs n_off_total MUST NOT leak 0.693147 or 0.405465 into headline/conclusion/failures!
    s_c10 = _run_val_case(
        "c10_clean_mismatch",
        {"n_triggers": 4, "n_on_total": 4, "n_off_total": 3, "n_on_below": 2, "n_off_below": 3},
    )
    assert s_c10["status"] == "failed"
    assert s_c10["final_summary"]["computed_value"] is None
    c10_text = json.dumps(s_c10["final_summary"], ensure_ascii=False)
    assert "0.693147" not in c10_text
    assert "0.405465" not in c10_text

    # V01: Duplicate trigger IDs -> failed
    s_v01 = _run_val_case(
        "v01_dup_triggers",
        {"n_triggers": 4, "n_on_below": 2, "n_off_below": 3, "trigger_ids_on": [1, 1, 2, 3], "trigger_ids_off": [1, 1, 2, 3]},
    )
    assert s_v01["status"] == "failed"
    assert s_v01["final_summary"]["computed_value"] is None
    assert "重复" in s_v01["final_summary"]["conclusion"]

    # V02: Boolean trigger IDs (True != 1!) -> failed
    s_v02 = _run_val_case(
        "v02_bool_triggers",
        {"n_triggers": 4, "n_on_below": 2, "n_off_below": 3, "trigger_ids_on": [True, 2, 3, 4], "trigger_ids_off": [1, 2, 3, 4]},
    )
    assert s_v02["status"] == "failed"
    assert s_v02["final_summary"]["computed_value"] is None
    assert "布尔" in s_v02["final_summary"]["conclusion"]

    # V03: Conflicting alias fields in the same JSON object -> failed
    s_v03 = _run_val_case(
        "v03_alias_conflict",
        {"n_triggers": 1000, "n_on_below": 800, "n_on_below_threshold": 700, "n_off_below": 960},
    )
    assert s_v03["status"] == "failed"
    assert s_v03["final_summary"]["computed_value"] is None
    assert "别名字段冲突" in s_v03["final_summary"]["conclusion"]

    # S03: Failed isolation probe MUST NEVER mark agent verified_ready=True!
    assert client.put(
        "/api/agents/codex/config",
        headers=headers,
        json={"executable": sys.executable, "args": [STUB_SCRIPT, "codex", "--fail-isolation-probe"]},
    ).status_code == 200
    iso_fail = client.post("/api/agents/codex/verify-isolation", headers=headers).json()
    assert iso_fail["ok"] is False
    assert iso_fail["verification"]["verified_ready"] is False
    assert iso_fail["verification"]["turn_status"] == "failed"
    assert iso_fail["verification"]["os_mandatory_sandbox_verified"] is False
    assert iso_fail["agent"]["can_dispatch_real_task"] is False
    # And when passing, probe_message explicitly notes non-OS-kernel boundary!
    assert client.put(
        "/api/agents/codex/config",
        headers=headers,
        json={"executable": sys.executable, "args": [STUB_SCRIPT, "codex"]},
    ).status_code == 200
    iso_ok = client.post("/api/agents/codex/verify-isolation", headers=headers).json()
    assert iso_ok["ok"] is True
    assert iso_ok["verification"]["os_mandatory_sandbox_verified"] is False
    assert "非 OS 内核级" in iso_ok["agent"]["probe_message"]

    # S05: StdioJSONRPCClient enforces real wall-clock timeout_s (not blocked forever in readline!)
    rpc = StdioJSONRPCClient([sys.executable, STUB_SCRIPT, "acp", "--delay-ms=650"], cwd=str(tmp_path), timeout_s=0.18)
    try:
        rpc.request("initialize", {"clientInfo": {"name": "AIRVA", "version": "0.2.0"}})
        sess = rpc.request("session/new", {"cwd": str(tmp_path)})
        t0 = time.monotonic()
        with pytest.raises(StdioRPCError) as ei:
            rpc.request("session/prompt", {"sessionId": sess["sessionId"], "prompt": "What is 23 plus 19?"})
        elapsed = time.monotonic() - t0
        assert "超时" in str(ei.value)
        assert elapsed < 0.55, f"RPC timeout took {elapsed:.3f}s, expected < 0.55s"
    finally:
        rpc.close()


def test_general_research_question_async_lead_and_independent_cross_check(real_env):
    """Real non-empty research projects asking general questions (e.g. threshold calibration)
    invoke Lead Agent (e.g. Neon) + Async Independent Reviewer (e.g. Codex) instead of blocking
    with a misleading dual-window JSON error, while keeping empty-project & dissent guards strict."""
    import time

    _, client, headers, _, tmp_path = real_env
    proj_dir = tmp_path / "proj_threshold"
    proj_dir.mkdir()
    (proj_dir / "threshold_notes.md").write_text(
        "# Threshold Calibration\nCandidate A: 3.5 PE (dark 0.018 Hz).\nCandidate B: 4.0 PE (dark 0.004 Hz).\n",
        encoding="utf-8",
    )
    p = client.post("/api/projects", headers=headers, json={"name": "阈值标定", "authorized_root": str(proj_dir)}).json()["project"]
    t = client.post(f"/api/projects/{p['id']}/tasks", headers=headers, json={"title": "阈值确认"}).json()["task"]

    # 1. With 0 verified agents -> honest blocked_unavailable (NOT misleading dual-window JSON error!)
    r0 = client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=headers,
        json={"goal_text": "确认一下阈值应该设定为多少"},
    ).json()["state"]
    assert r0["status"] == "blocked_unavailable"
    assert "双窗占有数" not in json.dumps(r0["final_summary"], ensure_ascii=False)
    assert r0["final_summary"].get("blocked_reason")

    # 2. Configure 2 verified live stubs (slow reviewer to observe mid-flight cross_checking!) -> async PASS!
    _configure_and_verify_stub(client, headers, "antigravity", ["acp", "--delay-ms=120"])
    _configure_and_verify_stub(client, headers, "codex", ["codex", "--delay-ms=450"])

    r_start = client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=headers,
        json={"goal_text": "确认一下阈值应该设定为多少", "lead_agent_id": "antigravity", "async_mode": True},
    ).json()
    assert r_start["async_started"] is True
    assert r_start["state"]["status"] == "running"
    assert r_start["state"]["lead_agent_id"] == "antigravity"

    saw_cross_checking = False
    final_st = None
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        cur = client.get(f"/api/tasks/{t['id']}/dispatch").json()["latest"]
        if cur["execution_status"] == "cross_checking":
            saw_cross_checking = True
            assert cur["final_summary"].get("lead_draft_ready") is True
            assert cur["final_summary"].get("lead_answer")
        if cur["status"] != "running":
            final_st = cur
            break
        time.sleep(0.06)

    assert saw_cross_checking is True, "Expected intermediate cross_checking state with Lead draft visible"
    assert final_st is not None
    assert final_st["status"] == "completed"
    assert final_st["final_summary"]["independent_review_passed"] is True
    assert final_st["final_summary"]["author_run_id"] != final_st["final_summary"]["reviewer_run_id"]
    assert "VERDICT: PASS" in final_st["final_summary"]["reviewer_notes"]

    # 3. Reviewer dissent (--reject-review) MUST block automatic pass and surface dissent honestly!
    _configure_and_verify_stub(client, headers, "codex", ["codex", "--reject-review"])
    r_dissent = client.post(
        f"/api/tasks/{t['id']}/dispatch",
        headers=headers,
        json={"goal_text": "确认一下阈值应该设定为多少", "lead_agent_id": "antigravity", "async_mode": False},
    ).json()["state"]
    assert r_dissent["status"] == "awaiting_decision"
    assert r_dissent["final_summary"]["independent_review_passed"] is False
    assert r_dissent["final_summary"]["fake_pass_blocked"] is True
    assert len(r_dissent["dissent"]) == 1
    assert "VERDICT: DISSENT" in r_dissent["final_summary"]["reviewer_notes"]
