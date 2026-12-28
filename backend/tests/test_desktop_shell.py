"""Unit tests for the native desktop launcher & bridge contracts (no GUI window required)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from app.config import REPO_ROOT, RuntimePaths
from app.main import create_app


def _load_launcher_module():
    launcher_path = REPO_ROOT / "desktop" / "launcher.py"
    spec = importlib.util.spec_from_file_location("desktop_launcher", str(launcher_path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_desktop_port_and_geometry_persistence(tmp_path: Path):
    mod = _load_launcher_module()
    port = mod.find_free_loopback_port()
    assert 1024 <= port <= 65535

    geom_file = tmp_path / "desktop_window_state.json"
    default_geom = mod.load_window_geometry(geom_file)
    assert default_geom["width"] == 1366 and default_geom["height"] == 820

    geom_file.write_text('{"width": 1280, "height": 800, "x": 100, "y": 80}', encoding="utf-8")
    loaded = mod.load_window_geometry(geom_file)
    assert loaded == {"width": 1280, "height": 800, "x": 100, "y": 80}


def test_single_instance_mutex_blocks_duplicate_launch(tmp_path: Path):
    mod = _load_launcher_module()
    g1 = mod.SingleInstanceGuard(tmp_path / "airva_user_data")
    g2 = mod.SingleInstanceGuard(tmp_path / "airva_user_data")
    try:
        assert g1.try_acquire() is True
        assert g2.try_acquire() is False
    finally:
        g1.release()
    # After release, a new instance can acquire cleanly
    g3 = mod.SingleInstanceGuard(tmp_path / "airva_user_data")
    try:
        assert g3.try_acquire() is True
    finally:
        g3.release()


def test_desktop_api_missing_snapshot_guard_and_info(tmp_path: Path):
    mod = _load_launcher_module()
    paths = RuntimePaths(tmp_path / "rt")
    app = create_app(runtime_paths=paths, seed=True)
    api = mod.DesktopApi(app.state, port=18765, session_token="tok_test", window_title="Test")

    info = api.get_info()
    assert info["isDesktop"] is True
    assert info["apiBaseUrl"] == "http://127.0.0.1:18765"
    assert info["sessionToken"] == "tok_test"

    # Missing historical snapshot MUST return ok=False with '旧版不可用' without ever opening dialog or returning v1
    res = api.save_revision_image("rev_b0_v0_missing", "B0_v0.png")
    assert res["ok"] is False
    assert "旧版不可用" in res["detail"]


def test_desktop_notification_target_deeplink(tmp_path: Path):
    from datetime import datetime, timedelta, timezone
    from fastapi.testclient import TestClient
    from app.config import LOCAL_SESSION_TOKEN

    mod = _load_launcher_module()
    paths = RuntimePaths(tmp_path / "rt_notif", workspace_mode="real")
    app = create_app(runtime_paths=paths, seed=False, initial_mode="real")
    client = TestClient(app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}

    # Two distinct projects, each with its own approval (one active, one expired)
    d1, d2 = tmp_path / "notif_p1", tmp_path / "notif_p2"
    d1.mkdir()
    d2.mkdir()
    p1 = client.post("/api/projects", headers=headers, json={"name": "通知项目A", "authorized_root": str(d1)}).json()["project"]
    p2 = client.post("/api/projects", headers=headers, json={"name": "通知项目B", "authorized_root": str(d2)}).json()["project"]
    t1 = client.post(f"/api/projects/{p1['id']}/tasks", headers=headers, json={"title": "任务A"}).json()["task"]
    t2 = client.post(f"/api/projects/{p2['id']}/tasks", headers=headers, json={"title": "任务B"}).json()["task"]

    a1 = client.post(
        "/api/approvals",
        headers=headers,
        json={"project_id": p1["id"], "task_id": t1["id"], "category": "scientific_ruling", "title": "项目A裁决"},
    ).json()["approval"]
    past = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    a2 = client.post(
        "/api/approvals",
        headers=headers,
        json={"project_id": p2["id"], "task_id": t2["id"], "category": "scientific_ruling", "title": "项目B已过期裁决", "expires_at": past},
    ).json()["approval"]

    # Save unsent draft in Project B session to prove clicking older Notification A preserves Project B draft!
    sess_b = client.post(f"/api/tasks/{t2['id']}/sessions", headers=headers, json={"agent_profile_id": "codex", "title": "B会话"}).json()["session"]
    client.put(f"/api/sessions/{sess_b['id']}/view", headers=headers, json={"draft_text": "项目B未发送草稿_KEEP"})

    tray_holder = {}
    api = mod.DesktopApi(app.state, port=18766, session_token="tok_notif", window_title="Test", tray_holder=tray_holder)
    captured_js: list[str] = []

    class FakeWindow:
        def evaluate_js(self, script: str):
            captured_js.append(script)
            return True

    api.attach_window(FakeWindow())
    # Sequential notifications from Project A, then Project B (B MUST NOT overwrite A!)
    na = api.notify("待处理", "通知项目A有一项审批", f'{{"project_id":"{p1["id"]}","approval_id":"{a1["id"]}","view":"inbox"}}')
    nb = api.notify("待处理", "通知项目B有一项审批", f'{{"project_id":"{p2["id"]}","approval_id":"{a2["id"]}","view":"inbox"}}')
    assert len(api.list_notifications()) == 2

    # Click OLDER Notification A first -> routes strictly back to Project A's approval while Project B draft stays intact!
    assert api.navigate_to_notification(na["notificationId"]) is True
    assert p1["id"] in captured_js[-1] and a1["id"] in captured_js[-1] and "__airvaNavigateTarget" in captured_js[-1]
    assert client.get(f"/api/sessions/{sess_b['id']}").json()["view"]["draft_text"] == "项目B未发送草稿_KEEP"

    # Click Notification B (expired) -> navigates to read-only expired item (409 on decision!)
    assert api.navigate_to_notification(nb["notificationId"]) is True
    assert p2["id"] in captured_js[-1] and a2["id"] in captured_js[-1]
    assert client.post(
        f"/api/inbox/{a2['id']}/decisions",
        headers=headers,
        json={"decision_choice": "adopt_with_reason", "reason": "过期尝试"},
    ).status_code == 409
    assert client.get(f"/api/inbox/{a2['id']}").json()["approval"]["status"] == "expired"
    assert client.get(f"/api/inbox/{a2['id']}").json()["approval"]["can_decide"] is False
