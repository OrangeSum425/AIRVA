import { useMemo, useState } from 'react';
import {
  Check,
  ChevronDown,
  ChevronRight,
  CornerDownRight,
  GitBranch,
  GitMerge,
  RotateCcw,
  ShieldAlert,
  X,
} from 'lucide-react';
import type { DispatchStep } from '../types/workbench';

const AGENT_SHORT: Record<string, string> = {
  codex: 'Codex',
  antigravity: 'Neon',
  deepseek: 'DeepSeek',
  kimi: 'Kimi',
  replay: 'Replay',
};

const ROLE_ZH: Record<string, string> = {
  author: '作者',
  reviewer: '独立复核',
  extra_reviewer: '额外复核',
  lead: '汇总',
};

const BRANCH_LABELS: Record<string, string> = {
  revision_loop: '自动纠错修订支线（发现问题 → 退回修改）',
  independent_counts: '支线 A · 独立计数核验',
  reporting_policy: '支线 B · 报告口径裁决',
  dissent_review: '支线 A · 审核反对意见',
  sys_err_recompute: '支线 B · 系统误差独立复算',
};

const STEP_STATUS_MAP: Record<string, { label: string; cls: string; dot: 'pass' | 'warn' | 'fail' | 'neutral' }> = {
  completed: { label: '已完成', cls: 'pill-pass', dot: 'pass' },
  running: { label: '执行中', cls: 'pill-accent', dot: 'warn' },
  awaiting_decision: { label: '待你确认', cls: 'pill-warn', dot: 'warn' },
  awaiting_approval: { label: '待你确认', cls: 'pill-warn', dot: 'warn' },
  rejected_revision: { label: '拦截·已退回', cls: 'pill-warn', dot: 'warn' },
  blocked_unavailable: { label: '已阻塞', cls: 'pill-fail', dot: 'fail' },
  failed: { label: '执行失败', cls: 'pill-fail', dot: 'fail' },
  cancelled: { label: '已取消', cls: 'pill', dot: 'neutral' },
  pending: { label: '排队中', cls: 'pill', dot: 'neutral' },
};

function getStepDetailText(step: DispatchStep): string {
  const out = step.output;
  if (out && typeof out === 'object') {
    const primary = out.summary || out.note || out.dissent || out.error;
    if (primary) return String(primary);
  }
  return step.expected_deliverable || '';
}

function isAttentionStatus(status: string): boolean {
  return (
    status === 'rejected_revision' ||
    status === 'awaiting_decision' ||
    status === 'awaiting_approval' ||
    status === 'failed' ||
    status === 'blocked_unavailable'
  );
}

type FlowSegment =
  | { kind: 'main'; step: DispatchStep }
  | { kind: 'revision_fork'; branchKey: string; steps: DispatchStep[]; mergedAfter: boolean }
  | { kind: 'parallel_fork'; branches: Array<{ branchKey: string; steps: DispatchStep[] }> };

/**
 * Group ordered dispatch steps into a readable tree/branch structure:
 * - Sequential main-trunk nodes sit on the primary vertical spine
 * - Revision loops (`branch_key === 'revision_loop'` or rejected step -> author_revision) indent as an amber fork subtree and visibly converge back
 * - Multiple distinct non-main branches render side-by-side as parallel lanes
 */
