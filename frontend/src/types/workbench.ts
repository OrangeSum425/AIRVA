export type WorkbenchTab = 'results' | 'chat' | 'history' | 'settings';
export type ThemeMode = 'light' | 'dark';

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
    protocol_support: Record<string, boolean>;
    model_available: Record<string, boolean>;
    verified_local_isolation: boolean;
  };
  probe_status: string;
  probe_version: string | null;
  probe_message: string;
  can_dispatch_real_task: boolean;
  outbound_policy: {
    allow_external_send?: boolean;
    allowed_materials?: string[];
    require_explicit_approval?: boolean;
  };
  is_simulated: boolean;
  missing_requirements: string[];
  notes: string;
  updated_at: string;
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

export interface UIPersistedState {
  project_id?: string;
  task_id?: string;
  artifact_id?: string;
  revision_id?: string;
  selected_object_id?: string | null;
  active_tab?: WorkbenchTab;
  theme?: ThemeMode;
  left_width?: number;
  right_width?: number;
  worklog_open?: boolean;
  active_agent_id?: string;
}
