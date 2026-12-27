"""Comprehensive M0 Acceptance & Adapter Contract Test Suite (T01–T10 + Security + MCP)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import LOCAL_SESSION_TOKEN, RuntimePaths, SYNTHETIC_DIR
from app.main import create_app
from app.security import PathSecurityError, resolve_authorized_path, sha256_file
from app.services.recompute import recompute_dual_window_occupancy, recompute_pmt_response_point


@pytest.fixture()
def env(tmp_path: Path):
    paths = RuntimePaths(tmp_path / "runtime")
    app = create_app(runtime_paths=paths, seed=True)
    client = TestClient(app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}
    return app, client, headers, app.state.paths


# ----------------------------------------------------------------------
# T01: Offline startup, synthetic figures, 4 providers + replay honesty
# ----------------------------------------------------------------------
def test_t01_offline_startup_and_four_providers(env):
    _, client, _, _ = env
    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    assert boot.json()["mode_label"] == "模拟"

    task_resp = client.get("/api/tasks/task-demo-01")
    assert task_resp.status_code == 200
    data = task_resp.json()
    artifact_ids = [a["id"] for a in data["artifacts"]]
    assert artifact_ids == ["N1", "N2", "B0"]

    # Every current revision PNG is readable and matches content hash
    for art in data["artifacts"]:
        rev_id = art["current_revision_id"]
        img = client.get(f"/api/revisions/{rev_id}/content")
        assert img.status_code == 200
        assert img.headers["content-type"] == "image/png"
        assert len(img.content) > 5000

    # Four real providers + replay registered honestly
    agents_resp = client.get("/api/agents")
    assert agents_resp.status_code == 200
    agents = {a["id"]: a for a in agents_resp.json()["agents"]}
    assert {"codex", "antigravity", "deepseek", "kimi", "replay"}.issubset(agents.keys())
    for real_id in ("codex", "antigravity", "deepseek", "kimi"):
        assert agents[real_id]["is_simulated"] is False
        assert agents[real_id]["can_dispatch_real_task"] is False
        assert agents[real_id]["capabilities"]["verified_local_isolation"] is False
    assert agents["replay"]["is_simulated"] is True
    assert agents["replay"]["probe_status"] == "simulated"
    assert agents["deepseek"]["probe_status"] == "unconfigured"


# ----------------------------------------------------------------------
# T02: Cross-figure linkage by stable object_id & row-order invariance
# ----------------------------------------------------------------------
def test_t02_cross_figure_linkage_and_row_order_invariance(env):
    _, client, _, _ = env
    state = client.get("/api/tasks/task-demo-01").json()
    arts = {a["id"]: a for a in state["artifacts"]}

    assert arts["N1"]["scene_id"] == arts["N2"]["scene_id"] == "scene_pmt_response"
    assert arts["B0"]["scene_id"] != arts["N2"]["scene_id"]

    n1_anchors = {anc["object_id"]: anc for anc in arts["N1"]["revisions"][0]["anchors"]}
    n2_anchors = {anc["object_id"]: anc for anc in arts["N2"]["revisions"][0]["anchors"]}
    b0_anchors = {anc["object_id"]: anc for anc in arts["B0"]["revisions"][0]["anchors"]}

    assert "pmt_1" in n1_anchors and "pmt_1" in n2_anchors
    assert "pmt_2" in n1_anchors and "pmt_2" in n2_anchors
    assert "pmt_1" not in b0_anchors
    assert n2_anchors["pmt_1"]["cross_artifact_map"].get("N1") == "pmt_1"

    # Normalized coordinates are strictly within [0, 1] and distinct per figure
    for anc in (n1_anchors["pmt_1"], n2_anchors["pmt_1"]):
        g = anc["geometry"]
        assert 0.0 <= g["x"] <= 1.0 and 0.0 <= g["y"] <= 1.0
    assert n1_anchors["pmt_1"]["geometry"] != n2_anchors["pmt_1"]["geometry"]

    # Shuffle N2 data row order and verify independent lookup still finds exact pmt_1 value!
    counts_doc = json.loads((SYNTHETIC_DIR / "evidence" / "counts_v1.json").read_text(encoding="utf-8"))
    shuffled = json.loads(json.dumps(counts_doc))
    shuffled["pmt_response_v1"]["rows"].reverse()
    res = recompute_pmt_response_point(shuffled, "/pmt_response_v1", "pmt_1", 0.842, atol=1e-3)
    assert res.passed is True
    assert res.computed_value == pytest.approx(0.842, abs=1e-6)


# ----------------------------------------------------------------------
# T03: UI persistence across restart & CoT / raw-image scrubbing
# ----------------------------------------------------------------------
def test_t03_ui_persistence_across_restart_and_scrubbing(tmp_path: Path):
    paths = RuntimePaths(tmp_path / "restart_runtime")
    app1 = create_app(runtime_paths=paths, seed=True)
    client1 = TestClient(app1)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}

    save = client1.put(
        "/api/ui-state",
        headers=headers,
        json={
            "artifact_id": "N1",
            "revision_id": "rev_n1_v1",
            "selected_object_id": "pmt_1",
            "left_width": 240,
            "right_width": 360,
            "theme": "dark",
            "worklog_open": False,
        },
    )
    assert save.status_code == 200

    # Verify CoT keys are stripped if someone sends them inside a finding payload
    snap = client1.get("/api/tasks/task-demo-01").json()["task"]["review_snapshot_id"]
    res = client1.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "post_finding",
            "expected_snapshot_id": snap,
            "actor_role": "reviewer",
            "payload": {
                "artifact_id": "N2",
                "target_revision_id": "rev_n2_v1",
                "severity": "question",
                "title": "分母是否为全部触发？",
                "anchor_snapshot": {
                    "anchor_type": "region",
                    "label": "图注区域",
                    "geometry": {"x": 0.12, "y": 0.78, "w": 0.4, "h": 0.1},
                    "thinking": "MUST_BE_STRIPPED_SECRET_COT",
                },
            },
        },
    )
    assert res.status_code == 200
    events_text = json.dumps(client1.get("/api/tasks/task-demo-01/events?format=json").json())
    assert "MUST_BE_STRIPPED_SECRET_COT" not in events_text

    # Re-create brand new FastAPI app pointing to same SQLite DB (simulating restart)
    app2 = create_app(runtime_paths=paths, seed=True)
    client2 = TestClient(app2)
    restored = client2.get("/api/bootstrap").json()["ui_state"]
    assert restored["artifact_id"] == "N1"
    assert restored["revision_id"] == "rev_n1_v1"
    assert restored["selected_object_id"] == "pmt_1"
    assert restored["left_width"] == 240
    assert restored["theme"] == "dark"


# ----------------------------------------------------------------------
# T04: Three independent invalidation scenarios + missing historical snapshot
# ----------------------------------------------------------------------
def test_t04_invalidation_scenarios_and_missing_snapshot(env):
    _, client, headers, _ = env

    # 4a: Missing historical snapshot MUST return 410 '旧版不可用', never substituting newer revision
    missing = client.get("/api/revisions/rev_b0_v0_missing/content")
    assert missing.status_code == 410
    assert "旧版不可用" in missing.json()["detail"]

    # 4b: Same-filename replacement of N2 -> creates new revision, invalidates N2 checks, preserves rev_n2_v1
    st0 = client.get("/api/tasks/task-demo-01").json()
    snap0 = st0["task"]["review_snapshot_id"]
    orig_n2_bytes = client.get("/api/revisions/rev_n2_v1/content").content

    sub = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "submit_revision",
            "expected_snapshot_id": snap0,
            "run_id": "run_author_sim_1",
            "payload": {
                "artifact_id": "N2",
                "use_synthetic_v2": True,
                "keep_same_filename": True,
                "impact_summary": "明确分母为全部 2000 次触发并更新图注",
                "addressed_finding_ids": ["fnd_demo_n2_denom"],
                "author_reply": "已在修订版图注和样本说明中补齐 N_trig = 2000 全部触发口径。",
            },
        },
    )
    assert sub.status_code == 200
    new_rev_id = sub.json()["data"]["new_revision_id"]
    snap1 = sub.json()["review_snapshot_id"]
    assert snap1 != snap0

    # Old revision bytes remain intact and distinct from new revision bytes
    assert client.get("/api/revisions/rev_n2_v1/content").content == orig_n2_bytes
    new_n2_bytes = client.get(f"/api/revisions/{new_rev_id}/content").content
    assert new_n2_bytes != orig_n2_bytes

    st1 = client.get("/api/tasks/task-demo-01").json()
    n2_checks = [c for c in st1["checks"] if c["artifact_id"] == "N2"]
    assert all(c["is_stale"] is True for c in n2_checks)
    # Old finding remains bound to rev_n2_v1 (does not drift onto new revision!)
    old_fnd = next(f for f in st1["findings"] if f["id"] == "fnd_demo_n2_denom")
    assert old_fnd["target_revision_id"] == "rev_n2_v1"
    assert old_fnd["status"] == "addressed"

    # 4c: Modify ONLY B0 input table (n_off_below: 1900 -> 1880) -> invalidates B0 recompute check
    mod_ev = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "update_evidence_counts",
            "expected_snapshot_id": snap1,
            "actor_role": "author",
            "payload": {"artifact_id": "B0", "section_key": "example_1", "updates": {"n_off_below": 1880}},
        },
    )
    assert mod_ev.status_code == 200
    snap2 = mod_ev.json()["review_snapshot_id"]
    assert snap2 != snap1
    b0_chk = next(c for c in client.get("/api/tasks/task-demo-01").json()["checks"] if c["id"] == "chk_b0_recomp")
    assert b0_chk["is_stale"] is True
    assert "1880" in (b0_chk["invalidated_reason"] or "")

    # Restore 1900 and re-verify pass before testing scenario 3 (sample selection only)
    client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "update_evidence_counts",
            "expected_snapshot_id": snap2,
            "actor_role": "author",
            "payload": {"artifact_id": "B0", "section_key": "example_1", "updates": {"n_off_below": 1900}},
        },
    )
    snap3 = client.get("/api/tasks/task-demo-01").json()["task"]["review_snapshot_id"]
    re_ok = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "run_recompute",
            "expected_snapshot_id": snap3,
            "actor_role": "reviewer",
            "payload": {"artifact_id": "B0"},
        },
    )
    assert re_ok.status_code == 200 and re_ok.json()["data"]["passed"] is True

    # 4d: Modify ONLY sample selection criteria -> invalidates B0 check again
    mod_sel = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "update_sample_selection",
            "expected_snapshot_id": snap3,
            "actor_role": "author",
            "payload": {"artifact_id": "B0", "selection_criteria": "all_triggers && daq_flag == 0 && run_quality == 'gold'"},
        },
    )
    assert mod_sel.status_code == 200
    assert mod_sel.json()["review_snapshot_id"] != snap3
    b0_chk_after = next(c for c in client.get("/api/tasks/task-demo-01").json()["checks"] if c["id"] == "chk_b0_recomp")
    assert b0_chk_after["is_stale"] is True


# ----------------------------------------------------------------------
# T05: Independent recomputation & "coincidentally right" denominator guard
# ----------------------------------------------------------------------
def test_t05_recompute_coincidentally_right_and_edge_cases():
    counts_doc = json.loads((SYNTHETIC_DIR / "evidence" / "counts_v1.json").read_text(encoding="utf-8"))

    # 1. Correct values pass
    ok = recompute_dual_window_occupancy(
        counts_doc,
        pointer="/example_1",
        reported={"n_on_total": 2000, "n_off_total": 2000, "p0_on": 0.86, "p0_off": 0.95},
        expected=0.09953,
        atol=5e-6,
    )
    assert ok.passed is True
    assert ok.computed_value == pytest.approx(0.0995295953, abs=1e-9)

    # 2. "Result coincidentally right": both denominators = 2500, p0_on = 0.688, p0_off = 0.76
    # Ratio 0.688 / 0.76 == 0.86 / 0.95 -> final mu_corr matches 0.09953, MUST STILL FAIL!
    tricky = recompute_dual_window_occupancy(
        counts_doc,
        pointer="/example_1",
        reported={"n_on_total": 2500, "n_off_total": 2500, "p0_on": 0.688, "p0_off": 0.76},
        expected=0.09953,
        atol=5e-6,
    )
    assert tricky.passed is False
    assert tricky.status == "fail"
    assert any("报告分母 2500 与证据 2000 不符" in f for f in tricky.failures)

    # 3. Missing reference count -> missing_evidence (never default to 0)
    missing_doc = {"example_1": {"n_triggers": 2000, "n_on_below": 1720}}
    miss = recompute_dual_window_occupancy(
        missing_doc,
        pointer="/example_1",
        reported={"n_on_total": 2000, "n_off_total": 2000, "p0_on": 0.86, "p0_off": 0.95},
        expected=0.09953,
    )
    assert miss.passed is False
    assert miss.status == "missing_evidence"

    # 4. Zero denominator -> fail
    zero_doc = {"example_1": {"n_triggers": 0, "n_on_below": 0, "n_off_below": 0}}
    zero = recompute_dual_window_occupancy(
        zero_doc,
        pointer="/example_1",
        reported={"n_on_total": 0, "n_off_total": 0, "p0_on": 0.0, "p0_off": 0.0},
        expected=0.09953,
    )
    assert zero.passed is False

    # 5. Wrong expected conclusion -> fail
    wrong_val = recompute_dual_window_occupancy(
        counts_doc,
        pointer="/example_1",
        reported={"n_on_total": 2000, "n_off_total": 2000, "p0_on": 0.86, "p0_off": 0.95},
        expected=0.11200,
        atol=5e-6,
    )
    assert wrong_val.passed is False

    # 6. Unpaired trigger IDs -> fail
    unpaired = json.loads(json.dumps(counts_doc))
    unpaired["example_1"]["trigger_ids_off"][0] = 999999
    unp = recompute_dual_window_occupancy(
        unpaired,
        pointer="/example_1",
        reported={"n_on_total": 2000, "n_off_total": 2000, "p0_on": 0.86, "p0_off": 0.95},
        expected=0.09953,
    )
    assert unp.passed is False


# ----------------------------------------------------------------------
# T06: Two-round confirmation, blocking rules, independent tracks & MCP parity
# ----------------------------------------------------------------------
def test_t06_two_round_confirmation_and_independent_tracks(env):
    _, client, headers, _ = env
    st = client.get("/api/tasks/task-demo-01").json()
    snap = st["task"]["review_snapshot_id"]

    # Raise a blocking finding on N2
    fnd_res = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "post_finding",
            "expected_snapshot_id": snap,
            "run_id": "run_reviewer_sim_1",
            "payload": {
                "artifact_id": "N2",
                "target_revision_id": "rev_n2_v1",
                "severity": "blocking",
                "title": "分母口径阻断意见",
            },
        },
    )
    assert fnd_res.status_code == 200
    blocker_id = fnd_res.json()["data"]["finding_id"]

    # Approve while blocking finding open -> 422
    v_block = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "vote",
            "expected_snapshot_id": snap,
            "run_id": "run_reviewer_sim_1",
            "payload": {"decision": "approve", "basis": "尝试跳过阻断意见"},
        },
    )
    assert v_block.status_code == 422

    # Author attempting to self-resolve -> 403
    self_res = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "resolve_finding",
            "expected_snapshot_id": snap,
            "run_id": "run_author_sim_1",
            "payload": {"finding_id": blocker_id, "status": "resolved"},
        },
    )
    assert self_res.status_code == 403

    # Role spoofing (author run_id pretending to be reviewer) -> 403
    spoof = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "resolve_finding",
            "expected_snapshot_id": snap,
            "run_id": "run_author_sim_1",
            "actor_role": "reviewer",
            "payload": {"finding_id": blocker_id, "status": "resolved"},
        },
    )
    assert spoof.status_code == 403

    # Reviewer resolves blocker and marks pending mandatory check pass
    assert client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "resolve_finding",
            "expected_snapshot_id": snap,
            "run_id": "run_reviewer_sim_1",
            "payload": {"finding_id": blocker_id, "status": "resolved"},
        },
    ).status_code == 200

    assert client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "update_checklist",
            "expected_snapshot_id": snap,
            "run_id": "run_reviewer_sim_1",
            "payload": {"check_id": "chk_n2_sample", "status": "pass", "reason": "样本口径核验通过"},
        },
    ).status_code == 200

    # Stale snapshot vote -> 409
    stale_v = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "vote",
            "expected_snapshot_id": "snap_outdated_0000",
            "run_id": "run_author_sim_1",
            "payload": {"decision": "approve", "basis": "旧快照投票"},
        },
    )
    assert stale_v.status_code == 409

    # Round 1: Author approves
    r1_a = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "vote",
            "expected_snapshot_id": snap,
            "run_id": "run_author_sim_1",
            "payload": {"decision": "approve", "confirmation_round": 1, "basis": "作者第1轮核对无误"},
        },
    )
    assert r1_a.status_code == 200

    # Duplicate vote by author in Round 1 -> 409 (cannot count as Round 2!)
    r1_dup = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "vote",
            "expected_snapshot_id": snap,
            "run_id": "run_author_sim_1",
            "payload": {"decision": "approve", "confirmation_round": 1, "basis": "重复投递"},
        },
    )
    assert r1_dup.status_code == 409

    # Author trying Round 2 before reviewer completes Round 1 -> 422
    r2_early = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "vote",
            "expected_snapshot_id": snap,
            "run_id": "run_author_sim_1",
            "payload": {"decision": "approve", "confirmation_round": 2, "basis": "抢跑第2轮"},
        },
    )
    assert r2_early.status_code == 422

    # Round 1: Reviewer approves via MCP facade (proving identical closing rules!)
    r1_r = client.post(
        "/api/mcp/call",
        headers=headers,
        json={
            "tool_name": "vote_stop",
            "arguments": {
                "task_id": "task-demo-01",
                "expected_snapshot_id": snap,
                "run_id": "run_reviewer_sim_1",
                "decision": "approve",
                "confirmation_round": 1,
                "basis": "审核第1轮独立复核通过",
            },
        },
    )
    assert r1_r.status_code == 200
    assert r1_r.json()["result"]["data"]["state"] == "CONFIRMING"

    # Round 2: Author + Reviewer -> CLOSED
    r2_a = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "vote",
            "expected_snapshot_id": snap,
            "run_id": "run_author_sim_1",
            "payload": {"decision": "approve", "confirmation_round": 2, "basis": "作者第2轮复核确认"},
        },
    )
    assert r2_a.status_code == 200
    assert r2_a.json()["data"]["state"] == "CONFIRMING"

    r2_r = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "vote",
            "expected_snapshot_id": snap,
            "run_id": "run_reviewer_sim_1",
            "payload": {"decision": "approve", "confirmation_round": 2, "basis": "审核第2轮复核确认结案"},
        },
    )
    assert r2_r.status_code == 200
    assert r2_r.json()["data"]["state"] == "CLOSED"

    # Independent signoff tracks: figure_approved=True MUST NOT auto-infer numeric_approved or ppt_updated!
    tr = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "update_signoff_track",
            "expected_snapshot_id": snap,
            "run_id": "run_reviewer_sim_1",
            "payload": {"track": "figure_approved", "value": True},
        },
    )
    assert tr.status_code == 200
    tracks = client.get("/api/tasks/task-demo-01").json()["task"]["signoff_tracks"]
    assert tracks["figure_approved"] is True
    assert tracks["numeric_approved"] is False
    assert tracks["ppt_updated"] is False


# ----------------------------------------------------------------------
# T07: Sandbox policy guard, Host/Origin/Session checks & Path Traversal
# ----------------------------------------------------------------------
def test_t07_sandbox_policy_and_security(env):
    _, client, headers, _ = env
    snap = client.get("/api/tasks/task-demo-01").json()["task"]["review_snapshot_id"]

    # Reviewer trying to write protected directory -> 403 + explicit unverified local isolation note
    sb = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "test_sandbox_violation",
            "expected_snapshot_id": snap,
            "run_id": "run_reviewer_sim_1",
            "payload": {"attempted_operation": "write_protected_dir"},
        },
    )
    assert sb.status_code == 403
    assert "未验证" in sb.json()["detail"]

    # Missing session header on mutating request -> 403
    no_tok = client.post(
        "/api/tasks/task-demo-01/actions",
        json={"action_type": "pause", "payload": {}},
    )
    assert no_tok.status_code == 403

    # Cross-site Origin -> 403
    bad_origin = client.get("/api/agents", headers={"Origin": "https://evil.example"})
    assert bad_origin.status_code == 403

    # Non-loopback Host -> 403
    bad_host = client.get("/api/agents", headers={"Host": "evil.example:8765"})
    assert bad_host.status_code == 403

    # Path traversal & absolute path defenses
    with pytest.raises(PathSecurityError):
        resolve_authorized_path(SYNTHETIC_DIR, "../../config/agents.template.json")
    with pytest.raises(PathSecurityError):
        resolve_authorized_path(SYNTHETIC_DIR, "C:/Windows/System32/drivers/etc/hosts")
    with pytest.raises(PathSecurityError):
        resolve_authorized_path(SYNTHETIC_DIR, r"\\server\share\secret.txt")


# ----------------------------------------------------------------------
# T08: Cancel run rejects late writes, idempotency & SSE cursor resume
# ----------------------------------------------------------------------
def test_t08_cancel_run_idempotency_and_cursor_resume(env):
    _, client, headers, _ = env
    st = client.get("/api/tasks/task-demo-01").json()
    snap = st["task"]["review_snapshot_id"]
    cursor0 = st["event_cursor"]

    # Idempotent replay returns exact same finding_id without duplicating
    req_id = f"req_{uuid.uuid4().hex[:8]}"
    body = {
        "action_type": "post_finding",
        "request_id": req_id,
        "expected_snapshot_id": snap,
        "run_id": "run_reviewer_sim_1",
        "payload": {"artifact_id": "N1", "target_revision_id": "rev_n1_v1", "severity": "minor", "title": "幂等测试意见"},
    }
    first = client.post("/api/tasks/task-demo-01/actions", headers=headers, json=body)
    second = client.post("/api/tasks/task-demo-01/actions", headers=headers, json=body)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["data"]["finding_id"] == second.json()["data"]["finding_id"]

    # Cancel reviewer run, then attempt late finding write -> rejected 409
    c = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={"action_type": "cancel_run", "actor_role": "human", "payload": {"target_run_id": "run_reviewer_sim_1", "status": "cancelled"}},
    )
    assert c.status_code == 200

    late = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "post_finding",
            "expected_snapshot_id": snap,
            "run_id": "run_reviewer_sim_1",
            "payload": {"artifact_id": "N1", "target_revision_id": "rev_n1_v1", "severity": "major", "title": "迟到写入"},
        },
    )
    assert late.status_code == 409
    assert late.json()["code"] == "late_write_rejected"

    # Incremental event resume strictly returns events > cursor0
    ev_resp = client.get(f"/api/tasks/task-demo-01/events?after={cursor0}&format=json")
    assert ev_resp.status_code == 200
    evts = ev_resp.json()["events"]
    assert len(evts) >= 2
    assert all(e["seq"] > cursor0 for e in evts)


# ----------------------------------------------------------------------
# T09: All 4 adapters replay 4 scenarios + Kimi late update + chat isolation
# ----------------------------------------------------------------------
def test_t09_four_adapters_replay_and_chat_isolation(env):
    _, client, headers, _ = env
    for agent_id in ("codex", "antigravity", "deepseek", "kimi"):
        for scenario in ("normal", "permission_denied", "no_vision", "missing_auth"):
            res = client.post(
                f"/api/agents/{agent_id}/simulate",
                headers=headers,
                json={"task_id": "task-demo-01", "scenario": scenario, "artifact_id": "N2", "revision_id": "rev_n2_v1"},
            )
            assert res.status_code == 200
            sim = res.json()["simulation"]
            assert sim["is_simulated"] is True
            assert sim["counts_as_real_probe"] is False
            if agent_id == "kimi" and scenario == "normal":
                assert any(e["payload"].get("is_background_late") for e in sim["events"])

    # Verify real probe status was NOT falsified by replay simulations
    agents = {a["id"]: a for a in client.get("/api/agents").json()["agents"]}
    assert agents["deepseek"]["probe_status"] == "unconfigured"
    assert agents["codex"]["can_dispatch_real_task"] is False

    # Antigravity forbids selecting unavailable model (no silent fallback)
    bad_model = client.put(
        "/api/agents/antigravity/config",
        headers=headers,
        json={"model_id": "nonexistent-model-xyz"},
    )
    assert bad_model.status_code == 400

    # Per-agent isolated chat sessions: sending to Codex must NOT appear in Antigravity chat!
    c1 = client.post(
        "/api/tasks/task-demo-01/chat/codex",
        headers=headers,
        json={"content": "请复核 B0 分母", "artifact_id": "B0", "revision_id": "rev_b0_v1", "scenario": "normal"},
    )
    assert c1.status_code == 200
    agy_chat = client.get("/api/tasks/task-demo-01/chat/antigravity").json()
    assert len(agy_chat["messages"]) == 0


# ----------------------------------------------------------------------
# T10: Read-only legacy AGENT_SYNC.md import & sanitized export
# ----------------------------------------------------------------------
def test_t10_legacy_import_readonly_and_sanitized_export(env):
    _, client, headers, paths = env
    src_file = SYNTHETIC_DIR / "legacy_agent_sync.md"
    before_sha = sha256_file(src_file)
    before_text = src_file.read_text(encoding="utf-8")

    imp = client.post(
        "/api/tasks/task-demo-01/import-legacy",
        headers=headers,
        json={"relative_path": "legacy_agent_sync.md"},
    )
    assert imp.status_code == 200
    imp_data = imp.json()["import"]
    assert len(imp_data["parsed_records"]) == 3
    assert len(imp_data["unparseable_segments"]) >= 1
    assert "UNPARSEABLE LEGACY SCRATCHPAD BLOCK" in imp_data["unparseable_segments"][0]["raw_text"]
    # Legacy approval votes MUST NOT count as active task votes
    votes = client.get("/api/tasks/task-demo-01").json()["votes"]
    assert len(votes) == 0
    # Source file completely untouched!
    assert sha256_file(src_file) == before_sha
    assert src_file.read_text(encoding="utf-8") == before_text

    # Add a human ruling to verify export clearly separates 已核验 / 未核验 / 人工裁决
    ruling = client.post(
        "/api/tasks/task-demo-01/actions",
        headers=headers,
        json={
            "action_type": "human_ruling",
            "actor_role": "human",
            "payload": {"override_reason": "合成演示例外放行核查", "return_state": "REVIEW"},
        },
    )
    assert ruling.status_code == 200

    for fmt in ("markdown", "json", "presentation_note"):
        exp = client.post(
            "/api/tasks/task-demo-01/export",
            headers=headers,
            json={"format": fmt, "artifact_id": "B0"},
        )
        assert exp.status_code == 200
        ex_data = exp.json()["export"]
        assert ex_data["contains_image_bytes"] is False
        assert "data:image/" not in ex_data["content"]
        assert (paths.exports_dir / ex_data["filename"]).exists()
        if fmt == "markdown":
            assert "[已核验]" in ex_data["content"]
            assert "[未核验" in ex_data["content"]
            assert "[人工裁决]" in ex_data["content"]
