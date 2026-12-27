import { useEffect, useState } from 'react';
import { Check, CheckCircle2, Copy, Inbox, ShieldAlert, ShieldCheck, XCircle } from 'lucide-react';
import { api } from '../api/client';
import { getDesktopBridge } from '../api/desktopBridge';
import type { ApprovalItem, ProjectSummary } from '../types/workbench';

interface InboxViewProps {
  projects: ProjectSummary[];
  initialSelectedId?: string | null;
  onChanged: () => Promise<void>;
  onToast: (msg: string) => void;
}

export function InboxView({
  projects,
  initialSelectedId,
  onChanged,
  onToast,
}: InboxViewProps) {
  const [statusFilter, setStatusFilter] = useState<'pending' | 'resolved'>('pending');
  const [projectFilter, setProjectFilter] = useState<string>('');
  const [items, setItems] = useState<ApprovalItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(initialSelectedId || null);
  const [detail, setDetail] = useState<ApprovalItem | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [copiedId, setCopiedId] = useState(false);

  const loadList = async (st = statusFilter, pid = projectFilter) => {
    try {
      const res = await api.listInbox(st, pid || undefined);
      setItems(res.items);
      if (res.items.length > 0) {
        const keep = res.items.find((x) => x.id === selectedId);
        const nextId = keep ? keep.id : res.items[0].id;
        setSelectedId(nextId);
      } else {
        setSelectedId(null);
        setDetail(null);
      }
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载待处理列表失败');
    }
  };

  useEffect(() => {
    if (initialSelectedId) {
      setSelectedId(initialSelectedId);
    }
  }, [initialSelectedId]);

  useEffect(() => {
    void loadList(statusFilter, projectFilter);
  }, [statusFilter, projectFilter]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let alive = true;
    (async () => {
      try {
        const res = await api.getInboxDetail(selectedId);
        if (alive) setDetail(res.approval);
      } catch {
        if (alive) setDetail(null);
      }
    })();
    return () => {
      alive = false;
    };
  }, [selectedId]);

  const handleDecision = async (choice: string) => {
    if (!detail) return;
    setBusy(true);
    try {
      if (detail.category === 'execution_permission') {
        await api.decideExecutionPermission(detail.run_id || 'run_inbox', detail.id, {
          decision: choice === 'reject' ? 'reject' : 'allow_once',
          reason: reason.trim() || `审批中心决定：${choice}`,
          expected_version: detail.version,
          expected_project_id: detail.project_id,
          expected_session_id: detail.session_id || undefined,
        });
      } else {
        await api.decideInboxItem(detail.id, {
          decision_choice: choice,
          reason: reason.trim() || `审批中心决定：${choice}`,
          expected_version: detail.version,
          expected_project_id: detail.project_id,
        });
      }
      setReason('');
      await loadList(statusFilter, projectFilter);
      await onChanged();
      if (selectedId) {
        const updated = await api.getInboxDetail(selectedId).catch(() => null);
        if (updated) setDetail(updated.approval);
      }
      onToast(
        detail.category === 'release_decision'
          ? '已记录发布决定（不会自动改写本地文件或 PPT）'
          : detail.category === 'execution_permission'
          ? choice === 'reject'
            ? '已拒绝该次执行请求'
            : '已仅允许本次执行（不授予全局权限）'
          : '已记录科研裁决结果'
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : '提交决定失败（可能已在另一窗口处理）');
      await loadList(statusFilter, projectFilter);
    } finally {
      setBusy(false);
    }
  };

  const categoryPillClass = (cat: ApprovalItem['category']) => {
    if (cat === 'execution_permission') return 'pill-warn';
    if (cat === 'scientific_ruling') return 'pill-accent';
    return 'pill-pass';
  };

  return (
    <div className="split-view" data-testid="inbox-view">
      {/* Left List Pane */}
      <div className="split-list-pane">
        <div className="split-list-header">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <strong style={{ fontSize: 15 }}>待我处理</strong>
            <div className="topbar-tabs" style={{ padding: 2 }}>
              <button
                type="button"
                className={`tab-btn ${statusFilter === 'pending' ? 'active' : ''}`}
                style={{ padding: '2px 9px', fontSize: 12 }}
                onClick={() => setStatusFilter('pending')}
              >
                待处理
              </button>
              <button
                type="button"
                className={`tab-btn ${statusFilter === 'resolved' ? 'active' : ''}`}
                style={{ padding: '2px 9px', fontSize: 12 }}
                onClick={() => setStatusFilter('resolved')}
              >
                已处理
              </button>
            </div>
          </div>

          <select
            className="select-clean"
            style={{ width: '100%' }}
            value={projectFilter}
            onChange={(e) => setProjectFilter(e.target.value)}
          >
            <option value="">全部项目</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>

        <div className="split-list-scroll">
          {items.length === 0 ? (
            <div style={{ padding: '32px 12px', textAlign: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
              <Inbox size={22} style={{ marginBottom: 6, opacity: 0.6 }} />
              <div>{statusFilter === 'pending' ? '当前没有待处理事项' : '暂无已处理记录'}</div>
            </div>
          ) : (
            items.map((item) => (
              <button
                key={item.id}
                type="button"
                data-testid={`inbox-item-${item.id}`}
                className={`split-list-item ${selectedId === item.id ? 'active' : ''}`}
                onClick={() => setSelectedId(item.id)}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <span className={`pill ${categoryPillClass(item.category)}`}>{item.category_label}</span>
                  <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{item.project_name}</span>
                </div>
                <div style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--text-primary)' }}>
                  {item.title}
                </div>
                <div style={{ fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.45 }}>
                  {item.summary || item.expected_side_effects || '查看完整上下文'}
                </div>
              </button>
            ))
          )}
        </div>
      </div>

      {/* Right Detail Pane */}
      <div className="split-detail-pane" data-testid="inbox-detail-pane">
        {!detail ? (
          <div style={{ padding: '64px 20px', textAlign: 'center', color: 'var(--text-muted)' }}>
            在左侧选择一项审批或裁决以查看详情。
          </div>
        ) : (
          <div style={{ maxWidth: 740, display: 'flex', flexDirection: 'column', gap: 16 }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span className={`pill ${categoryPillClass(detail.category)}`}>
                  {detail.category_label}
                </span>
                <span className={`pill ${detail.status === 'pending' ? 'pill-warn' : 'pill-pass'}`}>
                  {detail.status_label}
                </span>
                <span className="pill">{detail.project_name}</span>
              </div>
              <h2 style={{ margin: 0, fontSize: 20, fontWeight: 700 }}>{detail.title}</h2>
              {detail.summary && (
                <div style={{ fontSize: 14.5, color: 'var(--text-secondary)', lineHeight: 1.65 }}>
                  {detail.summary}
                </div>
              )}
            </div>

            {/* Category Safety Boundary Notice (T24) */}
            <div
              style={{
                padding: '10px 13px',
                borderRadius: 'var(--radius-sm)',
                background: 'var(--bg-elevated)',
                border: '1px solid var(--border)',
                fontSize: 12.5,
                color: 'var(--text-secondary)',
                display: 'flex',
                alignItems: 'center',
                gap: 8,
              }}
            >
              {detail.category === 'execution_permission' ? (
                <>
                  <ShieldAlert size={15} style={{ color: 'var(--warn-fg)', flexShrink: 0 }} />
                  <span>
                    <strong>执行授权边界：</strong>经专用运行权限接口提交，仅允许本次操作，不授予全局权限；不会自动替你做出科研裁决。
                  </span>
                </>
              ) : detail.category === 'release_decision' ? (
                <>
                  <ShieldCheck size={15} style={{ color: 'var(--pass-fg)', flexShrink: 0 }} />
                  <span>
                    <strong>发布决定边界：</strong>此处仅记录是否允许归档/汇报口径，不会自动修改本地文件或 PPT 演示文稿。
                  </span>
                </>
              ) : (
                <>
                  <ShieldCheck size={15} style={{ color: 'var(--accent)', flexShrink: 0 }} />
                  <span>
                    <strong>科研裁决边界：</strong>针对分歧或例外放行的显式研究者裁决，会完整留痕并关联证据版本。
                  </span>
                </>
              )}
            </div>

            {/* Context Key-Value Card */}
            <div className="detail-kv-grid">
              <span className="detail-kv-label">所属项目</span>
              <span>{detail.project_name}</span>
              <span className="detail-kv-label">发起方 / 角色</span>
              <span>
                {detail.requestor_agent_id || '系统协同'}（{detail.requestor_role}）
              </span>
              <span className="detail-kv-label">工作目录</span>
              <span className="mono" style={{ fontSize: 12 }}>
                {detail.working_dir || '当前项目授权目录'}
              </span>
              <span className="detail-kv-label">具体命令 / 动作</span>
              <span className="mono" style={{ fontSize: 12 }}>
                {String(detail.action_detail?.command || detail.action_detail?.action || detail.title)}
              </span>
              <span className="detail-kv-label">受影响文件</span>
              <span className="mono" style={{ fontSize: 12 }}>
                {detail.affected_files && detail.affected_files.length > 0
                  ? detail.affected_files.join('，')
                  : '无直接写入文件'}
              </span>
              <span className="detail-kv-label">外发对象</span>
              <span>
                {!detail.outbound_target || detail.outbound_target === 'none'
                  ? '无外发（严格本地）'
                  : detail.outbound_target}
              </span>
              <span className="detail-kv-label">预期副作用</span>
              <span>{detail.expected_side_effects || '无额外副作用'}</span>
            </div>

            {/* Evidence Comparison Context if present */}
            {detail.evidence_context && Object.keys(detail.evidence_context).length > 0 && (
              <div className="card">
                <strong style={{ fontSize: 13.5 }}>关联证据与差异对照</strong>
                <pre
                  className="mono"
                  style={{
                    margin: 0,
                    fontSize: 12,
                    whiteSpace: 'pre-wrap',
                    color: 'var(--text-secondary)',
                  }}
                >
                  {JSON.stringify(detail.evidence_context, null, 2)}
                </pre>
              </div>
            )}

            {/* Action Controls or Resolution Summary */}
            {detail.status === 'pending' ? (
              <div className="card">
                <strong style={{ fontSize: 14 }}>做出决定</strong>
                <textarea
                  className="textarea-clean"
                  style={{ minHeight: 46 }}
                  placeholder="可选：填写批准、拒绝或例外放行理由（将写入审计留痕）…"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  {detail.category === 'execution_permission' ? (
                    <>
                      <button
                        type="button"
                        className="btn btn-primary"
                        data-testid="inbox-allow-once-btn"
                        disabled={busy}
                        onClick={() => void handleDecision('allow_once')}
                      >
                        <CheckCircle2 size={14} />
                        仅允许本次
                      </button>
                      <button
                        type="button"
                        className="btn btn-danger"
                        data-testid="inbox-reject-btn"
                        disabled={busy}
                        onClick={() => void handleDecision('reject')}
                      >
                        <XCircle size={14} />
                        拒绝
                      </button>
                    </>
                  ) : (
                    (detail.options || []).map((opt, idx) => (
                      <button
                        key={opt}
                        type="button"
                        className={`btn ${idx === 0 ? 'btn-primary' : ''}`}
                        disabled={busy}
                        onClick={() => void handleDecision(opt)}
                      >
                        {opt}
                      </button>
                    ))
                  )}
                </div>
              </div>
            ) : (
              <div className="card">
                <strong style={{ fontSize: 14 }}>已处理留痕</strong>
                <div style={{ fontSize: 13.5 }}>
                  决定：<strong>{detail.decision_choice}</strong> · 处理人：{detail.decided_by || 'human'} · 时间：{detail.decided_at?.slice(0, 19)}
                </div>
                {detail.decision_reason && (
                  <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
                    说明：{detail.decision_reason}
                  </div>
                )}
                {detail.execution_result && (
                  <div
                    style={{
                      padding: '8px 10px',
                      borderRadius: 6,
                      background: 'var(--bg-canvas)',
                      border: '1px solid var(--border)',
                      fontSize: 12.5,
                      color: 'var(--text-secondary)',
                    }}
                  >
                    <strong>实际执行结果：</strong>
                    {String(detail.execution_result.note || JSON.stringify(detail.execution_result))}
                  </div>
                )}
              </div>
            )}

            {/* Technical details hidden behind disclosure */}
            <details className="tech-details">
              <summary>技术标识与路由详情</summary>
              <div style={{ marginTop: 6, display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                <span className="mono">approval_id: {detail.id}</span>
                {detail.run_id && <span className="mono">run_id: {detail.run_id}</span>}
                <span className="mono">version: {detail.version}</span>
                <span className="mono">
                  route:{' '}
                  {detail.category === 'execution_permission'
                    ? `/api/runs/${detail.run_id || '{run_id}'}/permissions/${detail.id}`
                    : `/api/inbox/${detail.id}/decisions`}
                </span>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={async () => {
                    const b = getDesktopBridge();
                    if (b) await b.copyText(detail.id);
                    else await navigator.clipboard?.writeText(detail.id).catch(() => undefined);
                    setCopiedId(true);
                    window.setTimeout(() => setCopiedId(false), 1500);
                  }}
                >
                  {copiedId ? <Check size={12} /> : <Copy size={12} />}
                  {copiedId ? '已复制' : '复制 ID'}
                </button>
              </div>
            </details>
          </div>
        )}
      </div>
    </div>
  );
}
