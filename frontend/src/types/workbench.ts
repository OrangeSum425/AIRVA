export type PrimaryView =
  | 'overview'
  | 'dispatch'
  | 'results'
  | 'chat'
  | 'history'
  | 'inbox'
  | 'records'
  | 'project_settings'
  | 'settings';

export type WorkbenchTab = PrimaryView;
export type ThemePreference = 'light' | 'dark' | 'system';
export type ThemeMode = 'light' | 'dark';
export type WorkspaceMode = 'real' | 'demo';

export interface VariableDef {
  symbol: string;
  name: string;
  unit: string;
  value: string;
}

export interface DataRow {
  object_id: string;
  label: string;
  theta_deg?: number;
  distance_m?: number;
  value: number;
  uncertainty?: number | null;
  unit: string;
  n_triggers?: number;
  detail?: string;
  verified?: boolean;
}

export interface ClaimData {
  id: string;
  artifact_id: string;
  revision_id: string;
  version_number: number;
  statement: string;
  plain_language_guide: string;
  quantity: string;
  unit: string;
  variables: VariableDef[];
  formula_tex: string;
  sample_scope: string;
  error_sources: string[];
  limitations: string[];
  verified_scope: string[];
  unverified_gaps: string[];
  data_rows: DataRow[];
  inputs: Record<string, unknown>;
  reported: Record<string, unknown>;
  evidence_refs: Array<Record<string, unknown>>;
  created_at: string;
}

export interface AnchorGeometry {
  x?: number;
  y?: number;
  w?: number;
  h?: number;
}

export interface AnchorData {
  id: string;
  artifact_id: string;
  revision_id: string;
  object_id: string;
  label: string;
  anchor_type: 'whole_figure' | 'region' | 'data_point' | 'formula' | 'claim';
  geometry: AnchorGeometry;
  claim_id?: string | null;
  cross_artifact_map: Record<string, string>;
  metadata: Record<string, unknown>;
}

export interface EvidenceItem {
  id: string;
  evidence_key: string;
  version_label: string;
  kind: string;
  content_sha256: string;
  manifest_ref: string;
  json_pointer: string;
  code_ref: string;
  selection_criteria: string;
  error_definition: string;
  missing_reason?: string | null;
  checksum_status: 'pending' | 'verified' | 'failed';
  created_at: string;
}

export interface RevisionData {
  id: string;
  artifact_id: string;
  version_number: number;
  content_sha256: string;
  media_type: string;
  relative_ref: string;
  snapshot_available: boolean;
  missing_reason?: string | null;
  generator_entry: string;
  config: Record<string, unknown>;
  input_versions: Record<string, unknown>;
  selection_config: Record<string, unknown>;
  is_synthetic: boolean;
  impact_summary: string;
  created_by_role: string;
  created_at: string;
  claim: ClaimData | null;
  anchors: AnchorData[];
  evidence_items: EvidenceItem[];
}

export interface ArtifactData {
  id: string;
  task_id: string;
  group_name: string;
  code: string;
  title: string;
  material_type: 'geometry' | 'statistics' | 'ppt';
  scene_id: string;
  display_order: number;
  current_revision_id: string;
  revisions: RevisionData[];
}

export interface AnchorSnapshot {
  anchor_type: 'whole_figure' | 'region' | 'data_point' | 'formula' | 'claim';
  object_id?: string;
  label?: string;
  geometry?: AnchorGeometry;
  formula_tex?: string;
}

export interface FindingData {
  id: string;
  task_id: string;
  artifact_id: string;
  target_revision_id: string;
  anchor_id?: string | null;
  anchor_snapshot: AnchorSnapshot;
  raised_by_role: string;
  raised_by_run_id?: string | null;
  severity: 'blocking' | 'major' | 'minor' | 'question';
  title: string;
  body: string;
  basis: string;
  revision_requirement: string;
  author_reply: string;
  status: 'open' | 'addressed' | 'resolved' | 'wont_fix_escalated';
  resolved_in_revision_id?: string | null;
  resolved_by_role?: string | null;
  created_at: string;
  updated_at: string;
}

export interface CheckStep {
  step: string;
  label: string;
  detail: string;
  value?: number;
  ok: boolean;
}

