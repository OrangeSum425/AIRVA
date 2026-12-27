"""Unit contract tests for all four real Agent adapters + Replay adapter (Section 6)."""

from __future__ import annotations

import pytest

from app.adapters.antigravity import AntigravityACPAdapter
from app.adapters.base import AgentProfileConfig
from app.adapters.codex import CodexAppServerAdapter
from app.adapters.deepseek import DeepSeekHarnessACPAdapter
from app.adapters.kimi import KimiCodeACPAdapter
from app.adapters.replay import ReplayAdapter, VALID_REPLAY_SCENARIOS


def _make_profile(
    agent_id: str,
    transport: str,
    executable: str,
    args: list[str],
    model_id: str,
    available_models: list[str],
    runtime_cwd: str | None = None,
) -> AgentProfileConfig:
    return AgentProfileConfig(
        id=agent_id,
        display_name=agent_id,
        transport=transport,
        role_default="reviewer",
        executable=executable,
        args=args,
        runtime_cwd=runtime_cwd,
        config_source="test",
        model_id=model_id,
        available_models=available_models,
    )


def test_codex_adapter_contract():
    ad = CodexAppServerAdapter()
    prof = _make_profile("codex", "codex_app_server", "nonexistent_codex_bin_xyz", ["app-server"], "gpt-6.3-astra", ["gpt-6.3-astra"])
    assert ad.validate_config(prof) == []
    probe = ad.probe(prof)
    assert probe.status == "not_detected"
    assert probe.available is False
    assert probe.capabilities.verified_local_isolation is False
    assert probe.capabilities.protocol_support["mcp"] is True

    # Missing executable fails config validation cleanly
    bad = _make_profile("codex", "codex_app_server", "", [], "", [])
    assert len(ad.validate_config(bad)) >= 2


def test_antigravity_adapter_contract_forbids_silent_model_fallback():
    ad = AntigravityACPAdapter()
    prof = _make_profile("antigravity", "acp", "nonexistent_agy_xyz", ["acp"], "gemini-4-neon", ["gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"])
    assert ad.validate_config(prof) == []
    caps = ad.capability_sample("gemini-4-neon")
    assert caps.protocol_support["history_replay"] is False
    assert caps.model_available["selected_model_vision"] is True

    bad_model = _make_profile("antigravity", "acp", "agy", ["acp"], "other-model", ["gemini-4-neon"])
    issues = ad.validate_config(bad_model)
    assert any("禁止静默换模型" in msg for msg in issues)


def test_deepseek_adapter_separate_runtime_cwd_and_shell_injection_guard():
    ad = DeepSeekHarnessACPAdapter()
    unconf = _make_profile("deepseek", "acp", "", ["dsh", "--profile", "acp"], "deepseek-v4-pro", ["deepseek-v4-pro", "deepseek-flash"], runtime_cwd="")
    probe = ad.probe(unconf)
    assert probe.status == "unconfigured"
    assert probe.capabilities.model_available["selected_model_vision"] is False
    # DeepSeek-V4.1-Flash (`deepseek-flash`) supports native multimodal vision
    assert ad.capability_sample("deepseek-flash").model_available["selected_model_vision"] is True

    # Spawn spec separates runtime_cwd from task_workspace and disables shell=True
    conf = _make_profile("deepseek", "acp", "pnpm", ["dsh", "--profile", "acp"], "deepseek-v4-pro", ["deepseek-v4-pro"], runtime_cwd="/opt/deepseek-harness")
    spec = ad.build_spawn_spec(conf, task_workspace="/tmp/authorized_task_dir")
    assert spec["shell"] is False
    assert spec["argv"] == ["pnpm", "dsh", "--profile", "acp"]
    assert spec["runtime_cwd"] == "/opt/deepseek-harness"
    assert spec["task_workspace"] == "/tmp/authorized_task_dir"

    # Rejects shell metacharacters in executable
    evil = _make_profile("deepseek", "acp", "pnpm; rm -rf /", ["dsh"], "deepseek-v4-pro", ["deepseek-v4-pro"], runtime_cwd="/tmp")
    with pytest.raises(ValueError):
        ad.build_spawn_spec(evil, "/tmp")


def test_kimi_adapter_distinguishes_vision_models_and_history():
    ad = KimiCodeACPAdapter()
    caps_k31 = ad.capability_sample("k3.1-pro")
    caps_k32 = ad.capability_sample("k3.2-flash")
    caps_text_only = ad.capability_sample("custom-text-only")
    assert caps_k31.protocol_support["history_replay"] is True
    assert caps_k31.model_available["selected_model_vision"] is True
    assert caps_k32.model_available["selected_model_vision"] is True
    assert caps_text_only.model_available["selected_model_vision"] is False


