"""Generate deterministic synthetic scientific figures and evidence datasets for M0.

All outputs are strictly synthetic ("合成示例") and contain no real experimental data
or personal paths. Coordinates for interactive UI overlays are computed directly from
Matplotlib figure-fraction transforms so pins align with plotted data points at pixel precision.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
import numpy as np


ROOT_DIR = Path(__file__).resolve().parent.parent
SYNTHETIC_DIR = ROOT_DIR / "data" / "synthetic"
FIGURES_DIR = SYNTHETIC_DIR / "figures"
EVIDENCE_DIR = SYNTHETIC_DIR / "evidence"


def configure_style() -> None:
    plt.rcParams["font.sans-serif"] = [
        "Microsoft YaHei",
        "SimHei",
        "Noto Sans CJK SC",
        "DejaVu Sans",
    ]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["figure.facecolor"] = "#FFFFFF"
    plt.rcParams["axes.facecolor"] = "#FFFFFF"
    plt.rcParams["axes.edgecolor"] = "#CBD5E1"
    plt.rcParams["axes.linewidth"] = 0.9
    plt.rcParams["grid.color"] = "#E2E8F0"
    plt.rcParams["grid.linewidth"] = 0.7
    plt.rcParams["xtick.color"] = "#475569"
    plt.rcParams["ytick.color"] = "#475569"
    plt.rcParams["text.color"] = "#0F172A"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def data_to_image_norm(fig: plt.Figure, ax: plt.Axes, x: float, y: float) -> dict[str, float]:
    """Convert Matplotlib data coordinates to normalized image coordinates [0, 1] (top-left origin)."""
    disp = ax.transData.transform((x, y))
    fig_x, fig_y = fig.transFigure.inverted().transform(disp)
    return {
        "x": round(float(fig_x), 5),
        "y": round(float(1.0 - fig_y), 5),
    }


def add_synthetic_badge(fig: plt.Figure, text: str = "合成示例 · Synthetic Demo") -> None:
    fig.text(
        0.975,
        0.965,
        text,
        ha="right",
        va="top",
        fontsize=8.5,
        color="#64748B",
        bbox={
            "boxstyle": "round,pad=0.28",
            "facecolor": "#F8FAFC",
            "edgecolor": "#CBD5E1",
            "linewidth": 0.75,
        },
    )


def generate_n1_geometry() -> dict:
    """N1: 2D optical geometry schematic sharing object IDs pmt_1, pmt_2, pmt_3 with N2."""
    fig, ax = plt.subplots(figsize=(8.0, 5.2), dpi=200)
    fig.subplots_adjust(left=0.10, right=0.95, top=0.87, bottom=0.13)

    # Coordinate frame: Center O at (0, 0), Source S at (-0.35, 0.25), Detector arc R = 1.65 m
    R = 1.65
    src = (-0.32, 0.18)
    angles_deg = np.linspace(-15, 95, 220)
    arc_x = R * np.cos(np.deg2rad(angles_deg))
    arc_y = R * np.sin(np.deg2rad(angles_deg))

    ax.plot(arc_x, arc_y, color="#94A3B8", linestyle="--", linewidth=1.4, label="合成探测球面截面 ($R=1.65\\,\\mathrm{m}$)")
    ax.axhline(0, color="#E2E8F0", linewidth=0.9, zorder=0)
    ax.axvline(0, color="#E2E8F0", linewidth=0.9, zorder=0)

    # Center O and Source S
    ax.scatter([0.0], [0.0], s=48, color="#334155", zorder=5)
    ax.text(-0.08, -0.14, "O (中心)", fontsize=9.5, fontweight="bold", color="#334155")

    ax.scatter([src[0]], [src[1]], s=95, marker="*", color="#D97706", edgecolor="#92400E", linewidth=0.7, zorder=6)
    ax.text(src[0] - 0.38, src[1] - 0.13, "S (合成源)", fontsize=9.5, fontweight="bold", color="#B45309")

    # PMTs placed on detector arc
    pmts = [
        {"object_id": "pmt_1", "label": "P₁", "tex_label": "$P_1$", "theta_deg": 22.5, "d_m": 1.42, "color": "#2563EB"},
        {"object_id": "pmt_2", "label": "P₂", "tex_label": "$P_2$", "theta_deg": 54.0, "d_m": 1.78, "color": "#0F766E"},
        {"object_id": "pmt_3", "label": "P₃", "tex_label": "$P_3$", "theta_deg": 78.0, "d_m": 2.08, "color": "#64748B"},
    ]

    anchors = {}
    for p in pmts:
        rad = math.radians(p["theta_deg"])
        px = R * math.cos(rad)
        py = R * math.sin(rad)

        # Radius from O to P (reference normal direction)
        ax.plot([0, px], [0, py], color="#CBD5E1", linewidth=1.0, linestyle=":", zorder=2)

        # Optical path from Source S to PMT
        ax.annotate(
            "",
            xy=(px - 0.06 * math.cos(rad), py - 0.06 * math.sin(rad)),
            xytext=src,
            arrowprops={
                "arrowstyle": "->,head_width=0.22,head_length=0.35",
                "color": p["color"],
                "lw": 1.45,
                "alpha": 0.85,
            },
            zorder=4,
        )

        # PMT marker (clean circular photocathode schematic)
        ax.scatter(
            [px],
            [py],
            s=115,
            facecolor="#FFFFFF",
            edgecolor=p["color"],
            linewidth=2.2,
            zorder=7,
        )
        ax.scatter([px], [py], s=22, color=p["color"], zorder=8)

        # Clean non-overlapping label
        lx = px + 0.11 * math.cos(rad) + (0.04 if p["theta_deg"] < 60 else -0.05)
        ly = py + 0.11 * math.sin(rad) + (0.03 if p["theta_deg"] >= 50 else -0.02)
        ax.text(
            lx,
            ly,
            f"{p['tex_label']} ($\\theta={p['theta_deg']:.1f}^\\circ$)",
            fontsize=9.5,
            fontweight="bold",
            color=p["color"],
            va="center",
        )

        anchors[p["object_id"]] = {
            "object_id": p["object_id"],
            "label": p["label"],
            "theta_deg": p["theta_deg"],
            "d_m": p["d_m"],
            "norm": None,  # populated after axis limits finalized
            "data_xy": (px, py),
        }

    # Opening angle arc for P1 relative to x-axis
    arc_patch = patches.Arc((0, 0), 0.72, 0.72, angle=0, theta1=0, theta2=22.5, color="#2563EB", lw=1.3)
    ax.add_patch(arc_patch)
    ax.text(0.41, 0.07, r"$\theta_1$", fontsize=9.5, color="#2563EB")

    arc_patch2 = patches.Arc((0, 0), 0.52, 0.52, angle=0, theta1=0, theta2=54.0, color="#0F766E", lw=1.1, linestyle="--")
    ax.add_patch(arc_patch2)
    ax.text(0.24, 0.25, r"$\theta_2$", fontsize=9.5, color="#0F766E")

    # Distance label along S -> P1
    mid_x = (src[0] + anchors["pmt_1"]["data_xy"][0]) * 0.52
    mid_y = (src[1] + anchors["pmt_1"]["data_xy"][1]) * 0.52 - 0.10
    ax.text(mid_x, mid_y, r"$d_1 = 1.42\,\mathrm{m}$", fontsize=8.5, color="#1E40AF")

    ax.set_xlim(-0.75, 2.25)
    ax.set_ylim(-0.35, 1.98)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("横向坐标 $x$ (m)", fontsize=10)
    ax.set_ylabel("纵向坐标 $y$ (m)", fontsize=10)
    ax.set_title("N1 · 合成几何定义（中心 O、源 S 与单管开角 $\\theta$）", fontsize=11.5, fontweight="bold", pad=12, loc="left")
    ax.grid(True, alpha=0.65)
    ax.legend(loc="upper left", frameon=True, facecolor="#FFFFFF", edgecolor="#E2E8F0", fontsize=8.5)

    add_synthetic_badge(fig)

    # Trigger draw so transforms reflect exact final layout
    fig.canvas.draw()
    for oid, item in anchors.items():
        px, py = item["data_xy"]
        item["norm"] = data_to_image_norm(fig, ax, px, py)
        del item["data_xy"]

    out_path = FIGURES_DIR / "N1_geometry_v1.png"
    fig.savefig(out_path, dpi=200)
    plt.close(fig)

    return {
        "file": str(out_path.relative_to(ROOT_DIR)).replace("\\", "/"),
        "sha256": sha256_file(out_path),
        "width": 1600,
        "height": 1040,
        "anchors": anchors,
    }


def generate_n2_response(version: int = 1) -> dict:
    """N2: Single-PMT relative response vs opening angle (v1 and revised v2)."""
    fig, ax = plt.subplots(figsize=(8.0, 5.2), dpi=200)
    fig.subplots_adjust(left=0.11, right=0.95, top=0.87, bottom=0.14)

    # Synthetic model curve: R(theta) = eta_0 * cos(theta) * exp(-alpha * d(theta))
    theta_curve = np.linspace(0, 86, 200)
    d_curve = 1.32 + 0.0095 * theta_curve
    eta0 = 1.04 if version == 1 else 1.035
    alpha = 0.095 if version == 1 else 0.092
    r_curve = eta0 * np.cos(np.deg2rad(theta_curve)) * np.exp(-alpha * d_curve)
    band = 0.022 if version == 1 else 0.017

    ax.fill_between(theta_curve, r_curve - band, r_curve + band, color="#DBEAFE", alpha=0.55, label="合成模型 1$\\sigma$ 误差带")
    ax.plot(theta_curve, r_curve, color="#2563EB", linewidth=1.6, linestyle="--", label=r"$R(\theta)=\eta_0\cos\theta\,e^{-\alpha d(\theta)}$")

    # 6 synthetic readout points; pmt_1, pmt_2, pmt_3 share exact stable object IDs with N1
    if version == 1:
        points = [
            {"object_id": "pmt_0", "label": "P₀", "tex_label": "$P_0$", "theta": 10.0, "d_m": 1.36, "resp": 0.908, "err": 0.019},
            {"object_id": "pmt_1", "label": "P₁", "tex_label": "$P_1$", "theta": 22.5, "d_m": 1.42, "resp": 0.842, "err": 0.018},
            {"object_id": "pmt_4", "label": "P₄", "tex_label": "$P_4$", "theta": 38.0, "d_m": 1.58, "resp": 0.706, "err": 0.017},
            {"object_id": "pmt_2", "label": "P₂", "tex_label": "$P_2$", "theta": 54.0, "d_m": 1.78, "resp": 0.516, "err": 0.015},
            {"object_id": "pmt_5", "label": "P₅", "tex_label": "$P_5$", "theta": 66.5, "d_m": 1.94, "resp": 0.342, "err": 0.014},
            {"object_id": "pmt_3", "label": "P₃", "tex_label": "$P_3$", "theta": 78.0, "d_m": 2.08, "resp": 0.194, "err": 0.012},
        ]
        subtitle = "N2 · 单管相对响应 $R(\\theta)$（合成初版 rev_n2_v1）"
        norm_note = "归一化口径：待核实（v1 未明确标注是否包含未过阈触发）"
    else:
        points = [
            {"object_id": "pmt_0", "label": "P₀", "tex_label": "$P_0$", "theta": 10.0, "d_m": 1.36, "resp": 0.905, "err": 0.016},
            {"object_id": "pmt_1", "label": "P₁", "tex_label": "$P_1$", "theta": 22.5, "d_m": 1.42, "resp": 0.838, "err": 0.015},
            {"object_id": "pmt_4", "label": "P₄", "tex_label": "$P_4$", "theta": 38.0, "d_m": 1.58, "resp": 0.703, "err": 0.015},
            {"object_id": "pmt_2", "label": "P₂", "tex_label": "$P_2$", "theta": 54.0, "d_m": 1.78, "resp": 0.514, "err": 0.013},
            {"object_id": "pmt_5", "label": "P₅", "tex_label": "$P_5$", "theta": 66.5, "d_m": 1.94, "resp": 0.345, "err": 0.012},
            {"object_id": "pmt_3", "label": "P₃", "tex_label": "$P_3$", "theta": 78.0, "d_m": 2.08, "resp": 0.196, "err": 0.011},
        ]
        subtitle = "N2 · 单管相对响应 $R(\\theta)$（修订版 rev_n2_v2 · 全部触发归一化）"
        norm_note = "归一化口径：全部触发 N_trig = 2000（已复算核验）"

    for pt in points:
        is_key = pt["object_id"] in {"pmt_1", "pmt_2"}
        color = "#1D4ED8" if pt["object_id"] == "pmt_1" else ("#0F766E" if pt["object_id"] == "pmt_2" else "#475569")
        ax.errorbar(
            pt["theta"],
            pt["resp"],
            yerr=pt["err"],
            fmt="o",
            color=color,
            ecolor=color,
            elinewidth=1.35,
            capsize=3.5,
            markersize=7.2 if is_key else 5.5,
            markerfacecolor="#FFFFFF" if is_key else color,
            markeredgewidth=2.0 if is_key else 1.2,
            zorder=6 if is_key else 4,
        )
        if pt["object_id"] in {"pmt_1", "pmt_2", "pmt_3"}:
            dy = 0.048 if pt["object_id"] != "pmt_2" else 0.052
            ax.text(
                pt["theta"] + 1.2,
                pt["resp"] + dy,
                f"{pt['tex_label']} ({pt['resp']:.3f})",
                fontsize=9.0,
                fontweight="bold" if is_key else "normal",
                color=color,
            )

    ax.text(
        0.02,
        0.06,
        norm_note,
        transform=ax.transAxes,
        fontsize=8.5,
        color="#334155",
        bbox={"boxstyle": "round,pad=0.35", "facecolor": "#F8FAFC", "edgecolor": "#CBD5E1", "linewidth": 0.8},
    )

    ax.set_xlim(0, 88)
    ax.set_ylim(0, 1.08)
    ax.set_xlabel("开角 $\\theta$ (deg)", fontsize=10)
    ax.set_ylabel("单管相对响应 $R(\\theta)$ (无量纲)", fontsize=10)
    ax.set_title(subtitle, fontsize=11.5, fontweight="bold", pad=12, loc="left")
    ax.grid(True, alpha=0.65)
    ax.legend(loc="upper right", frameon=True, facecolor="#FFFFFF", edgecolor="#E2E8F0", fontsize=8.5)

    add_synthetic_badge(fig)
    fig.canvas.draw()

    anchors = {}
    for pt in points:
        anchors[pt["object_id"]] = {
            "object_id": pt["object_id"],
            "label": pt["label"],
            "theta_deg": pt["theta"],
            "d_m": pt["d_m"],
            "resp": pt["resp"],
            "err": pt["err"],
            "norm": data_to_image_norm(fig, ax, pt["theta"], pt["resp"]),
        }

    out_path = FIGURES_DIR / f"N2_pmt_response_v{version}.png"
    fig.savefig(out_path, dpi=200)
    plt.close(fig)

    return {
        "file": str(out_path.relative_to(ROOT_DIR)).replace("\\", "/"),
        "sha256": sha256_file(out_path),
        "width": 1600,
        "height": 1040,
        "anchors": anchors,
    }


def generate_b0_dual_window() -> dict:
    """B0: Dual-window background-corrected occupancy using exact Section 4.2 numbers."""
    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(8.4, 5.0), dpi=200, gridspec_kw={"width_ratios": [1.45, 1.0], "wspace": 0.28}
    )
    fig.subplots_adjust(left=0.09, right=0.96, top=0.85, bottom=0.14)

    # Deterministic synthetic charge distributions matching exact counts below threshold 0.25 p.e.
    # n_triggers = 2000; on_below = 1720 (p0_on = 0.86), off_below = 1900 (p0_off = 0.95)
    rng = np.random.default_rng(20261227)
    on_below = np.clip(rng.normal(0.02, 0.06, 1720), -0.18, 0.245)
    on_above = np.clip(rng.normal(1.02, 0.32, 280), 0.26, 2.8)
    on_all = np.concatenate([on_below, on_above])

    off_below = np.clip(rng.normal(0.015, 0.055, 1900), -0.18, 0.245)
    off_above = np.clip(rng.normal(0.95, 0.35, 100), 0.26, 2.8)
    off_all = np.concatenate([off_below, off_above])

    bins = np.linspace(-0.2, 2.4, 42)
    ax1.hist(off_all, bins=bins, histtype="stepfilled", color="#CBD5E1", alpha=0.55, edgecolor="#64748B", lw=1.0, label="参考窗 Off (1900/2000 未过阈)")
    ax1.hist(on_all, bins=bins, histtype="step", color="#2563EB", lw=1.7, label="观测窗 On (1720/2000 未过阈)")
    ax1.axvline(0.25, color="#DC2626", linestyle="--", lw=1.35, label="统一阈值 $Q_{\\mathrm{th}}=0.25\\,\\mathrm{p.e.}$")
    ax1.set_yscale("log")
    ax1.set_ylim(1, 2500)
    ax1.set_xlim(-0.22, 2.45)
    ax1.set_xlabel("合成电荷 $Q$ (p.e.)", fontsize=9.5)
    ax1.set_ylabel("触发数 (对数坐标)", fontsize=9.5)
    ax1.set_title("同批触发双窗分布 ($N_{\\mathrm{trig}}=2000$)", fontsize=10, fontweight="bold", loc="left")
    ax1.grid(True, which="major", alpha=0.6)
    ax1.legend(loc="upper right", fontsize=7.6, frameon=True, facecolor="#FFFFFF", edgecolor="#E2E8F0")

    # Right panel: Zero-count probabilities and mu_corr
    labels = ["观测窗\n$P_0^{\\mathrm{on}}$", "参考窗\n$P_0^{\\mathrm{off}}$"]
    vals = [1720 / 2000, 1900 / 2000]
    bars = ax2.bar(labels, vals, width=0.46, color=["#3B82F6", "#64748B"], edgecolor="#1E293B", linewidth=0.8)
    for bar, v, c_str in zip(bars, vals, ["1720/2000\n= 0.860", "1900/2000\n= 0.950"]):
        ax2.text(
            bar.get_x() + bar.get_width() / 2,
            v + 0.022,
            c_str,
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
            color="#0F172A",
        )
    ax2.set_ylim(0, 1.15)
    ax2.set_ylabel("未过阈概率 $P_0$", fontsize=9.5)
    ax2.set_title("零计数概率与占有数", fontsize=10, fontweight="bold", loc="left")
    ax2.grid(True, axis="y", alpha=0.6)
    ax2.text(
        0.5,
        0.16,
        "$\\mu_{\\mathrm{corr}} = -\\ln(P_0^{\\mathrm{on}}/P_0^{\\mathrm{off}})$\n$= 0.09953$",
        transform=ax2.transAxes,
        ha="center",
        va="center",
        fontsize=9.2,
        color="#1E3A8A",
        bbox={"boxstyle": "round,pad=0.4", "facecolor": "#EFF6FF", "edgecolor": "#93C5FD", "linewidth": 0.9},
    )

    fig.suptitle("B0 · 双窗背景校正占有数（合成验收样例）", fontsize=11.5, fontweight="bold", x=0.09, ha="left", y=0.955)
    add_synthetic_badge(fig)
    fig.canvas.draw()

    anchors = {
        "b0_threshold": {
            "object_id": "b0_threshold",
            "label": "阈值线",
            "norm": data_to_image_norm(fig, ax1, 0.25, 180.0),
        },
        "b0_p0_on": {
            "object_id": "b0_p0_on",
            "label": "P₀_on",
            "norm": data_to_image_norm(fig, ax2, 0.0, 0.86),
        },
        "b0_p0_off": {
            "object_id": "b0_p0_off",
            "label": "P₀_off",
            "norm": data_to_image_norm(fig, ax2, 1.0, 0.95),
        },
    }

    out_path = FIGURES_DIR / "B0_dual_window_v1.png"
    fig.savefig(out_path, dpi=200)
    plt.close(fig)

    return {
        "file": str(out_path.relative_to(ROOT_DIR)).replace("\\", "/"),
        "sha256": sha256_file(out_path),
        "width": 1680,
        "height": 1000,
        "anchors": anchors,
    }


def generate_evidence_files(n1_meta: dict, n2_v1_meta: dict, n2_v2_meta: dict) -> dict:
    """Create counts_v1.json and legacy_agent_sync.md synthetic evidence fixtures."""
    trigger_ids = list(range(1, 2001))
    counts_payload = {
        "schema_version": 1,
        "dataset_id": "synthetic_demo_20261227",
        "is_synthetic": True,
        "note": "合成演示计数表，不代表任何真实实验数据。",
        "example_1": {
            "n_triggers": 2000,
            "n_on_below": 1720,
            "n_off_below": 1900,
            "threshold_pe": 0.25,
            "window_width_ns": 40.0,
            "selection_criteria": "all_triggers && daq_flag == 0 && dual_window_paired == true",
            "error_definition": "泊松零计数点估计；本样例仅核验点估计，不给出系统误差。",
            "trigger_ids_on": trigger_ids,
            "trigger_ids_off": trigger_ids,
        },
        "pmt_response_v1": {
            "n_triggers": 2000,
            "selection_criteria": "synthetic_all_triggers_v1",
            "rows": [
                {
                    "object_id": oid,
                    "label": meta["label"],
                    "theta_deg": meta["theta_deg"],
                    "distance_m": meta["d_m"],
                    "response": meta["resp"],
                    "stat_err": meta["err"],
                    "n_triggers": 2000,
                }
                for oid, meta in n2_v1_meta["anchors"].items()
            ],
        },
        "pmt_response_v2": {
            "n_triggers": 2000,
            "selection_criteria": "synthetic_all_triggers_explicit_denom_v2",
            "rows": [
                {
                    "object_id": oid,
                    "label": meta["label"],
                    "theta_deg": meta["theta_deg"],
                    "distance_m": meta["d_m"],
                    "response": meta["resp"],
                    "stat_err": meta["err"],
                    "n_triggers": 2000,
                }
                for oid, meta in n2_v2_meta["anchors"].items()
            ],
        },
    }

    counts_path = EVIDENCE_DIR / "counts_v1.json"
    counts_path.write_text(json.dumps(counts_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    legacy_sync_md = """# AGENT_SYNC (Synthetic Historical Archive)