export interface CheckData {
  id: string;
  task_id: string;
  artifact_id: string;
  revision_id: string;
  claim_id?: string | null;
  review_snapshot_id: string;
  checklist_item_key: string;
  checklist_label: string;
  is_mandatory: boolean;
  method: string;
  status: 'pass' | 'fail' | 'missing_evidence' | 'not_applicable' | 'pending_reverify';
  actor_role: string;
  run_id?: string | null;
  evidence_ref: string;
  independent_steps: CheckStep[];
  computed_value?: number | null;
  reported_value?: number | null;
  expected_value?: number | null;
  atol?: number | null;
  diff_value?: number | null;
  reason: string;
  is_stale: boolean;
  invalidated_reason?: string | null;
  created_at: string;
  updated_at: string;
}

export interface VoteData {
  id: string;
  task_id: string;
  review_snapshot_id: string;
  confirmation_round: number;
  actor_role: string;
  run_id?: string | null;
  decision: string;
  basis: string;
  is_human_override: boolean;
  override_reason?: string | null;
  created_at: string;
}

export interface AgentRunData {
  id: string;
  agent_profile_id: string;
  session_id: string;
  bound_role: string;
  transport: string;
  actual_program_version?: string | null;
  actual_model?: string | null;
  actual_reasoning_effort?: string | null;
  status: string;
  is_simulated: boolean;
  started_at: string;
  ended_at?: string | null;
  cancelled_at?: string | null;
}

export interface EventData {
  seq: number;
  event_id: string;
  task_id: string;
  run_id?: string | null;
  role?: string | null;
  target_revision_id?: string | null;
  event_type:
    | 'progress'
    | 'tool'
    | 'permission'
    | 'artifact'
    | 'answer'
    | 'finding'
    | 'check'
    | 'vote'
    | 'error'
    | 'completed';
  payload: Record<string, unknown>;
  created_at: string;
}

export interface LegacyImportData {
  id: string;
  source_filename: string;
  source_sha256: string;
  imported_at: string;
  parsed_records: Array<{
    timestamp: string;
    heading: string;
    line_start: number;
    line_end: number;
    entries: Array<{ line: number; text: string }>;
    historical_votes: Array<{
      raw: string;
      line: number;
      status: string;
      counted_in_current_snapshot: boolean;
    }>;
    display_only_notice?: string | null;
  }>;
  unparseable_segments: Array<{
    line_start: number;
    line_end: number;
    raw_text: string;
    reason: string;
  }>;
}

export interface TaskStateResponse {
  project: {
    id: string;
    name: string;
    research_question: string;
    delivery_scope: string;
    participants: Array<{ role: string; agent_id: string; label: string }>;
    status: string;
  } | null;
  task: {
    id: string;
    project_id: string;
    title: string;
    research_question: string;
    delivery_scope: string;
    state: string;
    max_review_rounds: number;
    current_review_round: number;
    confirmation_round: number;
    required_roles: string[];
    extra_reviewer_required: boolean;
    review_snapshot_id: string;
    signoff_tracks: {
      figure_approved: boolean;
      numeric_approved: boolean;
      ppt_updated: boolean;
    };
    budget: Record<string, unknown>;
    pause_reason?: string | null;
    escalation_reason?: string | null;
    updated_at: string;
  };
  artifacts: ArtifactData[];
  findings: FindingData[];
  checks: CheckData[];
  votes: VoteData[];
  runs: AgentRunData[];
  event_cursor: number;
  blocking_reasons: string[];
  legacy_imports: LegacyImportData[];
  mode_notice: string;
}

export interface NativeCapabilityEntry {
  status: 'verified' | 'pending_verify' | 'native_only' | 'policy_blocked' | 'unsupported';
  label?: string;
  note?: string;
}

export interface AgentProfile {
  id: string;
  display_name: string;
  transport: string;
  role_default: 'author' | 'reviewer' | 'extra_reviewer';
  executable: string;
  args: string[];
  runtime_cwd: string | null;
  config_source: string;
  model_id: string;
  available_models: string[];
  reasoning_effort: string;
  supported_efforts: string[];
  supported_efforts_by_model: Record<string, string[]>;
  capabilities: {
    protocol_supported: Record<string, boolean>;
    model_available: {
      selected_model: string;
      selected_model_vision: boolean;
      vision_models: string[];
    };
    policy_allowed: Record<string, boolean>;
    verified_local_isolation: boolean;
  };
  native_capabilities?: Record<string, NativeCapabilityEntry>;
  outbound_policy: Record<string, unknown>;
  probe_status: string;
  probe_version?: string | null;
  probe_message: string;
  last_probed_at?: string | null;
  is_simulated: boolean;
  can_dispatch_real_task: boolean;
  missing_requirements: string[];
  notes: string;
}

