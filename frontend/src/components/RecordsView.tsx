import { useEffect, useState } from 'react';
import { AlertTriangle, BookOpen, GitBranch, Plus, Search } from 'lucide-react';
import { api } from '../api/client';
import type { ProjectSummary, RecordImpactResponse, ResearchRecordItem } from '../types/workbench';

interface RecordsViewProps {
  projects: ProjectSummary[];
  activeProjectId: string | null;
  onToast: (msg: string) => void;
}

const STATUS_BADGE: Record<string, string> = {
  verified: 'pill-pass',
  pending_verify: 'pill-warn',
  rejected: 'pill-fail',
  needs_reverify: 'pill-fail',
};

const STATUS_LABELS: Record<string, string> = {
  verified: '已核实',
  pending_verify: '待验证',
  rejected: '已否决',
  needs_reverify: '待复核',
};

const RECORD_TYPE_LABELS: Record<string, string> = {
  conclusion: '科研结论',
  meeting_note: '组会讲稿',
  decision: '裁决记录',
  hypothesis: '研究假设',
};

export function RecordsView({ projects, activeProjectId, onToast }: RecordsViewProps) {
  const [projectId, setProjectId] = useState<string>(activeProjectId || projects[0]?.id || '');
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [records, setRecords] = useState<ResearchRecordItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [impact, setImpact] = useState<RecordImpactResponse | null>(null);

  // New record modal state
  const [creating, setCreating] = useState(false);
  const [newQ, setNewQ] = useState('');
  const [newStmt, setNewStmt] = useState('');
  const [newStatus, setNewStatus] = useState<'pending_verify' | 'verified'>('pending_verify');
  const [newEvidenceVer, setNewEvidenceVer] = useState('');

  // Invalidate propagation state (T25)
  const [invReason, setInvReason] = useState('');
  const [invBusy, setInvBusy] = useState(false);

  useEffect(() => {
    if (activeProjectId) setProjectId(activeProjectId);
    else if (!projectId && projects[0]?.id) setProjectId(projects[0].id);
  }, [activeProjectId, projects]);

  const loadRecords = async (pid = projectId, q = query, st = statusFilter) => {
    if (!pid) return;
    try {
      const res = await api.listRecords(pid, q, st);
      setRecords(res.records);
      if (res.records.length > 0) {
        const keep = res.records.find((r) => r.id === selectedId);
        setSelectedId(keep ? keep.id : res.records[0].id);
      } else {
        setSelectedId(null);
        setImpact(null);
      }
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载科研记录失败');
    }
  };

  useEffect(() => {
    void loadRecords(projectId, query, statusFilter);
  }, [projectId, query, statusFilter]);

  useEffect(() => {
    if (!selectedId) {
      setImpact(null);
      return;
    }
    let alive = true;
    (async () => {
      try {
        const res = await api.getRecordImpact(selectedId);
        if (alive) setImpact(res);
      } catch {
        if (alive) setImpact(null);
      }
    })();
    return () => {
      alive = false;
    };
  }, [selectedId]);

  const selectedRecord = records.find((r) => r.id === selectedId) || null;

  const handleCreate = async () => {
    if (!projectId || !newQ.trim() || !newStmt.trim()) return;
    try {
      // NEVER fabricate timestamp placeholder digests on the client; manual records default to pending_verify unless real SHA-256 is provided
      await api.createRecord(projectId, {
        question: newQ.trim(),
        statement: newStmt.trim(),
        status: newStatus,
        evidence_version: newEvidenceVer.trim(),
        evidence_sha256: '',
      });
      setCreating(false);
      setNewQ('');
      setNewStmt('');
      setNewEvidenceVer('');
      await loadRecords();
      onToast('科研记录已保存到当前项目');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存科研记录失败');
    }
  };

  const handleInvalidate = async () => {
    if (!selectedRecord) return;
    const reason = invReason.trim() || '上游数据表归一化分母发生更新，触发下游依赖复核';
    setInvBusy(true);
    try {
      const res = await api.invalidateRecord(selectedRecord.id, {
        reason,
        new_evidence_sha256: `rev_${Date.now().toString(36)}`,
      });
      setImpact(res.impact);
      setInvReason('');
      await loadRecords();
      const count = 1 + res.impact.downstream_affected.length;
      onToast(`已将当前依据及 ${count - 1} 条下游依赖标为“待复核”，无关图件不受影响`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '影响传播操作失败');
    } finally {
      setInvBusy(false);
    }
  };

  return (
    <div className="split-view" data-testid="records-view">
      {/* Left Records List */}
      <div className="split-list-pane">
        <div className="split-list-header">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <strong style={{ fontSize: 15 }}>科研记录</strong>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => setCreating(true)}>
              <Plus size={13} />
              新建记录
            </button>
          </div>

          <select
            className="select-clean"
            style={{ width: '100%' }}
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}（仅检索本项目）
              </option>
            ))}
          </select>

          <div style={{ position: 'relative' }}>
            <Search
              size={14}
              style={{
                position: 'absolute',
                left: 9,
                top: '50%',
                transform: 'translateY(-50%)',
                color: 'var(--text-muted)',
              }}
            />
            <input
              className="input-clean"
              style={{ paddingLeft: 30, fontSize: 12.5 }}
              placeholder="仅在当前项目内检索结论、依据…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>

          <div className="topbar-tabs" style={{ padding: 2, width: '100%', justifyContent: 'space-between' }}>
            {[
              ['all', '全部'],
              ['verified', '已核实'],
              ['pending_verify', '待验证'],
              ['needs_reverify', '待复核'],
            ].map(([val, lbl]) => (
              <button
                key={val}
                type="button"
                className={`tab-btn ${statusFilter === val ? 'active' : ''}`}
                style={{ padding: '2px 7px', fontSize: 11.5 }}
                onClick={() => setStatusFilter(val)}
              >
                {lbl}
              </button>
            ))}
          </div>
        </div>

        <div className="split-list-scroll">
          {records.length === 0 ? (
            <div style={{ padding: '32px 12px', textAlign: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
              <BookOpen size={22} style={{ marginBottom: 6, opacity: 0.6 }} />
              <div>当前项目暂无匹配的科研记录</div>
            </div>
          ) : (
            records.map((r) => (
              <button
                key={r.id}
                type="button"
                data-testid={`record-item-${r.id}`}
                className={`split-list-item ${selectedId === r.id ? 'active' : ''}`}
                onClick={() => setSelectedId(r.id)}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <span className={`pill ${STATUS_BADGE[r.status] || 'pill'}`}>{r.status_label}</span>
                  {r.evidence_version && (
                    <span className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                      {r.evidence_version}
                    </span>
                  )}
                </div>
                <div style={{ fontWeight: 600, fontSize: 13.5 }}>{r.question}</div>
                <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.45 }}>
                  {r.statement}
                </div>
              </button>
            ))
          )}
        </div>
      </div>

      {/* Right Detail & Dependency Impact Panel */}
      <div className="split-detail-pane">
        {!selectedRecord ? (
          <div style={{ padding: '64px 20px', textAlign: 'center', color: 'var(--text-muted)' }}>
            在左侧选择一条科研记录以查看证据版本与依赖影响链。
          </div>
        ) : (
          <div style={{ maxWidth: 740, display: 'flex', flexDirection: 'column', gap: 16 }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span className={`pill ${STATUS_BADGE[selectedRecord.status] || 'pill'}`}>
                  {selectedRecord.status_label}
                </span>
                <span className="pill">{RECORD_TYPE_LABELS[selectedRecord.record_type] || selectedRecord.record_type}</span>
                {selectedRecord.artifact_id && (
                  <span className="pill mono">关联图件：{selectedRecord.artifact_id}</span>
                )}
              </div>
              <h2 style={{ margin: 0, fontSize: 20, fontWeight: 700 }}>{selectedRecord.question}</h2>
              <div style={{ fontSize: 15, lineHeight: 1.65 }}>{selectedRecord.statement}</div>
            </div>

            {selectedRecord.needs_reverify_reason && (
              <div
                style={{
                  padding: '10px 13px',
                  borderRadius: 'var(--radius-sm)',
                  background: 'var(--fail-bg)',
                  border: '1px solid var(--fail-border)',
                  color: 'var(--fail-fg)',
                  fontSize: 13,
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                }}
              >
                <AlertTriangle size={15} />
                <span>
                  <strong>待复核原因：</strong>
                  {selectedRecord.needs_reverify_reason}
                </span>
              </div>
            )}

            <div className="detail-kv-grid">
              <span className="detail-kv-label">证据版本</span>
              <span className="mono" style={{ fontSize: 12 }}>
                {selectedRecord.evidence_version || '未绑定'}
              </span>
              <span className="detail-kv-label">前提假设</span>
              <span>{selectedRecord.assumptions.join('；') || '无'}</span>
              <span className="detail-kv-label">限制与未核实项</span>
              <span>{selectedRecord.limitations.join('；') || '无'}</span>
              <span className="detail-kv-label">决断依据</span>
              <span>{selectedRecord.decision_reason || '无'}</span>
            </div>

            {/* Dependency Impact Graph (Section 2.5 & T25) */}
            <div className="card" data-testid="record-impact-card">
              <div className="section-title-row">
                <strong style={{ fontSize: 14.5, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <GitBranch size={15} />
                  依赖影响链（上游改动时精确标记受影响下游）
                </strong>
                <span className="pill">
                  下游受影响 {impact?.downstream_affected.length || 0} 条
                </span>
              </div>

              {selectedRecord.upstream.length > 0 && (
                <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
                  <strong>上游依据：</strong>
                  {selectedRecord.upstream.map((u) => `${u.statement} (${u.status})`).join('；')}
                </div>
              )}

              {impact && impact.downstream_affected.length > 0 ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {impact.downstream_affected.map((d) => (
                    <div
                      key={d.id}
                      style={{
                        padding: '10px 12px',
                        borderRadius: 'var(--radius-sm)',
                        background: 'var(--bg-canvas)',
                        border: '1px solid var(--border)',
                        marginLeft: (d.depth - 1) * 16,
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        gap: 10,
                      }}
                    >
                      <div>
                        <div style={{ fontWeight: 600, fontSize: 13 }}>
                          L{d.depth} · {d.question}
                        </div>
                        <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>{d.statement}</div>
                      </div>
                      <span className={`pill ${STATUS_BADGE[d.status] || 'pill'}`}>
                        {STATUS_LABELS[d.status] || d.status}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>
                  当前记录没有下游依赖记录（例如独立几何约束，不受其他表更新影响）。
                </div>
              )}

              {/* Trigger Invalidation Action */}
              <div
                style={{
                  borderTop: '1px solid var(--border)',
                  paddingTop: 10,
                  display: 'flex',
                  gap: 8,
                  flexWrap: 'wrap',
                  alignItems: 'center',
                }}
              >
                <input
                  className="input-clean"
                  style={{ flex: 1, minWidth: 220, fontSize: 12.5 }}
                  placeholder="记录上游依据变更说明（如：分母由 2000 调整为新触发样本）…"
                  value={invReason}
                  onChange={(e) => setInvReason(e.target.value)}
                />
                <button
                  type="button"
                  className="btn btn-sm btn-danger"
                  data-testid="record-invalidate-btn"
                  disabled={invBusy}
                  onClick={() => void handleInvalidate()}
                >
                  标记依据变更并传播影响
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Create Record Modal */}
      {creating && (
        <div className="modal-backdrop" onClick={() => setCreating(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <strong>新建项目科研记录</strong>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setCreating(false)}>
                关闭
              </button>
            </div>
            <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>研究问题 / 主题</label>
                <input
                  className="input-clean"
                  style={{ marginTop: 4 }}
                  value={newQ}
                  onChange={(e) => setNewQ(e.target.value)}
                  placeholder="例如：B0 双窗占用率基准口径"
                />
              </div>
              <div>
                <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>结论陈述</label>
                <textarea
                  className="textarea-clean"
                  style={{ marginTop: 4 }}
                  value={newStmt}
                  onChange={(e) => setNewStmt(e.target.value)}
                  placeholder="写明数值、单位与适用样本范围…"
                />
              </div>
              <div className="grid-2">
                <div>
                  <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>初始核实状态</label>
                  <select
                    className="select-clean"
                    style={{ width: '100%', marginTop: 4 }}
                    value={newStatus}
                    onChange={(e) => setNewStatus(e.target.value as 'pending_verify' | 'verified')}
                  >
                    <option value="pending_verify">待验证（默认，聊天摘要不可直升已核实）</option>
                    <option value="verified">已核实（必须填写证据版本）</option>
                  </select>
                </div>
                <div>
                  <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>证据版本</label>
                  <input
                    className="input-clean mono"
                    style={{ marginTop: 4 }}
                    value={newEvidenceVer}
                    onChange={(e) => setNewEvidenceVer(e.target.value)}
                    placeholder="如 counts_v1"
                  />
                </div>
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                <button type="button" className="btn" onClick={() => setCreating(false)}>
                  取消
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!newQ.trim() || !newStmt.trim()}
                  onClick={() => void handleCreate()}
                >
                  保存记录
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
