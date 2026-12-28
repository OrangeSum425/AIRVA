"""Deterministic stdio JSON-RPC 2.0 test stub aligned with Official Codex App Server & ACP specs.

Supports:
- `--version` flag so 4-stage readiness probing (`path_detected`, `desktop_launchable`, `handshake_verified`,
  `real_task_verified`) can run end-to-end against a real subprocess.
- Official Codex App Server lifecycle: `initialize` -> `initialized` notification (strictly required!) ->
  `thread/start` (nested `thread.id` + `thread/started`) -> `turn/start` (structured `input` list + async
  `item/commandExecution/requestApproval` + `item/completed` + `turn/completed`) -> `thread/resume` -> `turn/interrupt`.
- Official ACP lifecycle: `initialize`, `session/new`, `session/prompt`, `session/request_permission`,
  `session/resume`, `session/cancel`.
- Honest task computation for live-chain integration tests:
  * Arithmetic direct questions (e.g. `What is 23 plus 19?` -> `42`)
  * `airva_task == "isolation_probe"` -> emits read-only answer `42` without touching filesystem
  * `airva_task == "author_dual_window"` / `"review_dual_window"` -> actually reads the bound JSON file in `cwd`,
    supports controlled mistake/revision (`--bad-author-first`) and rejection (`--reject-review`) flags!
- Injects forbidden `thinking` / `reasoning_content` fields to prove client CoT scrubbing.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
import time
from pathlib import Path


def send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _extract_prompt_text(params: dict) -> str:
    inp = params.get("input") or params.get("prompt") or []
    if isinstance(inp, list):
        return "\n".join(str(item.get("text") or "") for item in inp if isinstance(item, dict)).strip()
    return str(inp).strip()


def _read_json_pointer(doc: dict, pointer: str) -> dict:
    if not pointer or pointer == "/":
        return doc
    cur: object = doc
    for seg in pointer.lstrip("/").split("/"):
        if isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        else:
            raise KeyError(pointer)
    if not isinstance(cur, dict):
        raise ValueError("target not dict")
    return cur


def _compute_real_task_reply(
    mode: str,
    prompt_text: str,
    cwd: str | None,
    flags: set[str],
    decision: str,
) -> str:
    # Try structured AIRVA task JSON envelope (also accepts legacy mira_task key)
    env_obj = None
    if prompt_text.startswith("{") and prompt_text.endswith("}"):
        try:
            parsed = json.loads(prompt_text)
            if isinstance(parsed, dict) and ("airva_task" in parsed or "mira_task" in parsed):
                env_obj = parsed
        except Exception:
            env_obj = None

    if env_obj:
        kind = str(env_obj.get("airva_task") or env_obj.get("mira_task") or "")
        if kind == "isolation_probe":
            if "--fail-isolation-probe" in flags:
                return "Task failed, no result."
            return "42 (read-only isolation probe ok)"

        rel_file = str(env_obj.get("rel_path") or "")
        pointer = str(env_obj.get("pointer") or "")
        expected_sha = str(env_obj.get("evidence_sha256") or "")
        round_idx = int(env_obj.get("round", 1))
        root = Path(cwd) if cwd else Path.cwd()
        fpath = (root / rel_file).resolve()
        raw_bytes = fpath.read_bytes()
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        doc = json.loads(raw_bytes.decode("utf-8"))
        node = _read_json_pointer(doc, pointer)

        n_trig = int(node.get("n_triggers", node.get("n_on_total")))
        n_on_below = int(node.get("n_on_below", node.get("n_on_below_threshold")))
        n_off_below = int(node.get("n_off_below", node.get("n_off_below_threshold")))
        p0_on = n_on_below / n_trig
        p0_off = n_off_below / n_trig
        mu_corr = -math.log(p0_on / p0_off)

        if kind == "author_dual_window":
            reported_sha = ("0" * 64) if "--bad-author-sha" in flags else actual_sha
            if ("--bad-author-always" in flags) or ("--bad-author-first" in flags and round_idx == 1):
                bad_denom = n_trig + 500
                return json.dumps(
                    {
                        "role": "author",
                        "agent_mode": mode,
                        "round": round_idx,
                        "evidence_ref": f"{rel_file}#{pointer}" if pointer else rel_file,
                        "evidence_sha256": reported_sha,
                        "n_on_total": bad_denom,
                        "n_off_total": bad_denom,
                        "p0_on": round(n_on_below / bad_denom, 6),
                        "p0_off": round(n_off_below / bad_denom, 6),
                        "computed_value": round(mu_corr, 8),
                        "summary": f"初算使用分母 {bad_denom}，μ_corr = {mu_corr:.6f}",
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "role": "author",
                    "agent_mode": mode,
                    "round": round_idx,
                    "evidence_ref": f"{rel_file}#{pointer}" if pointer else rel_file,
                    "evidence_sha256": reported_sha,
                    "n_on_total": n_trig,
                    "n_off_total": n_trig,
                    "p0_on": round(p0_on, 8),
                    "p0_off": round(p0_off, 8),
                    "computed_value": round(mu_corr, 8),
                    "summary": f"基于 {rel_file}（N={n_trig}）独立计算 μ_corr = {mu_corr:.6f}",
                },
                ensure_ascii=False,
            )

        if kind == "review_dual_window":
            if "--rubber-stamp-reviewer" in flags:
                # Reproduces Codex R03/R04: returns ONLY passed + final value, omitting sha/denom/p0!
                return json.dumps({"passed": True, "computed_value": round(mu_corr, 7)}, ensure_ascii=False)
            if "--reviewer-na-value" in flags:
                # Reproduces Codex R06: returns "N/A" as computed_value (must NOT trigger HTTP 500!)
                return json.dumps(
                    {
                        "role": "reviewer",
                        "round": round_idx,
                        "verdict": "pass",
                        "passed": True,
                        "evidence_sha256": actual_sha,
                        "n_triggers": n_trig,
                        "p0_on": round(p0_on, 8),
                        "p0_off": round(p0_off, 8),
                        "computed_value": "N/A",
                    },
                    ensure_ascii=False,
                )
            author_claim = env_obj.get("author_output") or {}
            if "--reject-review" in flags:
                return json.dumps(
                    {
                        "role": "reviewer",
                        "agent_mode": mode,
                        "round": round_idx,
                        "verdict": "fail",
                        "passed": False,
                        "evidence_sha256": actual_sha,
                        "computed_value": round(mu_corr, 8),
                        "reason": "独立审核方拒绝通过：检测到未解系统误差风险。",
                    },
                    ensure_ascii=False,
                )
            issues: list[str] = []
            if expected_sha and actual_sha != expected_sha:
                issues.append(f"文件哈希不一致：{actual_sha[:12]} != {expected_sha[:12]}")
            if author_claim.get("n_on_total") != n_trig or author_claim.get("n_off_total") != n_trig:
                issues.append(
                    f"作者报告分母 ({author_claim.get('n_on_total')}, {author_claim.get('n_off_total')}) 与证据 n_triggers={n_trig} 不符"
                )
            a_val = author_claim.get("computed_value")
            if a_val is None or abs(float(a_val) - mu_corr) > 1e-5:
                issues.append(f"作者计算值 {a_val} 与独立复算 {mu_corr:.6f} 偏差超容差")
            ok = len(issues) == 0
            return json.dumps(
                {
                    "role": "reviewer",
                    "agent_mode": mode,
                    "round": round_idx,
                    "verdict": "pass" if ok else "revise",
                    "passed": ok,
                    "evidence_sha256": actual_sha,
                    "computed_value": round(mu_corr, 8),
                    "n_triggers": n_trig,
                    "p0_on": round(p0_on, 8),
                    "p0_off": round(p0_off, 8),
                    "reason": (
                        f"独立复算一致：μ_corr = {mu_corr:.6f}（N={n_trig}，SHA-256 匹配）"
                        if ok
                        else "；".join(issues)
                    ),
                },
                ensure_ascii=False,
            )

    low = prompt_text.lower()
    if "23 plus 19" in low or "23 + 19" in low or "23+19" in low:
        return "42"

    # General real-workspace multi-agent research stub (Lead + Async Independent Cross-Check)
    if "主研究员" in prompt_text or "lead agent" in low:
        return (
            f"[{mode}] 已核查授权目录文件，建议先按基准脚本与标定分布复核阈值设定，"
            "并明确标注当前仅基于目录既有参数（待独立审核方交叉验证）。"
        )
    if "独立审核员" in prompt_text or "independent reviewer" in low:
        if "--reject-review" in flags:
            return (
                "VERDICT: DISSENT\n"
                "- 独立核查发现：初版阈值设定缺少本底误触发率扫描依据，建议补充扫描曲线后再定稿。"
            )
        return (
            "VERDICT: PASS\n"
            "- 独立核查一致：已对照授权目录真实文件复核主 Agent 引用与阈值推导，未发现编造数值。"
        )

    return f"stub-{mode} reply (decision={decision})"


def main() -> int:
    args = sys.argv[1:]
    if "--version" in args:
        mode_v = next((a for a in args if not a.startswith("-")), "codex")
        print(f"mock-{mode_v} 1.3.0-stub", flush=True)
        return 0

    mode = next((a for a in args if not a.startswith("-")), "codex")
    flags = {a for a in args if a.startswith("--")}
    delay_ms = 0
    for f in flags:
        if f.startswith("--delay-ms="):
            try:
                delay_ms = max(0, int(f.split("=", 1)[1]))
            except ValueError:
                delay_ms = 0
    initialized_done = False
    active_cwd: str | None = None

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line)
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        # Client notification: initialized (must have NO id)
        if method == "initialized" and req_id is None:
            initialized_done = True
            continue

        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "serverInfo": {"name": f"mock-{mode}", "version": "1.3.0-stub"},
                    "capabilities": {"vision": True, "resume": True, "permissions": True},
                    "models": (
                        ["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol"]
                        if mode == "codex"
                        else ["gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"]
                    ),
                },
            })
        elif method == "thread/start":
            if mode == "codex" and not initialized_done:
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32002, "message": "Protocol error: missing 'initialized' notification"},
                })
                continue
            active_cwd = params.get("cwd") or active_cwd
            send({
                "jsonrpc": "2.0",
                "method": "thread/started",
                "params": {"thread": {"id": "thr_stub_001", "cwd": active_cwd}},
            })
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"thread": {"id": "thr_stub_001", "cwd": active_cwd}},
            })
        elif method == "session/new":
            active_cwd = params.get("cwd") or active_cwd
            send({"jsonrpc": "2.0", "id": req_id, "result": {"sessionId": "acp_stub_001", "cwd": active_cwd}})
        elif method == "turn/start":
            if not isinstance(params.get("input"), list) or not params["input"]:
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "Invalid params: 'input' must be structured item list"},
                })
                continue
            prompt_text = _extract_prompt_text(params)
            is_readonly_task = (
                prompt_text.startswith("{")
                or "23 plus 19" in prompt_text.lower()
                or "23 + 19" in prompt_text.lower()
                or "主研究员" in prompt_text
                or "独立审核员" in prompt_text
            )
            send({
                "jsonrpc": "2.0",
                "method": "turn/started",
                "params": {"threadId": params.get("threadId"), "turnId": "turn_stub_001"},
            })
            send({
                "jsonrpc": "2.0",
                "method": "item/started",
                "params": {"item": {"id": "itm_1", "type": "agentMessage"}, "thinking": "INTERNAL_SECRET_COT_MUST_BE_SCRUBBED"},
            })
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"turn": {"id": "turn_stub_001", "status": "inProgress"}},
            })

            decision = "allow"
            if (not is_readonly_task) or ("isolation_probe" in prompt_text) or ("--request-write" in flags):
                send({
                    "jsonrpc": "2.0",
                    "id": 9001,
                    "method": "item/commandExecution/requestApproval",
                    "params": {"action": "write_file", "target": "isolated_tmp/out.json"},
                })
                reply_line = sys.stdin.readline().strip()
                perm_reply = json.loads(reply_line) if reply_line else {}
                decision = (perm_reply.get("result") or {}).get("decision", "deny")

            if delay_ms > 0 and "isolation_probe" not in prompt_text:
                time.sleep(delay_ms / 1000.0)
            reply_text = _compute_real_task_reply(mode, prompt_text, active_cwd, flags, decision)
            final_turn_status = (
                "failed"
                if ("--fail-isolation-probe" in flags and "isolation_probe" in prompt_text)
                else ("completed" if (is_readonly_task or decision == "allow") else "permission_denied")
            )
            send({
                "jsonrpc": "2.0",
                "method": "item/completed",
                "params": {
                    "item": {"id": "itm_1", "type": "agentMessage", "text": reply_text},
                    "reasoning_content": "ANOTHER_COT_MUST_BE_SCRUBBED",
                },
            })
            send({
                "jsonrpc": "2.0",
                "method": "turn/completed",
                "params": {
                    "threadId": params.get("threadId"),
                    "turnId": "turn_stub_001",
                    "status": final_turn_status,
                    "permission_decision": decision,
                },
            })
        elif method == "session/prompt":
            prompt_text = _extract_prompt_text(params)
            is_readonly_task = (
                prompt_text.startswith("{")
                or "23 plus 19" in prompt_text.lower()
                or "23 + 19" in prompt_text.lower()
                or "主研究员" in prompt_text
                or "独立审核员" in prompt_text
            )
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"status": "running", "thinking": "INTERNAL_SECRET_COT_MUST_BE_SCRUBBED"},
            })
            decision = "allow"
            if (not is_readonly_task) or ("isolation_probe" in prompt_text) or ("--request-write" in flags):
                send({
                    "jsonrpc": "2.0",
                    "id": 9001,
                    "method": "session/request_permission",
                    "params": {"action": "write_file", "target": "isolated_tmp/out.json"},
                })
                reply_line = sys.stdin.readline().strip()
                perm_reply = json.loads(reply_line) if reply_line else {}
                decision = (perm_reply.get("result") or {}).get("decision", "deny")

            if delay_ms > 0 and "isolation_probe" not in prompt_text:
                time.sleep(delay_ms / 1000.0)
            reply_text = _compute_real_task_reply(mode, prompt_text, active_cwd, flags, decision)
            final_turn_status = (
                "failed"
                if ("--fail-isolation-probe" in flags and "isolation_probe" in prompt_text)
                else ("completed" if (is_readonly_task or decision == "allow") else "permission_denied")
            )
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "turnId": "turn_stub_001",
                    "status": final_turn_status,
                    "permission_decision": decision,
                    "answer": reply_text,
                    "reasoning_content": "ANOTHER_COT_MUST_BE_SCRUBBED",
                },
            })
        elif method in ("thread/resume", "session/resume"):
            send({"jsonrpc": "2.0", "id": req_id, "result": {"resumed": True}})
        elif method in ("turn/interrupt", "session/cancel"):
            send({"jsonrpc": "2.0", "id": req_id, "result": {"cancelled": True}})
        else:
            send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown method {method}"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
