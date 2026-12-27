import { useState } from 'react';
import {
  AlertCircle,
  Calculator,
  Check,
  CheckCircle2,
  Code2,
  Copy,
  FileText,
  History,
  MessageSquarePlus,
  RefreshCw,
  ShieldAlert,
  Shuffle,
  Sparkles,
} from 'lucide-react';
import { api } from '../api/client';
import { getDesktopBridge } from '../api/desktopBridge';
import type {
  AnchorSnapshot,
  ArtifactData,
  CheckData,
  DataRow,
  FindingData,
  RevisionData,
} from '../types/workbench';
import { MathFormula } from './MathFormula';

interface InspectorPanelProps {
  taskId: string;
  snapshotId: string;
  artifact: ArtifactData;
  revision: RevisionData;
  selectedObjectId: string | null;
  highlightedFindingId: string | null;
  currentFindings: FindingData[];
  historicalFindings: FindingData[];
  artifactChecks: CheckData[];
  onSelectObject: (objectId: string | null) => void;
  onSelectRevision: (revisionId: string) => void;
  onSelectFinding: (findingId: string) => void;
  onCreateAnchoredFinding: (anchor: AnchorSnapshot) => void;
  onActionSuccess: (toastMsg: string) => Promise<void>;
  onErrorToast: (msg: string) => void;
}