function buildFlowSegments(steps: DispatchStep[]): FlowSegment[] {
  const segments: FlowSegment[] = [];

  // Normalize steps: if an older DB stored T29 steps with branch_key='main', still detect rejected_revision -> author_revision as a revision_loop!
  const normalized = steps.map((s) => ({ ...s }));
  const rejectedKeys = new Set(
    normalized.filter((s) => s.status === 'rejected_revision').map((s) => s.step_key)
  );
  if (rejectedKeys.size > 0 && normalized.every((s) => (s.branch_key || 'main') === 'main')) {
    for (const s of normalized) {
      const dependsOnRejected = (s.depends_on || []).some((d) => rejectedKeys.has(d));
      if (s.status === 'rejected_revision' || (dependsOnRejected && s.step_kind === 'author_revision')) {
        s.branch_key = 'revision_loop';
      }
    }
  }

  let i = 0;
  while (i < normalized.length) {
    const cur = normalized[i];
    const bKey = cur.branch_key || 'main';
    if (bKey === 'main') {
      segments.push({ kind: 'main', step: cur });
      i += 1;
      continue;
    }

    // Collect contiguous non-main steps
    const runSteps: DispatchStep[] = [];
    while (i < normalized.length && (normalized[i].branch_key || 'main') !== 'main') {
      runSteps.push(normalized[i]);
      i += 1;
    }

    // Group contiguous non-main steps by branch_key preserving order
    const byBranch: Array<{ branchKey: string; steps: DispatchStep[] }> = [];
    for (const st of runSteps) {
      const k = st.branch_key || 'branch';
      let bucket = byBranch.find((b) => b.branchKey === k);
      if (!bucket) {
        bucket = { branchKey: k, steps: [] };
        byBranch.push(bucket);
      }
      bucket.steps.push(st);
    }

    if (byBranch.length === 1) {
      segments.push({
        kind: 'revision_fork',
        branchKey: byBranch[0].branchKey,
        steps: byBranch[0].steps,
        mergedAfter: i < normalized.length,
      });
    } else {
      segments.push({ kind: 'parallel_fork', branches: byBranch });
    }
  }

  return segments;
}

interface DispatchFlowTreeProps {
  dispatchId: string;
  steps: DispatchStep[];
}

