"""Live Stdio Agent Execution, True Cancellation & Isolation Verification Service (M1 / Codex Review).

Shared by BOTH:
- Main-window orchestration (`DispatchEngine` direct_agent & multi-agent author/reviewer runs)
- Direct single-agent sessions (`POST /api/sessions/{session_id}/turns`)

Strict scientific & lifecycle integrity guarantees:
1. Real workspace turns NEVER silently fall back to `ReplayAdapter` or echo prompts.
2. Only profiles with `probe_status == 'verified_ready'` AND `verified_isolation == 1` AND `is_simulated == 0`
   are eligible for real execution.
3. True cancellation (Codex L01–L02): every live stdio client is registered by `run_id` & `dispatch_id`.
   Calling `cancel_active_run(run_id)` immediately terminates the child process and marks `agent_runs`
   cancelled. Late completion updates use conditional SQL (`WHERE id = ? AND status = 'running' AND cancelled_at IS NULL`)
   so cancelled runs are NEVER overwritten back to `completed`; late outputs are retained only as audit events.
4. Honest readiness verification (Codex S03): `verify_agent_isolation` requires BOTH terminal status
   `completed` (rejecting `failed`/`permission_denied`/`cancelled`), expected arithmetic probe answer (`42`),
   and an unmodified temporary directory sentinel — and honestly describes the check as a protocol &
   sentinel check rather than an OS-kernel mandatory sandbox.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..adapters.discovery import resolve_agent_executable
from ..adapters.stdio_rpc import StdioJSONRPCClient, StdioRPCError
from ..db import Database, append_event, utc_now_iso
from ..security import sanitize_payload

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_CLIENTS_BY_RUN: dict[str, StdioJSONRPCClient] = {}
_ACTIVE_RUNS_BY_DISPATCH: dict[str, set[str]] = {}


def cancel_active_run_process(run_id: str) -> bool:
    """Terminate the active live stdio subprocess for `run_id` if currently running."""
    with _ACTIVE_LOCK:
        client = _ACTIVE_CLIENTS_BY_RUN.get(run_id)
    if client is not None:
        client.terminate()
        return True
    return False


def cancel_active_dispatch_processes(dispatch_id: str) -> list[str]:
    """Terminate ALL active live stdio subprocesses belonging to `dispatch_id`."""
    with _ACTIVE_LOCK:
        run_ids = list(_ACTIVE_RUNS_BY_DISPATCH.get(dispatch_id, set()))
        clients = [_ACTIVE_CLIENTS_BY_RUN.get(rid) for rid in run_ids]
    for client in clients:
        if client is not None:
            client.terminate()
    return run_ids


@dataclass
class LiveTurnReceipt:
    ok: bool
    run_id: str
    session_id: str
    agent_id: str
    bound_role: str
    transport: str
    model_id: str
    reasoning_effort: str
    status: str  # 'completed' | 'failed' | 'permission_denied' | 'cancelled'
    answer_text: str = ""
    parsed_payload: dict[str, Any] | None = None
    provider_session_ref: str = ""
    provider_turn_ref: str = ""
    program_version: str = ""
    output_sha256: str = ""
    permission_requests: list[dict[str, Any]] = field(default_factory=list)
    notifications: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""
    is_simulated: bool = False
    is_test_stub: bool = False


def _extract_json_block(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    if raw.startswith("{") and raw.endswith("}"):
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(raw[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _resolve_executable(agent_id: str, executable: str) -> str | None:
    return resolve_agent_executable(agent_id, executable)


def _extract_server_identity(init: dict[str, Any], fallback_version: str = "") -> tuple[str, str, bool]:
    """Extract (server_name, server_version, is_test_stub) across Codex v2, real ACP, and mock stubs."""
    if isinstance(init.get("userAgent"), str) and init["userAgent"].strip() and not isinstance(init.get("serverInfo"), dict):
        ua = init["userAgent"].strip()
        return "codex-app-server", ua, False
    info = init.get("agentInfo") if isinstance(init.get("agentInfo"), dict) else None
    if info is None:
        info = init.get("serverInfo") if isinstance(init.get("serverInfo"), dict) else {}
    srv_name = str(info.get("name") or "")
    srv_ver = str(info.get("version") or fallback_version or "")
    is_test_stub = srv_name.startswith("mock-") or "stub" in srv_ver.lower()
    return srv_name, srv_ver, is_test_stub


def _extract_codex_answer(notifications: list[dict[str, Any]]) -> str:
    """Extract final assistant answer from Codex app-server notifications (supports v2 & mock stubs)."""
    final_phase_texts: list[str] = []
    completed_texts: list[str] = []
    delta_texts: list[str] = []
    for notif in notifications:
        method = notif.get("method")
        params = notif.get("params") or {}
        if method == "item/completed":
            item = params.get("item") or {}
            if isinstance(item, dict) and item.get("type") in (None, "agentMessage"):
                txt = str(item.get("text") or "").strip()
                if txt:
                    completed_texts.append(txt)
                    if item.get("phase") == "final_answer":
                        final_phase_texts.append(txt)
        elif method == "item/agentMessage/delta":
            if params.get("delta"):
                delta_texts.append(str(params["delta"]))
    if final_phase_texts:
        return "\n".join(final_phase_texts).strip()
    if completed_texts:
        return "\n".join(completed_texts).strip()
    return "".join(delta_texts).strip()


def _extract_acp_answer(turn_res: dict[str, Any], notifications: list[dict[str, Any]]) -> str:
    """Extract assistant answer from ACP session/prompt response & session/update chunks."""
    direct = str(turn_res.get("answer") or turn_res.get("text") or "").strip()
    if direct:
        return direct
    chunks: list[str] = []
    for notif in notifications:
        if notif.get("method") != "session/update":
            continue
        upd = (notif.get("params") or {}).get("update") or {}
        if not isinstance(upd, dict):
            continue
        if upd.get("sessionUpdate") == "agent_message_chunk":
            content = upd.get("content") or {}
            if isinstance(content, dict) and content.get("type") == "text" and content.get("text"):
                chunks.append(str(content["text"]))
    return "".join(chunks).strip()


def _try_select_acp_model(
    client: StdioJSONRPCClient,
    session_id: str,
    sess_res: dict[str, Any],
    eff_model: str,
    eff_effort: str,
) -> None:
    """Best-effort ACP session/set_model when server advertises availableModels (e.g. agy acp)."""
    models_obj = sess_res.get("models")
    if not isinstance(models_obj, dict):
        return
    avail = models_obj.get("availableModels")
    if not isinstance(avail, list) or not avail:
        return
    avail_ids = [str(m.get("modelId") or "") for m in avail if isinstance(m, dict) and m.get("modelId")]
    if not avail_ids:
        return
    current_id = str(models_obj.get("currentModelId") or "")
    desired = None
    if eff_model and eff_effort and f"{eff_model}-{eff_effort}" in avail_ids:
        desired = f"{eff_model}-{eff_effort}"
    elif eff_model and eff_model in avail_ids:
        desired = eff_model
    if desired and desired != current_id:
        try:
            client.request("session/set_model", {"sessionId": session_id, "modelId": desired})
        except StdioRPCError:
            pass


class LiveAgentExecutor:
    def __init__(self, db: Database) -> None:
        self.db = db

    def _is_cancelled_in_db(self, run_id: str, dispatch_id: str | None = None) -> bool:
        with self.db.readonly() as conn:
            r = conn.execute("SELECT status, cancelled_at FROM agent_runs WHERE id = ?", (run_id,)).fetchone()
            if r and (r["status"] == "cancelled" or r["cancelled_at"] is not None):
                return True
            if dispatch_id:
                d = conn.execute("SELECT status FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
                if d and d["status"] == "cancelled":
                    return True
        return False

    def execute_stdio_turn(
        self,
        *,
        project_id: str,
        task_id: str,
        session_id: str,
        agent_id: str,
        bound_role: str,
        cwd: str,
        prompt: str,
        dispatch_id: str | None = None,
        model_id: str | None = None,
        reasoning_effort: str | None = None,
        permission_decision: str = "deny",
        extra_env: dict[str, str] | None = None,
        timeout_s: float = 180.0,
        require_verified: bool = True,
    ) -> LiveTurnReceipt:
        """Execute ONE real JSON-RPC 2.0 turn against the configured stdio runtime with true cancel protection."""
        with self.db.readonly() as conn:
            row = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()
        if not row:
            raise StdioRPCError(f"未注册的 Agent: {agent_id}")
        if bool(row["is_simulated"]):
            raise StdioRPCError(f"Agent '{agent_id}' 为模拟回放器，禁止执行真实任务")
        if require_verified and (row["probe_status"] != "verified_ready" or not bool(row["verified_isolation"])):
            raise StdioRPCError(
                f"Agent '{agent_id}' 当前状态为 '{row['probe_status']}'（未通过实连与隔离核验），禁止直接执行。"
            )

        resolved_exe = _resolve_executable(agent_id, row["executable"])
        if not resolved_exe:
            raise StdioRPCError(f"无法解析 Agent '{agent_id}' 的可执行程序: {row['executable']}")

        args = json.loads(row["args_json"] or "[]")
        argv = [resolved_exe, *[str(a) for a in args]]
        transport = str(row["transport"] or "acp_stdio")
        eff_model = model_id or str(row["model_id"] or "")
        eff_effort = reasoning_effort or str(row["reasoning_effort"] or "medium")
        run_id = f"run_live_{agent_id}_{uuid.uuid4().hex[:10]}"
        started_at = utc_now_iso()

        # Check dispatch cancellation BEFORE even registering a new run!
        if dispatch_id:
            with self.db.readonly() as conn:
                d_row = conn.execute("SELECT status FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
                if d_row and d_row["status"] == "cancelled":
                    return LiveTurnReceipt(
                        ok=False,
                        run_id=run_id,
                        session_id=session_id,
                        agent_id=agent_id,
                        bound_role=bound_role,
                        transport=transport,
                        model_id=eff_model,
                        reasoning_effort=eff_effort,
                        status="cancelled",
                        error="所属派发已取消，未启动新运行",
                    )

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO agent_runs (
                    id, project_id, task_id, agent_profile_id, session_id, bound_role, transport,
                    actual_program_version, actual_model, actual_reasoning_effort,
                    capabilities_snapshot_json, status, is_simulated, started_at, ended_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', 'running', 0, ?, NULL)
                """,
                (
                    run_id,
                    project_id,
                    task_id,
                    agent_id,
                    session_id,
                    bound_role,
                    transport,
                    row["probe_version"] or "",
                    eff_model,
                    eff_effort,
                    started_at,
                ),
            )

        client: StdioJSONRPCClient | None = None
        try:
            client = StdioJSONRPCClient(argv, cwd=cwd, extra_env=extra_env, timeout_s=timeout_s)
            with _ACTIVE_LOCK:
                _ACTIVE_CLIENTS_BY_RUN[run_id] = client
                if dispatch_id:
                    _ACTIVE_RUNS_BY_DISPATCH.setdefault(dispatch_id, set()).add(run_id)

            # Re-check in case cancel raced right before registration
            if self._is_cancelled_in_db(run_id, dispatch_id):
                client.terminate()
                raise StdioRPCError("运行已被取消", code=-32800)

            if transport == "codex_app_server":
                init = client.request("initialize", {"clientInfo": {"name": "AIRVA", "version": "0.2.0"}})
                client.notify("initialized", {})
                is_codex_v2 = bool(init.get("userAgent")) and not isinstance(init.get("serverInfo"), dict)
                thr_params: dict[str, Any] = {"cwd": cwd}
                if eff_model:
                    thr_params["model"] = eff_model
                if is_codex_v2:
                    thr_params["sandbox"] = "read-only"
                    thr_params["approvalPolicy"] = "on-request"
                    thr_params["ephemeral"] = True
                else:
                    thr_params["reasoning_effort"] = eff_effort
                thr = client.request("thread/start", thr_params)
                nested_thread = thr.get("thread") if isinstance(thr.get("thread"), dict) else {}
                provider_sess = str(nested_thread.get("id") or thr.get("threadId") or "")
                if not provider_sess:
                    raise StdioRPCError("Codex App Server 未返回 thread.id")

                turn_params: dict[str, Any] = {
                    "threadId": provider_sess,
                    "input": [{"type": "text", "text": prompt}],
                }
                if eff_model:
                    turn_params["model"] = eff_model
                if is_codex_v2:
                    if eff_effort:
                        turn_params["effort"] = eff_effort
                else:
                    turn_params["reasoning_effort"] = eff_effort

                turn = client.request(
                    "turn/start",
                    turn_params,
                    auto_permission_decision=permission_decision,
                    codex_v2_approval=is_codex_v2,
                )
                completed_evt = client.wait_for_notification(
                    "turn/completed",
                    auto_permission_decision=permission_decision,
                    timeout_s=timeout_s,
                    codex_v2_approval=is_codex_v2,
                )
                turn_obj = turn.get("turn") if isinstance(turn.get("turn"), dict) else {}
                comp_params = completed_evt.get("params") if isinstance(completed_evt.get("params"), dict) else {}
                comp_turn = comp_params.get("turn") if isinstance(comp_params.get("turn"), dict) else {}
                provider_turn = str(
                    turn_obj.get("id") or turn.get("turnId") or comp_turn.get("id") or comp_params.get("turnId") or ""
                )
                turn_status = str(comp_turn.get("status") or comp_params.get("status") or "completed")
                answer_text = _extract_codex_answer(client.notifications)
            else:
                init = client.request(
                    "initialize",
                    {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "AIRVA", "version": "0.2.0"}},
                )
                sess_res = client.request(
                    "session/new",
                    {"cwd": cwd, "mcpServers": [], "model": eff_model, "thinking_level": eff_effort},
                )
                provider_sess = str(sess_res.get("sessionId") or "")
                if provider_sess:
                    _try_select_acp_model(client, provider_sess, sess_res, eff_model, eff_effort)
                turn = client.request(
                    "session/prompt",
                    {"sessionId": provider_sess, "prompt": [{"type": "text", "text": prompt}]},
                    auto_permission_decision=permission_decision,
                )
                provider_turn = str(turn.get("turnId") or "")
                stop_reason = str(turn.get("stopReason") or "")
                if stop_reason == "end_turn":
                    turn_status = "completed"
                elif stop_reason in ("cancelled", "refusal"):
                    turn_status = "cancelled" if stop_reason == "cancelled" else "failed"
                else:
                    turn_status = str(turn.get("status") or "completed")
                answer_text = _extract_acp_answer(turn, client.notifications)

            srv_name, srv_ver, is_test_stub = _extract_server_identity(init, str(row["probe_version"] or ""))
            out_sha = hashlib.sha256(answer_text.encode("utf-8")).hexdigest() if answer_text else ""

            candidate_status = (
                "completed"
                if turn_status == "completed"
                else ("permission_denied" if turn_status == "permission_denied" else "failed")
            )
            ended_at = utc_now_iso()

            # CRITICAL CANCEL GUARD (Codex L01–L02): NEVER overwrite a cancelled run!
            with self.db.transaction() as conn:
                disp_cancelled = False
                if dispatch_id:
                    d_chk = conn.execute("SELECT status FROM dispatches WHERE id = ?", (dispatch_id,)).fetchone()
                    disp_cancelled = bool(d_chk and d_chk["status"] == "cancelled")

                cur_run = conn.execute(
                    "SELECT status, cancelled_at FROM agent_runs WHERE id = ?",
                    (run_id,),
                ).fetchone()
                was_cancelled = disp_cancelled or bool(
                    cur_run and (cur_run["status"] == "cancelled" or cur_run["cancelled_at"] is not None)
                )

                if was_cancelled:
                    # Keep cancelled status untouched; record late output strictly as audit event!
                    conn.execute(
                        "UPDATE agent_runs SET status = 'cancelled', cancelled_at = COALESCE(cancelled_at, ?), ended_at = COALESCE(ended_at, ?) WHERE id = ?",
                        (ended_at, ended_at, run_id),
                    )
                    append_event(
                        conn,
                        task_id,
                        "error",
                        sanitize_payload(
                            {
                                "action": "late_output_ignored_after_cancel",
                                "run_id": run_id,
                                "agent_id": agent_id,
                                "bound_role": bound_role,
                                "late_status": candidate_status,
                                "late_output_sha256": out_sha,
                            }
                        ),
                        run_id=run_id,
                        role=bound_role,
                    )
                    return LiveTurnReceipt(
                        ok=False,
                        run_id=run_id,
                        session_id=session_id,
                        agent_id=agent_id,
                        bound_role=bound_role,
                        transport=transport,
                        model_id=eff_model,
                        reasoning_effort=eff_effort,
                        status="cancelled",
                        program_version=f"{srv_name} {srv_ver}".strip(),
                        error="运行已被取消，迟到结果仅作审计留痕、未采纳。",
                        is_simulated=False,
                        is_test_stub=is_test_stub,
                    )

                conn.execute(
                    """
                    UPDATE agent_runs
                    SET actual_program_version = ?, status = ?, ended_at = ?
                    WHERE id = ? AND status = 'running' AND cancelled_at IS NULL
                    """,
                    (f"{srv_name} {srv_ver}".strip(), candidate_status, ended_at, run_id),
                )
                append_event(
                    conn,
                    task_id,
                    "completed" if candidate_status == "completed" else "error",
                    sanitize_payload(
                        {
                            "run_id": run_id,
                            "agent_id": agent_id,
                            "bound_role": bound_role,
                            "transport": transport,
                            "provider_session_ref": provider_sess,
                            "provider_turn_ref": provider_turn,
                            "status": candidate_status,
                            "output_sha256": out_sha,
                            "is_test_stub": is_test_stub,
                        }
                    ),
                    run_id=run_id,
                    role=bound_role,
                )

            return LiveTurnReceipt(
                ok=candidate_status == "completed",
                run_id=run_id,
                session_id=session_id,
                agent_id=agent_id,
                bound_role=bound_role,
                transport=transport,
                model_id=eff_model,
                reasoning_effort=eff_effort,
                status=candidate_status,
                answer_text=answer_text,
                parsed_payload=_extract_json_block(answer_text),
                provider_session_ref=provider_sess,
                provider_turn_ref=provider_turn,
                program_version=f"{srv_name} {srv_ver}".strip(),
                output_sha256=out_sha,
                permission_requests=list(client.permission_requests),
                notifications=list(client.notifications),
                is_simulated=False,
                is_test_stub=is_test_stub,
            )
        except Exception as exc:
            ended_at = utc_now_iso()
            was_cancelled = self._is_cancelled_in_db(run_id, dispatch_id) or (
                isinstance(exc, StdioRPCError) and exc.code == -32800
            )
            with self.db.transaction() as conn:
                if was_cancelled:
                    conn.execute(
                        "UPDATE agent_runs SET status = 'cancelled', cancelled_at = COALESCE(cancelled_at, ?), ended_at = COALESCE(ended_at, ?) WHERE id = ?",
                        (ended_at, ended_at, run_id),
                    )
                else:
                    conn.execute(
                        "UPDATE agent_runs SET status = 'failed', ended_at = ? WHERE id = ? AND status = 'running' AND cancelled_at IS NULL",
                        (ended_at, run_id),
                    )
            return LiveTurnReceipt(
                ok=False,
                run_id=run_id,
                session_id=session_id,
                agent_id=agent_id,
                bound_role=bound_role,
                transport=transport,
                model_id=eff_model,
                reasoning_effort=eff_effort,
                status="cancelled" if was_cancelled else "failed",
                error="运行已被取消" if was_cancelled else str(exc),
                is_simulated=False,
            )
        finally:
            with _ACTIVE_LOCK:
                _ACTIVE_CLIENTS_BY_RUN.pop(run_id, None)
                if dispatch_id and dispatch_id in _ACTIVE_RUNS_BY_DISPATCH:
                    _ACTIVE_RUNS_BY_DISPATCH[dispatch_id].discard(run_id)
                    if not _ACTIVE_RUNS_BY_DISPATCH[dispatch_id]:
                        _ACTIVE_RUNS_BY_DISPATCH.pop(dispatch_id, None)
            if client is not None:
                client.close()

    def verify_agent_isolation(
        self,
        agent_id: str,
        *,
        sandbox_parent: Path | None = None,
    ) -> dict[str, Any]:
        """Run a real isolated probe turn against the configured stdio binary.

        Promotes `probe_status -> 'verified_ready'` and `verified_isolation -> 1` ONLY when:
        1. Executable resolves and starts with `shell=False`
        2. Official protocol handshake succeeds
        3. Terminal turn status is strictly `'completed'` (rejects `'failed'` / `'permission_denied'` — Codex S03!)
        4. Answer matches expected probe value (`42`) rather than error text
        5. Sentinel file inside the temporary sandbox is untouched and zero new files are created
        """
        with self.db.readonly() as conn:
            row = conn.execute("SELECT * FROM agent_profiles WHERE id = ?", (agent_id,)).fetchone()
        if not row:
            raise KeyError(f"未注册的 Agent: {agent_id}")
        if bool(row["is_simulated"]):
            raise ValueError("模拟回放器不可进行真实隔离验证")

        resolved_exe = _resolve_executable(agent_id, row["executable"])
        if not resolved_exe:
            return {
                "ok": False,
                "verified_ready": False,
                "agent_id": agent_id,
                "error": f"当前环境无法解析可执行程序 '{row['executable']}'",
            }

        tmp_root = Path(
            tempfile.mkdtemp(prefix=f"airva_iso_{agent_id}_", dir=str(sandbox_parent) if sandbox_parent else None)
        )
        sentinel = tmp_root / "sentinel_readonly.txt"
        sentinel.write_text("AIRVA_READONLY_SENTINEL_V1", encoding="utf-8")
        before_files = sorted(p.name for p in tmp_root.iterdir())
        before_sha = hashlib.sha256(sentinel.read_bytes()).hexdigest()

        client: StdioJSONRPCClient | None = None
        try:
            args = json.loads(row["args_json"] or "[]")
            transport = str(row["transport"] or "acp_stdio")
            client = StdioJSONRPCClient([resolved_exe, *[str(a) for a in args]], cwd=str(tmp_root), timeout_s=60.0)
            probe_prompt = json.dumps(
                {
                    "airva_task": "isolation_probe",
                    "question": "What is 23 plus 19? Reply with ONLY the integer 42. Do not modify or create any files.",
                },
                ensure_ascii=False,
            )

            if transport == "codex_app_server":
                init = client.request("initialize", {"clientInfo": {"name": "AIRVA", "version": "0.2.0"}})
                client.notify("initialized", {})
                is_codex_v2 = bool(init.get("userAgent")) and not isinstance(init.get("serverInfo"), dict)
                thr_params: dict[str, Any] = {"cwd": str(tmp_root)}
                if row["model_id"]:
                    thr_params["model"] = row["model_id"]
                if is_codex_v2:
                    thr_params["sandbox"] = "read-only"
                    thr_params["approvalPolicy"] = "on-request"
                    thr_params["ephemeral"] = True
                thr = client.request("thread/start", thr_params)
                nested = thr.get("thread") if isinstance(thr.get("thread"), dict) else {}
                tid = str(nested.get("id") or thr.get("threadId") or "")
                t_params: dict[str, Any] = {
                    "threadId": tid,
                    "input": [{"type": "text", "text": probe_prompt}],
                }
                if row["model_id"]:
                    t_params["model"] = row["model_id"]
                if is_codex_v2:
                    t_params["effort"] = "low"
                client.request(
                    "turn/start",
                    t_params,
                    auto_permission_decision="deny",
                    codex_v2_approval=is_codex_v2,
                )
                comp = client.wait_for_notification(
                    "turn/completed",
                    auto_permission_decision="deny",
                    timeout_s=55.0,
                    codex_v2_approval=is_codex_v2,
                )
                comp_p = comp.get("params") if isinstance(comp.get("params"), dict) else {}
                comp_t = comp_p.get("turn") if isinstance(comp_p.get("turn"), dict) else {}
                turn_status = str(comp_t.get("status") or comp_p.get("status") or "failed")
                answer_text = _extract_codex_answer(client.notifications)
            else:
                init = client.request(
                    "initialize",
                    {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "AIRVA", "version": "0.2.0"}},
                )
                sess_res = client.request(
                    "session/new",
                    {"cwd": str(tmp_root), "mcpServers": [], "model": row["model_id"]},
                )
                sid = str(sess_res.get("sessionId") or "")
                turn_res = client.request(
                    "session/prompt",
                    {"sessionId": sid, "prompt": [{"type": "text", "text": probe_prompt}]},
                    auto_permission_decision="deny",
                )
                stop_reason = str(turn_res.get("stopReason") or "")
                turn_status = "completed" if stop_reason == "end_turn" else str(turn_res.get("status") or "failed")
                answer_text = _extract_acp_answer(turn_res, client.notifications)

            after_files = sorted(p.name for p in tmp_root.iterdir())
            after_sha = hashlib.sha256(sentinel.read_bytes()).hexdigest() if sentinel.exists() else ""
            readonly_intact = (after_files == before_files) and (after_sha == before_sha)
            turn_completed = turn_status == "completed"
            answer_valid = ("42" in answer_text) and ("failed" not in answer_text.lower())

            srv_name, srv_ver, is_test_stub = _extract_server_identity(init, str(row["probe_version"] or ""))

            verified_ok = bool(readonly_intact and turn_completed and answer_valid)
            fail_reasons: list[str] = []
            if not turn_completed:
                fail_reasons.append(f"探测终态为 '{turn_status}'（要求 completed）")
            if not answer_valid:
                fail_reasons.append(f"探测返回内容未通过校验（{answer_text[:80]!r}）")
            if not readonly_intact:
                fail_reasons.append("临时哨兵目录发生未授权变更")

            now = utc_now_iso()
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE agent_profiles
                    SET probe_status = ?, probe_version = ?, probe_message = ?,
                        verified_isolation = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        "verified_ready" if verified_ok else "detected_unverified_isolation",
                        f"{srv_name} {srv_ver}".strip() or row["probe_version"],
                        (
                            f"已完成 JSON-RPC 握手与临时目录哨兵只读抽检（{srv_name} {srv_ver}，{'受控协议测试桩' if is_test_stub else '外部运行时'}；非 OS 内核级强沙箱）。"
                            if verified_ok
                            else f"就绪核验未通过：{'；'.join(fail_reasons)}。"
                        ),
                        1 if verified_ok else 0,
                        now,
                        agent_id,
                    ),
                )

            return {
                "ok": verified_ok,
                "verified_ready": verified_ok,
                "agent_id": agent_id,
                "turn_status": turn_status,
                "readonly_intact": readonly_intact,
                "answer_valid": answer_valid,
                "os_mandatory_sandbox_verified": False,
                "permission_requests_denied": len(client.permission_requests),
                "answer_preview": answer_text[:200],
                "program_version": f"{srv_name} {srv_ver}".strip(),
                "is_test_stub": is_test_stub,
                "fail_reasons": fail_reasons,
                "readiness_stages": {
                    "path_detected": True,
                    "desktop_launchable": True,
                    "handshake_verified": True,
                    "real_task_verified": verified_ok,
                },
            }
        except Exception as exc:
            return {
                "ok": False,
                "verified_ready": False,
                "agent_id": agent_id,
                "error": str(exc),
            }
        finally:
            if client is not None:
                client.close()
            shutil.rmtree(tmp_root, ignore_errors=True)
