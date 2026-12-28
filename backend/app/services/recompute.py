"""Independent numerical recomputation & verification engine (Section 4.2 & T05).

Always recomputes independently from raw referenced evidence first, then compares against
author-reported intermediate values and final expected value. Explicitly catches
"coincidentally right" cases (e.g., both denominators wrong by the same factor so the ratio
and -ln(P0_on/P0_off) remain unchanged).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any


def parse_finite_float(raw: Any, field_name: str) -> tuple[float | None, str | None]:
    """Safely parse a finite float without ever accepting bool, NaN, Inf, or non-numeric strings."""
    if raw is None:
        return None, f"{field_name} 缺失"
    if isinstance(raw, bool):
        return None, f"{field_name} 必须为有限数值（收到布尔值 {raw}）"
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None, f"{field_name} 必须为有限数值（收到非法值 {raw!r}）"
    if not math.isfinite(val):
        return None, f"{field_name} 必须为有限数值（收到非有限值 {raw!r}）"
    return val, None


def _validate_trigger_id_list(ids: Any, label: str) -> tuple[list[tuple[str, Any]] | None, str | None]:
    """Validate trigger IDs: reject bool (True != 1!), non-(int|str), and duplicates."""
    if not isinstance(ids, list):
        return None, f"{label} 必须为列表"
    typed: list[tuple[str, Any]] = []
    seen: set[tuple[str, Any]] = set()
    for item in ids:
        if isinstance(item, bool) or not isinstance(item, (int, str)):
            return None, f"{label} 包含非法触发编号 {item!r}（仅允许整数或字符串，禁止布尔值）"
        if isinstance(item, str) and not item.strip():
            return None, f"{label} 包含空字符串触发编号"
        key = (type(item).__name__, item)
        if key in seen:
            return None, f"{label} 存在重复触发编号 {item!r}（需保持同批独立触发唯一性，跨 run 请使用组合键）"
        seen.add(key)
        typed.append(key)
    return typed, None


def parse_strict_count_int(raw: Any, field_name: str) -> tuple[int | None, str | None]:
    """Validate that a count field is an exact integer.

    Strictly rejects booleans, floats (e.g. 2.5, 800.5 — NEVER silently truncates!),
    and non-integer strings (e.g. 'N/A', '2.5').
    """
    if raw is None:
        return None, f"{field_name} 缺失"
    if isinstance(raw, bool):
        return None, f"{field_name} 必须为精确整数（收到布尔值 {raw}）"
    if isinstance(raw, int):
        return raw, None
    if isinstance(raw, float):
        return None, f"{field_name} 必须为精确整数，禁止静默截断小数（收到 {raw}）"
    if isinstance(raw, str):
        s = raw.strip()
        if re.fullmatch(r"-?\d+", s):
            return int(s), None
        return None, f"{field_name} 必须为有效整数（收到非法值 {raw!r}）"
    return None, f"{field_name} 必须为精确整数（收到非法类型 {type(raw).__name__}）"


@dataclass
class RecomputationResult:
    passed: bool
    status: str  # 'pass' | 'fail' | 'missing_evidence'
    method: str
    evidence_ref: str
    independent_steps: list[dict[str, Any]] = field(default_factory=list)
    computed_value: float | None = None
    reported_value: float | None = None
    expected_value: float | None = None
    atol: float = 5e-6
    diff_value: float | None = None
    failures: list[str] = field(default_factory=list)
    summary: str = ""


def resolve_json_pointer(doc: Any, pointer: str) -> Any:
    """Resolve an RFC 6901 JSON Pointer (e.g., '/example_1')."""
    if not pointer or pointer == "/":
        return doc
    if not pointer.startswith("/"):
        raise KeyError(f"Invalid JSON Pointer: {pointer}")
    current = doc
    for raw_token in pointer.lstrip("/").split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            if token not in current:
                raise KeyError(f"Pointer segment '{token}' not found")
            current = current[token]
        elif isinstance(current, list):
            idx = int(token)
            current = current[idx]
        else:
            raise KeyError(f"Cannot traverse '{token}' on non-container")
    return current


def recompute_dual_window_occupancy(
    evidence_payload: dict[str, Any],
    pointer: str,
    reported: dict[str, Any],
    expected: float,
    atol: float = 5e-6,
    evidence_ref: str = "counts_v1#/example_1",
) -> RecomputationResult:
    """Independently verify B0 dual-window background-corrected occupancy.

    Formula: mu_corr = -ln(P0_on / P0_off)
    where P0_on = n_on_below / n_triggers, P0_off = n_off_below / n_triggers.
    """
    steps: list[dict[str, Any]] = []
    failures: list[str] = []

    try:
        ev = resolve_json_pointer(evidence_payload, pointer)
    except (KeyError, ValueError, TypeError) as exc:
        return RecomputationResult(
            passed=False,
            status="missing_evidence",
            method="independent_recompute",
            evidence_ref=evidence_ref,
            expected_value=expected,
            atol=atol,
            failures=[f"无法解析证据指针 {pointer}: {exc}"],
            summary=f"缺证据：无法读取 {evidence_ref}",
        )

    if not isinstance(ev, dict):
        return RecomputationResult(
            passed=False,
            status="missing_evidence",
            method="independent_recompute",
            evidence_ref=evidence_ref,
            expected_value=expected,
            atol=atol,
            failures=["证据目标节点不是有效计数对象"],
            summary="缺证据：证据格式非法",
        )

    # 1. Validate raw evidence counts strictly — NEVER default missing values to 0.
    n_triggers = ev.get("n_triggers")
    n_on_below = ev.get("n_on_below")
    n_off_below = ev.get("n_off_below")

    missing_fields = []
    if n_triggers is None:
        missing_fields.append("n_triggers（总触发数）")
    if n_on_below is None:
        missing_fields.append("n_on_below（观测窗未过阈计数）")
    if n_off_below is None:
        missing_fields.append("n_off_below（参考窗未过阈计数）")
    if missing_fields:
        msg = f"证据缺少必需计数项：{', '.join(missing_fields)}（禁止默认补零）"
        return RecomputationResult(
            passed=False,
            status="missing_evidence",
            method="independent_recompute",
            evidence_ref=evidence_ref,
            expected_value=expected,
            atol=atol,
            failures=[msg],
            summary=msg,
        )

    field_errors: list[str] = []
    n_triggers_i, err_t = parse_strict_count_int(n_triggers, "n_triggers（总触发数）")
    if err_t:
        field_errors.append(err_t)
    n_on_below_i, err_on = parse_strict_count_int(n_on_below, "n_on_below（观测窗未过阈计数）")
    if err_on:
        field_errors.append(err_on)
    n_off_below_i, err_off = parse_strict_count_int(n_off_below, "n_off_below（参考窗未过阈计数）")
    if err_off:
        field_errors.append(err_off)

    if field_errors or n_triggers_i is None or n_on_below_i is None or n_off_below_i is None:
        msg = "；".join(field_errors) or "证据计数字段必须为精确整数"
        return RecomputationResult(
            passed=False,
            status="fail",
            method="independent_recompute",
            evidence_ref=evidence_ref,
            expected_value=expected,
            atol=atol,
            failures=field_errors or [msg],
            summary=msg,
        )

    if n_triggers_i <= 0:
        msg = f"分母为零或负数（n_triggers={n_triggers_i}），无法计算零计数概率"
        return RecomputationResult(
            passed=False,
            status="fail",
            method="independent_recompute",
            evidence_ref=evidence_ref,
            expected_value=expected,
            atol=atol,
            failures=[msg],
            summary=msg,
        )

    # 2. Verify paired trigger sets strictly (type+value equality, reject bools & duplicates — V01/V02)
    trig_on = ev.get("trigger_ids_on")
    trig_off = ev.get("trigger_ids_off")
    pairing_failed = False
    if trig_on is not None or trig_off is not None:
        typed_on, err_ton = _validate_trigger_id_list(trig_on, "观测窗触发编号清单")
        typed_off, err_toff = _validate_trigger_id_list(trig_off, "参考窗触发编号清单")
        if err_ton or err_toff:
            pairing_failed = True
            err_msg = "；".join(e for e in (err_ton, err_toff) if e)
            failures.append(err_msg)
            steps.append({"step": "trigger_pairing", "label": "核对双窗触发配对", "detail": err_msg, "ok": False})
        elif len(typed_on or []) != n_triggers_i or len(typed_off or []) != n_triggers_i:
            pairing_failed = True
            err_msg = f"触发清单长度（on={len(typed_on or [])}, off={len(typed_off or [])}）与 n_triggers={n_triggers_i} 不符"
            failures.append(err_msg)
            steps.append({"step": "trigger_pairing", "label": "核对双窗触发配对", "detail": err_msg, "ok": False})
        elif typed_on != typed_off:
            pairing_failed = True
            err_msg = "观测窗与参考窗未配对同一批触发编号清单"
            failures.append(err_msg)
            steps.append({"step": "trigger_pairing", "label": "核对双窗触发配对", "detail": err_msg, "ok": False})
        else:
            steps.append(
                {
                    "step": "trigger_pairing",
                    "label": "核对双窗触发配对",
                    "detail": f"两窗共享同一批 {len(typed_on or [])} 个唯一触发编号",
                    "ok": True,
                }
            )

    if n_on_below_i <= 0 or n_on_below_i > n_triggers_i:
        msg = f"观测窗未过阈计数超出有效范围：n_on_below={n_on_below_i}, n_triggers={n_triggers_i}"
        return RecomputationResult(
            passed=False,
            status="fail",
            method="independent_recompute",
            evidence_ref=evidence_ref,
            expected_value=expected,
            atol=atol,
            failures=[msg],
            summary=msg,
        )

    if n_off_below_i <= 0 or n_off_below_i > n_triggers_i:
        msg = f"参考窗未过阈计数超出有效范围：n_off_below={n_off_below_i}, n_triggers={n_triggers_i}"
        return RecomputationResult(
            passed=False,
            status="fail",
            method="independent_recompute",
            evidence_ref=evidence_ref,
            expected_value=expected,
            atol=atol,
            failures=[msg],
            summary=msg,
        )

    # 3. Independent probability & occupancy computation FIRST (before looking at author numbers)
    p0_on_ev = n_on_below_i / n_triggers_i
    p0_off_ev = n_off_below_i / n_triggers_i
    ratio_ev = p0_on_ev / p0_off_ev
    if ratio_ev <= 0:
        msg = "概率比值非正，无法取对数"
        return RecomputationResult(
            passed=False,
            status="fail",
            method="independent_recompute",
            evidence_ref=evidence_ref,
            expected_value=expected,
            atol=atol,
            failures=[msg],
            summary=msg,
        )
    mu_corr_ev = -math.log(ratio_ev)

    steps.append(
        {
            "step": "independent_p0_on",
            "label": "独立复算观测窗零计数概率 P₀^on",
            "detail": f"{n_on_below_i} / {n_triggers_i} = {p0_on_ev:.6f}",
            "value": round(p0_on_ev, 8),
            "ok": True,
        }
    )
    steps.append(
        {
            "step": "independent_p0_off",
            "label": "独立复算参考窗零计数概率 P₀^off",
            "detail": f"{n_off_below_i} / {n_triggers_i} = {p0_off_ev:.6f}",
            "value": round(p0_off_ev, 8),
            "ok": True,
        }
    )
    steps.append(
        {
            "step": "independent_mu_corr",
            "label": "独立复算背景校正占有数 μ_corr",
            "detail": f"-ln({p0_on_ev:.6f} / {p0_off_ev:.6f}) = {mu_corr_ev:.10f}",
            "value": round(mu_corr_ev, 10),
            "ok": True,
        }
    )

    # 4. Cross-check EVERY author-reported intermediate quantity (catches "coincidentally right")
    rep_n_on = reported.get("n_on_total")
    rep_n_off = reported.get("n_off_total")
    rep_p0_on = reported.get("p0_on")
    rep_p0_off = reported.get("p0_off")

    denom_mismatch = False
    rep_n_on_i, err_rep_on = parse_strict_count_int(rep_n_on, "报告观测窗总触发数 n_on_total")
    rep_n_off_i, err_rep_off = parse_strict_count_int(rep_n_off, "报告参考窗总触发数 n_off_total")
    if err_rep_on or rep_n_on_i != n_triggers_i:
        denom_mismatch = True
        failures.append(err_rep_on or f"报告分母 {rep_n_on} 与证据 {n_triggers_i} 不符（观测窗 n_on_total）")
    if err_rep_off or rep_n_off_i != n_triggers_i:
        denom_mismatch = True
        if err_rep_off:
            failures.append(err_rep_off)
        elif rep_n_off != rep_n_on:
            failures.append(f"报告分母 {rep_n_off} 与证据 {n_triggers_i} 不符（参考窗 n_off_total）")
        elif rep_n_on is not None and not err_rep_on:
            # Make sure exact canonical message appears cleanly once for identical wrong denominators
            failures[-1] = f"报告分母 {rep_n_on} 与证据 {n_triggers_i} 不符（观测窗与参考窗总触发数均不一致）"

    steps.append(
        {
            "step": "verify_denominators",
            "label": "核对报告分母与证据总触发数",
            "detail": f"报告 n_on_total={rep_n_on}, n_off_total={rep_n_off}；证据 n_triggers={n_triggers_i}",
            "ok": not denom_mismatch,
        }
    )

    p0_mismatch = False
    rep_p0_on_f, err_p0_on = parse_finite_float(rep_p0_on, "报告观测窗概率 P₀^on")
    rep_p0_off_f, err_p0_off = parse_finite_float(rep_p0_off, "报告参考窗概率 P₀^off")
    if err_p0_on or rep_p0_on_f is None or not math.isclose(rep_p0_on_f, p0_on_ev, abs_tol=1e-6):
        p0_mismatch = True
        failures.append(
            err_p0_on or f"报告观测窗概率 P₀^on={rep_p0_on} 与证据独立复算 {p0_on_ev:.6f} 不符"
        )
    if err_p0_off or rep_p0_off_f is None or not math.isclose(rep_p0_off_f, p0_off_ev, abs_tol=1e-6):
        p0_mismatch = True
        failures.append(
            err_p0_off or f"报告参考窗概率 P₀^off={rep_p0_off} 与证据独立复算 {p0_off_ev:.6f} 不符"
        )

    steps.append(
        {
            "step": "verify_probabilities",
            "label": "核对两窗零计数概率",
            "detail": f"报告 ({rep_p0_on}, {rep_p0_off}) vs 复算 ({p0_on_ev:.6f}, {p0_off_ev:.6f})",
            "ok": not p0_mismatch,
        }
    )

    # 5. Compare final expected value against independent recomputation within tolerance
    exp_f, err_exp = parse_finite_float(expected, "报告结论值")
    if err_exp or exp_f is None:
        diff = None
        final_ok = False
        failures.append(err_exp or "报告结论值格式非法")
    else:
        diff = abs(mu_corr_ev - exp_f)
        final_ok = diff <= atol
        # Do NOT append raw mu_corr diagnostic numbers to failures when denominator/pairing already failed (C10)!
        if not final_ok and not denom_mismatch and not pairing_failed:
            failures.append(
                f"结论值 {exp_f:.6f} 与独立复算值 {mu_corr_ev:.6f} 偏差 {diff:.6e}，超过容差 {atol:.1e}"
            )

    steps.append(
        {
            "step": "verify_final_value",
            "label": "比对最终结论与容差",
            "detail": (
                f"|{mu_corr_ev:.6f} - {exp_f:.6f}| = {diff:.2e} <= {atol:.1e}"
                if (final_ok and exp_f is not None and diff is not None)
                else (
                    f"|{mu_corr_ev:.6f} - {exp_f:.6f}| = {diff:.2e} > {atol:.1e}"
                    if (exp_f is not None and diff is not None)
                    else "结论值无效"
                )
            ),
            "ok": final_ok,
        }
    )

    # Also compute author's implied mu if reported p0 valid, for transparent reporting
    reported_mu = exp_f
    if rep_p0_on_f is not None and rep_p0_off_f is not None and rep_p0_on_f > 0 and rep_p0_off_f > 0:
        reported_mu = -math.log(rep_p0_on_f / rep_p0_off_f)

    passed = len(failures) == 0
    summary = (
        f"独立复算通过：μ_corr = {mu_corr_ev:.6f}（偏差 {diff:.2e} ≤ {atol:.1e}，分母与两窗概率一致）"
        if (passed and diff is not None)
        else "；".join(failures)
    )

    return RecomputationResult(
        passed=passed,
        status="pass" if passed else "fail",
        method="independent_recompute",
        evidence_ref=evidence_ref,
        independent_steps=steps,
        computed_value=round(mu_corr_ev, 10),
        reported_value=round(reported_mu, 10) if reported_mu is not None else None,
        expected_value=exp_f,
        atol=atol,
        diff_value=round(diff, 10) if diff is not None else None,
        failures=failures,
        summary=summary,
    )


def recompute_pmt_response_point(
    evidence_payload: dict[str, Any],
    pointer: str,
    target_object_id: str,
    expected_response: float,
    atol: float = 1e-3,
    evidence_ref: str = "counts_v1#/pmt_response_v1",
) -> RecomputationResult:
    """Independently verify a PMT response table readout by stable object_id (invariant to row order)."""
    try:
        section = resolve_json_pointer(evidence_payload, pointer)
        rows = section.get("rows", []) if isinstance(section, dict) else []
    except Exception as exc:
        return RecomputationResult(
            passed=False,
            status="missing_evidence",
            method="independent_table_lookup",
            evidence_ref=evidence_ref,
            expected_value=expected_response,
            atol=atol,
            failures=[f"无法读取响应读数表: {exc}"],
            summary="缺证据：响应读数表不可用",
        )

    matched = next((r for r in rows if r.get("object_id") == target_object_id), None)
    if not matched:
        return RecomputationResult(
            passed=False,
            status="missing_evidence",
            method="independent_table_lookup",
            evidence_ref=evidence_ref,
            expected_value=expected_response,
            atol=atol,
            failures=[f"读数表中未找到对象 ID '{target_object_id}'"],
            summary=f"缺证据：未找到对象 {target_object_id}",
        )

    actual = float(matched["response"])
    diff = abs(actual - expected_response)
    ok = diff <= atol
    steps = [
        {
            "step": "object_id_lookup",
            "label": f"按稳定对象 ID ({target_object_id}) 检索读数",
            "detail": f"θ = {matched['theta_deg']}°, d = {matched['distance_m']} m, R = {actual:.3f} ± {matched['stat_err']:.3f} (N_trig={matched['n_triggers']})",
            "ok": True,
        },
        {
            "step": "compare_value",
            "label": "核对图中展示值与证据表读数",
            "detail": f"|{actual:.4f} - {expected_response:.4f}| = {diff:.2e} (容差 {atol:.1e})",
            "ok": ok,
        },
    ]
    return RecomputationResult(
        passed=ok,
        status="pass" if ok else "fail",
        method="independent_table_lookup",
        evidence_ref=evidence_ref,
        independent_steps=steps,
        computed_value=actual,
        reported_value=expected_response,
        expected_value=expected_response,
        atol=atol,
        diff_value=diff,
        failures=[] if ok else [f"对象 {target_object_id} 读数偏差 {diff:.4f} 超出容差 {atol}"],
        summary=f"对象 {target_object_id} ({matched['label']}) 读数一致性核验通过：{actual:.3f}"
        if ok
        else f"对象 {target_object_id} 读数不一致",
    )
