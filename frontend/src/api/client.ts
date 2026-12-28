import type {
  AgentProfile,
  ApprovalItem,
  ChatMessage,
  CrossProjectRef,
  DispatchRecord,
  EventData,
  LegacyImportData,
  ProjectInputCandidate,
  ProjectSummary,
  ProjectTaskItem,
  RecordImpactResponse,
  ResearchRecordItem,
  SessionDetailResponse,
  SessionSummary,
  TaskStateResponse,
  UIPersistedState,
  WorkspaceMode,
} from '../types/workbench';

let sessionToken = '';

export function setSessionToken(token: string) {
  sessionToken = token;
}

export class ApiError extends Error {
  status: number;
  code?: string;
  blocking_reasons?: string[];
  current_snapshot_id?: string;

  constructor(
    status: number,
    message: string,
    extra?: { code?: string; blocking_reasons?: string[]; current_snapshot_id?: string }
  ) {
    super(message);
    this.status = status;
    this.code = extra?.code;
    this.blocking_reasons = extra?.blocking_reasons;
    this.current_snapshot_id = extra?.current_snapshot_id;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (!headers.has('Content-Type') && init.body) {
    headers.set('Content-Type', 'application/json');
  }
  if (sessionToken) {
    headers.set('X-Workbench-Session', sessionToken);
  }

  const res = await fetch(path, {
    ...init,
    headers,
    credentials: 'same-origin',
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(res.status, data.detail || `请求失败 (${res.status})`, {
      code: data.code,
      blocking_reasons: data.blocking_reasons,
      current_snapshot_id: data.current_snapshot_id,
    });
  }
  return data as T;
}

export interface BootstrapResponse {
  app_name: string;
  app_version: string;
  session_token: string;
  workspace_mode: WorkspaceMode;
  mode: string;
  mode_label: string;
  data_dir: string;
  ui_state: UIPersistedState;
  projects: ProjectSummary[];
  tasks: Array<{
    id: string;
    project_id: string;
    title: string;
    state: string;
    review_snapshot_id: string;
  }>;
  pending_inbox_count: number;
}

export const api = {
  async bootstrap(): Promise<BootstrapResponse> {
    const data = await request<BootstrapResponse>('/api/bootstrap');
    if (data.session_token) {
      setSessionToken(data.session_token);
    }
    return data;
  },

  switchWorkspaceMode(mode: WorkspaceMode) {
    return request<{
      ok: boolean;
      workspace_mode: WorkspaceMode;
      projects: ProjectSummary[];
      pending_inbox_count: number;
    }>('/api/workspace/mode', {
      method: 'POST',
      body: JSON.stringify({ mode }),
    });
  },

  getLifecycleStatus() {
    return request<{
      workspace_mode: WorkspaceMode;
      active_count: number;
      pending_approvals: number;
      should_keep_in_tray: boolean;
      close_behavior: string;
      notifications_enabled: boolean;
      theme: string;
    }>('/api/desktop/lifecycle-status');
  },

  saveUiState(partial: Partial<UIPersistedState>) {
    return request<{ ok: boolean; ui_state: UIPersistedState }>('/api/ui-state', {
      method: 'PUT',
      body: JSON.stringify(partial),
    });
  },

  // ------------------------------------------------------------------
  // Projects & Tasks
  // ------------------------------------------------------------------
  listProjects(includeArchived = false) {
    return request<{ workspace_mode: WorkspaceMode; projects: ProjectSummary[] }>(
      `/api/projects?include_archived=${includeArchived ? 'true' : 'false'}`
    );
  },

  createProject(body: {
    name: string;
    authorized_root: string;
    research_question?: string;
    readonly_inputs?: string[];
    output_dir?: string;
    default_agent_id?: string;
  }) {
    return request<{ ok: boolean; project: ProjectSummary }>('/api/projects', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  patchProject(projectId: string, updates: Record<string, unknown>) {
    return request<{ ok: boolean; project: ProjectSummary }>(
      `/api/projects/${encodeURIComponent(projectId)}`,
      {
        method: 'PATCH',
        body: JSON.stringify(updates),
      }
    );
  },

  listProjectTasks(projectId: string) {
    return request<{ project_id: string; tasks: ProjectTaskItem[] }>(
      `/api/projects/${encodeURIComponent(projectId)}/tasks`
    );
  },

  createProjectTask(
    projectId: string,
    body: {
      title: string;
      research_question?: string;
      create_session?: boolean;
      session_kind?: string;
      agent_profile_id?: string;
    }
  ) {
    return request<{
      ok: boolean;
      task: ProjectTaskItem;
      session?: SessionSummary | null;
    }>(`/api/projects/${encodeURIComponent(projectId)}/tasks`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  searchProject(projectId: string, query: string) {
    return request<{
      project_id: string;
      query: string;
      tasks: Array<Record<string, unknown>>;
      records: ResearchRecordItem[];
      messages: Array<Record<string, unknown>>;
    }>(`/api/projects/${encodeURIComponent(projectId)}/search?q=${encodeURIComponent(query)}`);
  },

  // Cross-Project References
  listTaskReferences(taskId: string) {
    return request<{ task_id: string; references: CrossProjectRef[] }>(
      `/api/tasks/${encodeURIComponent(taskId)}/references`
    );
  },

  addTaskReference(
    taskId: string,
    body: {
      source_project_id: string;
      source_record_id?: string;
      source_artifact_id?: string;
      source_revision_id?: string;
      recipient_agent_id?: string;
      visible_summary?: string;
    }
  ) {
    return request<{ ok: boolean; reference: CrossProjectRef }>(
      `/api/tasks/${encodeURIComponent(taskId)}/references`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      }
    );
  },

  revokeReference(refId: string) {
    return request<{ ok: boolean; reference: CrossProjectRef }>(
      `/api/references/${encodeURIComponent(refId)}/revoke`,
      { method: 'POST' }
    );
  },

  // ------------------------------------------------------------------
  // Sessions & Per-Session ViewState
  // ------------------------------------------------------------------
  createSession(
    taskId: string,
    body: {
      session_kind?: 'main_dispatch' | 'direct_agent';
      agent_profile_id?: string;
      title?: string;
    }
  ) {
    return request<{ ok: boolean; session: SessionSummary }>(
      `/api/tasks/${encodeURIComponent(taskId)}/sessions`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      }
    );
  },

  listProjectInputs(projectId: string) {
    return request<{ project_id: string; inputs: ProjectInputCandidate[] }>(
      `/api/projects/${encodeURIComponent(projectId)}/inputs`
    );
  },

  getSession(sessionId: string, userOpened = false) {
    const qs = userOpened ? '?user_opened=true' : '';
    return request<SessionDetailResponse>(`/api/sessions/${encodeURIComponent(sessionId)}${qs}`);
  },

  saveSessionView(sessionId: string, view: Record<string, unknown>) {
    return request<{ ok: boolean; view: Record<string, unknown> }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/view`,
      {
        method: 'PUT',
        body: JSON.stringify(view),
      }
    );
  },

  resumeSession(sessionId: string) {
    return request<{
      ok: boolean;
      mode: 'live_resume' | 'history_only' | 'manual_handoff';
      resumed_native_context: boolean;
      message: string;
      handoff_preview?: string | null;
    }>(`/api/sessions/${encodeURIComponent(sessionId)}/resume`, { method: 'POST' });
  },

  sendSessionTurn(
    sessionId: string,
    body: {
      content: string;
      artifact_id?: string;
      revision_id?: string;
      model_id?: string;
      reasoning_effort?: string;
      attachments?: Array<Record<string, unknown>>;
      scenario?: 'normal' | 'permission_denied' | 'no_vision' | 'missing_auth';
    }
  ) {
    return request<{
      ok: boolean;
      run_id: string;
      model_id: string;
      reasoning_effort: string;
      session: SessionDetailResponse;
    }>(`/api/sessions/${encodeURIComponent(sessionId)}/turns`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  cancelRun(runId: string) {
    return request<{ ok: boolean; run_id: string; status: string }>(
      `/api/runs/${encodeURIComponent(runId)}/cancel`,
      { method: 'POST' }
    );
  },

  // ------------------------------------------------------------------
  // Main-Window Goal Dispatch (T29–T33)
  // ------------------------------------------------------------------
  getTaskDispatch(taskId: string) {
    return request<{
      task_id: string;
      project_id: string;
      latest: DispatchRecord | null;
      history: DispatchRecord[];
    }>(`/api/tasks/${encodeURIComponent(taskId)}/dispatch`);
  },

  submitDispatch(
    taskId: string,
    body: {
      goal_text: string;
      mode?: 'auto_dispatch' | 'direct_agent';
      lead_agent_id?: string | null;
      pinned_agent_id?: string | null;
      available_agent_ids?: string[];
      scenario?: string;
      input_files?: string[];
      input_pointer?: string | null;
      expected_sha256?: string | null;
      confirm_dispatch_id?: string | null;
      async_mode?: boolean;
      request_id?: string;
    }
  ) {
    const request_id =
      body.request_id ||
      `disp_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
    return request<{ ok: boolean; dispatch_id: string; state: DispatchRecord }>(
      `/api/tasks/${encodeURIComponent(taskId)}/dispatch`,
      {
        method: 'POST',
        body: JSON.stringify({ ...body, request_id }),
      }
    );
  },

  cancelDispatch(taskId: string, dispatchId: string) {
    return request<{ ok: boolean; dispatch_id?: string; status?: string }>(
      `/api/tasks/${encodeURIComponent(taskId)}/dispatch/${encodeURIComponent(dispatchId)}/cancel`,
      { method: 'POST' }
    );
  },

  // ------------------------------------------------------------------
  // Unified Approval Center / Inbox (T24)
  // ------------------------------------------------------------------
  listInbox(status: 'all' | 'pending' | 'deferred' | 'resolved' = 'all', projectId?: string) {
    const qs = new URLSearchParams({ status });
    if (projectId) qs.set('project_id', projectId);
    return request<{ pending_count: number; event_cursor: number; items: ApprovalItem[] }>(
      `/api/inbox?${qs.toString()}`
    );
  },

  getInboxDetail(approvalId: string) {
    return request<{ approval: ApprovalItem }>(`/api/inbox/${encodeURIComponent(approvalId)}`);
  },

  decideExecutionPermission(
    runId: string,
    requestId: string,
    body: {
      decision: 'allow_once' | 'reject';
      reason?: string;
      expected_version?: number;
      expected_project_id?: string;
      expected_session_id?: string;
      expected_snapshot_id?: string;
    }
  ) {
    const reqKey = `perm_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
    return request<{ ok: boolean; approval: ApprovalItem; execution_result: Record<string, unknown> }>(
      `/api/runs/${encodeURIComponent(runId)}/permissions/${encodeURIComponent(requestId)}`,
      {
        method: 'POST',
        body: JSON.stringify({ ...body, request_id: reqKey }),
      }
    );
  },

  decideInboxItem(
    approvalId: string,
    body: {
      decision_choice: string;
      reason?: string;
      expected_version?: number;
      expected_project_id?: string;
      expected_snapshot_id?: string;
    }
  ) {
    const reqKey = `dec_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
    return request<{ ok: boolean; approval: ApprovalItem; execution_result: Record<string, unknown> }>(
      `/api/inbox/${encodeURIComponent(approvalId)}/decisions`,
      {
        method: 'POST',
        body: JSON.stringify({ ...body, request_id: reqKey }),
      }
    );
  },

  // ------------------------------------------------------------------
  // Research Records & Impact Propagation (T25)
  // ------------------------------------------------------------------
  listRecords(projectId: string, q = '', status = 'all') {
    const qs = new URLSearchParams({ q, status });
    return request<{ project_id: string; records: ResearchRecordItem[] }>(
      `/api/projects/${encodeURIComponent(projectId)}/records?${qs.toString()}`
    );
  },

  createRecord(
    projectId: string,
    body: {
      question: string;
      statement: string;
      record_type?: string;
      status?: 'verified' | 'pending_verify' | 'rejected' | 'needs_reverify';
      assumptions?: string[];
      limitations?: string[];
      decision_reason?: string;
      evidence_version?: string;
      evidence_sha256?: string;
      artifact_id?: string;
      revision_id?: string;
      task_id?: string;
      source_dispatch_id?: string;
      upstream_record_ids?: string[];
    }
  ) {
    return request<{ ok: boolean; record: ResearchRecordItem }>(
      `/api/projects/${encodeURIComponent(projectId)}/records`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      }
    );
  },

  getRecordImpact(recordId: string) {
    return request<RecordImpactResponse>(`/api/records/${encodeURIComponent(recordId)}/impact`);
  },

  invalidateRecord(recordId: string, body: { reason: string; new_evidence_sha256?: string }) {
    return request<{ ok: boolean; impact: RecordImpactResponse }>(
      `/api/records/${encodeURIComponent(recordId)}/invalidate`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      }
    );
  },

  // ------------------------------------------------------------------
  // Safe Legacy Runtime Migration (T23)
  // ------------------------------------------------------------------
  migrateLegacyRuntime(sourceRuntimeDir: string) {
    return request<{
      ok: boolean;
      status: string;
      target_mode?: string;
      backup_dir?: string;
      migrated_projects?: number;
      detail?: string;
    }>('/api/migration/import-legacy', {
      method: 'POST',
      body: JSON.stringify({ source_runtime_dir: sourceRuntimeDir }),
    });
  },

  // ------------------------------------------------------------------
  // M0 Figure Review, Events, Export, Import, Agents & Chat
  // ------------------------------------------------------------------
  getTask(taskId: string) {
    return request<TaskStateResponse>(`/api/tasks/${encodeURIComponent(taskId)}`);
  },

  getEventsJson(taskId: string, after = 0) {
    return request<{ events: EventData[]; last_seq: number }>(
      `/api/tasks/${encodeURIComponent(taskId)}/events?after=${after}&format=json`
    );
  },

  postAction<T = Record<string, unknown>>(
    taskId: string,
    body: {
      action_type: string;
      request_id?: string;
      expected_snapshot_id?: string;
      target_entity_version?: string;
      run_id?: string;
      actor_role?: string;
      payload: Record<string, unknown>;
    }
  ) {
    const request_id =
      body.request_id ||
      `req_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
    return request<{
      ok: boolean;
      request_id: string;
      action_type: string;
      review_snapshot_id: string;
      data: T;
    }>(`/api/tasks/${encodeURIComponent(taskId)}/actions`, {
      method: 'POST',
      body: JSON.stringify({ ...body, request_id }),
    });
  },

  exportTask(taskId: string, format: 'markdown' | 'json' | 'presentation_note', artifactId?: string) {
    return request<{
      ok: boolean;
      export: {
        format: string;
        filename: string;
        review_snapshot_id: string;
        bytes_written: number;
        contains_image_bytes: boolean;
        content: string;
      };
    }>(`/api/tasks/${encodeURIComponent(taskId)}/export`, {
      method: 'POST',
      body: JSON.stringify({ format, artifact_id: artifactId }),
    });
  },

  importLegacy(taskId: string, relativePath = 'legacy_agent_sync.md') {
    return request<{ ok: boolean; import: LegacyImportData }>(
      `/api/tasks/${encodeURIComponent(taskId)}/import-legacy`,
      {
        method: 'POST',
        body: JSON.stringify({ relative_path: relativePath }),
      }
    );
  },

  getAgents() {
    return request<{ agents: AgentProfile[]; replay_mode_active: boolean; notice: string }>(
      '/api/agents'
    );
  },

  updateAgentConfig(agentId: string, body: Record<string, unknown>) {
    return request<{ ok: boolean; agent: AgentProfile }>(
      `/api/agents/${encodeURIComponent(agentId)}/config`,
      {
        method: 'PUT',
        body: JSON.stringify(body),
      }
    );
  },

  autoDiscoverAgents() {
    return request<{ ok: boolean; discovered: AgentProfile[]; agents: AgentProfile[] }>(
      '/api/agents/auto-discover',
      { method: 'POST' }
    );
  },

  probeAgent(agentId: string) {
    return request<{ ok: boolean; agent: AgentProfile }>(
      `/api/agents/${encodeURIComponent(agentId)}/probe`,
      { method: 'POST' }
    );
  },

  verifyAgentIsolation(agentId: string) {
    return request<{ ok: boolean; verification: Record<string, unknown>; agent: AgentProfile }>(
      `/api/agents/${encodeURIComponent(agentId)}/verify-isolation`,
      { method: 'POST' }
    );
  },

  simulateAgent(
    agentId: string,
    body: {
      task_id: string;
      scenario: 'normal' | 'permission_denied' | 'no_vision' | 'missing_auth';
      artifact_id: string;
      revision_id: string;
      prompt?: string;
      model_id?: string;
      reasoning_effort?: string;
    }
  ) {
    return request<{
      ok: boolean;
      simulation: {
        agent_id: string;
        model_id: string;
        reasoning_effort: string;
        scenario: string;
        run_id: string;
        session_id: string;
        is_simulated: boolean;
        counts_as_real_probe: boolean;
        events: EventData[];
      };
    }>(`/api/agents/${encodeURIComponent(agentId)}/simulate`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  getChat(taskId: string, agentId: string) {
    return request<{
      task_id: string;
      agent_id: string;
      session_id: string;
      isolated_context_notice: string;
      messages: ChatMessage[];
    }>(`/api/tasks/${encodeURIComponent(taskId)}/chat/${encodeURIComponent(agentId)}`);
  },

  sendChat(
    taskId: string,
    agentId: string,
    body: {
      content: string;
      artifact_id?: string;
      revision_id?: string;
      model_id?: string;
      reasoning_effort?: string;
      attachments?: Array<Record<string, unknown>>;
      outbound_scope?: Record<string, unknown>;
      scenario?: 'normal' | 'permission_denied' | 'no_vision' | 'missing_auth';
    }
  ) {
    return request<{
      ok: boolean;
      run_id: string;
      model_id: string;
      reasoning_effort: string;
      is_simulated: boolean;
      reply_status: string;
      chat: {
        messages: ChatMessage[];
      };
    }>(`/api/tasks/${encodeURIComponent(taskId)}/chat/${encodeURIComponent(agentId)}`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },
};
