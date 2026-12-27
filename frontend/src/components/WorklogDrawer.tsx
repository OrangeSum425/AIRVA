import { useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Database,
  FileDiff,
  MessageSquare,
  Terminal,
} from 'lucide-react';
import type { ArtifactData, EventData, RevisionData } from '../types/workbench';

interface WorklogDrawerProps {
  open: boolean;
  onToggle: () => void;
  events: EventData[];
  artifact: ArtifactData;
  revision: RevisionData;
  taskState: string;
  pauseReason?: string | null;
  escalationReason?: string | null;
  onQuickAsk: () => void;
}

export function WorklogDrawer({
  open,
  onToggle,
  events,
  artifact,
  revision,
  taskState,
  pauseReason,
  escalationReason,
  onQuickAsk,
}: WorklogDrawerProps) {
  const [subTab, setSubTab] = useState<'log' | 'changes' | 'sources'>('log');

  const errorOrPermEvents = events.filter(
    (e) => e.event_type === 'error' || e.event_type === 'permission'
  );
  const showExceptionBanner =
    taskState === 'PAUSED' ||
    taskState === 'ESCALATED' ||
    taskState === 'CANCELLED' ||
    errorOrPermEvents.length > 0;

  const latestException = errorOrPermEvents[errorOrPermEvents.length - 1];

  return (
    <div className="worklog-dock" data-testid="worklog-dock">
      {/* Mandatory visible strip for permission / escalation / error / paused (Section 2.1) */}
      {showExceptionBanner && (
        <div className="exception-strip">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
            <AlertTriangle size={14} style={{ flexShrink: 0 }} />
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {taskState === 'ESCALATED'
                ? `需要人工裁决：${escalationReason || '请在“历史”标签处理裁决'}`
                : taskState === 'PAUSED'
                ? `已暂停：${pauseReason || '等待负责人恢复'}`
                : taskState === 'CANCELLED'
                ? `任务已取消：${pauseReason || ''}`
                : `最新异常/权限提示：${String(
                    latestException?.payload?.message ||
                      latestException?.payload?.reason ||
                      latestException?.event_type
                  )}`}
            </span>
          </div>
          {!open && (
            <button type="button" className="btn btn-sm" onClick={onToggle}>
              展开详情
            </button>
          )}
        </div>
      )}

      {/* Drawer Bar */}
      <div className="worklog-bar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            data-testid="worklog-toggle-btn"
            onClick={onToggle}
            style={{ fontWeight: 600 }}
          >
            {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            <Terminal size={13} />
            工作记录 ({events.length})
          </button>

          {open && (
            <div className="topbar-tabs" style={{ padding: 2 }}>
              <button
                type="button"
                className={`tab-btn ${subTab === 'log' ? 'active' : ''}`}
                style={{ padding: '1px 8px', fontSize: 11.5 }}
                onClick={() => setSubTab('log')}
              >
                进度与工具
              </button>
              <button
                type="button"
                className={`tab-btn ${subTab === 'changes' ? 'active' : ''}`}
                style={{ padding: '1px 8px', fontSize: 11.5 }}
                onClick={() => setSubTab('changes')}
              >
                <FileDiff size={11} />
                变更 ({artifact.revisions.length})
              </button>
              <button
                type="button"
                className={`tab-btn ${subTab === 'sources' ? 'active' : ''}`}
                style={{ padding: '1px 8px', fontSize: 11.5 }}
                onClick={() => setSubTab('sources')}
              >
                <Database size={11} />
                数据来源
              </button>
            </div>
          )}
        </div>

        <button
          type="button"
          className="btn btn-sm"
          onClick={onQuickAsk}
          title="在对话页针对当前图件与版本向作者提问或请求复核"
        >
          <MessageSquare size={12} />
          向作者提问 / 请求复核
          <span className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
            {artifact.code} · {revision.id}
          </span>
        </button>
      </div>

      {/* Collapsible Execution Log Panel — NEVER touches formal output scroll */}
      {open && (
        <div className="worklog-panel" data-testid="worklog-panel">
          {subTab === 'log' && (
            <>
              <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginBottom: 2 }}>
                仅展示公开进度、工具摘要、结构化审核事件与报错（已过滤模型内部思维链与原始协议流；与上方正式输出隔离）。
              </div>
              {[...events].reverse().map((ev) => {
                const p = ev.payload || {};
                const text = String(
                  p.summary ||
                    p.message ||
                    p.detail ||
                    p.title ||
                    p.impact_summary ||
                    p.reason ||
                    p.action ||
                    JSON.stringify(p)
                );
                return (
                  <div key={ev.event_id} className="log-row">
                    <span className="mono" style={{ color: 'var(--text-muted)', fontSize: 11 }}>
                      #{ev.seq} {ev.created_at.slice(11, 19)}
                    </span>
                    <span
                      className={`pill ${
                        ev.event_type === 'error'
                          ? 'pill-fail'
                          : ev.event_type === 'permission'
                          ? 'pill-warn'
                          : ev.event_type === 'check' || ev.event_type === 'completed'
                          ? 'pill-pass'
                          : ''
                      }`}
                      style={{ justifyContent: 'center', fontSize: 10.5 }}
                    >
                      {ev.event_type}
                    </span>
                    <div style={{ minWidth: 0, wordBreak: 'break-word' }}>
                      {ev.role && (
                        <span className="mono" style={{ fontSize: 11, color: 'var(--text-muted)', marginRight: 6 }}>
                          [{ev.role}]
                        </span>
                      )}
                      {text}
                    </div>
                  </div>
                );
              })}
            </>
          )}

          {subTab === 'changes' &&
            artifact.revisions.map((r) => (
              <div key={r.id} className="log-row" style={{ gridTemplateColumns: '120px 90px 1fr' }}>
                <span className="mono" style={{ fontWeight: 600 }}>
                  v{r.version_number} ({r.id})
                </span>
                <span className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                  {r.content_sha256.slice(0, 10)}…
                </span>
                <div>
                  {r.impact_summary || r.relative_ref}
                  {!r.snapshot_available && (
                    <span className="pill pill-fail" style={{ marginLeft: 6 }}>
                      旧版不可用
                    </span>
                  )}
                </div>
              </div>
            ))}

          {subTab === 'sources' &&
            revision.evidence_items.map((ev) => (
              <div key={ev.id} className="log-row" style={{ gridTemplateColumns: '140px 80px 1fr' }}>
                <span className="mono" style={{ fontWeight: 600 }}>
                  {ev.version_label}
                  {ev.json_pointer}
                </span>
                <span className={`pill ${ev.checksum_status === 'verified' ? 'pill-pass' : 'pill-warn'}`}>
                  {ev.checksum_status === 'verified' ? '已核验' : '未核验'}
                </span>
                <div>
                  <span className="mono">{ev.manifest_ref}</span> · 入口 <span className="mono">{ev.code_ref}</span>
                </div>
              </div>
            ))}
        </div>
      )}
    </div>
  );
}