def test_replay_adapter_all_scenarios_marked_simulated():
    rep = ReplayAdapter()
    prof = _make_profile("kimi", "acp", "kimi", ["acp"], "k3.1-pro", ["k3.1-pro"])
    sess = rep.open(prof, workspace="synthetic_demo", role="extra_reviewer", policy={})
    assert rep.resume(sess) is sess

    for sc in VALID_REPLAY_SCENARIOS:
        run_id = rep.start_turn(sess, {"scenario": sc, "artifact_id": "N2", "revision_id": "rev_n2_v1"})
        assert run_id.startswith("run_sim_kimi_")

    all_evts = rep.events(sess, 0)
    assert all(e.is_simulated is True for e in all_evts)
    # Kimi normal scenario emits isolated background late update
    assert any(e.is_background_late for e in all_evts)
    assert rep.close(sess) == "closed"
    assert rep.resume(sess) == "unsupported"


def test_model_and_reasoning_effort_switching_contract(tmp_path):
    from fastapi.testclient import TestClient
    from app.config import LOCAL_SESSION_TOKEN, RuntimePaths
    from app.main import create_app

    paths = RuntimePaths(tmp_path / "effort_rt")
    app = create_app(runtime_paths=paths, seed=True)
    client = TestClient(app)
    headers = {"X-Workbench-Session": LOCAL_SESSION_TOKEN}

    # 1. Default 2026-12 official lineup check + valid switch: Codex gpt-6.3-astra + xhigh
    init_agents = {a["id"]: a for a in client.get("/api/agents").json()["agents"]}
    assert init_agents["codex"]["model_id"] == "gpt-6.3-astra"
    assert init_agents["antigravity"]["model_id"] == "gemini-4-neon"
    assert init_agents["deepseek"]["model_id"] == "deepseek-v4-pro"
    assert init_agents["kimi"]["model_id"] == "k3.1-pro"
    assert len(init_agents["codex"]["native_capabilities"]) >= 4

    ok = client.put(
        "/api/agents/codex/config",
        headers=headers,
        json={"model_id": "gpt-6.3-astra", "reasoning_effort": "xhigh"},
    )
    assert ok.status_code == 200
    assert ok.json()["agent"]["model_id"] == "gpt-6.3-astra"
    assert ok.json()["agent"]["reasoning_effort"] == "xhigh"

    # 2. Invalid effort for model (gemini-4-carbon does NOT support xhigh) -> rejected 400 without silent downgrade!
    bad = client.put(
        "/api/agents/antigravity/config",
        headers=headers,
        json={"model_id": "gemini-4-carbon", "reasoning_effort": "xhigh"},
    )
    assert bad.status_code == 400
    assert "禁止静默降档" in bad.json()["detail"]

    # 3. Set DeepSeek V4 Pro to 'max', then switch ONLY model_id to deepseek-flash -> auto-aligns to 'medium' and enables vision
    ds_max = client.put(
        "/api/agents/deepseek/config",
        headers=headers,
        json={"model_id": "deepseek-v4-pro", "reasoning_effort": "max"},
    )
    assert ds_max.status_code == 200 and ds_max.json()["agent"]["reasoning_effort"] == "max"
    ds = client.put(
        "/api/agents/deepseek/config",
        headers=headers,
        json={"model_id": "deepseek-flash"},
    )
    assert ds.status_code == 200
    assert ds.json()["agent"]["reasoning_effort"] == "medium"
    assert ds.json()["agent"]["capabilities"]["model_available"]["selected_model_vision"] is True

    # 3b. Adding a custom model ID dynamically works cleanly
    custom = client.put(
        "/api/agents/kimi/config",
        headers=headers,
        json={"available_models": ["k3.1-pro", "k3.2-flash", "k3-custom-lab"], "model_id": "k3-custom-lab"},
    )
    assert custom.status_code == 200
    assert custom.json()["agent"]["model_id"] == "k3-custom-lab"

    # 4. Chat message records exact model_id and reasoning_effort and persists across restart
    chat_res = client.post(
        "/api/tasks/task-demo-01/chat/codex",
        headers=headers,
        json={"content": "请以极高思考强度复核 B0", "artifact_id": "B0", "revision_id": "rev_b0_v1"},
    )
    assert chat_res.status_code == 200
    assert chat_res.json()["model_id"] == "gpt-6.3-astra"
    assert chat_res.json()["reasoning_effort"] == "xhigh"
    msgs = chat_res.json()["chat"]["messages"]
    assert msgs[-1]["model_id"] == "gpt-6.3-astra"
    assert msgs[-1]["reasoning_effort"] == "xhigh"

    # Restart fresh app instance -> verify model + effort + custom model persisted in SQLite
    app2 = create_app(runtime_paths=paths, seed=True)
    client2 = TestClient(app2)
    agents2 = {a["id"]: a for a in client2.get("/api/agents").json()["agents"]}
    assert agents2["codex"]["model_id"] == "gpt-6.3-astra"
    assert agents2["codex"]["reasoning_effort"] == "xhigh"
    assert agents2["deepseek"]["model_id"] == "deepseek-flash"
    assert agents2["deepseek"]["reasoning_effort"] == "medium"
    assert agents2["kimi"]["model_id"] == "k3-custom-lab"

