import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  BookmarkPlus,
  Check,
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
import { useI18n } from '../i18n';
import type {
  AgentProfile,
  ApprovalItem,
  DispatchRecord,
  ProjectInputCandidate,
  ProjectSummary,
  ProjectTaskItem,
  WorkspaceMode,
} from '../types/workbench';
import { DispatchFlowTree } from './DispatchFlowTree';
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

const DISPATCH_STATUS_MAP: Record<string, { label: string; cls: string }> = {
  completed: { label: '已完成汇总', cls: 'pill-pass' },
  awaiting_decision: { label: '等待你的决定', cls: 'pill-warn' },
  awaiting_input_confirmation: { label: '待确认输入样本', cls: 'pill-warn' },
  awaiting_evidence: { label: '等待补充证据', cls: 'pill-warn' },
  pending_independent_review: { label: '待独立复核', cls: 'pill-warn' },
  running: { label: '协作推进中', cls: 'pill-accent' },
  blocked: { label: '条件未满足·已阻断', cls: 'pill-fail' },
  blocked_missing_input: { label: '缺少项目输入', cls: 'pill-fail' },
  blocked_unavailable: { label: 'Agent 未实连', cls: 'pill-fail' },
  failed: { label: '复核未通过', cls: 'pill-fail' },
  completed_with_dissent: { label: '已交付（含未解分歧）', cls: 'pill-warn' },
  cancelled: { label: '已取消', cls: 'pill' },
};

const DECISION_OPTION_LABELS: Record<string, string> = {
  split_report: '分开报告',
  merge_report: '合并报告',
  request_more_evidence: '要求补充证据',
  defer: '暂缓决定',
  reopen: '重新打开',
  adopt_with_reason: '说明理由并采纳',
  reject_and_rework: '退回重做',
  allow_release: '同意按此口径发布',
  hold_release: '暂缓发布',
  allow_once: '仅允许本次',
  reject: '拒绝',
};

function formatDissentItem(item: string | Record<string, unknown>): string {
  if (typeof item === 'string') return item;
  const parts = [item.agent || item.role, item.summary || item.reason || item.detail].filter(Boolean);
  return parts.length > 0 ? parts.join('：') : JSON.stringify(item);
}

const INLINE_MATH_MAP: Record<string, string> = {
  Q_th: 'Q_{\\mathrm{th}}',
  'P₀^on': 'P_0^{\\mathrm{on}}',
  'P_0^on': 'P_0^{\\mathrm{on}}',
  'P₀^off': 'P_0^{\\mathrm{off}}',
  'P_0^off': 'P_0^{\\mathrm{off}}',
  μ_corr: '\\mu_{\\mathrm{corr}}',
  mu_corr: '\\mu_{\\mathrm{corr}}',
};

const INLINE_MATH_REGEX = /(Q_th|P₀\^on|P_0\^on|P₀\^off|P_0\^off|μ_corr|mu_corr)/g;