export interface ChatMessage {
  id: string;
  session_id: string;
  run_id?: string | null;
  sender: 'user' | 'agent' | 'system_background';
  artifact_id?: string | null;
  revision_id?: string | null;
  content: string;
  model_id?: string | null;
  reasoning_effort?: string | null;
  attachments: Array<Record<string, unknown>>;
  outbound_scope: Record<string, unknown>;
  status: string;
  is_background_late: boolean;
  is_simulated: boolean;
  created_at: string;
}

// =========================================================================
// Round 2 Domain Models (Projects, Sessions, Dispatches, Approvals, Records)
// =========================================================================

export interface PathConflict {
  kind: 'same_root' | 'nested_child' | 'nested_parent' | 'junction_alias' | 'shared_readonly';
  severity: 'blocking' | 'warning' | 'info';
  other_project_id: string;
  other_project_name: string;
  message: string;
}

export interface ProjectSummary {
  id: string;
  name: string;
  research_question: string;
  delivery_scope: string;
  authorized_root: string;
  status: string;
  is_pinned: boolean;
  is_archived: boolean;
  is_demo: boolean;
  readonly_inputs: string[];
  output_dir: string;
  instruction_source: string;
  default_agent_id: string;
  model_prefs: Record<string, unknown>;
  allowed_tools: string[];
  outbound_scope: Record<string, unknown>;
  config_version: number;
  last_task_id?: string | null;
  last_session_id?: string | null;
  task_count: number;
  running_count: number;
  pending_approvals: number;
  record_count: number;
  status_label: string;
  path_conflicts: PathConflict[];
  created_at: string;
  updated_at: string;
}

export interface SessionSummary {
  id: string;
  session_kind: 'main_dispatch' | 'direct_agent' | 'sub_agent';
  agent_profile_id: string;
  model_id: string;
  reasoning_effort: string;
  status: string;
  resume_capability: 'live_resume' | 'history_only' | 'manual_handoff';
  title: string;
  updated_at: string;
}

export interface ProjectTaskItem {
  id: string;
  project_id: string;
  title: string;
  research_question: string;
  state: string;
  review_snapshot_id: string;
  artifact_count: number;
  latest_dispatch?: {
    id: string;
    plan_version: number;
    status: string;
    progress_summary: string;
    goal_text: string;
  } | null;
  sessions: SessionSummary[];
  updated_at: string;
}

export interface SessionViewState {
  session_id: string;
  draft_text: string;
  scroll_offset: number;
  selected_artifact_id: string;
  selected_revision_id: string;
  selected_object_id: string;
  panel_state: Record<string, unknown>;
  updated_at?: string;
}

export interface SessionDetailResponse {
  session: SessionSummary & {
    project_id: string;
    task_id: string;
    bound_root: string;
    current_project_root: string;
    binding_valid: boolean;
    provider_session_ref: string;
    is_simulated: boolean;
  };
  view: SessionViewState;
  messages: ChatMessage[];
}

export interface DispatchStep {
  id: string;
  step_key: string;
  title: string;
  step_kind: string;
  branch_key: string;
  depends_on?: string[];
  agent_profile_id?: string | null;
  bound_role: string;
  run_id?: string | null;
  expected_deliverable?: string;
  output?: Record<string, unknown>;
  status: string;
  retry_count?: number;
  updated_at?: string;
}

export interface ApprovalItem {
  id: string;
  project_id: string;
  project_name: string;
  task_id: string;
  dispatch_id?: string | null;
  step_id?: string | null;
  session_id?: string | null;
  run_id?: string | null;
  category: 'execution_permission' | 'scientific_ruling' | 'release_decision';
  category_label: string;
  title: string;
  summary: string;
  requestor_role: string;
  requestor_agent_id?: string | null;
  target_snapshot_id?: string;
  working_dir?: string;
  action_detail?: Record<string, unknown>;
  affected_files?: string[];
  outbound_target?: string;
  expected_side_effects?: string;
  evidence_context?: Record<string, unknown>;
  options?: string[];
  status: string;
  status_label: string;
  can_decide?: boolean;
  decision_choice?: string | null;
  decision_reason?: string | null;
  decided_by?: string | null;
  decided_at?: string | null;
  decision_history?: Array<{ choice: string; status: string; by: string; reason: string; at: string }>;
  execution_result?: Record<string, unknown> | null;
  expires_at?: string | null;
  version: number;
  created_at: string;
}

export interface ProjectInputCandidate {
  rel_path: string;
  filename?: string;
  pointer: string;
  sample_key?: string;
  evidence_ref: string;
  sha256: string;
}

