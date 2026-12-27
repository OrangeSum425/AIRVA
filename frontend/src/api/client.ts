import type {
  AgentProfile,
  ChatMessage,
  EventData,
  LegacyImportData,
  TaskStateResponse,
  UIPersistedState,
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
  session_token: string;
  mode: string;
  mode_label: string;
  ui_state: UIPersistedState;
  tasks: Array<{
    id: string;
    project_id: string;
    title: string;
    state: string;
    review_snapshot_id: string;
  }>;
}

export const api = {
  async bootstrap(): Promise<BootstrapResponse> {
    const data = await request<BootstrapResponse>('/api/bootstrap');
    if (data.session_token) {
      setSessionToken(data.session_token);
    }
    return data;
  },

  saveUiState(partial: Partial<UIPersistedState>) {
    return request<{ ok: boolean; ui_state: UIPersistedState }>('/api/ui-state', {
      method: 'PUT',
      body: JSON.stringify(partial),
    });
  },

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

  probeAgent(agentId: string) {
    return request<{ ok: boolean; agent: AgentProfile }>(
      `/api/agents/${encodeURIComponent(agentId)}/probe`,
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
