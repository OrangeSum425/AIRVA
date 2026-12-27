import { useEffect, useRef, useState } from 'react';
import { Brain, ChevronDown, Cpu, Eye, EyeOff, Plus, ShieldCheck } from 'lucide-react';
import { api } from '../api/client';
import type { AgentProfile } from '../types/workbench';

export const EFFORT_LABELS: Record<string, string> = {
  off: '关闭',
  low: '低',
  medium: '中',
  high: '高',
  xhigh: '极高',
  max: '最高',
};

export const CAP_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  verified: { label: '已验证', cls: 'pill-pass' },
  pending_verify: { label: '待验证', cls: 'pill-warn' },
  native_only: { label: '原生端专用', cls: 'pill-sim' },
  policy_blocked: { label: '策略禁用', cls: 'pill-fail' },
  unsupported: { label: '不支持', cls: 'pill' },
};

export function formatEffortLabel(effort?: string | null): string {
  if (!effort) return '中';
  return EFFORT_LABELS[effort] || effort;
}

interface ModelEffortPopoverProps {
  agents: AgentProfile[];
  activeAgentId: string;
  onSelectAgent: (agentId: string) => void;
  onAgentsUpdated: () => Promise<void>;
  onToast: (msg: string) => void;
  placement?: 'up' | 'down';
}

