import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  BookmarkPlus,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Image as ImageIcon,
  Layers,
  Send,
  ShieldAlert,
  Square,
  Wrench,
} from 'lucide-react';
import { api } from '../api/client';
import { getDesktopBridge } from '../api/desktopBridge';
import type {
  AgentProfile,
  ApprovalItem,
  DispatchRecord,
  ProjectSummary,
  ProjectTaskItem,
  WorkspaceMode,
} from '../types/workbench';
import { MathFormula } from './MathFormula';
import { CurrentAgentCapabilitiesMenu, ModelEffortPopover } from './ModelEffortBar';

interface MainDispatchViewProps {
  workspaceMode: WorkspaceMode;
  project: ProjectSummary;
  task: ProjectTaskItem;
  agents: AgentProfile[];
  activeAgentId: string;
  onSelectAgent: (agentId: string) => void;
  onRefreshAgents: () => Promise<void>;
  onRefreshAll: () => Promise<void>;
  onOpenResults: () => void;
  onOpenInboxItem: (approvalId: string) => void;
  onToast: (msg: string) => void;
}

const STEP_STATUS_MAP: Record<string, { label: string; cls: string }> = {
  completed: { label: '已完成', cls: 'pill-pass' },
  running: { label: '执行中', cls: 'pill-accent' },
  awaiting_decision: { label: '待你确认', cls: 'pill-warn' },
  rejected_revision: { label: '发现问题·已退回修订', cls: 'pill-warn' },
  blocked_unavailable: { label: '指定 Agent 不可用', cls: 'pill-fail' },
  failed: { label: '失败', cls: 'pill-fail' },
  cancelled: { label: '已取消', cls: 'pill' },
  pending: { label: '排队中', cls: 'pill' },
};

const DISPATCH_STATUS_MAP: Record<string, { label: string; cls: string }> = {
  completed: { label: '已完成汇总', cls: 'pill-pass' },
  awaiting_decision: { label: '等待你的决定', cls: 'pill-warn' },
  running: { label: '协作推进中', cls: 'pill-accent' },
  failed: { label: '已阻塞 / 失败', cls: 'pill-fail' },
  completed_with_dissent: { label: '已交付（含未解分歧）', cls: 'pill-warn' },
  cancelled: { label: '已取消', cls: 'pill' },
};

function formatDissentItem(item: string | Record<string, unknown>): string {
  if (typeof item === 'string') return item;
  const parts = [item.agent || item.role, item.summary || item.reason || item.detail].filter(Boolean);
  return parts.length > 0 ? parts.join('：') : JSON.stringify(item);
}

