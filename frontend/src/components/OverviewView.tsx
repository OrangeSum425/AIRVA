import { ArrowRight, CheckCircle2, FolderKanban, Inbox, Plus, Settings2 } from 'lucide-react';
import { useI18n } from '../i18n';
import type { ApprovalItem, ProjectSummary, WorkspaceMode } from '../types/workbench';

interface OverviewViewProps {
  workspaceMode: WorkspaceMode;
  projects: ProjectSummary[];
  pendingApprovals: ApprovalItem[];
  onOpenProject: (project: ProjectSummary) => void;
  onOpenProjectSettings: (project: ProjectSummary) => void;
  onOpenInboxItem: (approvalId?: string) => void;
  onOpenAddProject: () => void;
  onSwitchToDemo: () => void;
}

function formatChineseDate(): string {
  const d = new Date();
  const weekdays = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'];
  return `${d.getFullYear()} 年 ${d.getMonth() + 1} 月 ${d.getDate()} 日 · ${weekdays[d.getDay()]}`;
}

export function OverviewView({
  workspaceMode,
  projects,
  pendingApprovals,
  onOpenProject,
  onOpenProjectSettings,
  onOpenInboxItem,
  onOpenAddProject,
  onSwitchToDemo,
}: OverviewViewProps) {
  const { locale, t } = useI18n();
  const activeProjects = projects.filter((p) => !p.is_archived);
  const runningProjects = activeProjects.filter((p) => p.running_count > 0).length;
  const formattedDate =
    locale === 'zh-CN'
      ? formatChineseDate()
      : new Intl.DateTimeFormat(locale, { dateStyle: 'full' }).format(new Date());

  return (
    <div className="page-container" data-testid="overview-view">
      <div className="page-inner">
        {/* Clean Header: Title + Date */}
        <div className="page-header-row">
          <div>
            <h1 className="page-h1">{t('overview.title')}</h1>
            <div className="page-sub">{formattedDate}</div>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="btn btn-primary" onClick={onOpenAddProject}>
              <Plus size={14} />
              {t('overview.openLocal')}
            </button>
          </div>
        </div>

        {/* Top Summary Row: Strictly at most 2 concise solid cards (Section 2.4) */}
        <div className="summary-grid-2">
          <button
            type="button"
            className="summary-kpi-card"
            data-testid="overview-kpi-inbox"
            onClick={() => onOpenInboxItem()}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', color: 'var(--text-muted)', fontSize: 13 }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Inbox size={14} />
                {t('overview.pendingTitle')}
              </span>
              <ArrowRight size={14} />
            </div>
            <div className="summary-kpi-num" style={{ color: pendingApprovals.length > 0 ? 'var(--accent)' : 'var(--text-primary)' }}>
              {pendingApprovals.length}
            </div>
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
              {pendingApprovals.length > 0
                ? t('overview.pendingDesc')
                : t('overview.pendingEmpty')}
            </div>
          </button>

          <div className="summary-kpi-card" style={{ cursor: 'default' }} data-testid="overview-kpi-projects">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', color: 'var(--text-muted)', fontSize: 13 }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <FolderKanban size={14} />
                {t('overview.activeProjects')}
              </span>
              <span className="pill">{workspaceMode === 'demo' ? t('overview.demoBadge') : t('overview.localBadge')}</span>
            </div>
            <div className="summary-kpi-num">{activeProjects.length}</div>
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
              {runningProjects > 0
                ? t('overview.projectsRunning')
                : t('overview.projectsIdle')}
            </div>
          </div>
        </div>

        {/* Pending Approvals Section — Hidden completely when empty (Section 2.4) */}
        {pendingApprovals.length > 0 && (
          <div className="card" data-testid="overview-pending-section">
            <div className="section-title-row">
              <strong style={{ fontSize: 14.5 }}>{t('overview.pendingSection')}</strong>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => onOpenInboxItem()}>
                {t('overview.goInbox')}
                <ArrowRight size={13} />
              </button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {pendingApprovals.slice(0, 5).map((item) => (
                <div
                  key={item.id}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 12,
                    padding: '11px 13px',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--bg-canvas)',
                    border: '1px solid var(--border)',
                  }}
                >
                  <div style={{ minWidth: 0, display: 'flex', flexDirection: 'column', gap: 3 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
                      <span className="pill pill-warn">{item.category_label}</span>
                      <span style={{ fontWeight: 600, fontSize: 13.5 }}>{item.title}</span>
                    </div>
                    <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
                      项目：{item.project_name} · {item.summary || item.expected_side_effects || '等待确认'}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => onOpenInboxItem(item.id)}
                  >
                    处理
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Recent Projects List */}
        <div className="card">
          <div className="section-title-row">
            <strong style={{ fontSize: 14.5 }}>最近项目</strong>
            {workspaceMode === 'real' && activeProjects.length === 0 && (
              <button type="button" className="btn btn-sm" onClick={onSwitchToDemo}>
                体验离线示例
              </button>
            )}
          </div>

          {activeProjects.length === 0 ? (
            <div
              style={{
                padding: '28px 16px',
                textAlign: 'center',
                color: 'var(--text-secondary)',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: 10,
              }}
            >
              <CheckCircle2 size={24} style={{ color: 'var(--text-muted)' }} />
              <div style={{ fontWeight: 600, color: 'var(--text-primary)' }}>本地工作区当前为空</div>
              <div style={{ fontSize: 13, maxWidth: 420 }}>
                不会预置虚拟项目或示范数据。您可以直接打开一个本地研究文件夹，或随时切换到独立的离线示例空间体验完整流程。
              </div>
              <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
                <button type="button" className="btn btn-primary" onClick={onOpenAddProject}>
                  打开本地项目目录
                </button>
                <button type="button" className="btn" onClick={onSwitchToDemo}>
                  体验离线示例
                </button>
              </div>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {activeProjects.map((proj) => (
                <div
                  key={proj.id}
                  data-testid={`overview-project-${proj.id}`}
                  style={{
                    padding: '13px 15px',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--bg-canvas)',
                    border: '1px solid var(--border)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 14,
                    flexWrap: 'wrap',
                  }}
                >
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0, flex: 1 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 14.5 }}>{proj.name}</strong>
                      <span
                        className={`pill ${
                          proj.pending_approvals > 0
                            ? 'pill-warn'
                            : proj.running_count > 0
                            ? 'pill-accent'
                            : 'pill-pass'
                        }`}
                      >
                        {proj.status_label}
                      </span>
                      {proj.path_conflicts.length > 0 && (
                        <span className="pill pill-fail">存在目录重叠提示</span>
                      )}
                    </div>
                    <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
                      {proj.research_question || '可在主对话直接描述研究目标，由系统自动拆解分工并汇总结果。'}
                    </div>
                    <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                      {proj.authorized_root} · 任务 {proj.task_count} · 科研记录 {proj.record_count}
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => onOpenProjectSettings(proj)}
                    >
                      <Settings2 size={13} />
                      设置
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      onClick={() => onOpenProject(proj)}
                    >
                      进入主对话
                      <ArrowRight size={13} />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
