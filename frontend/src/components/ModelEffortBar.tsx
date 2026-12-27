import { useEffect, useRef, useState } from 'react';
import { Brain, ChevronDown, Cpu, Eye, EyeOff, Plus } from 'lucide-react';
import { api } from '../api/client';
import type { AgentProfile } from '../types/workbench';

export const EFFORT_LABELS: Record<string, string> = {
  off: '关闭',
  low: '低',
  medium: '中',
  high: '高',
  xhigh: '极高',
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
}

export function ModelEffortPopover({
  agents,
  activeAgentId,
  onSelectAgent,
  onAgentsUpdated,
  onToast,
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
      onToast(
        `${active.display_name} 已切换模型为 ${nextModel}（思考强度：${formatEffortLabel(nextEffort)}）`
      );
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
      onToast(
        `${active.display_name}（${active.model_id}）思考强度已调整为：${formatEffortLabel(nextEffort)}`
      );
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
        data-testid="topbar-model-trigger"
        onClick={() => setOpen((o) => !o)}
        title="快速切换当前 Agent 的模型与思考强度"
      >
        <Cpu size={12} />
        <span className="mono" style={{ fontSize: 11.5 }}>
          {active.model_id}
        </span>
        <span className="effort-chip">
          <Brain size={11} />
          {formatEffortLabel(active.reasoning_effort)}
        </span>
        <ChevronDown size={12} style={{ opacity: 0.65 }} />
      </button>

      {open && (
        <div className="model-popover-card" data-testid="topbar-model-popover">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong style={{ fontSize: 12.5 }}>模型与思考强度</strong>
            <span className="pill pill-sim" style={{ fontSize: 10.5 }}>
              本地模板 / 可自定义
            </span>
          </div>

          {/* Agent tabs */}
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

          {/* Model selector */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5, color: 'var(--text-muted)' }}>
              <span>模型 ({active.display_name})</span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                {active.capabilities.model_available.selected_model_vision ? (
                  <>
                    <Eye size={11} /> 支持读图
                  </>
                ) : (
                  <>
                    <EyeOff size={11} /> 仅数值/文字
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
                    onClick={() => void handleModelChange(m)}
                  >
                    <span className="mono" style={{ fontSize: 12, fontWeight: isSel ? 600 : 500 }}>
                      {m}
                    </span>
                    <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                      {mEfforts.map(formatEffortLabel).join('/')}
                    </span>
                  </button>
                );
              })}
            </div>
            <div style={{ display: 'flex', gap: 5, marginTop: 2 }}>
              <input
                className="input-clean mono"
                style={{ padding: '4px 7px', fontSize: 11.5 }}
                placeholder="添加自定义模型 ID（实连后动态拉取）…"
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
                title="添加并切换到该模型 ID"
              >
                <Plus size={12} />
                添加
              </button>
            </div>
          </div>

          {/* Reasoning effort selector */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
            <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
              思考强度（控制推理深度；仍不保存或展示原始思维链）
            </div>
            <div
              className="effort-segment"
              style={{ gridTemplateColumns: `repeat(${allowedEfforts.length}, 1fr)` }}
            >
              {allowedEfforts.map((ef) => (
                <button
                  key={ef}
                  type="button"
                  data-testid={`popover-effort-${ef}`}
                  disabled={saving}
                  className={`effort-btn ${active.reasoning_effort === ef ? 'active' : ''}`}
                  onClick={() => void handleEffortChange(ef)}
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
