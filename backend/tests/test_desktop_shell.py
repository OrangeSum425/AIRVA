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
    g1 = mod.SingleInstanceGuard(tmp_path / "mira_user_data")
    g2 = mod.SingleInstanceGuard(tmp_path / "mira_user_data")
    try:
        assert g1.try_acquire() is True
        assert g2.try_acquire() is False
    finally:
        g1.release()
    # After release, a new instance can acquire cleanly
    g3 = mod.SingleInstanceGuard(tmp_path / "mira_user_data")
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