export function DispatchFlowTree({ dispatchId, steps }: DispatchFlowTreeProps) {
  const [expandAll, setExpandAll] = useState(false);
  const [openNodes, setOpenNodes] = useState<Record<string, boolean>>(() => {
    const init: Record<string, boolean> = {};
    for (const s of steps) {
      if (isAttentionStatus(s.status)) {
        init[s.id] = true;
      }
    }
    return init;
  });

  const segments = useMemo(() => buildFlowSegments(steps), [steps]);

  const isNodeOpen = (id: string) => expandAll || Boolean(openNodes[id]);
  const toggleNode = (id: string) => {
    if (expandAll) {
      setExpandAll(false);
      setOpenNodes({ [id]: false });
    } else {
      setOpenNodes((prev) => ({ ...prev, [id]: !prev[id] }));
    }
  };

  const renderDotIcon = (status: string) => {
    const meta = STEP_STATUS_MAP[status] || { dot: 'neutral' };
    if (status === 'rejected_revision') return <RotateCcw size={10} />;
    if (status === 'awaiting_decision' || status === 'awaiting_approval') return <ShieldAlert size={10} />;
    if (meta.dot === 'fail') return <X size={10} />;
    if (meta.dot === 'pass') return <Check size={10} />;
    return null;
  };

  const renderNodeRow = (step: DispatchStep, opts: { isBranchChild?: boolean } = {}) => {
    const sm = STEP_STATUS_MAP[step.status] || { label: step.status, cls: 'pill', dot: 'neutral' as const };
    const agentName = AGENT_SHORT[step.agent_profile_id || ''] || step.agent_profile_id || '系统';
    const roleName = ROLE_ZH[step.bound_role] || step.bound_role;
    const detail = getStepDetailText(step);
    const open = isNodeOpen(step.id);

    return (
      <div
        key={step.id}
        className={`flow-node-card ${opts.isBranchChild ? 'branch-child' : ''} ${
          isAttentionStatus(step.status) ? 'attention' : ''
        }`}
      >
        <button
          type="button"
          className="flow-node-head"
          onClick={() => toggleNode(step.id)}
          aria-expanded={open}
        >
          <span className="flow-node-head-left">
            {detail ? (
              open ? (
                <ChevronDown size={13} style={{ flexShrink: 0, color: 'var(--text-muted)' }} />
              ) : (
                <ChevronRight size={13} style={{ flexShrink: 0, color: 'var(--text-muted)' }} />
              )
            ) : (
              <span style={{ width: 13 }} />
            )}
            <span className="flow-node-title">{step.title}</span>
          </span>

          <span className="flow-node-head-right">
            <span className="flow-actor-tag">
              {agentName} · {roleName}
            </span>
            <span className={`pill ${sm.cls}`} style={{ fontSize: 11, padding: '1px 7px' }}>
              {sm.label}
            </span>
          </span>
        </button>

        {open && detail && <div className="flow-node-detail">{detail}</div>}
      </div>
    );
  };

  return (
    <div className="flow-tree-container" data-testid={`steps-drawer-${dispatchId}`}>
      <div className="flow-tree-header">
        <span className="flow-tree-heading">
          <GitBranch size={13} />
          执行脉络（共 {steps.length} 步，点击节点查看依据）
        </span>
        <button
          type="button"
          className="btn btn-sm btn-ghost"
          style={{ padding: '2px 7px', fontSize: 11.5 }}
          onClick={() => setExpandAll((v) => !v)}
        >
          {expandAll ? '收起节点详情' : '展开全部详情'}
        </button>
      </div>

      <div className="flow-spine">
        {segments.map((seg, segIdx) => {
          const isLast = segIdx === segments.length - 1;

          if (seg.kind === 'main') {
            const sm = STEP_STATUS_MAP[seg.step.status] || { dot: 'neutral' as const };
            return (
              <div key={seg.step.id} className={`flow-trunk-row ${isLast ? 'is-last' : ''}`}>
                <div className="flow-rail-col">
                  <span className={`flow-dot dot-${sm.dot}`}>{renderDotIcon(seg.step.status)}</span>
                  {!isLast && <span className="flow-vline" />}
                </div>
                <div className="flow-content-col">{renderNodeRow(seg.step)}</div>
              </div>
            );
          }

          if (seg.kind === 'revision_fork') {
            const branchTitle = BRANCH_LABELS[seg.branchKey] || `分支：${seg.branchKey}`;
            return (
              <div key={`fork_${segIdx}`} className={`flow-trunk-row ${isLast ? 'is-last' : ''}`}>
                <div className="flow-rail-col">
                  <span className="flow-dot dot-warn">
                    <CornerDownRight size={10} />
                  </span>
                  {!isLast && <span className="flow-vline" />}
                </div>
                <div className="flow-content-col">
                  <div className="flow-branch-box">
                    <div className="flow-branch-banner">
                      <GitBranch size={12} />
                      <span>{branchTitle}</span>
                    </div>
                    <div className="flow-subspine">
                      {seg.steps.map((st, idx) => {
                        const sm = STEP_STATUS_MAP[st.status] || { dot: 'neutral' as const };
                        const subLast = idx === seg.steps.length - 1;
                        return (
                          <div key={st.id} className={`flow-sub-row ${subLast ? 'is-last' : ''}`}>
                            <div className="flow-rail-col compact">
                              <span className={`flow-dot sm dot-${sm.dot}`}>{renderDotIcon(st.status)}</span>
                              {!subLast && <span className="flow-vline warn" />}
                            </div>
                            <div className="flow-content-col">{renderNodeRow(st, { isBranchChild: true })}</div>
                          </div>
                        );
                      })}
                    </div>
                    {seg.mergedAfter && (
                      <div className="flow-merge-hint">
                        <GitMerge size={12} />
                        <span>修订完成，自动合流至主线复核</span>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            );
          }

          // Parallel multi-branch fork (e.g., T30 independent_counts || reporting_policy, T33 dissent || failed recompute)
          return (
            <div key={`par_${segIdx}`} className={`flow-trunk-row ${isLast ? 'is-last' : ''}`}>
              <div className="flow-rail-col">
                <span className="flow-dot dot-warn">
                  <GitBranch size={10} />
                </span>
                {!isLast && <span className="flow-vline" />}
              </div>
              <div className="flow-content-col">
                <div className="flow-parallel-header">
                  <GitBranch size={12} />
                  <span>并行分叉 · {seg.branches.length} 条独立支线（互不阻塞）</span>
                </div>
                <div className="flow-parallel-grid">
                  {seg.branches.map((br) => (
                    <div key={br.branchKey} className="flow-parallel-lane">
                      <div className="flow-lane-title">
                        {BRANCH_LABELS[br.branchKey] || br.branchKey}
                      </div>
                      <div className="flow-subspine">
                        {br.steps.map((st, idx) => {
                          const sm = STEP_STATUS_MAP[st.status] || { dot: 'neutral' as const };
                          const subLast = idx === br.steps.length - 1;
                          return (
                            <div key={st.id} className={`flow-sub-row ${subLast ? 'is-last' : ''}`}>
                              <div className="flow-rail-col compact">
                                <span className={`flow-dot sm dot-${sm.dot}`}>{renderDotIcon(st.status)}</span>
                                {!subLast && <span className="flow-vline" />}
                              </div>
                              <div className="flow-content-col">
                                {renderNodeRow(st, { isBranchChild: true })}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