> 本文件为合成历史同步记录样例，用于验证只读导入、来源行号保留、历史同意票隔离与不可解析段落保留。

## [2026-12-20 14:12:00] Round 1 · Author (Neon) -> Reviewer (Codex)
- Artifact: N2 (legacy draft v0)
- Claim: 单管响应随开角增大单调下降，P₁ 相对响应约 0.84。
- Note: 初始草图，分母口径尚未在图注中写明。

## [2026-12-20 14:28:15] Round 1 · Reviewer (Codex)
- Finding [MAJOR]: N2 图注未说明分母是否为全部触发，建议在下一版本补齐触发口径与复算输入表。
- Decision: REQUEST_REVISION

## [2026-12-20 15:05:40] Round 2 · Legacy Vote Record
- Vote: AGREE (Author)
- Vote: AGREE (Reviewer)
- Scope: 仅针对历史合成草图排版（导入后仅作历史展示，不计入当前快照有效确认票）。

---
[UNPARSEABLE LEGACY SCRATCHPAD BLOCK]
临时备注：待确认几何示意中 R=1.65m 是否需要加注辅助参考圆；
自由格式未按标准字段书写，导入器必须原样保留并记录原始行号，不得丢弃或改写原文件。
"""
    legacy_path = SYNTHETIC_DIR / "legacy_agent_sync.md"
    legacy_path.write_text(legacy_sync_md, encoding="utf-8")

    return {
        "counts_v1": {
            "file": str(counts_path.relative_to(ROOT_DIR)).replace("\\", "/"),
            "sha256": sha256_file(counts_path),
        },
        "legacy_agent_sync": {
            "file": str(legacy_path.relative_to(ROOT_DIR)).replace("\\", "/"),
            "sha256": sha256_file(legacy_path),
        },
    }


def main() -> None:
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    configure_style()

    n1 = generate_n1_geometry()
    n2_v1 = generate_n2_response(version=1)
    n2_v2 = generate_n2_response(version=2)
    b0 = generate_b0_dual_window()
    evidence = generate_evidence_files(n1, n2_v1, n2_v2)

    manifest = {
        "schema_version": 1,
        "generated_by": "scripts/generate_synthetic_data.py",
        "is_synthetic": True,
        "figures": {
            "N1_v1": n1,
            "N2_v1": n2_v1,
            "N2_v2": n2_v2,
            "B0_v1": b0,
        },
        "evidence": evidence,
    }
    manifest_path = SYNTHETIC_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Generated synthetic assets -> {manifest_path}")
    for k, v in manifest["figures"].items():
        print(f"  {k}: {v['file']} sha256={v['sha256'][:12]} anchors={list(v['anchors'].keys())}")


if __name__ == "__main__":
    main()