export interface DispatchFinalSummary {
  headline?: string;
  conclusion?: string;
  answer?: string;
  lead_answer?: string;
  reviewer_notes?: string;
  lead_draft_ready?: boolean;
  lead_agent_id?: string | null;
  reviewer_agent_id?: string | null;
  async_cross_check?: boolean;
  formula_tex?: string;
  correction_trace?: string;
  blocked_reason?: string;
  review_status?: string;
  computed_value?: number | null;
  evidence_ref?: string;
  evidence_sha256?: string;
  independent_review_passed?: boolean;
  live_response?: boolean;
  is_test_stub?: boolean;
  author_run_id?: string | null;
  reviewer_run_id?: string | null;
  candidate_inputs?: ProjectInputCandidate[];
  validation_failures?: string[];
  diagnostic?: {
    unpaired_arithmetic_value?: number | null;
    note?: string;
    remediation?: string;
  };
  local_arithmetic_check?: {
    passed: boolean;
    computed_value?: number | null;
    evidence_ref?: string;
    evidence_sha256?: string;
  };
  limitations?: string[];
  unverified_gaps?: string[];
  untouched_artifacts?: string[];
  evidence_links?: Array<{ label: string; artifact_id?: string; revision_id?: string; evidence_ref?: string }>;
  agents_invoked?: string[];
  subsession_opened_count?: number;
  manual_relay_count?: number;
}

export interface DispatchTelemetry {
  subsession_opened_count: number;
  manual_relay_requested_count: number;
  necessary_decision_count: number;
  resolved_decision_count: number;
  external_manual_relay_status: string;
  telemetry_note: string;
}

export interface DispatchRecord {
  id: string;
  project_id: string;
  task_id: string;
  main_session_id?: string | null;
  goal_text: string;
  mode: 'auto_dispatch' | 'direct_agent';
  lead_agent_id?: string | null;
  pinned_agent_id?: string | null;
  plan_version: number;
  status: string;
  provenance_status?: string;
  provenance_label?: string;
  execution_status?: string;
  review_status?: string;
  release_status?: string;
  progress_summary: string;
  final_summary: DispatchFinalSummary;
  dissent: Array<string | Record<string, unknown>>;
  unverified: string[];
  subsession_opened_count: number;
  manual_relay_count: number;
  telemetry?: DispatchTelemetry;
  steps: DispatchStep[];
  approvals: ApprovalItem[];
  created_at: string;
  updated_at: string;
}

export interface ResearchRecordItem {
  id: string;
  project_id: string;
  task_id?: string | null;
  source_session_id?: string | null;
  record_type: string;
  question: string;
  statement: string;
  assumptions: string[];
  limitations: string[];
  decision_reason: string;
  status: 'verified' | 'pending_verify' | 'rejected' | 'needs_reverify';
  status_label: string;
  evidence_version: string;
  evidence_sha256: string;
  artifact_id?: string | null;
  revision_id?: string | null;
  owner: string;
  supersedes_id?: string | null;
  needs_reverify_reason?: string | null;
  upstream: Array<{ id: string; statement: string; status: string; relation_type: string }>;
  downstream: Array<{ id: string; statement: string; status: string; relation_type: string }>;
  created_at: string;
  updated_at: string;
}

export interface RecordImpactResponse {
  record: ResearchRecordItem;
  downstream_affected: Array<{
    id: string;
    project_id: string;
    record_type: string;
    question: string;
    statement: string;
    decision_reason: string;
    status: string;
    needs_reverify_reason?: string | null;
    depth: number;
    relation_type: string;
  }>;
  cross_project_citations: Array<Record<string, unknown>>;
}

export interface CrossProjectRef {
  id: string;
  source_project_id: string;
  source_record_id?: string | null;
  source_artifact_id?: string | null;
  source_revision_id?: string | null;
  source_sha256: string;
  target_project_id: string;
  target_task_id: string;
  recipient_agent_id?: string | null;
  visible_summary: string;
  status: 'active' | 'source_updated' | 'revoked';
  source_changed: boolean;
  authorized_by: string;
  created_at: string;
  revoked_at?: string | null;
}

export interface UIPersistedState {
  project_id?: string;
  task_id?: string;
  session_id?: string;
  artifact_id?: string;
  revision_id?: string;
  selected_object_id?: string | null;
  left_width?: number;
  right_width?: number;
  theme?: ThemePreference;
  worklog_open?: boolean;
  active_tab?: PrimaryView;
  active_agent_id?: string;
  close_behavior?: 'tray_when_active' | 'always_tray';
  notifications_enabled?: boolean;
}
