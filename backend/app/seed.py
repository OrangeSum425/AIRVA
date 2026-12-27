"""Deterministic synthetic workspace seeder for M0 offline demonstration.

Populates SQLite from data/synthetic/manifest.json and counts_v1.json on first run.
Zero network calls, zero credentials, 100% synthetic data clearly marked '合成示例'.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import REPO_ROOT, SYNTHETIC_DIR
from .db import Database, append_event, refresh_task_snapshot, utc_now_iso
from .security import SnapshotStore
from .services.recompute import recompute_dual_window_occupancy


def seed_synthetic_workspace(db: Database, snapshots: SnapshotStore) -> None:
    """Idempotently populate the M0 synthetic demo workspace if empty."""
    with db.readonly() as conn:
        exists = conn.execute("SELECT COUNT(*) AS c FROM tasks WHERE id = 'task-demo-01'").fetchone()["c"]
        if exists:
            return

    manifest_path = SYNTHETIC_DIR / "manifest.json"
    counts_path = SYNTHETIC_DIR / "evidence" / "counts_v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    counts_data = json.loads(counts_path.read_text(encoding="utf-8"))
    counts_sha = manifest["evidence"]["counts_v1"]["sha256"]

    # Store immutable content-addressed snapshots for N1_v1, N2_v1, B0_v1
    fig_bytes_map = {}
    for key in ("N1_v1", "N2_v1", "B0_v1"):
        rel = manifest["figures"][key]["file"]
        abs_path = REPO_ROOT / rel
        digest, snap_key = snapshots.put_file(abs_path)
        fig_bytes_map[key] = (digest, snap_key, rel, manifest["figures"][key])

    now = utc_now_iso()

    with db.transaction() as conn:
        # 1. Project
        conn.execute(
            """
            INSERT INTO projects (
                id, name, research_question, authorized_root, delivery_scope,
                participants_json, checklist_template_json, budget_json, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (
                "proj-demo-01",
                "单管光学响应与双窗校正（合成示例）",
                "在统一合成触发样本下，单管响应随开角的变化规律及双窗背景校正占有数是否可独立复算？",
                str(SYNTHETIC_DIR),
                "合成审图验收范围：N1 几何定义、N2 单管响应曲线表达与分母口径、B0 双窗占有数点估计独立复算",
                json.dumps(
                    [
                        {"role": "author", "agent_id": "antigravity", "label": "Neon（默认作者）"},
                        {"role": "reviewer", "agent_id": "codex", "label": "Codex（默认审核）"},
                        {"role": "extra_reviewer", "agent_id": "deepseek", "label": "DeepSeek（可选复核）"},
                        {"role": "extra_reviewer", "agent_id": "kimi", "label": "Kimi（可选复核）"},
                    ],
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "geometry": ["顶点与坐标原点定义", "开角方向与参考法线", "示意边界说明"],
                        "statistics": ["样本选择与分母口径", "单位与归一化说明", "误差来源标注", "独立复算校验"],
                        "ppt": ["PPT 实际页码与图件版本一致性"],
                    },
                    ensure_ascii=False,
                ),
                json.dumps({"max_review_rounds": 6, "token_budget_note": "M0 离线回放无外部额度消耗"}, ensure_ascii=False),
                now,
                now,
            ),
        )

        # 2. Task
        conn.execute(
            """
            INSERT INTO tasks (
                id, project_id, title, research_question, delivery_scope, state,
                max_review_rounds, current_review_round, confirmation_round,
                required_roles_json, extra_reviewer_required, review_snapshot_id,
                figure_approved, numeric_approved, ppt_updated, budget_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'REVIEW', 6, 1, 0, ?, 0, '', 0, 0, 0, ?, ?, ?)
            """,
            (
                "task-demo-01",
                "proj-demo-01",
                "合成审图演示 · 响应研究与测量方法",
                "验证 N1/N2 几何与响应跨图对象一致性，以及 B0 双窗占有数独立复算与分母口径核验。",
                "仅验收合成示例图件表达、P₁/P₂ 读数映射及 B0 点估计复算；不包含真实探测器效率或系统误差标定。",
                json.dumps(["author", "reviewer"]),
                json.dumps({"max_review_rounds": 6, "mode": "offline_replay"}),
                now,
                now,
            ),
        )

        # 3. Four real Agent Registrations + Dedicated Replay Adapter (Section 6.2)
        profiles = [
            (
                "codex",
                "Codex",
                "codex_app_server",
                "reviewer",
                "codex",
                json.dumps(["app-server"]),
                None,
                "config/agents.template.json",
                "gpt-6.3-astra",
                json.dumps(["gpt-6.3-astra", "gpt-5.4"]),
                "high",
                json.dumps(["low", "medium", "high", "xhigh"]),
                json.dumps(
                    {
                        "vision": True,
                        "file_refs": True,
                        "session_resume": True,
                        "history_replay": True,
                        "cancel": True,
                        "permission_requests": True,
                        "model_selection": True,
                        "mcp": True,
                    }
                ),
                json.dumps({"selected_model_vision": True, "available_verified": False}),
                0,
                "unprobed",
                None,
                "尚未执行受控本地探测（M0 默认离线回放，不自动登录或调用额度）",
                json.dumps({"allow_external_send": False, "allowed_materials": ["synthetic_demo_only"], "require_explicit_approval": True}),
                0,
                "独立 JSON-RPC 适配器（codex app-server），映射 thread / turn / item / 审批 / 中断与终态。",
            ),
            (
                "antigravity",
                "Neon (Antigravity ACP)",
                "acp",
                "author",
                "agy",
                json.dumps(["acp"]),
                None,
                "config/agents.template.json",
                "gemini-neon",
                json.dumps(["gemini-neon", "gemini-carbon", "gemini-helium"]),
                "high",
                json.dumps(["low", "medium", "high", "xhigh"]),
                json.dumps(
                    {
                        "vision": True,
                        "file_refs": True,
                        "session_resume": True,
                        "history_replay": False,
                        "cancel": True,
                        "permission_requests": True,
                        "model_selection": True,
                        "mcp": True,
                    }
                ),
                json.dumps({"selected_model_vision": True, "available_verified": False}),
                0,
                "unprobed",
                None,
                "尚未执行受控本地探测；Neon 为首选模型系列，不可用时提示且禁止静默换模型。",
                json.dumps({"allow_external_send": False, "allowed_materials": ["synthetic_demo_only"], "require_explicit_approval": True}),
                0,
                "共享 ACP 客户端（agy acp）；官方 ACP 无法直接恢复 Antigravity App/IDE 旧对话，历史回放由本地事件库维护。",
            ),
            (
                "deepseek",
                "DeepSeek (Harness ACP)",
                "acp",
                "extra_reviewer",
                "",
                json.dumps(["dsh", "--profile", "acp"]),
                "",
                "config/agents.template.json",
                "deepseek-pro-4",
                json.dumps(["deepseek-pro-4", "deepseek-chat"]),
                "high",
                json.dumps(["low", "medium", "high", "xhigh"]),
                json.dumps(
                    {
                        "vision": False,
                        "file_refs": True,
                        "session_resume": True,
                        "history_replay": False,
                        "cancel": True,
                        "permission_requests": True,
                        "model_selection": True,
                        "mcp": False,
                    }
                ),
                json.dumps({"selected_model_vision": False, "available_verified": False}),
                0,
                "unconfigured",
                None,
                "未配置本地程序路径与源码运行目录（示例：pnpm dsh --profile acp）；未假定全局安装。",
                json.dumps({"allow_external_send": False, "allowed_materials": ["numeric_and_text_only"], "require_explicit_approval": True}),
                0,
                "共享 ACP 客户端；支持运行程序目录与任务授权目录分离，缺少读图能力时仅派发数值复算或文字核验任务。",
            ),
            (
                "kimi",
                "Kimi (Code CLI ACP)",
                "acp",
                "extra_reviewer",
                "kimi",
                json.dumps(["acp"]),
                None,
                "config/agents.template.json",
                "kimi-k3",
                json.dumps(["kimi-k3", "kimi-k3-thinking", "kimi-k3-vision"]),
                "medium",
                json.dumps(["off", "low", "medium", "high"]),
                json.dumps(
                    {
                        "vision": True,
                        "file_refs": True,
                        "session_resume": True,
                        "history_replay": True,
                        "cancel": True,
                        "permission_requests": True,
                        "model_selection": True,
                        "mcp": True,
                    }
                ),
                json.dumps({"selected_model_vision": False, "available_verified": False}),
                0,
                "unprobed",
                None,
                "尚未执行受控本地探测；kimi-k3 读图能力待实连探测核验，可切换至声明视觉模型 kimi-k3-vision 或添加自定义模型 ID。",
                json.dumps({"allow_external_send": False, "allowed_materials": ["synthetic_demo_only"], "require_explicit_approval": True}),
                0,
                "共享 ACP 客户端（kimi acp）；区分加载历史与恢复会话，单轮结束后收到的后台更新按会话与运行 ID 隔离，不混入正式结论。",
            ),
            (
                "replay",
                "离线回放模拟器 (Replay)",
                "replay",
                "reviewer",
                "builtin://replay",
                json.dumps([]),
                None,
                "builtin",
                "deterministic-replay-v1",
                json.dumps(["deterministic-replay-v1"]),
                "medium",
                json.dumps(["low", "medium", "high"]),
                json.dumps(
                    {
                        "vision": True,
                        "file_refs": True,
                        "session_resume": True,
                        "history_replay": True,
                        "cancel": True,
                        "permission_requests": True,
                        "model_selection": False,
                        "mcp": True,
                    }
                ),
                json.dumps({"selected_model_vision": True, "available_verified": True}),
                0,
                "simulated",
                "replay-m0.1",
                "离线确定性回放适配器（始终标注“模拟”，不启动外部 CLI，不发起网络请求）",
                json.dumps({"allow_external_send": False, "allowed_materials": ["local_offline_only"], "require_explicit_approval": False}),
                1,
                "用于离线演示与契约测试（T01–T09），绝不伪装为真实在线连接。",
            ),
        ]
        for p in profiles:
            conn.execute(
                """
                INSERT INTO agent_profiles (
                    id, display_name, transport, role_default, executable, args_json, runtime_cwd,
                    config_source, model_id, available_models_json, reasoning_effort, supported_efforts_json,
                    protocol_capabilities_json,
                    model_capabilities_json, verified_isolation, probe_status, probe_version,
                    probe_message, outbound_policy_json, is_simulated, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (*p, now),
            )

        # Seed distinct simulated runs for Author (Neon) & Reviewer (Codex) so server-bound role separation works cleanly
        conn.execute(
            """
            INSERT INTO agent_runs (
                id, task_id, agent_profile_id, session_id, bound_role, transport,
                actual_program_version, actual_model, actual_reasoning_effort, capabilities_snapshot_json, status, is_simulated, started_at
            ) VALUES
            ('run_author_sim_1', 'task-demo-01', 'antigravity', 'sess_author_sim_1', 'author', 'replay', 'replay-m0.1', 'gemini-neon (sim)', 'high', '{}', 'active', 1, ?),
            ('run_reviewer_sim_1', 'task-demo-01', 'codex', 'sess_reviewer_sim_1', 'reviewer', 'replay', 'replay-m0.1', 'gpt-6.3-astra (sim)', 'high', '{}', 'active', 1, ?)
            """,
            (now, now),
        )

        # ------------------------------------------------------------------
        # 4. Artifacts: N1 (几何定义), N2 (单管响应), B0 (双窗校正)
        # ------------------------------------------------------------------
        n1_sha, n1_snap, n1_rel, n1_meta = fig_bytes_map["N1_v1"]
        n2_sha, n2_snap, n2_rel, n2_meta = fig_bytes_map["N2_v1"]
        b0_sha, b0_snap, b0_rel, b0_meta = fig_bytes_map["B0_v1"]

        conn.execute(
            """
            INSERT INTO artifacts (id, task_id, group_name, code, title, material_type, scene_id, display_order, current_revision_id, created_at)
            VALUES
            ('N1', 'task-demo-01', '响应研究', 'N1', '几何定义', 'geometry', 'scene_pmt_response', 1, 'rev_n1_v1', ?),
            ('N2', 'task-demo-01', '响应研究', 'N2', '单管响应', 'statistics', 'scene_pmt_response', 2, 'rev_n2_v1', ?),
            ('B0', 'task-demo-01', '测量方法', 'B0', '双窗校正', 'statistics', 'scene_dual_window_b0', 3, 'rev_b0_v1', ?)
            """,
            (now, now, now),
        )

        # Revisions (including B0 historical unavailable snapshot for Section 2 Step 6 verification!)
        conn.execute(
            """
            INSERT INTO revisions (
                id, artifact_id, version_number, content_sha256, media_type, relative_ref,
                snapshot_key, snapshot_available, missing_reason, generator_entry, config_json,
                input_versions_json, selection_config_json, is_synthetic, impact_summary, created_by_role, created_at
            ) VALUES
            ('rev_n1_v1', 'N1', 1, ?, 'image/png', ?, ?, 1, NULL, 'scripts/generate_synthetic_data.py#generate_n1_geometry', '{"R_det_m":1.65}', '{"geometry_spec":"v1"}', '{"criteria":"synthetic_schematic_2d"}', 1, '初始合成几何示意图版本', 'author', ?),
            ('rev_n2_v1', 'N2', 1, ?, 'image/png', ?, ?, 1, NULL, 'scripts/generate_synthetic_data.py#generate_n2_response(1)', '{"eta0":1.04,"alpha":0.095}', '{"counts_v1":"' || ? || '"}', '{"criteria":"synthetic_all_triggers_v1"}', 1, '初始合成单管响应曲线（待核实分母口径）', 'author', ?),
            ('rev_b0_v0_missing', 'B0', 0, '0000000000000000000000000000000000000000000000000000000000000000', 'image/png', 'data/synthetic/figures/B0_dual_window_legacy_removed.png', NULL, 0, '旧版不可用：原始草图文件已被覆盖替换且未保存历史快照，系统拒绝以新版 B0 冒充旧版。', 'legacy_script_v0', '{}', '{"counts_v0":"missing"}', '{"criteria":"legacy_unrecorded"}', 1, '历史无快照占位版本（用于验证不可用保护）', 'author', ?),
            ('rev_b0_v1', 'B0', 1, ?, 'image/png', ?, ?, 1, NULL, 'scripts/generate_synthetic_data.py#generate_b0_dual_window', '{"threshold_pe":0.25,"window_ns":40}', '{"counts_v1":"' || ? || '"}', '{"criteria":"all_triggers && daq_flag == 0 && dual_window_paired == true"}', 1, '合成验收样例：2000 同批触发双窗零计数占有数', 'author', ?)
            """,
            (
                n1_sha, n1_rel, n1_snap, now,
                n2_sha, n2_rel, n2_snap, counts_sha[:12], now,
                "2026-12-26T09:00:00+00:00",
                b0_sha, b0_rel, b0_snap, counts_sha[:12], now,
            ),
        )

        # Claims
        conn.execute(
            """
            INSERT INTO claims (
                id, artifact_id, revision_id, version_number, statement, plain_language_guide,
                quantity, unit, variables_json, formula_tex, sample_scope, error_sources_json,
                limitations_json, verified_scope_json, unverified_gaps_json, data_rows_json,
                inputs_json, reported_json, evidence_refs_json, created_at
            ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "claim_n1_v1",
                "N1",
                "rev_n1_v1",
                "合成二维截面以探测球心 O 为原点、探测半径 R = 1.65 m，定义 P₁ (22.5°) 与 P₂ (54.0°) 相对于参考法线的开角 θ 与光程 d。",
                "这张示意图用于统一名词：中心点 O 是球心，星标 S 是合成光源，圆弧上的 P₁、P₂、P₃ 是三支示例光电倍增管（PMT）。横纵轴是平面空间位置（米），开角 θ 越大，单管偏离参考方向越远、光程 d 越长。本图仅定义几何口径，不含真实机械公差。",
                "theta, d",
                "deg, m",
                json.dumps(
                    [
                        {"symbol": "O", "name": "探测球心（Coordinate Origin）", "unit": "m", "value": "(0.00, 0.00)"},
                        {"symbol": "S", "name": "合成各向同性点光源（Synthetic Source）", "unit": "m", "value": "(-0.32, 0.18)"},
                        {"symbol": "\\theta", "name": "单管相对参考轴的开角（Opening Angle）", "unit": "deg", "value": "22.5° (P₁) / 54.0° (P₂)"},
                        {"symbol": "d", "name": "光源 S 到光电倍增管光阴极中心的光程距离", "unit": "m", "value": "1.42 m (P₁) / 1.78 m (P₂)"},
                        {"symbol": "R", "name": "合成探测球面半径（Detector Radius）", "unit": "m", "value": "1.65 m"},
                    ],
                    ensure_ascii=False,
                ),
                r"d(\theta)=\sqrt{(R\cos\theta - x_S)^2 + (R\sin\theta - y_S)^2}",
                "二维示意平面内的三支示例单管（P₁、P₂、P₃），与 N2 共享稳定对象 ID（pmt_1、pmt_2、pmt_3）。",
                json.dumps(["二维平面投影忽略方位角 φ 变化与管口有限张角"], ensure_ascii=False),
                json.dumps(["仅为合成几何示意，不代表实际探测器安装坐标或定位误差。"], ensure_ascii=False),
                json.dumps(["顶点 O/S 坐标、开角 θ 方向定义、与 N2 的稳定对象 ID 映射关系"], ensure_ascii=False),
                json.dumps(["三维立体角修正因子（未核实）", "真实安装机械公差（未核实）"], ensure_ascii=False),
                json.dumps(
                    [
                        {"object_id": "pmt_1", "label": "P₁", "theta_deg": 22.5, "distance_m": 1.42, "value": 1.42, "uncertainty": None, "unit": "m", "verified": True},
                        {"object_id": "pmt_2", "label": "P₂", "theta_deg": 54.0, "distance_m": 1.78, "value": 1.78, "uncertainty": None, "unit": "m", "verified": True},
                        {"object_id": "pmt_3", "label": "P₃", "theta_deg": 78.0, "distance_m": 2.08, "value": 2.08, "uncertainty": None, "unit": "m", "verified": True},
                    ],
                    ensure_ascii=False,
                ),
                json.dumps({"R_det_m": 1.65, "source_xy": [-0.32, 0.18]}),
                json.dumps({"pmt_1_theta": 22.5, "pmt_2_theta": 54.0}),
                json.dumps([{"artifact_id": "counts_v1", "pointer": "/pmt_response_v1"}]),
                now,
            ),
        )

        # N2 Claim
        n2_rows = [
            {
                "object_id": oid,
                "label": meta["label"],
                "theta_deg": meta["theta_deg"],
                "distance_m": meta["d_m"],
                "value": meta["resp"],
                "uncertainty": meta["err"],
                "unit": "无量纲",
                "n_triggers": 2000,
                "verified": True,
            }
            for oid, meta in n2_meta["anchors"].items()
        ]
        conn.execute(
            """
            INSERT INTO claims (
                id, artifact_id, revision_id, version_number, statement, plain_language_guide,
                quantity, unit, variables_json, formula_tex, sample_scope, error_sources_json,
                limitations_json, verified_scope_json, unverified_gaps_json, data_rows_json,
                inputs_json, reported_json, evidence_refs_json, created_at
            ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "claim_n2_v1",
                "N2",
                "rev_n2_v1",
                "合成单管相对响应随开角 θ 单调下降：P₁ (22.5°) 读数为 0.842 ± 0.018，P₂ (54.0°) 为 0.516 ± 0.015，与余弦衰减模型趋势一致。",
                "横轴是单管相对参考轴的开角 θ（度），纵轴是单管相对响应 R(θ)（无量纲，1 代表理想正入射参考值）。图上每个点对应一支合成单管，点击 P₁ 可在右侧直接看它的精确读数与来源行，并联动到 N1 几何位置。注意：当前初版尚未在图注中写清归一化分母是否为全部 2000 次触发，需审核确认。",
                "R(theta)",
                "无量纲 (1)",
                json.dumps(
                    [
                        {"symbol": "R(\\theta)", "name": "单管相对响应（Single-PMT Relative Response）", "unit": "无量纲", "value": "0.842 ± 0.018 (P₁)"},
                        {"symbol": "\\theta", "name": "开角（Opening Angle，定义见 N1）", "unit": "deg", "value": "10.0° – 78.0°"},
                        {"symbol": "\\eta_0", "name": "正入射合成归一化系数", "unit": "无量纲", "value": "1.04"},
                        {"symbol": "\\alpha", "name": "合成有效衰减系数", "unit": "m⁻¹", "value": "0.095"},
                        {"symbol": "\\sigma_{\\mathrm{sys}}", "name": "绝对效率系统误差", "unit": "无量纲", "value": "未核实"},
                    ],
                    ensure_ascii=False,
                ),
                r"R(\theta)=\eta_0\cos\theta\,e^{-\alpha d(\theta)}",
                "合成单管 6 组开角点（N_trig = 2000，初版归一化口径待审核确认）。",
                json.dumps(["误差棒仅反映合成统计涨落（1σ）", "蓝带为合成模型 1σ 包络，未计入增益漂移系统误差"], ensure_ascii=False),
                json.dumps(["合成示例数据，不得用于外推真实探测器量子效率。", "绝对量子效率标定项当前标记为“未核实”。"], ensure_ascii=False),
                json.dumps(["6 个合成开角点的读数与曲线走势", "P₁/P₂ 与 N1 几何图的稳定对象 ID 对应"], ensure_ascii=False),
                json.dumps(["初版分母是否包含未过阈触发（待修订说明）", "绝对量子效率与温度漂移系统误差（未核实）"], ensure_ascii=False),
                json.dumps(n2_rows, ensure_ascii=False),
                json.dumps({"n_triggers": 2000, "eta0": 1.04, "alpha": 0.095}),
                json.dumps({"pmt_1_response": 0.842, "pmt_2_response": 0.516}),
                json.dumps([{"artifact_id": "counts_v1", "pointer": "/pmt_response_v1"}]),
                now,
            ),
        )

        # B0 Claim (exact Section 4.2 protocol example!)
        conn.execute(
            """
            INSERT INTO claims (
                id, artifact_id, revision_id, version_number, statement, plain_language_guide,
                quantity, unit, variables_json, formula_tex, sample_scope, error_sources_json,
                limitations_json, verified_scope_json, unverified_gaps_json, data_rows_json,
                inputs_json, reported_json, evidence_refs_json, created_at
            ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "occupancy_v1",
                "B0",
                "rev_b0_v1",
                "背景校正后的平均占有数约为 0.09953。",
                "本图演示如何用“观测窗 + 参考窗”消除暗噪声背景：左图对比同一批 2000 次触发在两窗中的电荷分布，红虚线是统一阈值 0.25 p.e.；右图把未过阈比例分别算出来（观测窗 0.860、参考窗 0.950），再按泊松零计数公式相除取负对数得到平均占有数 0.09953。本样例仅验证该点估计及分母一致性，不给出系统误差。",
                "mu_corr",
                "1",
                json.dumps(
                    [
                        {"symbol": "\\mu_{\\mathrm{corr}}", "name": "背景校正后平均占有数（Background-Corrected Mean Occupancy）", "unit": "1", "value": "0.09953"},
                        {"symbol": "P_0^{\\mathrm{on}}", "name": "观测窗未过阈（零计数）概率", "unit": "1", "value": "1720 / 2000 = 0.860"},
                        {"symbol": "P_0^{\\mathrm{off}}", "name": "参考窗未过阈（零计数）概率", "unit": "1", "value": "1900 / 2000 = 0.950"},
                        {"symbol": "N_{\\mathrm{trig}}", "name": "双窗配对总触发数（Total Paired Triggers）", "unit": "次", "value": "2000"},
                        {"symbol": "Q_{\\mathrm{th}}", "name": "双窗统一判定阈值（Charge Threshold）", "unit": "p.e.", "value": "0.25"},
                        {"symbol": "\\sigma_{\\mathrm{sys}}(\\mu)", "name": "阈值漂移引起的系统误差", "unit": "1", "value": "未核实"},
                    ],
                    ensure_ascii=False,
                ),
                r"\mu_{\mathrm{corr}}=-\ln(P_0^{\mathrm{on}}/P_0^{\mathrm{off}})",
                "合成配对双窗样本：同批触发编号 1..2000，相同阈值 0.25 p.e.，窗宽 40 ns，假定参考窗代表独立背景。",
                json.dumps(["假定信号与背景服从独立泊松零计数模型", "未纳入时间窗边缘串扰与阈值标定不确定度"], ensure_ascii=False),
                json.dumps(["仅验证此样本的点估计，不据此给出系统误差或总体效率。"], ensure_ascii=False),
                json.dumps(["同批 2000 次触发配对一致性", "P₀^on = 0.86、P₀^off = 0.95 及 μ_corr = 0.09953 点估计独立复算"], ensure_ascii=False),
                json.dumps(["系统误差评估与总体探测效率（未核实）"], ensure_ascii=False),
                json.dumps(
                    [
                        {"object_id": "b0_p0_on", "label": "观测窗 P₀^on", "value": 0.86, "uncertainty": None, "unit": "1", "detail": "1720 / 2000", "verified": True},
                        {"object_id": "b0_p0_off", "label": "参考窗 P₀^off", "value": 0.95, "uncertainty": None, "unit": "1", "detail": "1900 / 2000", "verified": True},
                        {"object_id": "b0_threshold", "label": "统一阈值 Q_th", "value": 0.25, "uncertainty": None, "unit": "p.e.", "detail": "双窗一致", "verified": True},
                    ],
                    ensure_ascii=False,
                ),
                json.dumps({"n_triggers": 2000, "n_on_below": 1720, "n_off_below": 1900}),
                json.dumps({"n_on_total": 2000, "n_off_total": 2000, "p0_on": 0.86, "p0_off": 0.95}),
                json.dumps([{"artifact_id": "counts", "revision_id": "counts_v1", "pointer": "/example_1"}]),
                now,
            ),
        )

        # Historical missing-snapshot claim for B0 v0 (Section 2 Step 6 verification)
        conn.execute(
            """
            INSERT INTO claims (
                id, artifact_id, revision_id, version_number, statement, plain_language_guide,
                quantity, unit, variables_json, formula_tex, sample_scope, error_sources_json,
                limitations_json, verified_scope_json, unverified_gaps_json, data_rows_json,
                inputs_json, reported_json, evidence_refs_json, created_at
            ) VALUES (?, 'B0', 'rev_b0_v0_missing', 0, ?, ?, 'mu_corr', '1', '[]', ?, ?, '[]', ?, '[]', ?, '[]', '{}', '{}', '[]', ?)
            """,
            (
                "occupancy_v0_legacy",
                "历史草稿：背景校正后占有数约 0.10（原图已覆盖且无快照）。",
                "该历史版本仅保留文字记录；由于原图被覆盖时未保存快照，查看图片时系统严格提示“旧版不可用”。",
                r"\mu_{\mathrm{corr}}=-\ln(P_0^{\mathrm{on}}/P_0^{\mathrm{off}})",
                "历史草稿样本（原始输入表未归档）",
                json.dumps(["原图快照缺失，不可作为当前核验依据。"], ensure_ascii=False),
                json.dumps(["原始输入计数表缺失（未核实）"], ensure_ascii=False),
                "2026-12-26T09:00:00+00:00",
            ),
        )

        # 5. Evidence items
        conn.execute(
            """
            INSERT INTO evidence_items (
                id, task_id, artifact_id, revision_id, evidence_key, version_label, kind,
                content_sha256, manifest_ref, json_pointer, code_ref, selection_criteria,
                error_definition, checksum_status, payload_json, created_at
            ) VALUES
            ('ev_n1_geom', 'task-demo-01', 'N1', 'rev_n1_v1', 'counts', 'counts_v1', 'json_table', ?, 'data/synthetic/evidence/counts_v1.json', '/pmt_response_v1', 'scripts/generate_synthetic_data.py:L78-L165', 'synthetic_schematic_2d', '几何示意无统计误差', 'verified', ?, ?),
            ('ev_n2_resp', 'task-demo-01', 'N2', 'rev_n2_v1', 'counts', 'counts_v1', 'json_table', ?, 'data/synthetic/evidence/counts_v1.json', '/pmt_response_v1', 'scripts/generate_synthetic_data.py:L168-L245', 'synthetic_all_triggers_v1', '合成 1σ 统计误差', 'verified', ?, ?),
            ('ev_b0_counts', 'task-demo-01', 'B0', 'rev_b0_v1', 'counts', 'counts_v1', 'json_table', ?, 'data/synthetic/evidence/counts_v1.json', '/example_1', 'scripts/generate_synthetic_data.py:L248-L320', 'all_triggers && daq_flag == 0 && dual_window_paired == true', '泊松零计数点估计，不给出系统误差', 'verified', ?, ?)
            """,
            (
                counts_sha, json.dumps(counts_data, ensure_ascii=False), now,
                counts_sha, json.dumps(counts_data, ensure_ascii=False), now,
                counts_sha, json.dumps(counts_data, ensure_ascii=False), now,
            ),
        )

        # 6. Anchors (exact normalized image coords + explicit cross-artifact mapping by stable object_id!)
        for oid, meta in n1_meta["anchors"].items():
            conn.execute(
                """
                INSERT INTO anchors (id, artifact_id, revision_id, object_id, label, anchor_type, geometry_json, claim_id, cross_artifact_map_json, metadata_json)
                VALUES (?, 'N1', 'rev_n1_v1', ?, ?, 'data_point', ?, 'claim_n1_v1', ?, ?)
                """,
                (
                    f"anc_n1_{oid}",
                    oid,
                    meta["label"],
                    json.dumps(meta["norm"]),
                    json.dumps({"N2": oid}),
                    json.dumps({"theta_deg": meta["theta_deg"], "distance_m": meta["d_m"], "unit": "m"}),
                ),
            )

        for oid, meta in n2_meta["anchors"].items():
            cross_map = {"N1": oid} if oid in n1_meta["anchors"] else {}
            conn.execute(
                """
                INSERT INTO anchors (id, artifact_id, revision_id, object_id, label, anchor_type, geometry_json, claim_id, cross_artifact_map_json, metadata_json)
                VALUES (?, 'N2', 'rev_n2_v1', ?, ?, 'data_point', ?, 'claim_n2_v1', ?, ?)
                """,
                (
                    f"anc_n2_{oid}",
                    oid,
                    meta["label"],
                    json.dumps(meta["norm"]),
                    json.dumps(cross_map),
                    json.dumps({"theta_deg": meta["theta_deg"], "distance_m": meta["d_m"], "response": meta["resp"], "err": meta["err"], "unit": "无量纲"}),
                ),
            )

        for oid, meta in b0_meta["anchors"].items():
            conn.execute(
                """
                INSERT INTO anchors (id, artifact_id, revision_id, object_id, label, anchor_type, geometry_json, claim_id, cross_artifact_map_json, metadata_json)
                VALUES (?, 'B0', 'rev_b0_v1', ?, ?, 'data_point', ?, 'occupancy_v1', '{}', ?)
                """,
                (
                    f"anc_b0_{oid}",
                    oid,
                    meta["label"],
                    json.dumps(meta["norm"]),
                    json.dumps({"scene": "scene_dual_window_b0"}),
                ),
            )

        # 7. Initial realistic Finding on N2 rev_n2_v1 (so N2 shows the status dot ● right away!)
        conn.execute(
            """
            INSERT INTO findings (
                id, task_id, artifact_id, target_revision_id, anchor_id, anchor_snapshot_json,
                raised_by_role, raised_by_run_id, severity, title, body, basis, revision_requirement,
                author_reply, status, created_at, updated_at
            ) VALUES (?, 'task-demo-01', 'N2', 'rev_n2_v1', 'anc_n2_pmt_1', ?, 'reviewer', 'run_reviewer_sim_1', 'major', ?, ?, ?, ?, '', 'open', ?, ?)
            """,
            (
                "fnd_demo_n2_denom",
                json.dumps(
                    {
                        "anchor_type": "data_point",
                        "object_id": "pmt_1",
                        "label": "P₁ (22.5°)",
                        "geometry": n2_meta["anchors"]["pmt_1"]["norm"],
                    },
                    ensure_ascii=False,
                ),
                "归一化分母口径需在图注中写明是否为全部触发",
                "N2 初版（rev_n2_v1）图注标注“待核实”，未明确说明 P₁ 与其余开角点的相对响应归一化分母是全部 2000 次触发还是仅过阈触发。",
                "依据 counts_v1#/pmt_response_v1：数据表给出 n_triggers = 2000，但图件文字与样本口径未显式声明。",
                "请补充修订版图注与样本说明，并在修订后触发受影响检查项重新复核。",
                now,
                now,
            ),
        )

        # 8. Refresh snapshot ID first, then seed initial Checklist + Independent Recomputation for B0
        snap_id = refresh_task_snapshot(conn, "task-demo-01")

        b0_recomp = recompute_dual_window_occupancy(
            counts_data,
            pointer="/example_1",
            reported={"n_on_total": 2000, "n_off_total": 2000, "p0_on": 0.86, "p0_off": 0.95},
            expected=0.09953,
            atol=5e-6,
            evidence_ref="counts_v1#/example_1",
        )

        initial_checks = [
            # N1 geometry checklist
            ("chk_n1_vertices", "N1", "rev_n1_v1", "claim_n1_v1", "geometry_vertices", "顶点、方向、变量与示意边界", 1, "checklist", "pass", "reviewer", "counts_v1#/pmt_response_v1", "[]", None, None, None, None, None, "中心 O、合成源 S、开角 θ 方向与二维示意边界均已标注。"),
            # N2 statistics checklist
            ("chk_n2_sample", "N2", "rev_n2_v1", "claim_n2_v1", "sample_normalization", "样本选择、归一化与单位", 1, "checklist", "pending_reverify", "reviewer", "counts_v1#/pmt_response_v1", "[]", None, None, None, None, None, "待作者在修订版中写明归一化分母口径。"),
            ("chk_n2_recomp", "N2", "rev_n2_v1", "claim_n2_v1", "independent_recompute", "独立复算（P₁ 响应读数）", 1, "independent_table_lookup", "pass", "reviewer", "counts_v1#/pmt_response_v1", json.dumps([{"step": "lookup", "label": "按稳定对象 ID (pmt_1) 核验", "detail": "R(22.5°) = 0.842 ± 0.018，与图表展示一致", "ok": True}], ensure_ascii=False), 0.842, 0.842, 0.842, 0.001, 0.0, "对象 pmt_1 读数与证据表一致（按对象 ID 匹配，不受行顺序影响）。"),
            # B0 statistics + independent recomputation
            ("chk_b0_recomp", "B0", "rev_b0_v1", "occupancy_v1", "independent_recompute", "独立复算（双窗占有数与分母一致性）", 1, "independent_recompute", b0_recomp.status, "reviewer", b0_recomp.evidence_ref, json.dumps(b0_recomp.independent_steps, ensure_ascii=False), b0_recomp.computed_value, b0_recomp.reported_value, b0_recomp.expected_value, b0_recomp.atol, b0_recomp.diff_value, b0_recomp.summary),
            # PPT slide alignment (optional / marked not_applicable with explicit reason in M0 demo)
            ("chk_ppt_sync", "B0", "rev_b0_v1", "occupancy_v1", "ppt_slide_check", "PPT 实际页码、图版本与正文核对", 0, "checklist", "not_applicable", "reviewer", "", "[]", None, None, None, None, None, "M0 范围暂缓自动改 PPT，此项登记为独立签核轨道人工核对。"),
        ]
        for row in initial_checks:
            conn.execute(
                """
                INSERT INTO checks (
                    id, task_id, artifact_id, revision_id, claim_id, review_snapshot_id,
                    checklist_item_key, checklist_label, is_mandatory, method, status,
                    actor_role, evidence_ref, independent_steps_json,
                    computed_value, reported_value, expected_value, atol, diff_value,
                    reason, is_stale, created_at, updated_at
                ) VALUES (?, 'task-demo-01', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (row[0], row[1], row[2], row[3], snap_id, *row[4:], now, now),
            )

        # 9. Initial Work-Log Events (strictly separated from Formal Output!)
        append_event(
            conn,
            "task-demo-01",
            "progress",
            {"title": "初始化合成演示工作区", "detail": "已加载 3 张合成图件（N1、N2、B0）及只读内容摘要快照（离线回放模式）。"},
            run_id="run_author_sim_1",
            role="author",
            target_revision_id="rev_n2_v1",
        )
        append_event(
            conn,
            "task-demo-01",
            "tool",
            {"tool": "snapshot_indexer", "summary": "校验 3 份图件 PNG 与 counts_v1.json 的 SHA-256 摘要完成，已归档至只读快照区。"},
            run_id="run_author_sim_1",
            role="author",
            target_revision_id="rev_b0_v1",
        )
        append_event(
            conn,
            "task-demo-01",
            "check",
            {"check_id": "chk_b0_recomp", "artifact_id": "B0", "status": "pass", "summary": b0_recomp.summary},
            run_id="run_reviewer_sim_1",
            role="reviewer",
            target_revision_id="rev_b0_v1",
        )
        append_event(
            conn,
            "task-demo-01",
            "finding",
            {"finding_id": "fnd_demo_n2_denom", "artifact_id": "N2", "severity": "major", "title": "归一化分母口径需在图注中写明是否为全部触发"},
            run_id="run_reviewer_sim_1",
            role="reviewer",
            target_revision_id="rev_n2_v1",
        )

        # 10. Initial UI persisted state (starts on N2 单管响应 as described in Section 2 Step 1!)
        conn.execute(
            """
            INSERT OR REPLACE INTO ui_state (key, value_json, updated_at)
            VALUES ('workspace_view', ?, ?)
            """,
            (
                json.dumps(
                    {
                        "project_id": "proj-demo-01",
                        "task_id": "task-demo-01",
                        "artifact_id": "N2",
                        "revision_id": "rev_n2_v1",
                        "selected_object_id": None,
                        "active_tab": "results",
                        "theme": "light",
                        "left_width": 216,
                        "right_width": 340,
                        "worklog_open": False,
                    }
                ),
                now,
            ),
        )
