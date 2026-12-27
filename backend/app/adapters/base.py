"""Unified Agent Adapter Contract (Section 6.1).

Separates agent_profile_id, transport, model_id, role, and session_id.
Roles are NEVER hardcoded to vendor names.
Unknown capabilities default to False (unavailable).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class CapabilityMatrix:
    """Strictly separates protocol support, selected model availability, and verified local isolation."""

    protocol_support: dict[str, bool] = field(
        default_factory=lambda: {
            "vision": False,
            "file_refs": False,
            "session_resume": False,
            "history_replay": False,
            "cancel": False,
            "permission_requests": False,
            "model_selection": False,
            "mcp": False,
        }
    )
    model_available: dict[str, bool] = field(
        default_factory=lambda: {
            "selected_model_vision": False,
            "available_verified": False,
        }
    )
    verified_local_isolation: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_support": dict(self.protocol_support),
            "model_available": dict(self.model_available),
            "verified_local_isolation": self.verified_local_isolation,
        }


@dataclass
class AgentProfileConfig:
    id: str
    display_name: str
    transport: str
    role_default: str
    executable: str
    args: list[str]
    runtime_cwd: str | None
    config_source: str
    model_id: str
    available_models: list[str]
    reasoning_effort: str = "medium"
    outbound_policy: dict[str, Any] = field(default_factory=dict)
    is_simulated: bool = False


@dataclass
class ProbeResult:
    agent_id: str
    status: str  # 'unconfigured' | 'not_detected' | 'detected_unverified_isolation' | 'simulated' | 'error'
    available: bool
    version: str | None
    capabilities: CapabilityMatrix
    models: list[str]
    message: str
    missing_requirements: list[str] = field(default_factory=list)
    is_simulated: bool = False


@dataclass
class SessionHandle:
    session_id: str
    agent_profile_id: str
    transport: str
    role: str
    workspace: str
    model_id: str
    policy: dict[str, Any]
    reasoning_effort: str = "medium"
    active_run_id: str | None = None
    closed: bool = False


@dataclass
class NormalizedAdapterEvent:
    event_type: str  # progress|tool|permission|artifact|answer|finding|check|vote|error|completed
    run_id: str
    session_id: str
    role: str
    payload: dict[str, Any]
    is_background_late: bool = False
    is_simulated: bool = True


class AgentAdapter(ABC):
    """Exact 8-method internal adapter contract from Section 6.1."""

    adapter_id: str = ""
    transport_name: str = ""

    @abstractmethod
    def validate_config(self, profile: AgentProfileConfig) -> list[str]:
        """Return list of missing or invalid configuration items (empty if valid)."""

    @abstractmethod
    def capability_sample(self, model_id: str | None = None) -> CapabilityMatrix:
        """Return declared capability sample for this adapter and model."""

    def supported_efforts(self, model_id: str | None = None) -> list[str]:
        """Return allowed reasoning/thinking effort levels for the given model."""
        return ["low", "medium", "high"]

    def default_effort(self, model_id: str | None = None) -> str:
        efforts = self.supported_efforts(model_id)
        return "medium" if "medium" in efforts else efforts[0]

    @abstractmethod
    def probe(self, profile: AgentProfileConfig) -> ProbeResult:
        """Controlled local probe only — never auto-download, auto-login, or consume quota."""

    @abstractmethod
    def open(
        self, profile: AgentProfileConfig, workspace: str, role: str, policy: dict[str, Any]
    ) -> SessionHandle:
        """Open a session handle bound to workspace, role, and policy."""

    @abstractmethod
    def resume(self, session_handle: SessionHandle) -> SessionHandle | str:
        """Resume an existing session or return 'unsupported'."""

    @abstractmethod
    def start_turn(self, session_handle: SessionHandle, request: dict[str, Any]) -> str:
        """Start a turn on an open session; returns run_id."""

    @abstractmethod
    def events(self, session_handle: SessionHandle, after_seq: int = 0) -> list[NormalizedAdapterEvent]:
        """Return normalized events after local sequence cursor."""

    @abstractmethod
    def answer_permission(self, request_id: str, decision: str) -> dict[str, Any]:
        """Respond to a permission request (allow / deny)."""

    @abstractmethod
    def cancel(self, run_id: str) -> str:
        """Cancel an active run: returns 'cancelling' | 'stopped' | 'unknown'."""

    @abstractmethod
    def close(self, session_handle: SessionHandle) -> str:
        """Close session handle: returns 'closed' | 'unknown'."""