export function MainDispatchView({
  workspaceMode,
  project,
  task,
  agents,
  activeAgentId,
  onSelectAgent,
  onRefreshAgents,
  onRefreshAll,
  onOpenResults,
  onOpenInboxItem,
  onToast,
}: MainDispatchViewProps) {
  const [dispatches, setDispatches] = useState<DispatchRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [goalInput, setGoalInput] = useState('');
  const [dispatchMode, setDispatchMode] = useState<'auto_dispatch' | 'direct_agent'>('auto_dispatch');
  const [submitting, setSubmitting] = useState(false);
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});
  const [decisionBusyId, setDecisionBusyId] = useState<string | null>(null);
  const [decisionReasons, setDecisionReasons] = useState<Record<string, string>>({});
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const realAgents = agents.filter((a) => a.id !== 'replay');
  const currentAgent = realAgents.find((a) => a.id === activeAgentId) || realAgents[0];

  const loadDispatches = async () => {
    try {
      const res = await api.getTaskDispatch(task.id);
      setDispatches(Array.isArray(res.history) ? res.history : []);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载主对话记录失败');
      setDispatches([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setLoading(true);
    void loadDispatches();
  }, [task.id]);

  const copyId = async (id: string) => {
    const bridge = getDesktopBridge();
    if (bridge) {
      await bridge.copyText(id);
    } else {
      await navigator.clipboard?.writeText(id).catch(() => undefined);
    }
    setCopiedId(id);
    window.setTimeout(() => setCopiedId((cur) => (cur === id ? null : cur)), 1500);
  };

  const handleSubmitGoal = async (overrideGoal?: string, scenarioOverride = 'auto') => {
    const text = (overrideGoal ?? goalInput).trim();
    if (!text) return;
    setSubmitting(true);
    try {
      const res = await api.submitDispatch(task.id, {
        goal_text: text,
        mode: dispatchMode,
        pinned_agent_id: dispatchMode === 'direct_agent' ? activeAgentId : null,
        scenario: scenarioOverride,
      });
      if (!overrideGoal) setGoalInput('');
      await loadDispatches();
      await onRefreshAll();
      const st = res.state?.status;
      if (st === 'awaiting_decision') {
        onToast('有一项关键操作需要你的确认，已直接在主对话展示（与“待我处理”同步）');
      } else if (st === 'completed') {
        onToast('协作已完成并汇总结果（手动开启子会话 0 次，手动转述 0 次）');
      }
      window.setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: 'smooth' }), 80);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '提交目标失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleInlineDecision = async (apr: ApprovalItem, choice: string) => {
    setDecisionBusyId(apr.id);
    try {
      const reason = (decisionReasons[apr.id] || '').trim() || `在主对话中确认：${choice}`;
      if (apr.category === 'execution_permission') {
        await api.decideExecutionPermission(apr.run_id || 'run_inline', apr.id, {
          decision: choice === 'reject' ? 'reject' : 'allow_once',
          reason,
          expected_version: apr.version,
          expected_project_id: apr.project_id,
          expected_session_id: apr.session_id || undefined,
        });
      } else {
        await api.decideInboxItem(apr.id, {
          decision_choice: choice,
          reason,
          expected_version: apr.version,
          expected_project_id: apr.project_id,
        });
      }
      await loadDispatches();
      await onRefreshAll();
      onToast(
        choice === 'reject'
          ? '已拒绝该操作，对应支线已停止'
          : '已确认放行本次操作，系统已继续推进并同步更新“待我处理”'
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : '审批处理失败');
      await loadDispatches();
    } finally {
      setDecisionBusyId(null);
    }
  };

  const handleSaveToRecord = async (d: DispatchRecord) => {
    try {
      const fs = d.final_summary || {};
      const hasVerified = d.status === 'completed' && (d.dissent?.length || 0) === 0;
      await api.createRecord(project.id, {
        question: d.goal_text,
        statement: fs.conclusion || fs.answer || fs.headline || d.progress_summary,
        record_type: 'conclusion',
        status: hasVerified ? 'verified' : 'pending_verify',
        limitations: [...(fs.limitations || []), ...(d.unverified || [])],
        decision_reason: `来自主对话汇总（分工步骤 ${(d.steps || []).length} 步）`,
        evidence_version: hasVerified ? `dispatch_v${d.plan_version}` : '',
        evidence_sha256: hasVerified ? `sha_${d.id}` : '',
        task_id: task.id,
      });
      await onRefreshAll();
      onToast(hasVerified ? '已保存为“已核实”科研记录' : '已保存为“待验证”科研记录');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存科研记录失败');
    }
  };

  const handleCancelDispatch = async (dispatchId: string) => {
    try {
      await api.cancelDispatch(task.id, dispatchId);
      await loadDispatches();
      await onRefreshAll();
      onToast('已取消本次协作任务');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '取消任务失败');
    }
  };

  const activeRunning = dispatches.find((d) => d.status === 'running' || d.status === 'awaiting_decision');

  return (
    <div className="dispatch-shell" data-testid="main-dispatch-view">
      {/* Main Centered Conversation Scroll */}
      <div className="dispatch-scroll">
        <div className="dispatch-column">
          {loading ? (
            <div style={{ color: 'var(--text-muted)', textAlign: 'center', padding: '48px 0' }}>
              正在读取主对话记录…
            </div>
          ) : dispatches.length === 0 ? (
            <div
              style={{
                padding: '40px 16px 20px',
                display: 'flex',
                flexDirection: 'column',
                gap: 14,
              }}
            >
              <div style={{ fontSize: 22, fontWeight: 700, color: 'var(--text-primary)' }}>
                {project.name} · {task.title}
              </div>
              <div style={{ fontSize: 15, color: 'var(--text-secondary)', lineHeight: 1.7 }}>
                只需在下方说清研究目标，MIRA 会自动规划分工、执行独立数值复算并在发现问题时触发自动修正，最终在同一窗口汇总交付结果。需要你拍板的权限或科研裁决也会直接呈现在对话中。
              </div>

              {workspaceMode === 'demo' && (
                <div
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 8,
                    marginTop: 8,
                    padding: 14,
                    borderRadius: 'var(--radius-md)',
                    background: 'var(--bg-elevated)',
                    border: '1px solid var(--border)',
                  }}
                >
                  <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-muted)' }}>
                    快速验证主流程（离线合成示例）
                  </div>
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn btn-sm"
                      data-testid="quick-goal-t29"
                      disabled={submitting}
                      onClick={() =>
                        void handleSubmitGoal(
                          '核算 B0 双窗占有数并校对公式，核对通过后汇总组会结论',
                          't29_wrong_denom_autofix'
                        )
                      }
                    >
                      全自动复核与纠错（T29）
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      data-testid="quick-goal-t30"
                      disabled={submitting}
                      onClick={() =>
                        void handleSubmitGoal(
                          '并行核对计数表并决定两批触发是否分开报告',
                          'branch_decision'
                        )
                      }
                    >
                      支线决定 + 并行推进（T30）
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      data-testid="quick-goal-t33"
                      disabled={submitting}
                      onClick={() =>
                        void handleSubmitGoal(
                          '检查高噪窗口是否存在未解系统误差并如实汇报分歧',
                          'dissent_and_failure'
                        )
                      }
                    >
                      分歧与失败如实呈现（T33）
                    </button>
                  </div>
                </div>
              )}
            </div>
          ) : (
            dispatches.map((d) => {
              const stMeta = DISPATCH_STATUS_MAP[d.status] || { label: d.status, cls: 'pill' };
              const stepsOpen = Boolean(expandedSteps[d.id]);
              const steps = Array.isArray(d.steps) ? d.steps : [];
              const pendingAprs = (Array.isArray(d.approvals) ? d.approvals : []).filter(
                (a) => a.status === 'pending'
              );
              const fs = d.final_summary || {};
              const hasDelivery = Boolean(fs.headline || fs.conclusion || fs.answer || fs.blocked_reason);
              const dissentList = Array.isArray(d.dissent) ? d.dissent : [];
              const unverifiedList = Array.isArray(d.unverified) ? d.unverified : [];

              return (
                <div key={d.id} className="dispatch-turn" data-testid={`dispatch-card-${d.id}`}>
                  {/* User Goal Bubble */}
                  <div className="goal-bubble">{d.goal_text}</div>

                  {/* Calm 1-line Verifiable Progress Strip + Collapsible Steps Drawer */}
                  <div className="progress-strip">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flexWrap: 'wrap' }}>
                      <span className={`pill ${stMeta.cls}`}>{stMeta.label}</span>
                      <span style={{ color: 'var(--text-primary)', fontWeight: 500 }}>
                        {d.progress_summary}
                      </span>
                      {workspaceMode === 'demo' && (
                        <span className="pill pill-sim" style={{ fontSize: 10.5 }}>
                          离线示例
                        </span>
                      )}
                    </div>
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      data-testid={`toggle-steps-${d.id}`}
                      onClick={() =>
                        setExpandedSteps((prev) => ({ ...prev, [d.id]: !prev[d.id] }))
                      }
                    >
                      {stepsOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                      <Layers size={13} />
                      {stepsOpen ? '收起分工' : `展开分工 (${steps.length})`}
                    </button>
                  </div>

                  {/* Collapsible Step DAG Details (Collapsed by default!) */}
                  {stepsOpen && (
                    <div className="steps-drawer" data-testid={`steps-drawer-${d.id}`}>
                      {steps.map((step, idx) => {
                        const sm = STEP_STATUS_MAP[step.status] || { label: step.status, cls: 'pill' };
                        const outSummary =
                          step.output && typeof step.output === 'object'
                            ? String(
                                step.output.summary ||
                                  step.output.note ||
                                  step.output.error ||
                                  step.expected_deliverable ||
                                  ''
                              )
                            : step.expected_deliverable || '';
                        return (
                          <div key={step.id} className="step-row">
                            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                                <strong style={{ fontSize: 13 }}>
                                  {idx + 1}. {step.title}
                                </strong>
                                <span className="pill" style={{ fontSize: 11 }}>
                                  {step.agent_profile_id || 'system'} · {step.bound_role}
                                </span>
                              </div>
                              <span className={`pill ${sm.cls}`}>{sm.label}</span>
                            </div>
                            {outSummary && (
                              <div style={{ color: 'var(--text-secondary)', fontSize: 12.5 }}>
                                {outSummary}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {/* Inline Necessary Decision Cards (Shared 1:1 approval.id with Inbox — T30) */}
                  {pendingAprs.map((apr) => {
                    const files = Array.isArray(apr.affected_files) ? apr.affected_files : [];
                    const opts = Array.isArray(apr.options) ? apr.options : [];
                    return (
                      <div
                        key={apr.id}
                        className="inline-decision-card"
                        data-testid={`inline-approval-${apr.id}`}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                            <ShieldAlert size={16} style={{ color: 'var(--warn-fg)' }} />
                            <strong>{apr.title}</strong>
                            <span className="pill pill-warn">{apr.category_label}</span>
                          </div>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => onOpenInboxItem(apr.id)}
                          >
                            在“待我处理”中查看详情
                          </button>
                        </div>

                        <div style={{ color: 'var(--text-secondary)' }}>{apr.summary}</div>

                        <div className="detail-kv-grid">
                          <span className="detail-kv-label">所属项目</span>
                          <span>{apr.project_name}</span>
                          <span className="detail-kv-label">工作目录</span>
                          <span className="mono" style={{ fontSize: 12 }}>
                            {apr.working_dir || project.authorized_root}
                          </span>
                          <span className="detail-kv-label">具体动作</span>
                          <span className="mono" style={{ fontSize: 12 }}>
                            {String(apr.action_detail?.command || apr.action_detail?.action || apr.title)}
                          </span>
                          <span className="detail-kv-label">受影响文件</span>
                          <span className="mono" style={{ fontSize: 12 }}>
                            {files.length > 0 ? files.join('，') : '无新增写入文件'}
                          </span>
                          <span className="detail-kv-label">外发对象</span>
                          <span>
                            {!apr.outbound_target || apr.outbound_target === 'none'
                              ? '无外发（仅本地）'
                              : apr.outbound_target}
                          </span>
                        </div>

                        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                          <input
                            className="input-clean"
                            style={{ flex: 1, minWidth: 200, padding: '6px 10px', fontSize: 12.5 }}
                            placeholder="可选：补充确认或拒绝理由…"
                            value={decisionReasons[apr.id] || ''}
                            onChange={(e) =>
                              setDecisionReasons((prev) => ({ ...prev, [apr.id]: e.target.value }))
                            }
                          />
                          {apr.category === 'execution_permission' ? (
                            <>
                              <button
                                type="button"
                                className="btn btn-primary"
                                data-testid={`inline-allow-${apr.id}`}
                                disabled={decisionBusyId === apr.id}
                                onClick={() => void handleInlineDecision(apr, 'allow_once')}
                              >
                                仅允许本次
                              </button>
                              <button
                                type="button"
                                className="btn btn-danger"
                                data-testid={`inline-reject-${apr.id}`}
                                disabled={decisionBusyId === apr.id}
                                onClick={() => void handleInlineDecision(apr, 'reject')}
                              >
                                拒绝
                              </button>
                            </>
                          ) : (
                            opts.map((opt, i) => (
                              <button
                                key={opt}
                                type="button"
                                className={`btn btn-sm ${i === 0 ? 'btn-primary' : ''}`}
                                disabled={decisionBusyId === apr.id}
                                onClick={() => void handleInlineDecision(apr, opt)}
                              >
                                {opt}
                              </button>
                            ))
                          )}
                        </div>
                      </div>
                    );
                  })}

                  {/* Unified Delivery Card */}
                  {hasDelivery && (
                    <div className="delivery-card" data-testid={`delivery-card-${d.id}`}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                        <h3 className="delivery-headline">
                          {fs.headline || '协作汇总结论'}
                        </h3>
                        <span className={`pill ${stMeta.cls}`}>{fs.review_status || stMeta.label}</span>
                      </div>

                      <div style={{ color: 'var(--text-primary)', whiteSpace: 'pre-wrap' }}>
                        {fs.conclusion || fs.answer || fs.blocked_reason || d.progress_summary}
                      </div>

                      {fs.formula_tex && (
                        <div className="formula-box">
                          <MathFormula tex={fs.formula_tex} displayMode />
                        </div>
                      )}

                      {fs.correction_trace && (
                        <div
                          style={{
                            padding: '9px 12px',
                            borderRadius: 'var(--radius-sm)',
                            background: 'var(--teal-soft)',
                            border: '1px solid var(--pass-border)',
                            color: 'var(--pass-fg)',
                            fontSize: 13,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 4,
                          }}
                        >
                          <div style={{ fontWeight: 600, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                            <Wrench size={13} />
                            自动核验与修正记录
                          </div>
                          <div>{fs.correction_trace}</div>
                        </div>
                      )}

                      {dissentList.length > 0 && (
                        <div
                          style={{
                            padding: '9px 12px',
                            borderRadius: 'var(--radius-sm)',
                            background: 'var(--fail-bg)',
                            border: '1px solid var(--fail-border)',
                            color: 'var(--fail-fg)',
                            fontSize: 13,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 4,
                          }}
                        >
                          <div style={{ fontWeight: 600, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                            <AlertTriangle size={13} />
                            未解分歧 / 阻塞说明（系统不粉饰为通过）
                          </div>
                          {dissentList.map((item, i) => (
                            <div key={i}>· {formatDissentItem(item)}</div>
                          ))}
                        </div>
                      )}

                      {/* Verified vs Unverified Scope */}
                      {(fs.review_status || unverifiedList.length > 0 || (fs.limitations?.length || 0) > 0) && (
                        <div className="scope-strip">
                          <div className="scope-card">
                            <div className="scope-card-title" style={{ color: 'var(--pass-fg)' }}>
                              <CheckCircle2 size={13} />
                              核验结论与依据
                            </div>
                            <div style={{ color: 'var(--text-secondary)' }}>
                              {fs.review_status || '已完成当前步骤'}
                              {fs.evidence_links && fs.evidence_links.length > 0
                                ? ` · ${fs.evidence_links.map((x) => x.label).join('；')}`
                                : ''}
                            </div>
                          </div>
                          <div className="scope-card">
                            <div className="scope-card-title" style={{ color: 'var(--warn-fg)' }}>
                              <AlertTriangle size={13} />
                              未核实项与限制
                            </div>
                            <div style={{ color: 'var(--text-secondary)' }}>
                              {[...unverifiedList, ...(fs.limitations || [])].join('；') || '无'}
                            </div>
                          </div>
                        </div>
                      )}

                      {fs.untouched_artifacts && fs.untouched_artifacts.length > 0 && (
                        <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
                          未改动图件：{fs.untouched_artifacts.join('、')}
                        </div>
                      )}

                      {/* Next Actions */}
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', paddingTop: 2 }}>
                        {task.artifact_count > 0 && (
                          <button type="button" className="btn btn-sm" onClick={onOpenResults}>
                            <ImageIcon size={13} />
                            查看关联图件与公式
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => void handleSaveToRecord(d)}
                        >
                          <BookmarkPlus size={13} />
                          保存到科研记录
                        </button>
                        {workspaceMode === 'demo' && d.status === 'completed' && (
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            disabled={submitting}
                            onClick={() =>
                              void handleSubmitGoal('只更新讲稿，图不要动', 'followup_notes_only')
                            }
                          >
                            追问：只更新讲稿，图不要动
                          </button>
                        )}
                      </div>

                      {/* Quiet Technical Details Disclosure */}
                      <details className="tech-details">
                        <summary>
                          协同统计与技术详情（手动开启子会话 {d.subsession_opened_count ?? 0} 次 · 手动转述 {d.manual_relay_count ?? 0} 次）
                        </summary>
                        <div style={{ marginTop: 6, display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                          <span className="mono">dispatch_id: {d.id}</span>
                          <span className="mono">plan_version: v{d.plan_version}</span>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => void copyId(d.id)}
                          >
                            {copiedId === d.id ? <Check size={12} /> : <Copy size={12} />}
                            {copiedId === d.id ? '已复制' : '复制 ID'}
                          </button>
                        </div>
                      </details>
                    </div>
                  )}
                </div>
              );
            })
          )}
          <div ref={bottomRef} />
        </div>
      </div>

      {/* Single Unified Bottom Composer */}
      <div className="composer-dock">
        <div className="composer-box">
          <textarea
            className="composer-textarea"
            data-testid="dispatch-composer-input"
            placeholder="输入研究目标或追问（例如：核验 B0 响应占用率并汇总结果；或：只更新讲稿，图不要动）…"
            value={goalInput}
            onChange={(e) => setGoalInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                void handleSubmitGoal();
              }
            }}
          />

          <div className="composer-toolbar">
            <div className="composer-controls-left">
              <div className="topbar-tabs" style={{ padding: 2 }}>
                <button
                  type="button"
                  className={`tab-btn ${dispatchMode === 'auto_dispatch' ? 'active' : ''}`}
                  style={{ padding: '2px 9px', fontSize: 12 }}
                  onClick={() => setDispatchMode('auto_dispatch')}
                >
                  自动分派
                </button>
                <button
                  type="button"
                  className={`tab-btn ${dispatchMode === 'direct_agent' ? 'active' : ''}`}
                  style={{ padding: '2px 9px', fontSize: 12 }}
                  onClick={() => setDispatchMode('direct_agent')}
                >
                  指定 Agent
                </button>
              </div>

              <ModelEffortPopover
                agents={agents}
                activeAgentId={activeAgentId}
                onSelectAgent={onSelectAgent}
                onAgentsUpdated={onRefreshAgents}
                onToast={onToast}
                placement="up"
              />

              <CurrentAgentCapabilitiesMenu agent={currentAgent} placement="up" />
            </div>

            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              {activeRunning && (
                <button
                  type="button"
                  className="btn btn-sm btn-danger"
                  onClick={() => void handleCancelDispatch(activeRunning.id)}
                >
                  <Square size={12} />
                  取消当前任务
                </button>
              )}
              <button
                type="button"
                className="btn btn-primary"
                data-testid="dispatch-send-btn"
                disabled={submitting || !goalInput.trim()}
                onClick={() => void handleSubmitGoal()}
              >
                <Send size={13} />
                {submitting ? '协同推进中…' : '发送目标'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
