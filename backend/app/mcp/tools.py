"""Optional MCP tool facade reusing the exact same ReviewEngine & audit rules (Section 7).

Exposes short, non-blocking tool calls:
- get_session_state
- submit_round
- post_audit
- log_recomputation
- vote_stop
- escalate_to_human

Enabling or disabling MCP never alters closing rules or snapshot validation.
"""

from __future__ import annotations

from typing import Any

from ..services.review_engine import ActionError, ReviewEngine


class MCPToolFacade:
    def __init__(self, engine: ReviewEngine) -> None:
        self.engine = engine

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {"name": "get_session_state", "description": "读取任务当前状态、快照、必查清单与事件游标"},
            {"name": "submit_round", "description": "作者提交候选修订版本（短调用，不阻塞等待下一轮）"},
            {"name": "post_audit", "description": "审核方追加结构化意见或确认意见解决"},
            {"name": "log_recomputation", "description": "记录基于证据的独立复算结果"},
            {"name": "vote_stop", "description": "按当前快照投递连续确认轮次投票（复用统一结案规则）"},
            {"name": "escalate_to_human", "description": "证据不足或存在分歧时升级交由人类负责人裁决"},
        ]

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        task_id = arguments.get("task_id", "task-demo-01")
        request_id = arguments.get("request_id")
        expected_snapshot_id = arguments.get("expected_snapshot_id")
        run_id = arguments.get("run_id")
        actor_role = arguments.get("actor_role")

        if tool_name == "get_session_state":
            state = self.engine.get_task_state(task_id)
            if not state:
                raise ActionError(404, f"任务不存在: {task_id}")
            return {
                "task": state["task"],
                "event_cursor": state["event_cursor"],
                "blocking_reasons": state["blocking_reasons"],
                "artifact_revisions": {
                    a["id"]: a["current_revision_id"] for a in state["artifacts"]
                },
            }

        if tool_name == "submit_round":
            return self.engine.execute_action(
                task_id,
                "submit_revision",
                arguments,
                request_id=request_id,
                expected_snapshot_id=expected_snapshot_id,
                run_id=run_id,
                actor_role_hint=actor_role or "author",
            )

        if tool_name == "post_audit":
            action = "resolve_finding" if arguments.get("finding_id") and arguments.get("resolve") else "post_finding"
            return self.engine.execute_action(
                task_id,
                action,
                arguments,
                request_id=request_id,
                expected_snapshot_id=expected_snapshot_id,
                run_id=run_id,
                actor_role_hint=actor_role or "reviewer",
            )

        if tool_name == "log_recomputation":
            return self.engine.execute_action(
                task_id,
                "run_recompute",
                arguments,
                request_id=request_id,
                expected_snapshot_id=expected_snapshot_id,
                run_id=run_id,
                actor_role_hint=actor_role or "reviewer",
            )

        if tool_name == "vote_stop":
            return self.engine.execute_action(
                task_id,
                "vote",
                arguments,
                request_id=request_id,
                expected_snapshot_id=expected_snapshot_id,
                run_id=run_id,
                actor_role_hint=actor_role,
            )

        if tool_name == "escalate_to_human":
            return self.engine.execute_action(
                task_id,
                "escalate",
                arguments,
                request_id=request_id,
                expected_snapshot_id=expected_snapshot_id,
                run_id=run_id,
                actor_role_hint=actor_role,
            )

        raise ActionError(400, f"未知的 MCP 工具: {tool_name}")
