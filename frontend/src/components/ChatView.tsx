import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Brain,
  Cpu,
  Paperclip,
  RotateCcw,
  Send,
  ShieldCheck,
  Square,
} from 'lucide-react';
import { api } from '../api/client';
import type { AgentProfile, ArtifactData, ChatMessage, RevisionData } from '../types/workbench';
import { formatEffortLabel } from './ModelEffortBar';

interface ChatViewProps {
  taskId: string;
  taskTitle: string;
  agents: AgentProfile[];
  activeAgentId: string;
  onSelectAgent: (agentId: string) => void;
  currentArtifact: ArtifactData;
  currentRevision: RevisionData;
  onRefreshAgents: () => Promise<void>;
  onRefreshTask: () => Promise<void>;
  onToast: (msg: string) => void;
}

export function ChatView({
  taskId,
  taskTitle,
  agents,
  activeAgentId,
  onSelectAgent,
  currentArtifact,
  currentRevision,
  onRefreshAgents,
  onRefreshTask,
  onToast,
}: ChatViewProps) {
  const selectableAgents = agents.filter((a) => a.id !== 'replay');
  const selectedAgentId = selectableAgents.some((a) => a.id === activeAgentId)
    ? activeAgentId
    : selectableAgents[0]?.id || 'codex';
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [attachCurrentFig, setAttachCurrentFig] = useState(true);
  const [scenario, setScenario] = useState<'normal' | 'permission_denied' | 'no_vision' | 'missing_auth'>('normal');
  const [sending, setSending] = useState(false);
  const [switchingCfg, setSwitchingCfg] = useState(false);
  const [lastPrompt, setLastPrompt] = useState('');

  const activeAgent = selectableAgents.find((a) => a.id === selectedAgentId) || selectableAgents[0];
  const allowedEfforts =
    activeAgent?.supported_efforts_by_model?.[activeAgent.model_id] ||
    activeAgent?.supported_efforts ||
    ['low', 'medium', 'high'];

  const handleQuickModelChange = async (nextModel: string) => {
    if (!activeAgent) return;
    setSwitchingCfg(true);
    try {
      const nextEfforts = activeAgent.supported_efforts_by_model?.[nextModel] || ['medium'];
      const nextEffort = nextEfforts.includes(activeAgent.reasoning_effort)
        ? activeAgent.reasoning_effort
        : nextEfforts[nextEfforts.length - 1] || nextEfforts[0];
      await api.updateAgentConfig(activeAgent.id, {
        model_id: nextModel,
        reasoning_effort: nextEffort,
      });
      await onRefreshAgents();
      onToast(`${activeAgent.display_name} 模型已切换为 ${nextModel}（思考强度：${formatEffortLabel(nextEffort)}）`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '切换模型失败');
    } finally {
      setSwitchingCfg(false);
    }
  };

  const handleQuickEffortChange = async (nextEffort: string) => {
    if (!activeAgent || nextEffort === activeAgent.reasoning_effort) return;
    setSwitchingCfg(true);
    try {
      await api.updateAgentConfig(activeAgent.id, { reasoning_effort: nextEffort });
      await onRefreshAgents();
      onToast(`${activeAgent.display_name} 思考强度已切换为：${formatEffortLabel(nextEffort)}`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '切换思考强度失败');
    } finally {
      setSwitchingCfg(false);
    }
  };

  const loadChat = async (agentId: string) => {
    try {
      const res = await api.getChat(taskId, agentId);
      setMessages(res.messages);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载对话失败');
    }
  };

  useEffect(() => {
    if (selectedAgentId) {
      void loadChat(selectedAgentId);
    }
  }, [taskId, selectedAgentId]);

  const handleSend = async (overrideText?: string) => {
    const text = (overrideText ?? input).trim();
    if (!text || !activeAgent) return;
    setSending(true);
    setLastPrompt(text);
    try {
      const attachments = attachCurrentFig
        ? [
            {
              kind: 'artifact_revision',
              artifact_id: currentArtifact.id,
              revision_id: currentRevision.id,
              label: `${currentArtifact.code} (${currentRevision.id})`,
            },
          ]
        : [];
      const res = await api.sendChat(taskId, activeAgent.id, {
        content: text,
        artifact_id: currentArtifact.id,
        revision_id: currentRevision.id,
        model_id: activeAgent.model_id,
        reasoning_effort: activeAgent.reasoning_effort,
        attachments,
        outbound_scope: {
          allow_external_send: false,
          mode: 'offline_replay_m0',
          allowed_materials: activeAgent.outbound_policy.allowed_materials || ['synthetic_demo_only'],
        },
        scenario,
      });
      setMessages(res.chat.messages);
      if (!overrideText) setInput('');
      await onRefreshTask();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '发送失败');
    } finally {
      setSending(false);
    }
  };

  const handleStop = () => {
    setSending(false);
    onToast('已中止当前模拟请求（M0 离线回放未向外部发送数据）');
  };

  return (
    <div className="chat-shell" data-testid="chat-view">
      {/* Left Agent Switcher Rail */}
      <div className="chat-agents-rail">
        <div className="sidebar-heading">已注册 Agent（会话互相隔离）</div>
        {selectableAgents.map((ag) => {
          const active = ag.id === selectedAgentId;
          const hasVision = ag.capabilities.model_available.selected_model_vision;
          return (
            <button
              key={ag.id}
              type="button"
              className={`artifact-item ${active ? 'active' : ''}`}
              style={{ paddingLeft: 10, flexDirection: 'column', alignItems: 'flex-start', gap: 4 }}
              onClick={() => onSelectAgent(ag.id)}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', width: '100%', alignItems: 'center' }}>
                <span style={{ fontWeight: 600, fontSize: 13 }}>{ag.display_name}</span>
                <span className="pill pill-sim" style={{ fontSize: 10 }}>
                  模拟
                </span>
              </div>
              <div className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                {ag.model_id} · 思考:{formatEffortLabel(ag.reasoning_effort)}
              </div>
              <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                <span className="pill" style={{ fontSize: 10.5 }}>
                  角色: {ag.role_default}
                </span>
                <span className={`pill ${hasVision ? 'pill-pass' : 'pill-warn'}`} style={{ fontSize: 10.5 }}>
                  {hasVision ? '支持读图' : '仅数值/文字'}
                </span>
              </div>
            </button>
          );
        })}

        <div
          style={{
            marginTop: 'auto',
            padding: 10,
            borderRadius: 8,
            border: '1px solid var(--border)',
            background: 'var(--bg-elevated)',
            fontSize: 11.5,
            color: 'var(--text-secondary)',
            lineHeight: 1.5,
          }}
        >
          <strong>上下文隔离原则：</strong>
          切换不同 Agent 仅切换其独立会话，不会自动把其他 Agent 的对话全文转发给当前对象；普通对话内容也不会自动改写“正式输出”。
        </div>
      </div>

      {/* Main Chat Pane */}
      <div className="chat-main">
        {/* Session Header */}
        <div
          style={{
            padding: '10px 20px',
            borderBottom: '1px solid var(--border)',
            background: 'var(--bg-panel)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 8,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <strong>{activeAgent?.display_name}</strong>
            <span className="pill mono">{activeAgent?.model_id}</span>
            <span className="pill pill-accent">
              <Brain size={11} />
              思考：{formatEffortLabel(activeAgent?.reasoning_effort)}
            </span>
            <span className="pill pill-sim">M0 离线模拟回放</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: 'var(--text-muted)' }}>
            <ShieldCheck size={14} />
            <span>默认不外发材料 · 仅本地回放契约验证</span>
          </div>
        </div>

        {/* Message List */}
        <div className="chat-messages">
          {messages.length === 0 ? (
            <div
              style={{
                margin: 'auto',
                textAlign: 'center',
                maxWidth: 420,
                color: 'var(--text-muted)',
                fontSize: 13,
              }}
            >
              <div style={{ fontWeight: 600, color: 'var(--text-primary)', marginBottom: 6 }}>
                与 {activeAgent?.display_name} 的独立会话
              </div>
              <div>
                此会话严格绑定到当前 Agent，不与其他会话共享全文。下方可选择 4 种契约回放场景（正常、权限受拒、无读图能力、缺少登录）验证统一交互行为。
              </div>
            </div>
          ) : (
            messages.map((m) => (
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
                    fontSize: 11,
                    color: 'var(--text-muted)',
                    marginBottom: 4,
                  }}
                >
                  <span>
                    {m.sender === 'user'
                      ? '研究者'
                      : m.is_background_late
                      ? '后台迟到更新（已按 run_id 隔离）'
                      : `${activeAgent?.display_name} [模拟]`}
                  </span>
                  <span className="mono">
                    {m.model_id ? `${m.model_id}` : ''}
                    {m.reasoning_effort ? ` · 思考:${formatEffortLabel(m.reasoning_effort)}` : ''}
                    {m.artifact_id ? ` · ${m.artifact_id}/${m.revision_id}` : ''} · {m.created_at.slice(11, 19)}
                  </span>
                </div>
                <div style={{ whiteSpace: 'pre-wrap' }}>{m.content}</div>
                {m.attachments.length > 0 && (
                  <div style={{ marginTop: 6, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {m.attachments.map((att, i) => (
                      <span key={i} className="pill mono" style={{ fontSize: 10.5 }}>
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

        {/* Composer with Explicit Recipient / Task / Artifact / Outbound Scope */}
        <div className="chat-composer">
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 8,
              flexWrap: 'wrap',
              fontSize: 12,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <span className="pill">收件人：{activeAgent?.display_name}</span>
              <span className="pill">任务：{taskTitle}</span>
              <span className="pill mono">
                图件：{currentArtifact.code} · {currentRevision.id}
              </span>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={attachCurrentFig}
                  onChange={(e) => setAttachCurrentFig(e.target.checked)}
                />
                引用当前图件资源 ID
              </label>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              {/* Inline Codex-style Model & Thinking Effort Switcher */}
              {activeAgent && (
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, color: 'var(--text-muted)', fontSize: 11.5 }}>
                    <Cpu size={12} />
                    模型
                  </span>
                  <select
                    aria-label="对话模型选择"
                    data-testid="chat-model-select"
                    className="select-clean mono"
                    disabled={switchingCfg}
                    value={activeAgent.model_id}
                    onChange={(e) => void handleQuickModelChange(e.target.value)}
                  >
                    {activeAgent.available_models.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>

                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, color: 'var(--text-muted)', fontSize: 11.5 }}>
                    <Brain size={12} />
                    思考强度
                  </span>
                  <div
                    className="effort-segment"
                    data-testid="chat-effort-segment"
                    style={{ gridTemplateColumns: `repeat(${allowedEfforts.length}, auto)` }}
                  >
                    {allowedEfforts.map((ef) => (
                      <button
                        key={ef}
                        type="button"
                        data-testid={`chat-effort-${ef}`}
                        disabled={switchingCfg}
                        className={`effort-btn ${activeAgent.reasoning_effort === ef ? 'active' : ''}`}
                        style={{ padding: '2px 8px' }}
                        onClick={() => void handleQuickEffortChange(ef)}
                      >
                        {formatEffortLabel(ef)}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                <span style={{ color: 'var(--text-muted)', fontSize: 11.5 }}>回放场景：</span>
                <select
                  className="select-clean"
                  value={scenario}
                  onChange={(e) => setScenario(e.target.value as typeof scenario)}
                >
                  <option value="normal">正常回放 (normal)</option>
                  <option value="permission_denied">权限受拒 (permission_denied)</option>
                  <option value="no_vision">无读图能力 (no_vision)</option>
                  <option value="missing_auth">缺少登录 (missing_auth)</option>
                </select>
              </div>
            </div>
          </div>

          {!activeAgent?.capabilities.model_available.selected_model_vision && attachCurrentFig && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                fontSize: 11.5,
                color: 'var(--warn-fg)',
                background: 'var(--warn-bg)',
                border: '1px solid var(--warn-border)',
                padding: '5px 9px',
                borderRadius: 6,
              }}
            >
              <AlertTriangle size={13} />
              提示：当前所选模型（{activeAgent?.model_id}）不具备读图能力，真实分派时仅允许发送可验证的数值或文本任务。
            </div>
          )}

          <div style={{ display: 'flex', gap: 8 }}>
            <textarea
              className="textarea-clean"
              style={{ minHeight: 54 }}
              placeholder={`向 ${activeAgent?.display_name} 提问或发起复核（仅离线回放，不外发真实科研数据）…`}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e: React.KeyboardEvent<HTMLTextAreaElement>) => {
                if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                  e.preventDefault();
                  void handleSend();
                }
              }}
            />
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {sending ? (
                <button type="button" className="btn" onClick={handleStop}>
                  <Square size={13} />
                  停止
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!input.trim()}
                  onClick={() => void handleSend()}
                >
                  <Send size={13} />
                  发送
                </button>
              )}
              <button
                type="button"
                className="btn btn-sm"
                disabled={!lastPrompt || sending}
                onClick={() => void handleSend(lastPrompt)}
                title="重试上一条消息"
              >
                <RotateCcw size={12} />
                重试
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