export function ModelEffortPopover({
  agents,
  activeAgentId,
  onSelectAgent,
  onAgentsUpdated,
  onToast,
  placement = 'up',
}: ModelEffortPopoverProps) {
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [customModelInput, setCustomModelInput] = useState('');
  const wrapRef = useRef<HTMLDivElement | null>(null);

  const realAgents = agents.filter((a) => a.id !== 'replay');
  const active = realAgents.find((a) => a.id === activeAgentId) || realAgents[0];

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  if (!active) return null;

  const allowedEfforts =
    active.supported_efforts_by_model?.[active.model_id] ||
    active.supported_efforts ||
    ['low', 'medium', 'high'];

  const handleModelChange = async (nextModel: string) => {
    setSaving(true);
    try {
      const nextEfforts = active.supported_efforts_by_model?.[nextModel] || ['medium'];
      const nextEffort = nextEfforts.includes(active.reasoning_effort)
        ? active.reasoning_effort
        : nextEfforts[nextEfforts.length - 1] || nextEfforts[0];
      await api.updateAgentConfig(active.id, {
        model_id: nextModel,
        reasoning_effort: nextEffort,
      });
      await onAgentsUpdated();
      onToast(`${active.display_name} 已切换模型为 ${nextModel}（思考强度：${formatEffortLabel(nextEffort)}）`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '切换模型失败');
    } finally {
      setSaving(false);
    }
  };

  const handleEffortChange = async (nextEffort: string) => {
    if (nextEffort === active.reasoning_effort) return;
    setSaving(true);
    try {
      await api.updateAgentConfig(active.id, { reasoning_effort: nextEffort });
      await onAgentsUpdated();
      onToast(`${active.display_name} 思考强度已切换为：${formatEffortLabel(nextEffort)}`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '切换思考强度失败');
    } finally {
      setSaving(false);
    }
  };

  const handleAddCustomModel = async () => {
    const trimmed = customModelInput.trim();
    if (!trimmed) return;
    setSaving(true);
    try {
      const nextList = active.available_models.includes(trimmed)
        ? active.available_models
        : [...active.available_models, trimmed];
      await api.updateAgentConfig(active.id, {
        available_models: nextList,
        model_id: trimmed,
      });
      setCustomModelInput('');
      await onAgentsUpdated();
      onToast(`${active.display_name} 已添加并切换至自定义模型：${trimmed}`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '添加自定义模型失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div ref={wrapRef} className="model-popover-wrap">
      <button
        type="button"
        className="btn btn-sm model-trigger-btn"
        data-testid="composer-model-trigger"
        onClick={() => setOpen((o) => !o)}
        title="切换当前 Agent、模型与思考强度"
      >
        <Cpu size={12} />
        <span className="mono" style={{ fontSize: 12 }}>
          {active.model_id}
        </span>
        <span className="effort-chip">
          <Brain size={11} />
          {formatEffortLabel(active.reasoning_effort)}
        </span>
        <ChevronDown size={12} style={{ opacity: 0.7 }} />
      </button>

      {open && (
        <div className={`model-popover-card ${placement}`} data-testid="composer-model-popover">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong style={{ fontSize: 12.5 }}>模型与思考强度</strong>
            <span className="pill pill-sim" style={{ fontSize: 10.5 }}>
              可自定义模型
            </span>
          </div>

          <div className="effort-segment" style={{ gridTemplateColumns: `repeat(${realAgents.length}, 1fr)` }}>
            {realAgents.map((ag) => (
              <button
                key={ag.id}
                type="button"
                data-testid={`popover-agent-${ag.id}`}
                className={`effort-btn ${ag.id === active.id ? 'active' : ''}`}
                onClick={() => onSelectAgent(ag.id)}
              >
                {ag.id === 'antigravity'
                  ? 'Neon'
                  : ag.id === 'deepseek'
                  ? 'DeepSeek'
                  : ag.id === 'kimi'
                  ? 'Kimi'
                  : 'Codex'}
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5, color: 'var(--text-muted)' }}>
              <span>模型（{active.display_name}）</span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                {active.capabilities.model_available.selected_model_vision ? (
                  <>
                    <Eye size={11} /> 支持读图
                  </>
                ) : (
                  <>
                    <EyeOff size={11} /> 仅文字与数值
                  </>
                )}
              </span>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              {active.available_models.map((m) => {
                const isSel = m === active.model_id;
                const mEfforts = active.supported_efforts_by_model?.[m] || [];
                return (
                  <button
                    key={m}
                    type="button"
                    data-testid={`popover-model-${m}`}
                    disabled={saving}
                    className={`model-option-btn ${isSel ? 'active' : ''}`}
                    onClick={() => handleModelChange(m)}
                  >
                    <span className="mono" style={{ fontSize: 12, fontWeight: isSel ? 600 : 400 }}>
                      {m}
                    </span>
                    <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                      {mEfforts.length > 0 ? mEfforts.map((e) => formatEffortLabel(e)).join('/') : '默认'}
                    </span>
                  </button>
                );
              })}
            </div>

            <div style={{ display: 'flex', gap: 5, marginTop: 2 }}>
              <input
                className="input-clean mono"
                style={{ fontSize: 11.5, padding: '4px 8px' }}
                placeholder="输入自定义模型 ID…"
                value={customModelInput}
                onChange={(e) => setCustomModelInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    void handleAddCustomModel();
                  }
                }}
              />
              <button
                type="button"
                className="btn btn-sm"
                disabled={saving || !customModelInput.trim()}
                onClick={() => void handleAddCustomModel()}
              >
                <Plus size={12} />
                添加
              </button>
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
            <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>思考强度</div>
            <div
              className="effort-segment"
              style={{ gridTemplateColumns: `repeat(${Math.max(1, allowedEfforts.length)}, 1fr)` }}
            >
              {allowedEfforts.map((ef) => (
                <button
                  key={ef}
                  type="button"
                  data-testid={`popover-effort-${ef}`}
                  disabled={saving}
                  className={`effort-btn ${ef === active.reasoning_effort ? 'active' : ''}`}
                  onClick={() => handleEffortChange(ef)}
                >
                  {formatEffortLabel(ef)}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export function CurrentAgentCapabilitiesMenu({
  agent,
  placement = 'up',
}: {
  agent?: AgentProfile;
  placement?: 'up' | 'down';
}) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [open]);

  if (!agent) return null;
  const entries = Object.entries(agent.native_capabilities || {});

  return (
    <div ref={wrapRef} className="model-popover-wrap">
      <button
        type="button"
        className="btn btn-sm btn-ghost"
        data-testid="current-agent-menu-btn"
        onClick={() => setOpen((o) => !o)}
      >
        <ShieldCheck size={13} />
        当前 Agent 能力
      </button>

      {open && (
        <div className={`model-popover-card ${placement}`} style={{ width: 340 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong style={{ fontSize: 12.5 }}>{agent.display_name} · 原生能力</strong>
            <span className="pill">{agent.transport}</span>
          </div>
          <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
            原生端专用或未实测验证的能力均明确标注，不伪造已接通状态。
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5, maxHeight: 220, overflowY: 'auto' }}>
            {entries.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>当前未声明额外原生能力。</div>
            ) : (
              entries.map(([key, cap]) => {
                const meta = CAP_STATUS_LABELS[cap.status] || { label: cap.status, cls: 'pill' };
                return (
                  <div
                    key={key}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: 8,
                      padding: '5px 8px',
                      borderRadius: 6,
                      background: 'var(--bg-canvas)',
                      border: '1px solid var(--border)',
                      fontSize: 12,
                    }}
                  >
                    <span>{cap.label || key}</span>
                    <span className={`pill ${meta.cls}`} style={{ fontSize: 10.5 }}>
                      {meta.label}
                    </span>
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}
    </div>
  );
}