export function InspectorPanel({
  taskId,
  snapshotId,
  artifact,
  revision,
  selectedObjectId,
  highlightedFindingId,
  currentFindings,
  historicalFindings,
  artifactChecks,
  onSelectObject,
  onSelectRevision,
  onSelectFinding,
  onCreateAnchoredFinding,
  onActionSuccess,
  onErrorToast,
}: InspectorPanelProps) {
  const [formulaView, setFormulaView] = useState<'rendered' | 'latex'>('rendered');
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [rowsShuffled, setRowsShuffled] = useState<boolean>(false);

  // Interactive recomputation lab state (T04 / T05)
  const [recompOpen, setRecompOpen] = useState<boolean>(false);
  const [recompBusy, setRecompBusy] = useState<boolean>(false);
  const [recompPreview, setRecompPreview] = useState<{
    passed: boolean;
    status: string;
    computed_value?: number | null;
    expected_value?: number | null;
    diff_value?: number | null;
    summary: string;
    failures: string[];
    independent_steps: Array<{ label: string; detail: string; ok: boolean }>;
  } | null>(null);

  // Author reply & revision draft per finding
  const [replyDrafts, setReplyDrafts] = useState<Record<string, string>>({});
  const [submittingId, setSubmittingId] = useState<string | null>(null);

  const claim = revision.claim;
  const isCurrentRev = revision.id === artifact.current_revision_id;

  const copyText = async (key: string, text: string) => {
    try {
      const bridge = getDesktopBridge();
      if (bridge) {
        await bridge.copyText(text);
      } else {
        await navigator.clipboard.writeText(text);
      }
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    setCopiedKey(key);
    window.setTimeout(() => setCopiedKey(null), 1800);
  };

  const buildPresentationNote = () => {
    if (!claim) return '';
    return [
      `【${artifact.code} · ${artifact.title}（${revision.id}）】`,
      `结论：${claim.statement}`,
      `公式：$${claim.formula_tex}$`,
      `适用样本：${claim.sample_scope}`,
      `已核验范围：${claim.verified_scope.join('；') || '无'}`,
      `未核实与限制：${[...claim.unverified_gaps, ...claim.limitations].join('；')}`,
    ].join('\n');
  };

  const displayRows: DataRow[] = (() => {
    const rows = claim?.data_rows ? [...claim.data_rows] : [];
    if (rowsShuffled && rows.length > 1) {
      return rows.reverse();
    }
    return rows;
  })();

  const runB0Test = async (
    label: string,
    payload: Record<string, unknown>,
    actionType: 'run_recompute' | 'update_evidence_counts' | 'update_sample_selection' = 'run_recompute'
  ) => {
    setRecompBusy(true);
    try {
      const res = await api.postAction<Record<string, unknown>>(taskId, {
        action_type: actionType,
        expected_snapshot_id: snapshotId,
        actor_role: actionType === 'run_recompute' ? 'reviewer' : 'author',
        payload,
      });
      if (actionType === 'run_recompute') {
        const d = res.data as {
          passed: boolean;
          status: string;
          computed_value?: number | null;
          expected_value?: number | null;
          diff_value?: number | null;
          summary: string;
          failures: string[];
          independent_steps: Array<{ label: string; detail: string; ok: boolean }>;
        };
        setRecompPreview(d);
      } else {
        setRecompPreview(null);
      }
      await onActionSuccess(`${label}：已完成`);
    } catch (err) {
      onErrorToast(err instanceof Error ? err.message : '操作失败');
    } finally {
      setRecompBusy(false);
    }
  };

  const handleAuthorReply = async (findingId: string) => {
    const text = (replyDrafts[findingId] || '').trim();
    if (!text) return;
    setSubmittingId(findingId);
    try {
      await api.postAction(taskId, {
        action_type: 'reply_finding',
        expected_snapshot_id: snapshotId,
        run_id: 'run_author_sim_1',
        payload: { finding_id: findingId, author_reply: text },
      });
      setReplyDrafts((prev) => ({ ...prev, [findingId]: '' }));
      await onActionSuccess('作者答复已提交（等待审核方复核确认）');
    } catch (err) {
      onErrorToast(err instanceof Error ? err.message : '提交答复失败');
    } finally {
      setSubmittingId(null);
    }
  };

  const handleSubmitN2Revision = async (findingId: string) => {
    setSubmittingId(`rev_${findingId}`);
    try {
      const reply =
        (replyDrafts[findingId] || '').trim() ||
        '已提交修订版：补充全部 2000 次触发作为归一化分母，并触发受影响检查项重新复核。';
      const res = await api.postAction<{ new_revision_id: string }>(taskId, {
        action_type: 'submit_revision',
        expected_snapshot_id: snapshotId,
        run_id: 'run_author_sim_1',
        payload: {
          artifact_id: artifact.id,
          use_synthetic_v2: artifact.id === 'N2',
          keep_same_filename: true,
          impact_summary: `回应意见 ${findingId}：明确归一化分母为全部 2000 次触发；原旧版保留，受影响检查标为待复核。`,
          addressed_finding_ids: [findingId],
          author_reply: reply,
        },
      });
      onSelectRevision(res.data.new_revision_id);
      await onActionSuccess(`已发布修订版 ${res.data.new_revision_id}，旧版意见仍保留在原版本`);
    } catch (err) {
      onErrorToast(err instanceof Error ? err.message : '提交修订版失败');
    } finally {
      setSubmittingId(null);
    }
  };

  const handleReviewerResolve = async (findingId: string, nextStatus: 'resolved' | 'open') => {
    setSubmittingId(`res_${findingId}`);
    try {
      await api.postAction(taskId, {
        action_type: 'resolve_finding',
        expected_snapshot_id: snapshotId,
        run_id: 'run_reviewer_sim_1',
        payload: {
          finding_id: findingId,
          status: nextStatus,
          resolved_in_revision_id: artifact.current_revision_id,
        },
      });
      await onActionSuccess(nextStatus === 'resolved' ? '审核方已确认意见解决' : '审核方已重新打开意见');
    } catch (err) {
      onErrorToast(err instanceof Error ? err.message : '复核操作失败');
    } finally {
      setSubmittingId(null);
    }
  };

  const renderSeverityPill = (sev: FindingData['severity']) => {
    if (sev === 'blocking') return <span className="pill pill-fail">阻断</span>;
    if (sev === 'major') return <span className="pill pill-warn">重要</span>;
    if (sev === 'minor') return <span className="pill">轻微</span>;
    return <span className="pill pill-accent">提问</span>;
  };

  const renderStatusLabel = (st: FindingData['status']) => {
    if (st === 'resolved') return <span className="pill pill-pass">已确认解决</span>;
    if (st === 'addressed') return <span className="pill pill-accent">作者已回应·待复核</span>;
    return <span className="pill pill-warn">待处理</span>;
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      <div className="inspector-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontWeight: 600, fontSize: 13.5 }}>这张图的备注</span>
          <span className="pill mono">{artifact.code}</span>
        </div>
        <span className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
          {revision.id}
        </span>
      </div>

      {/* 1. Formula Section */}
      <div className="inspector-section">
        <div className="section-title-row">
          <span className="section-title">公式</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            <div className="topbar-tabs" style={{ padding: 2 }}>
              <button
                type="button"
                className={`tab-btn ${formulaView === 'rendered' ? 'active' : ''}`}
                style={{ padding: '1px 7px', fontSize: 11.5 }}
                onClick={() => setFormulaView('rendered')}
              >
                排版
              </button>
              <button
                type="button"
                className={`tab-btn ${formulaView === 'latex' ? 'active' : ''}`}
                style={{ padding: '1px 7px', fontSize: 11.5 }}
                onClick={() => setFormulaView('latex')}
              >
                <Code2 size={11} />
                LaTeX
              </button>
            </div>
          </div>
        </div>

        {claim?.formula_tex ? (
          formulaView === 'rendered' ? (
            <div className="formula-box" data-testid="formula-rendered">
              <MathFormula tex={claim.formula_tex} displayMode />
            </div>
          ) : (
            <div className="latex-source-box" data-testid="formula-latex">
              {claim.formula_tex}
            </div>
          )
        ) : (
          <div style={{ color: 'var(--text-muted)', fontSize: 12 }}>当前版本未附带公式。</div>
        )}

        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-sm"
            data-testid="copy-latex-btn"
            disabled={!claim?.formula_tex}
            onClick={() => claim?.formula_tex && copyText('latex', claim.formula_tex)}
          >
            {copiedKey === 'latex' ? <Check size={12} /> : <Copy size={12} />}
            {copiedKey === 'latex' ? '已复制 LaTeX' : '复制 LaTeX'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            data-testid="copy-note-btn"
            disabled={!claim}
            onClick={() => copyText('note', buildPresentationNote())}
          >
            {copiedKey === 'note' ? <Check size={12} /> : <FileText size={12} />}
            {copiedKey === 'note' ? '已复制备注' : '复制汇报备注'}
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() =>
              onCreateAnchoredFinding({
                anchor_type: 'formula',
                label: `公式 (${claim?.quantity || artifact.code})`,
                formula_tex: claim?.formula_tex,
              })
            }
          >
            <MessageSquarePlus size={12} />
            评公式
          </button>
        </div>
      </div>

      {/* 2. Variables, Units, Sample & Linked Data Rows */}
      <div className="inspector-section">
        <div className="section-title-row">
          <span className="section-title">变量、单位与读数行</span>
          {displayRows.length > 1 && (
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              title="调换数据行顺序，验证联动仅依赖稳定 object_id 而非行号"
              onClick={() => setRowsShuffled((s) => !s)}
            >
              <Shuffle size={12} />
              {rowsShuffled ? '已倒序' : '换序验 ID'}
            </button>
          )}
        </div>

        {claim && (
          <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
            <strong>适用样本：</strong>
            {claim.sample_scope}
          </div>
        )}

        {/* Linked clickable readout table */}
        {displayRows.length > 0 && (
          <table className="data-table" data-testid="linked-data-table">
            <thead>
              <tr>
                <th>对象</th>
                <th>读数与单位</th>
                <th>参数</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {displayRows.map((row) => {
                const isSelected = selectedObjectId === row.object_id;
                return (
                  <tr
                    key={row.object_id}
                    data-testid={`data-row-${row.object_id}`}
                    className={`clickable ${isSelected ? 'selected-row' : ''}`}
                    onClick={() => onSelectObject(isSelected ? null : row.object_id)}
                  >
                    <td>
                      <strong>{row.label}</strong>
                      <div className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                        {row.object_id}
                      </div>
                    </td>
                    <td className="mono">
                      {row.value}
                      {row.uncertainty != null ? ` ± ${row.uncertainty}` : ''}
                      <div style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>{row.unit}</div>
                    </td>
                    <td style={{ fontSize: 11.5, color: 'var(--text-secondary)' }}>
                      {row.theta_deg !== undefined && `θ=${row.theta_deg}°`}
                      {row.detail ? row.detail : ''}
                    </td>
                    <td style={{ textAlign: 'right' }}>
                      <button
                        type="button"
                        className="btn btn-ghost btn-icon"
                        style={{ width: 22, height: 22 }}
                        title="针对该数据量提出意见"
                        onClick={(ev) => {
                          ev.stopPropagation();
                          onCreateAnchoredFinding({
                            anchor_type: 'data_point',
                            object_id: row.object_id,
                            label: `${row.label} (${row.value} ${row.unit})`,
                          });
                        }}
                      >
                        <MessageSquarePlus size={12} />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}

        {/* Variable definitions */}
        {claim && claim.variables.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5, marginTop: 4 }}>
            <div style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--text-muted)' }}>
              变量全称与物理含义
            </div>
            {claim.variables.map((v, idx) => (
              <div
                key={idx}
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'baseline',
                  gap: 8,
                  fontSize: 12,
                  padding: '4px 6px',
                  borderRadius: 6,
                  background: 'var(--bg-elevated)',
                  border: '1px solid var(--border)',
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <MathFormula tex={v.symbol} displayMode={false} />
                  <span style={{ marginLeft: 6, color: 'var(--text-secondary)' }}>{v.name}</span>
                </div>
                <span
                  className={v.value.includes('未核实') ? 'pill pill-warn' : 'mono'}
                  style={{ fontSize: 11.5, flexShrink: 0 }}
                >
                  {v.value}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 3. Independent Recomputation & Evidence */}
      <div className="inspector-section">
        <div className="section-title-row">
          <span className="section-title">
            <Calculator size={13} />
            复算证据与检查
          </span>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => setRecompOpen((o) => !o)}
          >
            <Sparkles size={12} />
            {recompOpen ? '收起验证台' : '复算 / 失效测试'}
          </button>
        </div>

        {/* Evidence checksum badges */}
        {revision.evidence_items.map((ev) => (
          <div
            key={ev.id}
            style={{
              padding: '7px 9px',
              borderRadius: 7,
              border: '1px solid var(--border)',
              background: 'var(--bg-elevated)',
              fontSize: 11.5,
              display: 'flex',
              flexDirection: 'column',
              gap: 3,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span className="mono" style={{ fontWeight: 600 }}>
                {ev.version_label}
                {ev.json_pointer}
              </span>
              <span
                className={`pill ${
                  ev.checksum_status === 'verified' ? 'pill-pass' : 'pill-warn'
                }`}
              >
                {ev.checksum_status === 'verified' ? '已核验摘要' : '未核验'}
              </span>
            </div>
            <div className="mono" style={{ color: 'var(--text-muted)', fontSize: 11 }}>
              SHA-256: {ev.content_sha256.slice(0, 14)}… · {ev.code_ref}
            </div>
            <div style={{ color: 'var(--text-secondary)' }}>选择条件：{ev.selection_criteria}</div>
          </div>
        ))}

        {/* Recorded checks for this artifact */}
        {artifactChecks.map((chk) => (
          <div
            key={chk.id}
            style={{
              padding: '8px 10px',
              borderRadius: 7,
              border: '1px solid var(--border)',
              background: 'var(--bg-elevated)',
              fontSize: 12,
              display: 'flex',
              flexDirection: 'column',
              gap: 5,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6 }}>
              <strong style={{ fontSize: 12 }}>{chk.checklist_label}</strong>
              {chk.is_stale ? (
                <span className="pill pill-warn">已失效·待复核</span>
              ) : chk.status === 'pass' ? (
                <span className="pill pill-pass">通过</span>
              ) : chk.status === 'fail' ? (
                <span className="pill pill-fail">未通过</span>
              ) : chk.status === 'missing_evidence' ? (
                <span className="pill pill-fail">缺证据</span>
              ) : chk.status === 'not_applicable' ? (
                <span className="pill">不适用</span>
              ) : (
                <span className="pill pill-warn">待复核</span>
              )}
            </div>
            <div style={{ color: 'var(--text-secondary)', fontSize: 11.5 }}>
              {chk.is_stale && chk.invalidated_reason ? chk.invalidated_reason : chk.reason}
            </div>
            {chk.computed_value !== null && chk.computed_value !== undefined && (
              <div className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                复算={chk.computed_value} · 目标={chk.expected_value} · 差={chk.diff_value} (容差{' '}
                {chk.atol})
              </div>
            )}
          </div>
        ))}

        {/* Interactive Recomputation & Invalidation Test Bench (T04 & T05) */}
        {recompOpen && (
          <div
            style={{
              padding: 10,
              borderRadius: 8,
              border: '1px solid var(--accent-ring)',
              background: 'var(--bg-elevated)',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
              fontSize: 12,
            }}
          >
            <div style={{ fontWeight: 600 }}>独立复算与失效校验台（T04 / T05）</div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              <button
                type="button"
                className="btn btn-sm"
                disabled={recompBusy}
                onClick={() =>
                  runB0Test('正常独立复算', {
                    artifact_id: 'B0',
                    mode: 'dual_window',
                    persist: true,
                  })
                }
              >
                <CheckCircle2 size={12} />
                B0 正常复算
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={recompBusy}
                onClick={() =>
                  runB0Test('结果碰巧正确拦截测试', {
                    artifact_id: 'B0',
                    mode: 'dual_window',
                    persist: false,
                    override_reported: {
                      n_on_total: 2500,
                      n_off_total: 2500,
                      p0_on: 0.688,
                      p0_off: 0.76,
                    },
                    override_expected: 0.09953,
                  })
                }
              >
                <ShieldAlert size={12} />
                错分母 2500 拦截
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={recompBusy}
                onClick={() =>
                  runB0Test('缺参考计数测试', {
                    artifact_id: 'B0',
                    mode: 'dual_window',
                    persist: false,
                    override_evidence_payload: { example_1: { n_triggers: 2000, n_on_below: 1720 } },
                  })
                }
              >
                <AlertCircle size={12} />
                缺参考计数
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={recompBusy}
                onClick={() =>
                  runB0Test(
                    '仅改输入表 n_off_below→1880',
                    { artifact_id: 'B0', section_key: 'example_1', updates: { n_off_below: 1880 } },
                    'update_evidence_counts'
                  )
                }
              >
                <RefreshCw size={12} />
                改输入表 (1880)
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={recompBusy}
                onClick={() =>
                  runB0Test(
                    '恢复输入表 n_off_below→1900',
                    { artifact_id: 'B0', section_key: 'example_1', updates: { n_off_below: 1900 } },
                    'update_evidence_counts'
                  )
                }
              >
                恢复 1900
              </button>
            </div>

            {recompPreview && (
              <div
                style={{
                  padding: 8,
                  borderRadius: 6,
                  background: recompPreview.passed ? 'var(--pass-bg)' : 'var(--fail-bg)',
                  border: `1px solid ${recompPreview.passed ? 'var(--pass-border)' : 'var(--fail-border)'}`,
                  color: recompPreview.passed ? 'var(--pass-fg)' : 'var(--fail-fg)',
                  fontSize: 11.5,
                }}
              >
                <div style={{ fontWeight: 600 }}>
                  {recompPreview.passed ? '复算通过' : `复算拦截 (${recompPreview.status})`}
                </div>
                <div style={{ marginTop: 3 }}>{recompPreview.summary}</div>
                {recompPreview.independent_steps.length > 0 && (
                  <ul style={{ margin: '6px 0 0 16px', padding: 0 }}>
                    {recompPreview.independent_steps.map((s, i) => (
                      <li key={i}>
                        {s.ok ? '✓' : '✗'} {s.label}：{s.detail}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* 4. Scope & Limitations */}
      {claim && (
        <div className="inspector-section">
          <div className="section-title">适用范围与限制</div>
          <ul style={{ margin: 0, paddingLeft: 16, fontSize: 12, color: 'var(--text-secondary)', display: 'flex', flexDirection: 'column', gap: 4 }}>
            {claim.limitations.map((lim, idx) => (
              <li key={idx}>{lim}</li>
            ))}
            {claim.error_sources.map((es, idx) => (
              <li key={`err-${idx}`}>误差来源：{es}</li>
            ))}
          </ul>
        </div>
      )}

      {/* 5. Current Revision Findings */}
      <div className="inspector-section">
        <div className="section-title-row">
          <span className="section-title">本版审核意见 ({currentFindings.length})</span>
          <button
            type="button"
            className="btn btn-sm"
            data-testid="new-finding-btn"
            onClick={() =>
              onCreateAnchoredFinding({
                anchor_type: 'whole_figure',
                label: `整张图 (${artifact.code})`,
              })
            }
          >
            <MessageSquarePlus size={12} />
            提意见
          </button>
        </div>

        {currentFindings.length === 0 ? (
          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            本版本（{revision.id}）暂无新增审核意见。
          </div>
        ) : (
          currentFindings.map((f) => (
            <div
              key={f.id}
              data-testid={`finding-card-${f.id}`}
              className={`finding-card ${highlightedFindingId === f.id ? 'highlighted' : ''}`}
              onClick={() => {
                onSelectFinding(f.id);
                if (f.anchor_snapshot?.object_id) {
                  onSelectObject(f.anchor_snapshot.object_id);
                }
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                  {renderSeverityPill(f.severity)}
                  {renderStatusLabel(f.status)}
                </div>
                <span className="pill" style={{ fontSize: 11 }}>
                  {f.anchor_snapshot?.label || f.anchor_snapshot?.anchor_type || '整张图'}
                </span>
              </div>

              <div style={{ fontWeight: 600 }}>{f.title}</div>
              {f.body && f.body !== f.title && (
                <div style={{ color: 'var(--text-secondary)', fontSize: 12 }}>{f.body}</div>
              )}
              {f.basis && (
                <div style={{ color: 'var(--text-muted)', fontSize: 11.5 }}>依据：{f.basis}</div>
              )}

              {f.author_reply && (
                <div
                  style={{
                    padding: '6px 8px',
                    borderRadius: 6,
                    background: 'var(--bg-subtle)',
                    fontSize: 12,
                  }}
                >
                  <strong>作者答复：</strong>
                  {f.author_reply}
                </div>
              )}

              {/* Action controls for active finding */}
              {f.status !== 'resolved' && isCurrentRev && (
                <div
                  style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 4 }}
                  onClick={(e) => e.stopPropagation()}
                >
                  <input
                    className="input-clean"
                    style={{ padding: '5px 8px', fontSize: 12 }}
                    placeholder="输入作者答复或修订说明…"
                    value={replyDrafts[f.id] || ''}
                    onChange={(e) =>
                      setReplyDrafts((prev) => ({ ...prev, [f.id]: e.target.value }))
                    }
                  />
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={submittingId !== null || !(replyDrafts[f.id] || '').trim()}
                      onClick={() => handleAuthorReply(f.id)}
                    >
                      作者答复
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      data-testid={`submit-revision-for-${f.id}`}
                      disabled={submittingId !== null}
                      onClick={() => handleSubmitN2Revision(f.id)}
                    >
                      提交修订版
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={submittingId !== null}
                      onClick={() => handleReviewerResolve(f.id, 'resolved')}
                    >
                      审核确认解决
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))
        )}
      </div>

      {/* 6. Linked Historical Revision Findings (Strictly separated from current revision!) */}
      {historicalFindings.length > 0 && (
        <div className="inspector-section">
          <div className="section-title">
            <History size={13} />
            关联旧版意见 ({historicalFindings.length})
          </div>
          <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
            以下意见归属历史版本，不混入当前版本的未解意见；可切换查看原版本现场。
          </div>
          {historicalFindings.map((f) => (
            <div key={f.id} className="finding-card historical">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                <span className="pill mono" style={{ fontSize: 11 }}>
                  原版 {f.target_revision_id}
                </span>
                {renderStatusLabel(f.status)}
              </div>
              <div style={{ fontWeight: 600 }}>{f.title}</div>
              {f.author_reply && (
                <div style={{ fontSize: 11.5, color: 'var(--text-secondary)' }}>
                  作者回应：{f.author_reply}
                </div>
              )}
              <div style={{ display: 'flex', gap: 6, marginTop: 2 }}>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => onSelectRevision(f.target_revision_id)}
                >
                  查看原版
                </button>
                {f.status !== 'resolved' && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => handleReviewerResolve(f.id, 'resolved')}
                  >
                    审核确认已在新版解决
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