function ScientificText({ text }: { text: string }) {
  const parts = text.split(INLINE_MATH_REGEX);
  return (
    <>
      {parts.map((part, idx) => {
        const tex = INLINE_MATH_MAP[part];
        if (tex) {
          return <MathFormula key={idx} tex={tex} displayMode={false} />;
        }
        return <span key={idx}>{part}</span>;
      })}
    </>
  );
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
  const { t } = useI18n();
  const [dispatches, setDispatches] = useState<DispatchRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [goalInput, setGoalInput] = useState('');
  const [dispatchMode, setDispatchMode] = useState<'auto_dispatch' | 'direct_agent'>('auto_dispatch');
  const [submitting, setSubmitting] = useState(false);
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});
  const [decisionBusyId, setDecisionBusyId] = useState<string | null>(null);
  const [decisionReasons, setDecisionReasons] = useState<Record<string, string>>({});
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [projectInputs, setProjectInputs] = useState<ProjectInputCandidate[]>([]);
  const [selectedEvidenceRef, setSelectedEvidenceRef] = useState<string>('');
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const realAgents = agents.filter((a) => a.id !== 'replay');
  const currentAgent = realAgents.find((a) => a.id === activeAgentId) || realAgents[0];
  const verifiedAgents = realAgents.filter((a) => a.can_dispatch_real_task);
  const leadAgent =
    verifiedAgents.find((a) => a.id === activeAgentId) ||
    verifiedAgents.find((a) => a.id === 'antigravity') ||
    verifiedAgents[0] ||
    null;
  const asyncReviewer =
    leadAgent && verifiedAgents.length >= 2
      ? verifiedAgents.find((a) => a.id === 'codex' && a.id !== leadAgent.id) ||
        verifiedAgents.find((a) => a.id !== leadAgent.id) ||
        null
      : null;

  const hasRunningDispatch = dispatches.some((d) => d.status === 'running');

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

  // Live polling while any async Lead + Reviewer dispatch is running!
  useEffect(() => {
    if (!hasRunningDispatch) return;
    const timer = window.setInterval(() => {
      void api
        .getTaskDispatch(task.id)
        .then((res) => {
          const hist = Array.isArray(res.history) ? res.history : [];
          setDispatches(hist);
          if (!hist.some((d) => d.status === 'running')) {
            void onRefreshAll();
          }
        })
        .catch(() => undefined);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [hasRunningDispatch, task.id]);

  useEffect(() => {
    if (workspaceMode !== 'real') {
      setProjectInputs([]);
      setSelectedEvidenceRef('');
      return;
    }
    let alive = true;
    void api
      .listProjectInputs(project.id)
      .then((res) => {
        if (!alive) return;
        setProjectInputs(Array.isArray(res.inputs) ? res.inputs : []);
      })
      .catch(() => {
        if (alive) setProjectInputs([]);
      });
    return () => {
      alive = false;
    };
  }, [project.id, workspaceMode]);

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

  const handleSubmitGoal = async (
    overrideGoal?: string,
    scenarioOverride = 'auto',
    explicitTarget?: {
      input_files: string[];
      input_pointer?: string | null;
      expected_sha256?: string | null;
      confirm_dispatch_id?: string | null;
    }
  ) => {
    const text = (overrideGoal ?? goalInput).trim();
    if (!text) return;
    setSubmitting(true);
    try {
      let chosenFiles = explicitTarget?.input_files;
      let chosenPtr = explicitTarget?.input_pointer;
      let chosenSha = explicitTarget?.expected_sha256;
      const confirmDispId = explicitTarget?.confirm_dispatch_id;
      if (!chosenFiles && selectedEvidenceRef) {
        const found = projectInputs.find((x) => x.evidence_ref === selectedEvidenceRef);
        if (found) {
          chosenFiles = [found.rel_path];
          chosenPtr = found.pointer || null;
          chosenSha = found.sha256;
        }
      }
      const res = await api.submitDispatch(task.id, {
        goal_text: text,
        mode: dispatchMode,
        lead_agent_id: dispatchMode === 'auto_dispatch' ? (leadAgent?.id || activeAgentId || null) : null,
        pinned_agent_id: dispatchMode === 'direct_agent' ? activeAgentId : null,
        scenario: scenarioOverride,
        input_files: chosenFiles,
        input_pointer: chosenPtr,
        expected_sha256: chosenSha,
        confirm_dispatch_id: confirmDispId,
        async_mode: workspaceMode === 'real' && dispatchMode === 'auto_dispatch' && !explicitTarget && !selectedEvidenceRef,
      });
      if (!overrideGoal) setGoalInput('');
      await loadDispatches();
      await onRefreshAll();
      const st = res.state?.status;
      if (st === 'awaiting_decision') {
        const apr = res.state?.approvals?.[0];
        onToast('有一项关键决定需要确认，已同步至“待我处理”');
        if (apr) {
          void getDesktopBridge()?.notify(
            'AIRVA · 需要你的决定',
            `${project.name} 有待处理审批事项`,
            { project_id: project.id, task_id: task.id, approval_id: apr.id, view: 'inbox' }
          );
        }
      } else if (st === 'blocked_missing_input' || st === 'blocked_unavailable' || st === 'blocked') {
        onToast('任务已阻断，请查看缺口说明');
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
      const reason = (decisionReasons[apr.id] || '').trim() || `主对话决定：${DECISION_OPTION_LABELS[choice] || choice}`;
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
      if (choice === 'defer') {
        onToast('已暂缓该决定，保留在“待我处理”中可随时继续');
      } else if (choice === 'reject') {
        onToast('已拒绝该操作，对应支线已停止');
      } else if (choice === 'request_more_evidence') {
        onToast('已记录补证要求，已创建后续补充证据步骤');
      } else {
        onToast('已记录决定并同步更新主对话与“待我处理”');
      }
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
      // Ordinary save ALWAYS defaults to `pending_verify` (server also rejects test-stub/unverified promotions to `verified`!)
      await api.createRecord(project.id, {
        question: d.goal_text,
        statement: fs.conclusion || fs.answer || fs.headline || d.progress_summary,
        record_type: 'conclusion',
        status: 'pending_verify',
        limitations: [...(fs.limitations || []), ...(d.unverified || [])],
        decision_reason: `来自主对话保存（分工步骤 ${(d.steps || []).length} 步，状态：${d.provenance_label || d.status}）`,
        evidence_version: fs.evidence_ref ? `dispatch_v${d.plan_version}:${fs.evidence_ref}` : `dispatch_v${d.plan_version}`,
        evidence_sha256: fs.evidence_sha256 || '',
        task_id: task.id,
        source_dispatch_id: d.id,
      });
      await onRefreshAll();
      onToast('已保存为“待验证”科研记录（需正式核验与人工确认后升级）');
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
                padding: '36px 12px 20px',
                display: 'flex',
                flexDirection: 'column',
                gap: 14,
              }}
            >
              <div style={{ fontSize: 21, fontWeight: 700, color: 'var(--text-primary)' }}>
                {project.name} · {task.title}
              </div>
              <div style={{ fontSize: 14.5, color: 'var(--text-secondary)', lineHeight: 1.7 }}>
                {workspaceMode === 'real'
                  ? '在下方输入研究目标，系统仅读取当前授权项目目录内的本地输入文件并按实连 Agent 独立分工核验，绝不借用内置示例数据。'
                  : '在下方输入研究目标或选择离线合成示例，体验自动分工、错分母拦截、树状修正分支与审批同步流程。'}
              </div>

              {workspaceMode === 'demo' && (
                <div
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 8,
                    marginTop: 4,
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
                          '核算 B0 双窗占有数并校对公式，核对通过后汇总结论',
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
              const actionableAprs = (Array.isArray(d.approvals) ? d.approvals : []).filter(
                (a) => a.can_decide ?? (a.status === 'pending' || a.status === 'deferred')
              );
              const fs = d.final_summary || {};
              const hasDelivery = Boolean(fs.headline || fs.conclusion || fs.answer || fs.blocked_reason);
              const dissentList = Array.isArray(d.dissent) ? d.dissent : [];
              const unverifiedList = Array.isArray(d.unverified) ? d.unverified : [];
              const limitationsText = [...unverifiedList, ...(fs.limitations || [])].filter(Boolean).join('；');
              const evidenceText =
                fs.evidence_links && fs.evidence_links.length > 0
                  ? fs.evidence_links.map((x) => x.label).join('；')
                  : fs.evidence_ref || '';

              return (
                <div key={d.id} className="dispatch-turn" data-testid={`dispatch-card-${d.id}`}>
                  {/* User Goal Bubble */}
                  <div className="goal-bubble">{d.goal_text}</div>

                  {/* Single Quiet Status Strip (No duplicated completion badges elsewhere) */}
                  <div className="progress-strip">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flexWrap: 'wrap' }}>
                      <span className={`pill ${stMeta.cls}`}>{stMeta.label}</span>
                      <span style={{ color: 'var(--text-secondary)', fontSize: 13 }}>
                        {d.progress_summary}
                      </span>
                      {d.provenance_status === 'synthetic_demo' && (
                        <span className="pill pill-sim" style={{ fontSize: 10.5 }}>
                          离线示例
                        </span>
                      )}
                      {d.provenance_status === 'unverified_legacy' && (
                        <span className="pill pill-warn" style={{ fontSize: 10.5 }}>
                          来源待核实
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
                      {stepsOpen ? '收起分工' : `分工流程 (${steps.length})`}
                    </button>
                  </div>

                  {/* Collapsible Tree / Branch Flow Graph */}
                  {stepsOpen && <DispatchFlowTree dispatchId={d.id} steps={steps} />}

                  {/* Inline Actionable Decision Cards (Pending or Deferred — Resumable on same approval_id) */}
                  {actionableAprs.map((apr) => {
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
                            <ShieldAlert size={15} style={{ color: 'var(--warn-fg)' }} />
                            <strong>{apr.title}</strong>
                            <span className="pill pill-warn">{apr.category_label}</span>
                            {apr.status === 'deferred' && (
                              <span className="pill">已暂缓 · 可继续决定</span>
                            )}
                          </div>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => onOpenInboxItem(apr.id)}
                          >
                            查看审批详情
                          </button>
                        </div>

                        <div style={{ color: 'var(--text-secondary)' }}>{apr.summary}</div>

                        <div className="detail-kv-grid">
                          <span className="detail-kv-label">所属项目</span>
                          <span>{apr.project_name}</span>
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
                            style={{ flex: 1, minWidth: 190, padding: '6px 10px', fontSize: 12.5 }}
                            placeholder="可选：补充理由…"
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
                                {DECISION_OPTION_LABELS[opt] || opt}
                              </button>
                            ))
                          )}
                        </div>
                      </div>
                    );
                  })}

                  {/* Clean Formal Delivery Card (Flattened borders, single status hierarchy, folded correction trace) */}
                  {hasDelivery && (
                    <div className="delivery-card" data-testid={`delivery-card-${d.id}`}>
                      <h3 className="delivery-headline">
                        {fs.headline || '协作汇总结论'}
                      </h3>

                      {/* Failure-First Banner when validation or independent review failed (Codex P0-3) */}
                      {fs.validation_failures && fs.validation_failures.length > 0 && (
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
                            输入核验失败原因（未输出正式点估计）
                          </div>
                          {fs.validation_failures.map((errMsg, idx) => (
                            <div key={idx}>· {errMsg}</div>
                          ))}
                        </div>
                      )}

                      <div style={{ color: 'var(--text-primary)', whiteSpace: 'pre-wrap' }}>
                        <ScientificText text={fs.conclusion || fs.answer || fs.blocked_reason || d.progress_summary} />
                      </div>

                      {/* Independent Reviewer Async Cross-Check Notes */}
                      {fs.reviewer_notes && (
                        <div
                          data-testid={`reviewer-notes-${d.id}`}
                          style={{
                            padding: '10px 12px',
                            borderRadius: 'var(--radius-sm)',
                            background: 'var(--bg-canvas)',
                            border: `1px solid ${fs.independent_review_passed ? 'var(--pass-border)' : 'var(--warn-border)'}`,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 5,
                          }}
                        >
                          <div
                            style={{
                              fontSize: 12.5,
                              fontWeight: 600,
                              color: fs.independent_review_passed ? 'var(--pass-fg)' : 'var(--warn-fg)',
                            }}
                          >
                            {t('dispatch.reviewerNotesTitle')}
                            {fs.reviewer_agent_id ? ` · ${fs.reviewer_agent_id}` : ''}
                          </div>
                          <div style={{ fontSize: 13.5, color: 'var(--text-primary)', lineHeight: 1.65, whiteSpace: 'pre-wrap' }}>
                            <ScientificText text={fs.reviewer_notes} />
                          </div>
                        </div>
                      )}

                      {/* In-place Candidate Input Confirmation Chips (Codex P0-1, zero sub-session required!) */}
                      {d.status === 'awaiting_input_confirmation' &&
                        fs.candidate_inputs &&
                        fs.candidate_inputs.length > 0 && (
                          <div
                            style={{
                              display: 'flex',
                              flexDirection: 'column',
                              gap: 8,
                              padding: '10px 12px',
                              borderRadius: 'var(--radius-sm)',
                              background: 'var(--bg-canvas)',
                              border: '1px solid var(--warn-border)',
                            }}
                            data-testid={`input-confirm-${d.id}`}
                          >
                            <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--warn-fg)' }}>
                              请选择本次要核验的具体文件与样本节点：
                            </div>
                            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                              {fs.candidate_inputs.map((cand) => (
                                <button
                                  key={cand.evidence_ref}
                                  type="button"
                                  className="btn btn-sm btn-primary"
                                  disabled={submitting}
                                  onClick={() =>
                                    void handleSubmitGoal(d.goal_text, 'auto', {
                                      input_files: [cand.rel_path],
                                      input_pointer: cand.pointer || null,
                                      expected_sha256: cand.sha256,
                                      confirm_dispatch_id: d.id,
                                    })
                                  }
                                >
                                  仅核验 {cand.evidence_ref} ({cand.sha256.slice(0, 8)})
                                </button>
                              ))}
                            </div>
                          </div>
                        )}

                      {/* Optional collapsed diagnostic reference on validation failure (NEVER placed in formal conclusion) */}
                      {fs.diagnostic && fs.diagnostic.note && (
                        <details className="quiet-disclosure">
                          <summary>查看排错诊断与修正建议（非正式结果）</summary>
                          <div className="quiet-disclosure-body" style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                            <div>{fs.diagnostic.note}</div>
                            {fs.diagnostic.remediation && <div>建议：{fs.diagnostic.remediation}</div>}
                          </div>
                        </details>
                      )}

                      {fs.formula_tex && (
                        <div className="formula-box">
                          <MathFormula tex={fs.formula_tex} displayMode />
                        </div>
                      )}

                      {/* Revision trace collapsed by default so it does not dominate visual focus */}
                      {fs.correction_trace && (
                        <details className="quiet-disclosure" data-testid={`correction-trace-${d.id}`}>
                          <summary>
                            <Wrench size={12.5} style={{ verticalAlign: '-2px', marginRight: 5 }} />
                            查看自动核验与修正记录
                          </summary>
                          <div className="quiet-disclosure-body">{fs.correction_trace}</div>
                        </details>
                      )}

                      {dissentList.length > 0 && (
                        <div
                          style={{
                            padding: '8px 11px',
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
                            未解分歧 / 阻塞说明
                          </div>
                          {dissentList.map((item, i) => (
                            <div key={i}>· {formatDissentItem(item)}</div>
                          ))}
                        </div>
                      )}

                      {/* Flattened Evidence & Limitations Strip (No nested bordered cards) */}
                      {(evidenceText || limitationsText) && (
                        <div className="delivery-meta-strip">
                          {evidenceText && (
                            <div className="delivery-meta-col">
                              <span className="delivery-meta-label">核验依据</span>
                              <span>{evidenceText}</span>
                            </div>
                          )}
                          {limitationsText && (
                            <div className="delivery-meta-col">
                              <span className="delivery-meta-label warn">未核实项与限制</span>
                              <span>{limitationsText}</span>
                            </div>
                          )}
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

                      {/* Technical Metadata & Measured Telemetry Folded Cleanly Off Main Reading Path */}
                      <details className="tech-details" data-testid={`tech-details-${d.id}`}>
                        <summary>技术详情与统计</summary>
                        <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                            <span className="mono">dispatch: {d.id}</span>
                            <span className="mono">v{d.plan_version}</span>
                            {d.provenance_label && <span>来源：{d.provenance_label}</span>}
                            {fs.evidence_sha256 && (
                              <span className="mono">sha256: {fs.evidence_sha256.slice(0, 12)}</span>
                            )}
                            <button
                              type="button"
                              className="btn btn-sm btn-ghost"
                              onClick={() => void copyId(d.id)}
                            >
                              {copiedId === d.id ? <Check size={12} /> : <Copy size={12} />}
                              {copiedId === d.id ? '已复制' : '复制 ID'}
                            </button>
                          </div>
                          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                            应用内实测：开启子会话 {d.telemetry?.subsession_opened_count ?? d.subsession_opened_count ?? 0} 次 · 请求人工转述 {d.telemetry?.manual_relay_requested_count ?? d.manual_relay_count ?? 0} 次 · 应用外手动复制：未测
                          </div>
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
          {workspaceMode === 'real' && dispatchMode === 'auto_dispatch' && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
                padding: '0 2px 6px',
                fontSize: 12,
                color: 'var(--text-muted)',
                flexWrap: 'wrap',
              }}
            >
              {leadAgent ? (
                <span>
                  {t('dispatch.leadLabel')}：<strong>{leadAgent.display_name}</strong>
                  {' → '}
                  {asyncReviewer ? (
                    <>
                      {t('dispatch.crossCheckWith')}：<strong>{asyncReviewer.display_name}</strong>
                    </>
                  ) : (
                    <span>{t('dispatch.singleOnly')}</span>
                  )}
                </span>
              ) : (
                <span style={{ color: 'var(--warn-fg)' }}>{t('dispatch.noReadyAgent')}</span>
              )}
              {hasRunningDispatch && (
                <span style={{ color: 'var(--accent)' }}>{t('dispatch.runningHint')}</span>
              )}
            </div>
          )}

          <textarea
            className="composer-textarea"
            data-testid="dispatch-composer-input"
            placeholder={
              dispatchMode === 'auto_dispatch'
                ? t('dispatch.placeholderAuto')
                : t('dispatch.placeholderDirect')
            }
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
                  {t('dispatch.autoMode')}
                </button>
                <button
                  type="button"
                  className={`tab-btn ${dispatchMode === 'direct_agent' ? 'active' : ''}`}
                  style={{ padding: '2px 9px', fontSize: 12 }}
                  onClick={() => setDispatchMode('direct_agent')}
                >
                  {t('dispatch.directMode')}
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

              {workspaceMode === 'real' && projectInputs.length > 0 && (
                <select
                  className="select-clean"
                  style={{ maxWidth: 210, fontSize: 12, padding: '3px 7px' }}
                  data-testid="composer-evidence-select"
                  title={t('dispatch.evidenceScope')}
                  value={selectedEvidenceRef}
                  onChange={(e) => setSelectedEvidenceRef(e.target.value)}
                >
                  <option value="">{t('dispatch.autoDetect')} ({projectInputs.length})</option>
                  {projectInputs.map((inp) => (
                    <option key={inp.evidence_ref} value={inp.evidence_ref}>
                      {inp.evidence_ref} ({inp.sha256.slice(0, 6)})
                    </option>
                  ))}
                </select>
              )}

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
                  {t('dispatch.cancelRun')}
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
                {submitting ? t('dispatch.submitting') : t('dispatch.submit')}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
