import { useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileUp,
  Gavel,
  History,
  ShieldAlert,
  Vote,
} from 'lucide-react';
import { api } from '../api/client';
import { getDesktopBridge } from '../api/desktopBridge';
import type { TaskStateResponse } from '../types/workbench';

interface HistoryViewProps {
  taskState: TaskStateResponse;
  onInspectRevision: (artifactId: string, revisionId: string) => void;
  onRefresh: () => Promise<void>;
  onToast: (msg: string) => void;
}

export function HistoryView({
  taskState,
  onInspectRevision,
  onRefresh,
  onToast,
}: HistoryViewProps) {
  const { task, artifacts, findings, checks, votes, legacy_imports, blocking_reasons } = taskState;
  const [busy, setBusy] = useState(false);
  const [rulingReason, setRulingReason] = useState('');
  const [exportPreview, setExportPreview] = useState<{
    filename: string;
    format: string;
    content: string;
  } | null>(null);

  const runAction = async (
    label: string,
    actionType: string,
    payload: Record<string, unknown>,
    opts?: { run_id?: string; actor_role?: string; expected_snapshot_id?: string }
  ) => {
    setBusy(true);
    try {
      await api.postAction(task.id, {
        action_type: actionType,
        expected_snapshot_id: opts?.expected_snapshot_id ?? task.review_snapshot_id,
        run_id: opts?.run_id,
        actor_role: opts?.actor_role,
        payload,
      });
      await onRefresh();
      onToast(`${label}：已记录`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : `${label}失败`);
    } finally {
      setBusy(false);
    }
  };

  const handleImportLegacy = async () => {
    setBusy(true);
    try {
      const res = await api.importLegacy(task.id, 'legacy_agent_sync.md');
      await onRefresh();
      onToast(
        `已只读导入 ${res.import.source_filename}（解析 ${res.import.parsed_records.length} 段，保留未解析 ${res.import.unparseable_segments.length} 段；原件未改动）`
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : '导入失败');
    } finally {
      setBusy(false);
    }
  };

  const handleExport = async (fmt: 'markdown' | 'json' | 'presentation_note') => {
    setBusy(true);
    try {
      const res = await api.exportTask(task.id, fmt);
      setExportPreview({
        filename: res.export.filename,
        format: res.export.format,
        content: res.export.content,
      });
      onToast(`已生成导出文件 ${res.export.filename}（不含原始图像字节）`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '导出失败');
    } finally {
      setBusy(false);
    }
  };

  const downloadExport = async () => {
    if (!exportPreview) return;
    const bridge = getDesktopBridge();
    if (bridge) {
      const res = await bridge.saveExportFile(exportPreview.filename, exportPreview.content);
      if (res.ok && res.filePath) {
        onToast(`已另存导出文件：${res.filePath}`);
      }
      return;
    }
    const blob = new Blob([exportPreview.content], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = exportPreview.filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  const nextRound = task.confirmation_round === 0 ? 1 : 2;

  return (
    <div className="page-container" data-testid="history-view">
      <div className="page-inner">
        {/* 1. Three Independent Sign-off Tracks (Section 2.1) */}
        <div className="card">
          <div className="section-title-row">
            <div>
              <strong style={{ fontSize: 15 }}>独立签核轨道与结案控制</strong>
              <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                图件通过、数值通过和 PPT 已换图分别记录；后两项绝不从“图件通过”自动推断。
              </div>
            </div>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <span className="pill mono">快照 {task.review_snapshot_id}</span>
              <span className={`pill ${task.state === 'CLOSED' ? 'pill-pass' : 'pill-accent'}`}>
                状态 {task.state}
              </span>
            </div>
          </div>

          <div className="grid-3">
            {[
              {
                key: 'figure_approved',
                label: '1. 图件通过',
                desc: '图面表达、坐标轴、单位与边界说明',
                val: task.signoff_tracks.figure_approved,
              },
              {
                key: 'numeric_approved',
                label: '2. 数值通过',
                desc: '要求全部独立复算通过且未失效',
                val: task.signoff_tracks.numeric_approved,
              },
              {
                key: 'ppt_updated',
                label: '3. PPT 已换图',
                desc: '实际页码、图版本与汇报正文同步',
                val: task.signoff_tracks.ppt_updated,
              },
            ].map((tr) => (
              <div
                key={tr.key}
                style={{
                  padding: '10px 12px',
                  borderRadius: 8,
                  border: '1px solid var(--border)',
                  background: 'var(--bg-elevated)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <strong>{tr.label}</strong>
                  <span className={`pill ${tr.val ? 'pill-pass' : ''}`}>
                    {tr.val ? '已确认' : '未确认'}
                  </span>
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{tr.desc}</div>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy}
                  onClick={() =>
                    void runAction(
                      `更新${tr.label}`,
                      'update_signoff_track',
                      { track: tr.key, value: !tr.val },
                      { run_id: 'run_reviewer_sim_1' }
                    )
                  }
                >
                  {tr.val ? '撤销记录' : '单独标记已通过'}
                </button>
              </div>
            ))}
          </div>

          {/* Two-round confirmation panel */}
          <div
            style={{
              padding: 12,
              borderRadius: 8,
              border: '1px solid var(--border)',
              background: 'var(--bg-elevated)',
              display: 'flex',
              flexDirection: 'column',
              gap: 10,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Vote size={15} />
                <strong>连续两轮确认结案（当前 {task.confirmation_round} / 2 轮 · 评审轮次 {task.current_review_round} / {task.max_review_rounds}）</strong>
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy || task.state === 'CLOSED'}
                  onClick={() =>
                    void runAction(
                      `作者第 ${nextRound} 轮同意`,
                      'vote',
                      {
                        decision: 'approve',
                        confirmation_round: nextRound,
                        basis: `作者针对快照 ${task.review_snapshot_id} 完成第 ${nextRound} 轮确认`,
                      },
                      { run_id: 'run_author_sim_1' }
                    )
                  }
                >
                  作者投第 {nextRound} 轮同意
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={busy || task.state === 'CLOSED'}
                  onClick={() =>
                    void runAction(
                      `审核第 ${nextRound} 轮同意`,
                      'vote',
                      {
                        decision: 'approve',
                        confirmation_round: nextRound,
                        basis: `审核方针对快照 ${task.review_snapshot_id} 完成第 ${nextRound} 轮独立复核`,
                      },
                      { run_id: 'run_reviewer_sim_1' }
                    )
                  }
                >
                  审核投第 {nextRound} 轮同意
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy}
                  onClick={() =>
                    void runAction(
                      '升级人类裁决',
                      'escalate',
                      { reason: '审核存在分歧或证据边界待确认，请求人类负责人裁决' },
                      { actor_role: 'reviewer' }
                    )
                  }
                >
                  <AlertTriangle size={12} />
                  升级裁决
                </button>
              </div>
            </div>

            {blocking_reasons.length > 0 ? (
              <div
                style={{
                  padding: '8px 10px',
                  borderRadius: 7,
                  background: 'var(--warn-bg)',
                  border: '1px solid var(--warn-border)',
                  color: 'var(--warn-fg)',
                  fontSize: 12,
                }}
              >
                <strong>当前存在 {blocking_reasons.length} 项结案阻断条件（此时投同意票将被服务端拒绝）：</strong>
                <ul style={{ margin: '4px 0 0 18px', padding: 0 }}>
                  {blocking_reasons.map((r, i) => (
                    <li key={i}>{r}</li>
                  ))}
                </ul>
              </div>
            ) : (
              <div
                style={{
                  padding: '7px 10px',
                  borderRadius: 7,
                  background: 'var(--pass-bg)',
                  border: '1px solid var(--pass-border)',
                  color: 'var(--pass-fg)',
                  fontSize: 12,
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                }}
              >
                <CheckCircle2 size={14} />
                当前快照已无阻断条件，可由作者与审核方连续两轮确认在约定范围内结案。
              </div>
            )}

            {/* Human Ruling Form */}
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <Gavel size={14} style={{ color: 'var(--text-muted)' }} />
              <input
                className="input-clean"
                style={{ flex: 1, minWidth: 220 }}
                placeholder="输入人类负责人裁决书面理由（人工例外将明确标注，绝不计作自动验证通过）…"
                value={rulingReason}
                onChange={(e) => setRulingReason(e.target.value)}
              />
              <button
                type="button"
                className="btn btn-sm"
                disabled={busy || !rulingReason.trim()}
                onClick={() => {
                  void runAction(
                    '登记人工裁决',
                    'human_ruling',
                    { override_reason: rulingReason.trim(), return_state: 'REVIEW' },
                    { actor_role: 'human' }
                  );
                  setRulingReason('');
                }}
              >
                登记人工裁决
              </button>
            </div>
          </div>
        </div>

        {/* 2. Revision History & Missing Snapshot Verification */}
        <div className="card">
          <div className="section-title-row">
            <strong style={{ fontSize: 14 }}>
              <History size={14} style={{ verticalAlign: 'middle', marginRight: 6 }} />
              图件版本档案（支持回溯历史图与“旧版不可用”保护）
            </strong>
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy}
              onClick={() =>
                void runAction(
                  'T07 策略验证（审核身份试写受保护目录）',
                  'test_sandbox_violation',
                  { attempted_operation: 'write_protected_dir' },
                  { run_id: 'run_reviewer_sim_1' }
                )
              }
            >
              <ShieldAlert size={12} />
              演示 T07 只读策略拦截
            </button>
          </div>

          <table className="data-table">
            <thead>
              <tr>
                <th>图件</th>
                <th>版本 ID</th>
                <th>内容摘要</th>
                <th>状态与影响说明</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {artifacts.flatMap((art) =>
                art.revisions.map((rev) => (
                  <tr key={rev.id}>
                    <td>
                      <strong>
                        {art.code} {art.title}
                      </strong>
                    </td>
                    <td className="mono">
                      v{rev.version_number} · {rev.id}
                      {rev.id === art.current_revision_id && (
                        <span className="pill pill-accent" style={{ marginLeft: 6, fontSize: 10 }}>
                          当前
                        </span>
                      )}
                    </td>
                    <td className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                      {rev.content_sha256.slice(0, 12)}…
                    </td>
                    <td style={{ fontSize: 12 }}>
                      {!rev.snapshot_available ? (
                        <span className="pill pill-fail">旧版不可用（无快照）</span>
                      ) : (
                        rev.impact_summary
                      )}
                    </td>
                    <td style={{ textAlign: 'right' }}>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => onInspectRevision(art.id, rev.id)}
                      >
                        打开查看
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* 3. Mandatory Checklist & Votes Audit Trail */}
        <div className="grid-2">
          <div className="card">
            <strong style={{ fontSize: 14 }}>必查项清单 ({checks.length})</strong>
            {checks.map((c) => (
              <div
                key={c.id}
                style={{
                  padding: '8px 10px',
                  borderRadius: 7,
                  border: '1px solid var(--border)',
                  background: 'var(--bg-elevated)',
                  fontSize: 12,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6 }}>
                  <strong>
                    [{c.artifact_id}] {c.checklist_label}
                  </strong>
                  <span
                    className={`pill ${
                      c.is_stale
                        ? 'pill-warn'
                        : c.status === 'pass'
                        ? 'pill-pass'
                        : c.status === 'fail'
                        ? 'pill-fail'
                        : ''
                    }`}
                  >
                    {c.is_stale ? '已失效待复核' : c.status}
                  </span>
                </div>
                <div style={{ color: 'var(--text-secondary)', fontSize: 11.5 }}>
                  {c.is_stale && c.invalidated_reason ? c.invalidated_reason : c.reason}
                </div>
                {(c.is_stale || c.status === 'pending_reverify') && (
                  <div style={{ display: 'flex', gap: 6, marginTop: 2 }}>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          `核验通过 ${c.checklist_label}`,
                          c.method === 'independent_recompute' ? 'run_recompute' : 'update_checklist',
                          c.method === 'independent_recompute'
                            ? { artifact_id: c.artifact_id, mode: 'dual_window', persist: true }
                            : { check_id: c.id, status: 'pass', reason: '审核方基于新版本复核通过' },
                          { run_id: 'run_reviewer_sim_1' }
                        )
                      }
                    >
                      审核方重新核验通过
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>

          <div className="card">
            <strong style={{ fontSize: 14 }}>投票、裁决与意见流水</strong>
            {votes.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>当前快照尚无投票或裁决记录。</div>
            ) : (
              votes.map((v) => (
                <div
                  key={v.id}
                  style={{
                    padding: '8px 10px',
                    borderRadius: 7,
                    border: '1px solid var(--border)',
                    background: 'var(--bg-elevated)',
                    fontSize: 12,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6 }}>
                    <strong>
                      {v.is_human_override
                        ? '人工裁决（非自动验证）'
                        : `第 ${v.confirmation_round} 轮 · ${v.actor_role} · ${v.decision}`}
                    </strong>
                    <span className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                      {v.review_snapshot_id}
                    </span>
                  </div>
                  <div style={{ color: 'var(--text-secondary)', marginTop: 3 }}>
                    {v.override_reason || v.basis}
                  </div>
                </div>
              ))
            )}
            <div style={{ fontSize: 12, fontWeight: 600, marginTop: 6 }}>
              全部意见 ({findings.length})
            </div>
            {findings.map((f) => (
              <div
                key={f.id}
                style={{
                  padding: '6px 9px',
                  borderRadius: 7,
                  border: '1px solid var(--border)',
                  background: 'var(--bg-subtle)',
                  fontSize: 12,
                }}
              >
                <span className="mono" style={{ marginRight: 6 }}>
                  [{f.artifact_id}/{f.target_revision_id}]
                </span>
                {f.title} — <em>{f.status}</em>
              </div>
            ))}
          </div>
        </div>

        {/* 4. Legacy Read-Only Import & Sanitized Snapshot Export (T10) */}
        <div className="card">
          <div className="section-title-row">
            <div>
              <strong style={{ fontSize: 14 }}>历史记录只读导入与脱敏导出（T10）</strong>
              <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                只读导入不修改原文件，旧记录同意票仅作历史展示；导出在新目录生成文件，明确区分已核验、未核验与人工裁决，不嵌入图像字节。
              </div>
            </div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <button type="button" className="btn btn-sm" disabled={busy} onClick={handleImportLegacy}>
                <FileUp size={12} />
                只读导入 AGENT_SYNC.md
              </button>
              <button type="button" className="btn btn-sm" disabled={busy} onClick={() => handleExport('markdown')}>
                <Download size={12} />
                导出 Markdown
              </button>
              <button type="button" className="btn btn-sm" disabled={busy} onClick={() => handleExport('json')}>
                导出 JSON
              </button>
              <button type="button" className="btn btn-sm" disabled={busy} onClick={() => handleExport('presentation_note')}>
                导出汇报备注
              </button>
            </div>
          </div>

          {legacy_imports.length > 0 && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {legacy_imports.map((imp) => (
                <div
                  key={imp.id}
                  style={{
                    padding: 10,
                    borderRadius: 8,
                    border: '1px solid var(--border)',
                    background: 'var(--bg-elevated)',
                    fontSize: 12,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
                    <strong>只读导入来源：{imp.source_filename}</strong>
                    <span className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                      SHA-256: {imp.source_sha256.slice(0, 14)}…
                    </span>
                  </div>
                  {imp.parsed_records.map((rec, i) => (
                    <div key={i} style={{ marginBottom: 6, paddingLeft: 8, borderLeft: '2px solid var(--border-strong)' }}>
                      <div>
                        <span className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                          L{rec.line_start}-L{rec.line_end} · {rec.timestamp}
                        </span>{' '}
                        <strong>{rec.heading}</strong>
                      </div>
                      {rec.display_only_notice && (
                        <div className="pill pill-warn" style={{ marginTop: 4 }}>
                          {rec.display_only_notice}
                        </div>
                      )}
                    </div>
                  ))}
                  {imp.unparseable_segments.map((seg, i) => (
                    <div
                      key={`unp-${i}`}
                      style={{
                        marginTop: 6,
                        padding: 8,
                        borderRadius: 6,
                        background: 'var(--bg-subtle)',
                        fontSize: 11.5,
                      }}
                    >
                      <div style={{ fontWeight: 600 }}>
                        原样保留未解析段落（L{seg.line_start}-L{seg.line_end}）：{seg.reason}
                      </div>
                      <pre className="mono" style={{ margin: '4px 0 0', whiteSpace: 'pre-wrap' }}>
                        {seg.raw_text}
                      </pre>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}

          {exportPreview && (
            <div
              style={{
                padding: 12,
                borderRadius: 8,
                border: '1px solid var(--accent-ring)',
                background: 'var(--bg-elevated)',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                <strong className="mono" style={{ fontSize: 12 }}>
                  导出预览：{exportPreview.filename}
                </strong>
                <div style={{ display: 'flex', gap: 6 }}>
                  {getDesktopBridge() && (
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => void getDesktopBridge()?.openExportsDir()}
                    >
                      打开导出目录
                    </button>
                  )}
                  <button type="button" className="btn btn-sm btn-primary" onClick={downloadExport}>
                    <Download size={12} />
                    另存文件
                  </button>
                </div>
              </div>
              <pre
                className="mono"
                style={{
                  margin: 0,
                  maxHeight: 280,
                  overflow: 'auto',
                  fontSize: 11.5,
                  whiteSpace: 'pre-wrap',
                  padding: 10,
                  borderRadius: 6,
                  background: 'var(--bg-subtle)',
                }}
              >
                {exportPreview.content}
              </pre>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
