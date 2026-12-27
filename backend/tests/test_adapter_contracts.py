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
    prof = _make_profile("codex", "codex_app_server", "nonexistent_codex_bin_xyz", ["app-server"], "gpt-5-codex", ["gpt-5-codex"])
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
    prof = _make_profile("antigravity", "acp", "nonexistent_agy_xyz", ["acp"], "gemini-neon", ["gemini-neon", "gemini-carbon"])
    assert ad.validate_config(prof) == []
    caps = ad.capability_sample("gemini-neon")
    assert caps.protocol_support["history_replay"] is False
    assert caps.model_available["selected_model_vision"] is True

    bad_model = _make_profile("antigravity", "acp", "agy", ["acp"], "other-model", ["gemini-neon"])
    issues = ad.validate_config(bad_model)
    assert any("禁止静默换模型" in msg for msg in issues)


def test_deepseek_adapter_separate_runtime_cwd_and_shell_injection_guard():
    ad = DeepSeekHarnessACPAdapter()
    unconf = _make_profile("deepseek", "acp", "", ["dsh", "--profile", "acp"], "deepseek-reasoner", ["deepseek-reasoner"], runtime_cwd="")
    probe = ad.probe(unconf)
    assert probe.status == "unconfigured"
    assert probe.capabilities.protocol_support["vision"] is False
    assert probe.capabilities.model_available["selected_model_vision"] is False

    # Spawn spec separates runtime_cwd from task_workspace and disables shell=True
    conf = _make_profile("deepseek", "acp", "pnpm", ["dsh", "--profile", "acp"], "deepseek-reasoner", ["deepseek-reasoner"], runtime_cwd="/opt/deepseek-harness")
    spec = ad.build_spawn_spec(conf, task_workspace="/tmp/authorized_task_dir")
    assert spec["shell"] is False
    assert spec["argv"] == ["pnpm", "dsh", "--profile", "acp"]
    assert spec["runtime_cwd"] == "/opt/deepseek-harness"
    assert spec["task_workspace"] == "/tmp/authorized_task_dir"

    # Rejects shell metacharacters in executable
    evil = _make_profile("deepseek", "acp", "pnpm; rm -rf /", ["dsh"], "deepseek-reasoner", ["deepseek-reasoner"], runtime_cwd="/tmp")
    with pytest.raises(ValueError):
        ad.build_spawn_spec(evil, "/tmp")


def test_kimi_adapter_distinguishes_vision_models_and_history():
    ad = KimiCodeACPAdapter()
    caps_text = ad.capability_sample("kimi-k2")
    caps_vis = ad.capability_sample("kimi-k2-vision")
    assert caps_text.protocol_support["history_replay"] is True
    assert caps_text.model_available["selected_model_vision"] is False
    assert caps_vis.model_available["selected_model_vision"] is True


def test_replay_adapter_all_scenarios_marked_simulated():
    rep = ReplayAdapter()
    prof = _make_profile("kimi", "acp", "kimi", ["acp"], "kimi-k2", ["kimi-k2"])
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
