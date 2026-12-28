import { useState } from 'react';
import {
  Bell,
  CheckCircle2,
  Cpu,
  FolderInput,
  Globe,
  Monitor,
  Play,
  Radar,
  Save,
  ShieldAlert,
} from 'lucide-react';
import { api } from '../api/client';
import { getDesktopBridge } from '../api/desktopBridge';
import { LOCALE_OPTIONS, useI18n, type LocaleCode } from '../i18n';
import type {
  AgentProfile,
  EventData,
  ThemePreference,
} from '../types/workbench';
import { CAP_STATUS_LABELS, formatEffortLabel } from './ModelEffortBar';

interface SettingsAgentsViewProps {
  taskId: string | null;
  agents: AgentProfile[];
  themePref: ThemePreference;
  closeBehavior: 'tray_when_active' | 'always_tray';
  notificationsEnabled: boolean;
  dataDir: string;
  onChangeTheme: (pref: ThemePreference) => void;
  onChangeCloseBehavior: (b: 'tray_when_active' | 'always_tray') => void;
  onChangeNotifications: (enabled: boolean) => void;
  onRefreshAgents: () => Promise<void>;
  onRefreshAll: () => Promise<void>;
  onToast: (msg: string) => void;
}

export function SettingsAgentsView({
  taskId,
  agents,
  themePref,
  closeBehavior,
  notificationsEnabled,
  dataDir,
  onChangeTheme,
  onChangeCloseBehavior,
  onChangeNotifications,
  onRefreshAgents,
  onRefreshAll,
  onToast,
}: SettingsAgentsViewProps) {
  const { locale, setLocale, t } = useI18n();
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
  const [legacyPath, setLegacyPath] = useState('');
  const [migrationMsg, setMigrationMsg] = useState<string | null>(null);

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
    patch: Partial<ReturnType<typeof getDraft>>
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
      onToast(`${ag.display_name} 配置已保存`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存配置失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleAutoDiscover = async () => {
    setBusyId('auto_discover');
    try {
      const res = await api.autoDiscoverAgents();
      await onRefreshAgents();
      const found = res.agents.filter(
        (a) => !a.is_simulated && (a.probe_status === 'verified_ready' || a.probe_status === 'detected_unverified_isolation')
      );
      onToast(
        found.length > 0
          ? `检测到 ${found.length} 个本地 CLI（${found.map((a) => a.display_name).join('、')}），请执行“隔离抽检”以启用真实调用`
          : '未在常见目录中检测到已安装的本机 CLI'
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : '自动检测失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleProbe = async (ag: AgentProfile) => {
    setBusyId(`probe_${ag.id}`);
    try {
      const res = await api.probeAgent(ag.id);
      await onRefreshAgents();
      onToast(`${ag.display_name} 探测完成：${res.agent.probe_message}`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '探测失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleVerifyIsolation = async (ag: AgentProfile) => {
    setBusyId(`iso_${ag.id}`);
    try {
      const res = await api.verifyAgentIsolation(ag.id);
      await onRefreshAgents();
      onToast(
        res.ok
          ? `${ag.display_name} 协议握手与临时哨兵只读抽检通过`
          : `${ag.display_name} 隔离抽检未通过：${String(res.verification?.error || res.agent?.probe_message || '')}`
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : '隔离抽检失败');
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
        task_id: taskId || 'task-demo-01',
        scenario,
        artifact_id: 'N2',
        revision_id: 'rev_n2_v1',
      });
      setSimLogs((prev) => ({
        ...prev,
        [ag.id]: { scenario, events: res.simulation.events },
      }));
      onToast(`${ag.display_name} 模拟回放 (${scenario}) 完成（不计作实测在线）`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '回放失败');
    } finally {
      setBusyId(null);
    }
  };

  const handlePickLegacyDir = async () => {
    const bridge = getDesktopBridge();
    if (bridge) {
      const picked = await bridge.pickDirectory('选择旧版 MIRA 的 runtime 目录');
      if (picked.ok && picked.path) {
        setLegacyPath(picked.path);
      }
    }
  };

  const handleMigrateLegacy = async () => {
    if (!legacyPath.trim()) return;
    setBusyId('migrate');
    try {
      const res = await api.migrateLegacyRuntime(legacyPath.trim());
      setMigrationMsg(
        res.status === 'already_migrated'
          ? '该目录已导入过，本次自动跳过（幂等保护，未产生重复数据）。'
          : `安全迁移完成：目标空间 ${res.target_mode}，已备份至 ${res.backup_dir || '本地备份目录'}。`
      );
      await onRefreshAll();
      onToast('旧版数据安全迁移完成');
    } catch (err) {
      setMigrationMsg(err instanceof Error ? err.message : '迁移失败，原目录未被改动');
      onToast('旧版数据迁移失败，原数据已完整保留');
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
        <div>
          <h1 className="page-h1">设置</h1>
          <div className="page-sub">外观与桌面行为、用户数据目录迁移，以及四种 Agent 接入与原生能力矩阵</div>
        </div>

        {/* Desktop Appearance & Lifecycle Preferences */}
        <div className="card">
          <strong style={{ fontSize: 15, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <Monitor size={15} />
            外观与 Windows 桌面行为
          </strong>
          <div className="grid-3">
            <div>
              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginBottom: 6 }}>主题模式（纯色，无毛玻璃）</div>
              <div className="topbar-tabs" style={{ width: '100%', justifyContent: 'space-between' }}>
                {([
                  ['dark', t('settings.themeDark')],
                  ['light', t('settings.themeLight')],
                  ['system', t('settings.themeSystem')],
                ] as const).map(([val, lbl]) => (
                  <button
                    key={val}
                    type="button"
                    data-testid={`theme-opt-${val}`}
                    className={`tab-btn ${themePref === val ? 'active' : ''}`}
                    style={{ flex: 1, justifyContent: 'center' }}
                    onClick={() => onChangeTheme(val)}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginBottom: 6, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                <Globe size={13} />
                {t('settings.languageLabel')}
              </div>
              <select
                className="select-clean"
                style={{ width: '100%' }}
                data-testid="settings-language-select"
                value={locale}
                onChange={(e) => setLocale(e.target.value as LocaleCode)}
              >
                {LOCALE_OPTIONS.map((opt) => (
                  <option key={opt.code} value={opt.code}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginBottom: 6 }}>点击关闭窗口时</div>
              <select
                className="select-clean"
                style={{ width: '100%' }}
                value={closeBehavior}
                onChange={(e) =>
                  onChangeCloseBehavior(e.target.value as 'tray_when_active' | 'always_tray')
                }
              >
                <option value="tray_when_active">有任务或待审批时最小化到托盘，空闲时直接退出</option>
                <option value="always_tray">始终最小化到系统托盘（通过托盘菜单退出）</option>
              </select>
            </div>

            <div>
              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginBottom: 6 }}>系统通知</div>
              <label
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '6px 10px',
                  borderRadius: 'var(--radius-sm)',
                  background: 'var(--bg-canvas)',
                  border: '1px solid var(--border)',
                  fontSize: 12.5,
                }}
              >
                <input
                  type="checkbox"
                  checked={notificationsEnabled}
                  onChange={(e) => onChangeNotifications(e.target.checked)}
                />
                <Bell size={13} />
                <span>待审批与完成提醒（默认不显示正文和路径）</span>
              </label>
            </div>
          </div>

          <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
            当前本地数据目录（与程序安装目录完全分离，升级卸载不删数据）：{dataDir || '%LOCALAPPDATA%\\MIRA'}
          </div>
        </div>

        {/* Safe Legacy Data Migration (T23) */}
        <div className="card">
          <strong style={{ fontSize: 14.5, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <FolderInput size={15} />
            旧版数据安全导入（先校验并备份，不改动原目录）
          </strong>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <input
              className="input-clean mono"
              style={{ flex: 1, minWidth: 260, fontSize: 12.5 }}
              placeholder="输入旧版 runtime 目录路径…"
              value={legacyPath}
              onChange={(e) => setLegacyPath(e.target.value)}
            />
            {getDesktopBridge() && (
              <button type="button" className="btn" onClick={() => void handlePickLegacyDir()}>
                选择目录
              </button>
            )}
            <button
              type="button"
              className="btn btn-primary"
              disabled={busyId === 'migrate' || !legacyPath.trim()}
              onClick={() => void handleMigrateLegacy()}
            >
              备份并安全导入
            </button>
          </div>
          {migrationMsg && (
            <div style={{ fontSize: 12.5, color: 'var(--pass-fg)' }}>{migrationMsg}</div>
          )}
        </div>

        {/* Four-Agent Architecture + Native Capabilities Matrix */}
        <div className="section-title-row" style={{ marginTop: 4 }}>
          <div style={{ fontWeight: 700, fontSize: 16 }}>
            {t('settings.agentsTitle')}（Codex · Neon · DeepSeek · Kimi + Replay）
          </div>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            data-testid="auto-discover-cli-btn"
            disabled={busyId !== null}
            onClick={() => void handleAutoDiscover()}
          >
            <Radar size={13} />
            {busyId === 'auto_discover' ? t('settings.discovering') : t('settings.autoDiscover')}
          </button>
        </div>

        {agents.map((ag) => {
          const d = getDraft(ag);
          const sim = simLogs[ag.id];
          const nativeCaps = Object.entries(ag.native_capabilities || {});
          return (
            <div key={ag.id} className="card" data-testid={`agent-card-${ag.id}`}>
              <div className="section-title-row">
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Cpu size={16} />
                  <strong style={{ fontSize: 14.5 }}>{ag.display_name}</strong>
                  <span className="pill mono">{ag.transport}</span>
                  {renderStatusPill(ag)}
                </div>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busyId !== null}
                    onClick={() => void handleProbe(ag)}
                  >
                    <Radar size={12} />
                    受控本地探测
                  </button>
                  {!ag.is_simulated && (
                    <button
                      type="button"
                      className="btn btn-sm"
                      data-testid={`verify-isolation-${ag.id}`}
                      disabled={busyId !== null}
                      onClick={() => void handleVerifyIsolation(ag)}
                    >
                      <CheckCircle2 size={12} />
                      隔离抽检
                    </button>
                  )}
                  {!ag.is_simulated && (
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      disabled={busyId !== null}
                      onClick={() => void handleSave(ag)}
                    >
                      <Save size={12} />
                      保存配置
                    </button>
                  )}
                </div>
              </div>

              <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>{ag.notes}</div>

              <div
                style={{
                  padding: '9px 12px',
                  borderRadius: 'var(--radius-sm)',
                  background: 'var(--bg-canvas)',
                  border: '1px solid var(--border)',
                  fontSize: 12.5,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                }}
              >
                <div>
                  <strong>检测结论：</strong>
                  {ag.probe_message}
                </div>
                {ag.missing_requirements.length > 0 && (
                  <div style={{ color: 'var(--warn-fg)', display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                    <ShieldAlert size={13} />
                    <span>当前缺失条件：{ag.missing_requirements.join('；')}</span>
                  </div>
                )}
              </div>

              {/* Native Capabilities Matrix (Section 6.3) */}
              {nativeCaps.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {nativeCaps.map(([k, entry]) => {
                    const meta = CAP_STATUS_LABELS[entry.status] || { label: entry.status, cls: 'pill' };
                    return (
                      <span key={k} className={`pill ${meta.cls}`} title={entry.note || ''}>
                        {entry.label || k}：{meta.label}
                      </span>
                    );
                  })}
                </div>
              )}

              {!ag.is_simulated && (
                <div className="grid-3">
                  <div>
                    <label style={{ fontSize: 12, color: 'var(--text-muted)' }}>可执行程序</label>
                    <input
                      className="input-clean mono"
                      style={{ marginTop: 3, fontSize: 12 }}
                      value={d.executable}
                      onChange={(e) => patchDraft(ag, { executable: e.target.value })}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: 12, color: 'var(--text-muted)' }}>默认模型</label>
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
                    <label style={{ fontSize: 12, color: 'var(--text-muted)' }}>思考强度</label>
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
              )}

              {/* Replay Contract Verification Controls */}
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>契约回放检验：</span>
                {(['normal', 'permission_denied', 'no_vision', 'missing_auth'] as const).map((sc) => (
                  <button
                    key={sc}
                    type="button"
                    className="btn btn-sm"
                    disabled={busyId !== null}
                    onClick={() => void handleSimulate(ag, sc)}
                  >
                    <Play size={11} />
                    {sc === 'normal'
                      ? '正常'
                      : sc === 'permission_denied'
                      ? '权限受拒'
                      : sc === 'no_vision'
                      ? '无读图'
                      : '缺登录'}
                  </button>
                ))}
              </div>

              {sim && (
                <div
                  style={{
                    padding: '8px 10px',
                    borderRadius: 7,
                    background: 'var(--bg-canvas)',
                    border: '1px solid var(--border)',
                    fontSize: 12,
                  }}
                >
                  <strong>模拟回放结果（{sim.scenario}，不计作实测在线）：</strong>
                  {sim.events.map((e) => (
                    <div key={e.event_id} className="mono" style={{ fontSize: 11.5, color: 'var(--text-secondary)' }}>
                      [{e.event_type}] {String(e.payload.text || e.payload.message || e.payload.summary || JSON.stringify(e.payload))}
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
