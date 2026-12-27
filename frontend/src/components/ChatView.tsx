import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  History,
  Paperclip,
  Plus,
  RotateCcw,
  Send,
  ShieldCheck,
  Square,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  AgentProfile,
  ArtifactData,
  ProjectTaskItem,
  RevisionData,
  SessionDetailResponse,
  SessionSummary,
} from '../types/workbench';
import {
  CurrentAgentCapabilitiesMenu,
  ModelEffortPopover,
  formatEffortLabel,
} from './ModelEffortBar';

interface ChatViewProps {
  task: ProjectTaskItem;
  agents: AgentProfile[];
  activeAgentId: string;
  onSelectAgent: (agentId: string) => void;
  currentArtifact?: ArtifactData;
  currentRevision?: RevisionData;
  onRefreshAgents: () => Promise<void>;
  onRefreshTask: () => Promise<void>;
  onToast: (msg: string) => void;
}

const RESUME_LABELS: Record<string, { label: string; cls: string }> = {
  live_resume: { label: '可直接续接', cls: 'pill-pass' },
  history_only: { label: '仅历史记录', cls: 'pill-sim' },
  manual_handoff: { label: '需手动交接', cls: 'pill-warn' },
};

export function ChatView({
  task,
  agents,
  activeAgentId,
  onSelectAgent,
  currentArtifact,
  currentRevision,
  onRefreshAgents,
  onRefreshTask,
  onToast,
}: ChatViewProps) {
  const realAgents = agents.filter((a) => a.id !== 'replay');
  const directSessions: SessionSummary[] = task.sessions.filter(
    (s) => s.session_kind === 'direct_agent' || s.session_kind === 'main_dispatch'
  );

  const [selectedSessionId, setSelectedSessionId] = useState<string>(
    directSessions[0]?.id || ''
  );
  const [sessionDetail, setSessionDetail] = useState<SessionDetailResponse | null>(null);
  const [draft, setDraft] = useState('');
  const [attachCurrentFig, setAttachCurrentFig] = useState(Boolean(currentArtifact));
  const [scenario, setScenario] = useState<'normal' | 'permission_denied' | 'no_vision' | 'missing_auth'>('normal');
  const [sending, setSending] = useState(false);
  const [lastRunId, setLastRunId] = useState<string | null>(null);
  const [resumeBanner, setResumeBanner] = useState<{ mode: string; message: string; handoff?: string | null } | null>(null);

  useEffect(() => {
    if (!directSessions.some((s) => s.id === selectedSessionId)) {
      setSelectedSessionId(directSessions[0]?.id || '');
    }
  }, [task.id, task.sessions.length]);

  const loadSession = async (sid: string, userOpened = false) => {
    if (!sid) {
      setSessionDetail(null);
      return;
    }
    try {
      const detail = await api.getSession(sid, userOpened);
      setSessionDetail(detail);
      setDraft(detail.view?.draft_text || '');
      setResumeBanner(null);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '读取会话失败');
    }
  };

  useEffect(() => {
    void loadSession(selectedSessionId, Boolean(selectedSessionId));
  }, [selectedSessionId]);

  const saveDraftView = (text: string) => {
    setDraft(text);
    if (selectedSessionId) {
      void api.saveSessionView(selectedSessionId, { draft_text: text }).catch(() => undefined);
    }
  };

  const handleCreateDirectSession = async (agentId: string) => {
    try {
      const ag = realAgents.find((a) => a.id === agentId);
      const res = await api.createSession(task.id, {
        session_kind: 'direct_agent',
        agent_profile_id: agentId,
        title: `直接对话 · ${ag?.display_name || agentId}`,
      });
      await onRefreshTask();
      setSelectedSessionId(res.session.id);
      onSelectAgent(agentId);
      onToast(`已新建与 ${ag?.display_name || agentId} 的独立会话`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '新建会话失败');
    }
  };

  const handleResumeCheck = async () => {
    if (!selectedSessionId) return;
    try {
      const res = await api.resumeSession(selectedSessionId);
      setResumeBanner({
        mode: res.mode,
        message: res.message,
        handoff: res.handoff_preview,
      });
    } catch (err) {
      onToast(err instanceof Error ? err.message : '检查会话续接状态失败');
    }
  };

  const activeAgent =
    realAgents.find((a) => a.id === (sessionDetail?.session.agent_profile_id || activeAgentId)) ||
    realAgents[0];

  const handleSend = async () => {
    const content = draft.trim();
    if (!content) return;

    let sid = selectedSessionId;
    if (!sid) {
      const created = await api.createSession(task.id, {
        session_kind: 'direct_agent',
        agent_profile_id: activeAgent?.id || 'codex',
        title: `直接对话 · ${activeAgent?.display_name || 'Codex'}`,
      });
      sid = created.session.id;
      setSelectedSessionId(sid);
    }

    setSending(true);
    try {
      const attachments =
        attachCurrentFig && currentArtifact && currentRevision
          ? [
              {
                kind: 'artifact_revision',
                artifact_id: currentArtifact.id,
                revision_id: currentRevision.id,
                label: `${currentArtifact.code} (${currentRevision.id})`,
              },
            ]
          : [];
      const res = await api.sendSessionTurn(sid, {
        content,
        artifact_id: currentArtifact?.id,
        revision_id: currentRevision?.id,
        model_id: activeAgent?.model_id,
        reasoning_effort: activeAgent?.reasoning_effort,
        attachments,
        scenario,
      });
      setSessionDetail(res.session);
      setLastRunId(res.run_id);
      setDraft('');
      await onRefreshTask();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '发送消息失败');
    } finally {
      setSending(false);
    }
  };

  const handleCancelLastRun = async () => {
    if (!lastRunId) return;
    try {
      await api.cancelRun(lastRunId);
      onToast('已取消当前单次运行（不影响其他项目与并行会话）');
      setLastRunId(null);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '取消运行失败');
    }
  };

  const resumeMeta =
    RESUME_LABELS[sessionDetail?.session.resume_capability || 'history_only'] ||
    RESUME_LABELS.history_only;

  return (
    <div className="chat-shell" data-testid="chat-view">
      {/* Left Sessions Rail (Strictly scoped to current project & task) */}
      <div className="chat-agents-rail">
        <div className="sidebar-heading">
          <span>独立直接会话</span>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            title="新建独立 Agent 会话"
            onClick={() => void handleCreateDirectSession(activeAgent?.id || 'codex')}
          >
            <Plus size={13} />
          </button>
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, padding: '0 4px 6px' }}>
          {realAgents.map((ag) => (
            <button
              key={ag.id}
              type="button"
              className="btn btn-sm"
              style={{ fontSize: 11.5, padding: '2px 7px' }}
              onClick={() => void handleCreateDirectSession(ag.id)}
            >
              + {ag.id === 'antigravity' ? 'Neon' : ag.id === 'deepseek' ? 'DeepSeek' : ag.id === 'kimi' ? 'Kimi' : 'Codex'}
            </button>
          ))}
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          {directSessions.map((sess) => {
            const isSel = sess.id === selectedSessionId;
            const rm = RESUME_LABELS[sess.resume_capability] || RESUME_LABELS.history_only;
            return (
              <button
                key={sess.id}
                type="button"
                data-testid={`session-item-${sess.id}`}
                className={`artifact-item ${isSel ? 'active' : ''}`}
                style={{ paddingLeft: 10, flexDirection: 'column', alignItems: 'flex-start', gap: 4 }}
                onClick={() => setSelectedSessionId(sess.id)}
              >
                <div style={{ fontWeight: 600, fontSize: 12.5, width: '100%', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {sess.title || sess.agent_profile_id}
                </div>
                <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                  <span className="pill mono" style={{ fontSize: 10.5 }}>
                    {sess.agent_profile_id}
                  </span>
                  <span className={`pill ${rm.cls}`} style={{ fontSize: 10.5 }}>
                    {rm.label}
                  </span>
                </div>
              </button>
            );
          })}
        </div>

        <div
          style={{
            marginTop: 'auto',
            padding: 10,
            borderRadius: 'var(--radius-sm)',
            border: '1px solid var(--border)',
            background: 'var(--bg-elevated)',
            fontSize: 12,
            color: 'var(--text-secondary)',
            lineHeight: 1.55,
          }}
        >
          <strong>隔离保证：</strong>
          每个会话有独立草稿、历史与目录绑定；切换项目或 Agent 绝不会丢失未发草稿，也不会私自串流上下文。
        </div>
      </div>

      {/* Main Direct Conversation Stage */}
      <div className="chat-main">
        {/* Clean Session Status Header */}
        <div
          style={{
            padding: '10px 20px',
            borderBottom: '1px solid var(--border)',
            background: 'var(--bg-canvas)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 8,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <strong>{sessionDetail?.session.title || activeAgent?.display_name || '直接会话'}</strong>
            <span className={`pill ${resumeMeta.cls}`}>{resumeMeta.label}</span>
            {sessionDetail && !sessionDetail.session.binding_valid && (
              <span className="pill pill-fail">目录绑定已漂移·请新建会话</span>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <button type="button" className="btn btn-sm" onClick={() => void handleResumeCheck()}>
              <History size={12} />
              检查续接模式
            </button>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, color: 'var(--text-muted)' }}>
              <ShieldCheck size={13} />
              默认不外发
            </span>
          </div>
        </div>

        {/* Resume / Handoff Preview Notice (T19) */}
        {resumeBanner && (
          <div
            style={{
              padding: '10px 20px',
              background: 'var(--bg-elevated)',
              borderBottom: '1px solid var(--border)',
              fontSize: 12.5,
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <AlertTriangle size={14} style={{ color: 'var(--warn-fg)' }} />
              <strong>{resumeBanner.message}</strong>
            </div>
            {resumeBanner.handoff && (
              <pre
                className="mono"
                style={{
                  margin: 0,
                  padding: '8px 10px',
                  borderRadius: 6,
                  background: 'var(--bg-canvas)',
                  border: '1px solid var(--border)',
                  fontSize: 11.5,
                  whiteSpace: 'pre-wrap',
                }}
              >
                {resumeBanner.handoff}
              </pre>
            )}
          </div>
        )}

        {/* Messages */}
        <div className="chat-messages">
          <div className="chat-messages-inner">
            {!sessionDetail || sessionDetail.messages.length === 0 ? (
              <div style={{ margin: '48px auto', textAlign: 'center', maxWidth: 460, color: 'var(--text-muted)' }}>
                <div style={{ fontWeight: 600, fontSize: 15, color: 'var(--text-primary)', marginBottom: 6 }}>
                  与 {activeAgent?.display_name} 的独立直接对话
                </div>
                <div>
                  适合单点深聊、单独提问某个 Agent 或按指定模型与思考强度排查局部细节。需要全流程自动协同与复核时，推荐回到“主对话”。
                </div>
              </div>
            ) : (
              sessionDetail.messages.map((m) => (
                <div
                  key={m.id}
                  className={`chat-bubble ${
                    m.is_background_late ? 'background-late' : m.sender === 'user' ? 'user' : 'agent'
                  }`}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      gap: 12,
                      fontSize: 11.5,
                      color: 'var(--text-muted)',
                      marginBottom: 4,
                    }}
                  >
                    <span>
                      {m.sender === 'user'
                        ? '研究者'
                        : m.is_background_late
                        ? '后台迟到消息'
                        : `${activeAgent?.display_name || 'Agent'}${m.is_simulated ? ' · 模拟' : ''}`}
                    </span>
                    <span className="mono">
                      {m.model_id ? m.model_id : ''}
                      {m.reasoning_effort ? ` · 思考:${formatEffortLabel(m.reasoning_effort)}` : ''} ·{' '}
                      {m.created_at.slice(11, 19)}
                    </span>
                  </div>
                  <div style={{ whiteSpace: 'pre-wrap' }}>{m.content}</div>
                  {m.attachments.length > 0 && (
                    <div style={{ marginTop: 6, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {m.attachments.map((att, i) => (
                        <span key={i} className="pill mono" style={{ fontSize: 11 }}>
                          <Paperclip size={10} />
                          {String(att.label || att.revision_id)}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </div>

        {/* Single Unified Bottom Composer */}
        <div className="composer-dock">
          <div className="composer-box">
            <textarea
              className="composer-textarea"
              data-testid="direct-chat-input"
              placeholder={`向 ${activeAgent?.display_name || '当前 Agent'} 提问（切换项目或会话时草稿会自动保留）…`}
              value={draft}
              onChange={(e) => saveDraftView(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  void handleSend();
                }
              }}
            />

            <div className="composer-toolbar">
              <div className="composer-controls-left">
                <ModelEffortPopover
                  agents={agents}
                  activeAgentId={activeAgent?.id || activeAgentId}
                  onSelectAgent={onSelectAgent}
                  onAgentsUpdated={onRefreshAgents}
                  onToast={onToast}
                  placement="up"
                />

                <CurrentAgentCapabilitiesMenu agent={activeAgent} placement="up" />

                {currentArtifact && (
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, color: 'var(--text-secondary)' }}>
                    <input
                      type="checkbox"
                      checked={attachCurrentFig}
                      onChange={(e) => setAttachCurrentFig(e.target.checked)}
                    />
                    附带 {currentArtifact.code}
                  </label>
                )}

                <select
                  className="select-clean"
                  style={{ fontSize: 11.5, padding: '3px 7px' }}
                  value={scenario}
                  onChange={(e) =>
                    setScenario(
                      e.target.value as 'normal' | 'permission_denied' | 'no_vision' | 'missing_auth'
                    )
                  }
                  title="离线契约回放场景"
                >
                  <option value="normal">回放：正常响应</option>
                  <option value="permission_denied">回放：权限受拒</option>
                  <option value="no_vision">回放：无读图能力</option>
                  <option value="missing_auth">回放：缺少登录</option>
                </select>
              </div>

              <div style={{ display: 'inline-flex', gap: 6 }}>
                {lastRunId && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => void handleCancelLastRun()}
                  >
                    <Square size={12} />
                    取消本次运行
                  </button>
                )}
                {draft && (
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={() => saveDraftView('')}
                  >
                    <RotateCcw size={12} />
                    清空
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-primary"
                  data-testid="direct-chat-send-btn"
                  disabled={sending || !draft.trim()}
                  onClick={() => void handleSend()}
                >
                  <Send size={13} />
                  {sending ? '发送中…' : '发送'}
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
