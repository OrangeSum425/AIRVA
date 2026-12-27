import { useState } from 'react';
import {
  CheckCircle2,
  Cpu,
  Play,
  Radar,
  Save,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import { api } from '../api/client';
import type { AgentProfile, EventData } from '../types/workbench';
import { formatEffortLabel } from './ModelEffortBar';

interface SettingsAgentsViewProps {
  taskId: string;
  agents: AgentProfile[];
  onRefreshAgents: () => Promise<void>;
  onRefreshTask: () => Promise<void>;
  onToast: (msg: string) => void;
}

const CAP_LABELS: Record<string, string> = {
  vision: '图像输入',
  file_refs: '文件引用',
  session_resume: '会话恢复',
  history_replay: '历史回放',
  cancel: '中断取消',
  permission_requests: '权限请求',
  model_selection: '模型选择',
  mcp: 'MCP 集成',
};

export function SettingsAgentsView({
  taskId,
  agents,
  onRefreshAgents,
  onRefreshTask,
  onToast,
}: SettingsAgentsViewProps) {
  const [drafts, setDrafts] = useState<
    Record<
      string,
      {
        executable: string;
        argsStr: string;
        runtime_cwd: string;
        model_id: string;
        available_models_str: string;
        reasoning_effort: string;
        role_default: 'author' | 'reviewer' | 'extra_reviewer';
        allow_external_send: boolean;
      }
    >
  >({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [simLogs, setSimLogs] = useState<Record<string, { scenario: string; events: EventData[] }>>({});

  const getDraft = (ag: AgentProfile) => {
    return (
      drafts[ag.id] || {
        executable: ag.executable,
        argsStr: ag.args.join(' '),
        runtime_cwd: ag.runtime_cwd || '',
        model_id: ag.model_id,
        available_models_str: ag.available_models.join(', '),
        reasoning_effort: ag.reasoning_effort,
        role_default: ag.role_default,
        allow_external_send: Boolean(ag.outbound_policy.allow_external_send),
      }
    );
  };

  const patchDraft = (
    ag: AgentProfile,
    patch: Partial<{
      executable: string;
      argsStr: string;
      runtime_cwd: string;
      model_id: string;
      available_models_str: string;
      reasoning_effort: string;
      role_default: 'author' | 'reviewer' | 'extra_reviewer';
      allow_external_send: boolean;
    }>
  ) => {
    const current = getDraft(ag);
    const merged = { ...current, ...patch };
    if (patch.model_id) {
      const allowed = ag.supported_efforts_by_model?.[patch.model_id] || ag.supported_efforts || ['medium'];
      if (!allowed.includes(merged.reasoning_effort)) {
        merged.reasoning_effort = allowed[allowed.length - 1] || allowed[0];
      }
    }
    setDrafts((prev) => ({ ...prev, [ag.id]: merged }));
  };

  const handleSave = async (ag: AgentProfile) => {
    const d = getDraft(ag);
    setBusyId(`save_${ag.id}`);
    try {
      const parsedModels = d.available_models_str
        .split(/[,，\n]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const finalModels = parsedModels.length > 0 ? parsedModels : ag.available_models;
      const finalModel = finalModels.includes(d.model_id) ? d.model_id : finalModels[0];
      await api.updateAgentConfig(ag.id, {
        executable: d.executable,
        args: d.argsStr.trim() ? d.argsStr.trim().split(/\s+/) : [],
        runtime_cwd: d.runtime_cwd.trim() || null,
        available_models: finalModels,
        model_id: finalModel,
        reasoning_effort: d.reasoning_effort,
        role_default: d.role_default,
        outbound_policy: {
          ...ag.outbound_policy,
          allow_external_send: d.allow_external_send,
        },
      });
      await onRefreshAgents();
      onToast(`${ag.display_name} 配置已保存（模型 ${finalModel} · 思考强度 ${formatEffortLabel(d.reasoning_effort)}）`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存配置失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleProbe = async (ag: AgentProfile) => {
    setBusyId(`probe_${ag.id}`);
    try {
      const res = await api.probeAgent(ag.id);
      await onRefreshAgents();
      onToast(`${ag.display_name} 探测完成：${res.agent.probe_status}`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '探测失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleSimulate = async (
    ag: AgentProfile,
    scenario: 'normal' | 'permission_denied' | 'no_vision' | 'missing_auth'
  ) => {
    setBusyId(`sim_${ag.id}_${scenario}`);
    try {
      const res = await api.simulateAgent(ag.id, {
        task_id: taskId,
        scenario,
        artifact_id: 'N2',
        revision_id: 'rev_n2_v1',
      });
      setSimLogs((prev) => ({
        ...prev,
        [ag.id]: { scenario, events: res.simulation.events },
      }));
      await onRefreshTask();
      onToast(`${ag.display_name} 模拟回放 (${scenario}) 完成（不记作实测在线）`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '回放测试失败');
    } finally {
      setBusyId(null);
    }
  };

  const renderStatusPill = (ag: AgentProfile) => {
    if (ag.is_simulated) return <span className="pill pill-sim">模拟回放</span>;
    if (ag.probe_status === 'unconfigured') return <span className="pill pill-warn">未配置</span>;
    if (ag.probe_status === 'not_detected') return <span className="pill pill-fail">未检测到程序</span>;
    if (ag.probe_status === 'detected_unverified_isolation')
      return <span className="pill pill-accent">已检测到程序（隔离未验证）</span>;
    return <span className="pill">未探测</span>;
  };

  return (
    <div className="page-container" data-testid="settings-agents-view">
      <div className="page-inner">
        <div className="card">
          <div className="section-title-row">
            <div>
              <strong style={{ fontSize: 15 }}>设置 → Agent 接入架构（Codex · Neon · DeepSeek · Kimi + Replay）</strong>
              <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
                四种 Agent 均保留独立注册定义、能力矩阵与角色配置（不将角色写死为厂商名）。未接入或隔离未验证的条目不可派发真实任务；模拟测试绝不记作实测在线。
              </div>
            </div>
            <span className="pill pill-sim">M0 离线回放模式</span>
          </div>
        </div>

        {agents.map((ag) => {
          const d = getDraft(ag);
          const sim = simLogs[ag.id];
          return (
            <div key={ag.id} className="card" data-testid={`agent-card-${ag.id}`}>
              <div className="section-title-row">
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Cpu size={16} />
                  <strong style={{ fontSize: 14.5 }}>{ag.display_name}</strong>
                  <span className="pill mono">{ag.id}</span>
                  <span className="pill mono">{ag.transport}</span>
                  {renderStatusPill(ag)}
                </div>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busyId !== null}
                    onClick={() => handleProbe(ag)}
                  >
                    <Radar size={12} />
                    受控本地探测
                  </button>
                  {!ag.is_simulated && (
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      disabled={busyId !== null}
                      onClick={() => handleSave(ag)}
                    >
                      <Save size={12} />
                      保存配置
                    </button>
                  )}
                </div>
              </div>

              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>{ag.notes}</div>

              {/* Status & Missing Requirements */}
              <div
                style={{
                  padding: '8px 11px',
                  borderRadius: 7,
                  background: 'var(--bg-elevated)',
                  border: '1px solid var(--border)',
                  fontSize: 12,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                }}
              >
                <div>
                  <strong>检测说明：</strong>
                  {ag.probe_message}
                  {ag.probe_version && (
                    <span className="mono" style={{ marginLeft: 8, color: 'var(--text-muted)' }}>
                      ({ag.probe_version})
                    </span>
                  )}
                </div>
                <div style={{ color: 'var(--text-muted)', fontSize: 11.5 }}>
                  配置来源：<span className="mono">{ag.config_source}</span> · 真实派单：
                  <strong>{ag.can_dispatch_real_task ? '允许' : '禁止（M0 仅模拟）'}</strong>
                </div>
                {ag.missing_requirements.length > 0 && (
                  <div style={{ color: 'var(--warn-fg)', display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                    <ShieldAlert size={13} />
                    <span>缺失条件：{ag.missing_requirements.join('；')}</span>
                  </div>
                )}
              </div>

              {/* Editable Runtime & Role Config */}
              {!ag.is_simulated && (
                <>
                <div className="grid-3">
                  <div>
                    <label style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>可执行程序</label>
                    <input
                      className="input-clean mono"
                      style={{ marginTop: 3, fontSize: 12 }}
                      value={d.executable}
                      placeholder={ag.id === 'deepseek' ? '例如：pnpm（不假定全局安装）' : ag.id}
                      onChange={(e) => patchDraft(ag, { executable: e.target.value })}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>启动参数（空格分隔）</label>
                    <input
                      className="input-clean mono"
                      style={{ marginTop: 3, fontSize: 12 }}
                      value={d.argsStr}
                      onChange={(e) => patchDraft(ag, { argsStr: e.target.value })}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                      运行程序目录 runtime_cwd（可独立于任务目录）
                    </label>
                    <input
                      className="input-clean mono"
                      style={{ marginTop: 3, fontSize: 12 }}
                      value={d.runtime_cwd}
                      placeholder="留空则使用受控工作区"
                      onChange={(e) => patchDraft(ag, { runtime_cwd: e.target.value })}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>分配角色（可自由切换）</label>
                    <select
                      className="select-clean"
                      style={{ marginTop: 3, width: '100%' }}
                      value={d.role_default}
                      onChange={(e) =>
                        patchDraft(ag, {
                          role_default: e.target.value as 'author' | 'reviewer' | 'extra_reviewer',
                        })
                      }
                    >
                      <option value="author">作者 (author)</option>
                      <option value="reviewer">审核 (reviewer)</option>
                      <option value="extra_reviewer">额外审核 (extra_reviewer)</option>
                    </select>
                  </div>
                  <div>
                    <label style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>所选模型（禁止静默回退）</label>
                    <select
                      className="select-clean mono"
                      style={{ marginTop: 3, width: '100%' }}
                      value={d.model_id}
                      onChange={(e) => patchDraft(ag, { model_id: e.target.value })}
                    >
                      {ag.available_models.map((m) => (
                        <option key={m} value={m}>
                          {m}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                      思考强度（按所选模型支持档位）
                    </label>
                    <select
                      className="select-clean"
                      style={{ marginTop: 3, width: '100%' }}
                      value={d.reasoning_effort}
                      onChange={(e) => patchDraft(ag, { reasoning_effort: e.target.value })}
                    >
                      {(ag.supported_efforts_by_model?.[d.model_id] || ag.supported_efforts || ['medium']).map(
                        (ef) => (
                          <option key={ef} value={ef}>
                            {formatEffortLabel(ef)} ({ef})
                          </option>
                        )
                      )}
                    </select>
                  </div>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: -2 }}>
                  <div>
                    <label style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                      本地候选模型列表（逗号分隔；M1/M2 实连探测后自动从账户拉取实际可用 ID）
                    </label>
                    <input
                      className="input-clean mono"
                      style={{ marginTop: 3, fontSize: 12 }}
                      value={d.available_models_str}
                      onChange={(e) => patchDraft(ag, { available_models_str: e.target.value })}
                    />
                  </div>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, cursor: 'pointer' }}>
                    <input
                      type="checkbox"
                      checked={d.allow_external_send}
                      onChange={(e) => patchDraft(ag, { allow_external_send: e.target.checked })}
                    />
                    允许向外部模型发送授权材料（默认关闭）
                  </label>
                </div>
                </>
              )}

              {/* 3-Layer Capability Matrix (Protocol / Selected Model / Verified Isolation) */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--text-muted)' }}>
                  能力矩阵（协议支持 · 模型可用性 · 本机隔离实测分开标识）
                </div>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  {Object.entries(ag.capabilities.protocol_support).map(([k, v]) => (
                    <span key={k} className={`pill ${v ? 'pill-pass' : ''}`} style={{ fontSize: 11 }}>
                      {v ? <CheckCircle2 size={11} /> : <XCircle size={11} />}
                      {CAP_LABELS[k] || k}
                    </span>
                  ))}
                  <span
                    className={`pill ${
                      ag.capabilities.model_available.selected_model_vision ? 'pill-accent' : 'pill-warn'
                    }`}
                    style={{ fontSize: 11 }}
                  >
                    当前模型读图：
                    {ag.capabilities.model_available.selected_model_vision ? '声明支持' : '不支持'}
                  </span>
                  <span
                    className={`pill ${ag.capabilities.verified_local_isolation ? 'pill-pass' : 'pill-fail'}`}
                    style={{ fontSize: 11 }}
                  >
                    本机隔离实测：{ag.capabilities.verified_local_isolation ? '已验证' : '未验证'}
                  </span>
                </div>
              </div>

              {/* T09 Contract Replay Test Triggers */}
              {!ag.is_simulated && (
                <div
                  style={{
                    borderTop: '1px solid var(--border)',
                    paddingTop: 10,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 8,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <span style={{ fontSize: 12, fontWeight: 600 }}>离线契约回放测试（T09 · 仅模拟）：</span>
                    {(
                      [
                        ['normal', '正常回放'],
                        ['permission_denied', '权限受拒'],
                        ['no_vision', '无读图能力'],
                        ['missing_auth', '缺少登录'],
                      ] as const
                    ).map(([sc, lbl]) => (
                      <button
                        key={sc}
                        type="button"
                        className="btn btn-sm"
                        disabled={busyId !== null}
                        onClick={() => handleSimulate(ag, sc)}
                      >
                        <Play size={11} />
                        {lbl}
                      </button>
                    ))}
                  </div>

                  {sim && (
                    <div
                      style={{
                        padding: 9,
                        borderRadius: 7,
                        background: 'var(--bg-elevated)',
                        border: '1px solid var(--sim-border)',
                        fontSize: 11.5,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 4,
                      }}
                    >
                      <div style={{ fontWeight: 600, color: 'var(--sim-fg)' }}>
                        模拟回放结果（场景：{sim.scenario} · 不记作真实在线探测）
                      </div>
                      {sim.events.map((ev) => (
                        <div key={ev.event_id} className="mono" style={{ fontSize: 11 }}>
                          [{ev.event_type}] {String(ev.payload.message || ev.payload.text || ev.payload.detail || ev.payload.summary || ev.payload.title || ev.payload.status)}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
