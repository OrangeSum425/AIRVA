"""SQLite persistence layer — single authoritative state store.

All domain mutations and Event inserts commit atomically inside the same SQLite transaction.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import AUDIT_RULES_VERSION
from .security import sanitize_payload


VALID_EVENT_TYPES = frozenset(
    {
        "progress",
        "tool",
        "permission",
        "artifact",
        "answer",
        "finding",
        "check",
        "vote",
        "error",
        "completed",
    }
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    research_question TEXT NOT NULL,
    authorized_root TEXT NOT NULL,
    delivery_scope TEXT NOT NULL,
    participants_json TEXT NOT NULL,
    checklist_template_json TEXT NOT NULL,
    budget_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    title TEXT NOT NULL,
    research_question TEXT NOT NULL,
    delivery_scope TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'REVIEW',
    max_review_rounds INTEGER NOT NULL DEFAULT 6,
    current_review_round INTEGER NOT NULL DEFAULT 1,
    confirmation_round INTEGER NOT NULL DEFAULT 0,
    required_roles_json TEXT NOT NULL,
    extra_reviewer_required INTEGER NOT NULL DEFAULT 0,
    review_snapshot_id TEXT NOT NULL DEFAULT '',
    figure_approved INTEGER NOT NULL DEFAULT 0,
    numeric_approved INTEGER NOT NULL DEFAULT 0,
    ppt_updated INTEGER NOT NULL DEFAULT 0,
    budget_json TEXT NOT NULL,
    pause_reason TEXT,
    escalation_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_profiles (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    transport TEXT NOT NULL,
    role_default TEXT NOT NULL,
    executable TEXT NOT NULL DEFAULT '',
    args_json TEXT NOT NULL DEFAULT '[]',
    runtime_cwd TEXT,
    config_source TEXT NOT NULL DEFAULT 'template',
    model_id TEXT NOT NULL DEFAULT '',
    available_models_json TEXT NOT NULL DEFAULT '[]',
    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
    supported_efforts_json TEXT NOT NULL DEFAULT '["low","medium","high"]',
    protocol_capabilities_json TEXT NOT NULL DEFAULT '{}',
    model_capabilities_json TEXT NOT NULL DEFAULT '{}',
    verified_isolation INTEGER NOT NULL DEFAULT 0,
    probe_status TEXT NOT NULL DEFAULT 'unprobed',
    probe_version TEXT,
    probe_message TEXT NOT NULL DEFAULT '',
    outbound_policy_json TEXT NOT NULL DEFAULT '{}',
    is_simulated INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_runs (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    agent_profile_id TEXT NOT NULL REFERENCES agent_profiles(id),
    session_id TEXT NOT NULL,
    bound_role TEXT NOT NULL,
    transport TEXT NOT NULL,
    actual_program_version TEXT,
    actual_model TEXT,
    actual_reasoning_effort TEXT,
    capabilities_snapshot_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active',
    is_simulated INTEGER NOT NULL DEFAULT 1,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    cancelled_at TEXT
);

CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    group_name TEXT NOT NULL,
    code TEXT NOT NULL,
    title TEXT NOT NULL,
    material_type TEXT NOT NULL,
    scene_id TEXT NOT NULL,
    display_order INTEGER NOT NULL DEFAULT 0,
    current_revision_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS revisions (
    id TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    version_number INTEGER NOT NULL,
    content_sha256 TEXT NOT NULL,
    media_type TEXT NOT NULL DEFAULT 'image/png',
    relative_ref TEXT NOT NULL,
    snapshot_key TEXT,
    snapshot_available INTEGER NOT NULL DEFAULT 1,
    missing_reason TEXT,
    generator_entry TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    input_versions_json TEXT NOT NULL DEFAULT '{}',
    selection_config_json TEXT NOT NULL DEFAULT '{}',
    is_synthetic INTEGER NOT NULL DEFAULT 1,
    impact_summary TEXT NOT NULL DEFAULT '',
    created_by_role TEXT NOT NULL DEFAULT 'author',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    revision_id TEXT NOT NULL REFERENCES revisions(id),
    version_number INTEGER NOT NULL DEFAULT 1,
    statement TEXT NOT NULL,
    plain_language_guide TEXT NOT NULL DEFAULT '',
    quantity TEXT NOT NULL DEFAULT '',
    unit TEXT NOT NULL DEFAULT '',
    variables_json TEXT NOT NULL DEFAULT '[]',
    formula_tex TEXT NOT NULL DEFAULT '',
    sample_scope TEXT NOT NULL DEFAULT '',
    error_sources_json TEXT NOT NULL DEFAULT '[]',
    limitations_json TEXT NOT NULL DEFAULT '[]',
    verified_scope_json TEXT NOT NULL DEFAULT '[]',
    unverified_gaps_json TEXT NOT NULL DEFAULT '[]',
    data_rows_json TEXT NOT NULL DEFAULT '[]',
    inputs_json TEXT NOT NULL DEFAULT '{}',
    reported_json TEXT NOT NULL DEFAULT '{}',
    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence_items (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    revision_id TEXT NOT NULL REFERENCES revisions(id),
    evidence_key TEXT NOT NULL,
    version_label TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'json_table',
    content_sha256 TEXT NOT NULL,
    manifest_ref TEXT NOT NULL,
    json_pointer TEXT NOT NULL DEFAULT '',
    code_ref TEXT NOT NULL DEFAULT '',
    selection_criteria TEXT NOT NULL DEFAULT '',
    error_definition TEXT NOT NULL DEFAULT '',
    missing_reason TEXT,
    checksum_status TEXT NOT NULL DEFAULT 'pending',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS anchors (
    id TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    revision_id TEXT NOT NULL REFERENCES revisions(id),
    object_id TEXT NOT NULL,
    label TEXT NOT NULL,
    anchor_type TEXT NOT NULL,
    geometry_json TEXT NOT NULL DEFAULT '{}',
    claim_id TEXT,
    cross_artifact_map_json TEXT NOT NULL DEFAULT '{}',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS findings (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    target_revision_id TEXT NOT NULL REFERENCES revisions(id),
    anchor_id TEXT,
    anchor_snapshot_json TEXT NOT NULL DEFAULT '{}',
    raised_by_role TEXT NOT NULL,
    raised_by_run_id TEXT,
    severity TEXT NOT NULL DEFAULT 'major',
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    basis TEXT NOT NULL DEFAULT '',
    revision_requirement TEXT NOT NULL DEFAULT '',
    author_reply TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    resolved_in_revision_id TEXT,
    resolved_by_role TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checks (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    revision_id TEXT NOT NULL REFERENCES revisions(id),
    claim_id TEXT,
    review_snapshot_id TEXT NOT NULL DEFAULT '',
    checklist_item_key TEXT NOT NULL,
    checklist_label TEXT NOT NULL,
    is_mandatory INTEGER NOT NULL DEFAULT 1,
    method TEXT NOT NULL DEFAULT 'checklist',
    status TEXT NOT NULL DEFAULT 'pending_reverify',
    actor_role TEXT NOT NULL DEFAULT 'reviewer',
    run_id TEXT,
    evidence_ref TEXT NOT NULL DEFAULT '',
    independent_steps_json TEXT NOT NULL DEFAULT '[]',
    computed_value REAL,
    reported_value REAL,
    expected_value REAL,
    atol REAL,
    diff_value REAL,
    reason TEXT NOT NULL DEFAULT '',
    is_stale INTEGER NOT NULL DEFAULT 0,
    invalidated_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS votes (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    review_snapshot_id TEXT NOT NULL,
    confirmation_round INTEGER NOT NULL,
    actor_role TEXT NOT NULL,
    run_id TEXT,
    decision TEXT NOT NULL,
    basis TEXT NOT NULL DEFAULT '',
    is_human_override INTEGER NOT NULL DEFAULT 0,
    override_reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    run_id TEXT,
    role TEXT,
    target_revision_id TEXT,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    agent_profile_id TEXT NOT NULL REFERENCES agent_profiles(id),
    session_id TEXT NOT NULL,
    run_id TEXT,
    sender TEXT NOT NULL,
    artifact_id TEXT,
    revision_id TEXT,
    content TEXT NOT NULL,
    model_id TEXT,
    reasoning_effort TEXT,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    outbound_scope_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'delivered',
    is_background_late INTEGER NOT NULL DEFAULT 0,
    is_simulated INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    request_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    response_status INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ui_state (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS legacy_imports (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    source_filename TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    parsed_records_json TEXT NOT NULL,
    unparseable_segments_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_task_seq ON events(task_id, seq);
CREATE INDEX IF NOT EXISTS idx_findings_artifact_rev ON findings(artifact_id, target_revision_id);
CREATE INDEX IF NOT EXISTS idx_checks_task_artifact ON checks(task_id, artifact_id, revision_id);
CREATE INDEX IF NOT EXISTS idx_votes_task_snapshot ON votes(task_id, review_snapshot_id, confirmation_round);
CREATE INDEX IF NOT EXISTS idx_chat_agent_session ON chat_messages(task_id, agent_profile_id, created_at);
"""


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    def init_db(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(SCHEMA_SQL)
            # Safe idempotent column migrations for existing local SQLite databases
            migrations = [
                ("agent_profiles", "reasoning_effort", "TEXT NOT NULL DEFAULT 'medium'"),
                ("agent_profiles", "supported_efforts_json", "TEXT NOT NULL DEFAULT '[\"low\",\"medium\",\"high\"]'"),
                ("agent_runs", "actual_reasoning_effort", "TEXT"),
                ("chat_messages", "model_id", "TEXT"),
                ("chat_messages", "reasoning_effort", "TEXT"),
            ]
            for table, col, ddl in migrations:
                existing_cols = {
                    r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
                if col not in existing_cols:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
            conn.commit()
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def readonly(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()


def append_event(
    conn: sqlite3.Connection,
    task_id: str,
    event_type: str,
    payload: dict[str, Any],
    *,
    run_id: str | None = None,
    role: str | None = None,
    target_revision_id: str | None = None,
) -> dict[str, Any]:
    """Append a normalized, sanitized event inside an active SQLite transaction."""
    if event_type not in VALID_EVENT_TYPES:
        raise ValueError(f"Unsupported event_type: {event_type}")

    event_id = f"evt_{uuid.uuid4().hex[:12]}"
    now = utc_now_iso()
    clean_payload = sanitize_payload(payload)
    payload_str = json.dumps(clean_payload, ensure_ascii=False, sort_keys=True)

    cur = conn.execute(
        """
        INSERT INTO events (event_id, task_id, run_id, role, target_revision_id, event_type, payload_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (event_id, task_id, run_id, role, target_revision_id, event_type, payload_str, now),
    )
    seq = cur.lastrowid
    return {
        "seq": seq,
        "event_id": event_id,
        "task_id": task_id,
        "run_id": run_id,
        "role": role,
        "target_revision_id": target_revision_id,
        "event_type": event_type,
        "payload": clean_payload,
        "created_at": now,
    }


def compute_review_snapshot_id(conn: sqlite3.Connection, task_id: str) -> str:
    """Deterministically hash the complete reviewable state set (Section 4.1).

    Binds: delivery_scope, artifact current revisions & digests, claim versions,
    input/evidence digests & selection configs, audit rules version, and required roles.
    Work logs, UI state, and comment timestamps deliberately do NOT affect this hash.
    """
    task_row = conn.execute(
        "SELECT delivery_scope, required_roles_json, extra_reviewer_required FROM tasks WHERE id = ?",
        (task_id,),
    ).fetchone()
    if not task_row:
        return ""

    artifacts = conn.execute(
        "SELECT id, current_revision_id FROM artifacts WHERE task_id = ? ORDER BY id ASC",
        (task_id,),
    ).fetchall()

    artifact_fingerprints = []
    for art in artifacts:
        rev_id = art["current_revision_id"]
        rev = conn.execute(
            """
            SELECT id, content_sha256, input_versions_json, selection_config_json
            FROM revisions WHERE id = ?
            """,
            (rev_id,),
        ).fetchone()
        claim = conn.execute(
            """
            SELECT id, version_number, statement, formula_tex, inputs_json, reported_json
            FROM claims WHERE revision_id = ? ORDER BY version_number DESC LIMIT 1
            """,
            (rev_id,),
        ).fetchone()
        evidences = conn.execute(
            """
            SELECT evidence_key, version_label, content_sha256, selection_criteria
            FROM evidence_items WHERE revision_id = ? ORDER BY evidence_key ASC
            """,
            (rev_id,),
        ).fetchall()

        artifact_fingerprints.append(
            {
                "artifact_id": art["id"],
                "revision_id": rev_id,
                "content_sha256": rev["content_sha256"] if rev else "",
                "input_versions": json.loads(rev["input_versions_json"]) if rev else {},
                "selection_config": json.loads(rev["selection_config_json"]) if rev else {},
                "claim": {
                    "id": claim["id"],
                    "version": claim["version_number"],
                    "statement": claim["statement"],
                    "formula_tex": claim["formula_tex"],
                    "inputs": json.loads(claim["inputs_json"]),
                    "reported": json.loads(claim["reported_json"]),
                }
                if claim
                else None,
                "evidences": [
                    {
                        "key": e["evidence_key"],
                        "version": e["version_label"],
                        "sha256": e["content_sha256"],
                        "selection_criteria": e["selection_criteria"],
                    }
                    for e in evidences
                ],
            }
        )

    canonical = {
        "audit_rules_version": AUDIT_RULES_VERSION,
        "delivery_scope": task_row["delivery_scope"],
        "required_roles": json.loads(task_row["required_roles_json"]),
        "extra_reviewer_required": bool(task_row["extra_reviewer_required"]),
        "artifacts": artifact_fingerprints,
    }
    blob = json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(blob).hexdigest()[:16]
    return f"snap_{digest}"


def refresh_task_snapshot(conn: sqlite3.Connection, task_id: str) -> str:
    new_snap = compute_review_snapshot_id(conn, task_id)
    conn.execute(
        "UPDATE tasks SET review_snapshot_id = ?, updated_at = ? WHERE id = ?",
        (new_snap, utc_now_iso(), task_id),
    )
    return new_snap
