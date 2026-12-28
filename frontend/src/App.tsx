import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Archive,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FolderOpen,
  FolderPlus,
  Globe,
  HelpCircle,
  History,
  Image as ImageIcon,
  Inbox,
  LayoutDashboard,
  LayoutPanelLeft,
  MessageSquare,
  Moon,
  Pause,
  Play,
  Plus,
  PanelRight,
  Settings,
  Settings2,
  Sparkles,
  Sun,
  Terminal,
  X,
} from 'lucide-react';
import { api } from './api/client';
import { getDesktopBridge } from './api/desktopBridge';
import { LOCALE_OPTIONS, useI18n, type LocaleCode } from './i18n';
import { ChatView } from './components/ChatView';
import { FigureViewer } from './components/FigureViewer';
import { FindingModal } from './components/FindingModal';
import { HistoryView } from './components/HistoryView';
import { InboxView } from './components/InboxView';
import { InspectorPanel } from './components/InspectorPanel';
import { MainDispatchView } from './components/MainDispatchView';
import { OverviewView } from './components/OverviewView';
import { ProjectSettingsView } from './components/ProjectSettingsView';
import { RecordsView } from './components/RecordsView';
import { SettingsAgentsView } from './components/SettingsAgentsView';
import { WorklogDrawer } from './components/WorklogDrawer';
import type {
  AgentProfile,
  AnchorSnapshot,
  ApprovalItem,
  ArtifactData,
  EventData,
  PrimaryView,
  ProjectSummary,
  ProjectTaskItem,
  TaskStateResponse,
  ThemeMode,
  ThemePreference,
  WorkspaceMode,
} from './types/workbench';

function resolveTheme(pref: ThemePreference): ThemeMode {
  if (pref === 'light' || pref === 'dark') return pref;
  if (typeof window !== 'undefined' && window.matchMedia) {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  return 'dark';
}

export function App() {
  const { locale, setLocale, t } = useI18n();
  const [loading, setLoading] = useState(true);
  const [workspaceMode, setWorkspaceMode] = useState<WorkspaceMode>('real');
  const [dataDir, setDataDir] = useState('');
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [archivedProjects, setArchivedProjects] = useState<ProjectSummary[]>([]);
  const [showArchived, setShowArchived] = useState(false);
  const [tasksByProject, setTasksByProject] = useState<Record<string, ProjectTaskItem[]>>({});
  const [expandedProjects, setExpandedProjects] = useState<Record<string, boolean>>({});
  const [pendingApprovals, setPendingApprovals] = useState<ApprovalItem[]>([]);
  const [agents, setAgents] = useState<AgentProfile[]>([]);

  // Active navigation selection
  const [activeView, setActiveView] = useState<PrimaryView>('overview');
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [inboxFocusId, setInboxFocusId] = useState<string | null>(null);

  // Figure Review state (for tasks with artifacts)
  const [taskState, setTaskState] = useState<TaskStateResponse | null>(null);
  const [events, setEvents] = useState<EventData[]>([]);
  const [selectedArtifactId, setSelectedArtifactId] = useState<string>('N2');
  const [selectedRevisionId, setSelectedRevisionId] = useState<string>('rev_n2_v1');
  const [selectedObjectId, setSelectedObjectId] = useState<string | null>(null);
  const [rightWidth, setRightWidth] = useState<number>(324);
  const [worklogOpen, setWorklogOpen] = useState<boolean>(false);
  const [showPlainGuide, setShowPlainGuide] = useState<boolean>(false);
  const [highlightedFindingId, setHighlightedFindingId] = useState<string | null>(null);
  const [pendingFindingAnchor, setPendingFindingAnchor] = useState<AnchorSnapshot | null>(null);
  const [inspectorDrawerOpen, setInspectorDrawerOpen] = useState<boolean>(false);

  // Preferences
  const [themePref, setThemePref] = useState<ThemePreference>(() => {
    const saved = localStorage.getItem('airva_theme_pref') || localStorage.getItem('mira_theme_pref');
    if (saved === 'light' || saved === 'dark' || saved === 'system') return saved;
    return 'dark';
  });
  const [closeBehavior, setCloseBehavior] = useState<'tray_when_active' | 'always_tray'>('tray_when_active');
  const [notificationsEnabled, setNotificationsEnabled] = useState<boolean>(true);
  const [activeAgentId, setActiveAgentId] = useState<string>('codex');

  // Responsive sidebar
  const [isNarrow, setIsNarrow] = useState<boolean>(window.innerWidth < 1100);
  const [railOpen, setRailOpen] = useState<boolean>(window.innerWidth >= 1100);

  // Add Project modal
  const [addProjectOpen, setAddProjectOpen] = useState(false);
  const [newProjName, setNewProjName] = useState('');
  const [newProjRoot, setNewProjRoot] = useState('');
  const [newProjRq, setNewProjRq] = useState('');

  // New Task modal
  const [newTaskProjectId, setNewTaskProjectId] = useState<string | null>(null);
  const [newTaskTitle, setNewTaskTitle] = useState('');

  const [toast, setToast] = useState<string | null>(null);
  const draggingRef = useRef<'right' | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((cur) => (cur === msg ? null : cur));
    }, 3600);
  }, []);

  const persistUi = useCallback((partial: Record<string, unknown>) => {
    void api.saveUiState(partial).catch(() => undefined);
  }, []);

  // Sync theme to documentElement + localStorage + native Windows DWM titlebar
  useEffect(() => {
    const apply = () => {
      const resolved = resolveTheme(themePref);
      document.documentElement.setAttribute('data-theme', resolved);
      localStorage.setItem('airva_theme_pref', themePref);
      void getDesktopBridge()?.setTheme(resolved);
    };
    apply();
    window.addEventListener('pywebviewready', apply);
    const mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
    const onMqChange = () => {
      if (themePref === 'system') apply();
    };
    mq?.addEventListener?.('change', onMqChange);
    return () => {
      window.removeEventListener('pywebviewready', apply);
      mq?.removeEventListener?.('change', onMqChange);
    };
  }, [themePref]);

  // Responsive listener
  useEffect(() => {
    const onResize = () => {
      const narrow = window.innerWidth < 1100;
      setIsNarrow(narrow);
      setRailOpen(!narrow);
      if (!narrow) setInspectorDrawerOpen(false);
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const refreshAgents = useCallback(async () => {
    const res = await api.getAgents();
    setAgents(res.agents);
  }, []);

  const refreshInboxSummary = useCallback(async () => {
    const res = await api.listInbox('pending');
    setPendingApprovals(res.items);
  }, []);

  const refreshProjectTasks = useCallback(async (pid: string) => {
    const res = await api.listProjectTasks(pid);
    setTasksByProject((prev) => ({ ...prev, [pid]: res.tasks }));
    return res.tasks;
  }, []);

  const refreshTaskDetail = useCallback(async (tid: string | null) => {
    if (!tid) {
      setTaskState(null);
      setEvents([]);
      return null;
    }
    try {
      const st = await api.getTask(tid);
      setTaskState(st);
      const ev = await api.getEventsJson(tid, 0);
      setEvents(ev.events);
      if (st.artifacts.length > 0) {
        const curArt =
          st.artifacts.find((a) => a.id === selectedArtifactId) ||
          st.artifacts.find((a) => a.id === 'N2') ||
          st.artifacts[0];
        setSelectedArtifactId(curArt.id);
        setSelectedRevisionId(curArt.current_revision_id);
      }
      return st;
    } catch {
      setTaskState(null);
      return null;
    }
  }, [selectedArtifactId]);

  // Desktop notification deep-link bridge (T22)
  useEffect(() => {
    const w = window as unknown as {
      __airvaNavigateTarget?: (target: {
        project_id?: string;
        task_id?: string;
        approval_id?: string;
        view?: PrimaryView;
      }) => void;
    };
    w.__airvaNavigateTarget = (target) => {
      if (!target || typeof target !== 'object') return;
      if (target.project_id) setActiveProjectId(target.project_id);
      if (target.task_id) {
        setActiveTaskId(target.task_id);
        void refreshTaskDetail(target.task_id);
      }
      if (target.approval_id) {
        setInboxFocusId(target.approval_id);
        setActiveView('inbox');
        return;
      }
      if (target.view) {
        setActiveView(target.view);
      }
    };
    return () => {
      delete w.__airvaNavigateTarget;
    };
  }, [refreshTaskDetail]);

  const refreshWorkspace = useCallback(
    async (preferredProjectId?: string | null, preferredTaskId?: string | null) => {
      const [allProjRes, inboxRes, agentsRes] = await Promise.all([
        api.listProjects(true),
        api.listInbox('pending'),
        api.getAgents(),
      ]);
      const activeList = allProjRes.projects.filter((p) => !p.is_archived);
      const archivedList = allProjRes.projects.filter((p) => p.is_archived);
      setWorkspaceMode(allProjRes.workspace_mode);
      setProjects(activeList);
      setArchivedProjects(archivedList);
      setPendingApprovals(inboxRes.items);
      setAgents(agentsRes.agents);

      // Load tasks for all active projects
      const taskMap: Record<string, ProjectTaskItem[]> = {};
      await Promise.all(
        activeList.map(async (p) => {
          const tRes = await api.listProjectTasks(p.id);
          taskMap[p.id] = tRes.tasks;
        })
      );
      setTasksByProject(taskMap);

      const chosenProj =
        activeList.find((p) => p.id === (preferredProjectId ?? activeProjectId)) ||
        activeList[0] ||
        null;
      setActiveProjectId(chosenProj ? chosenProj.id : null);

      if (chosenProj) {
        setExpandedProjects((prev) => ({ ...prev, [chosenProj.id]: true }));
        const pTasks = taskMap[chosenProj.id] || [];
        const chosenTask =
          pTasks.find((t) => t.id === (preferredTaskId ?? activeTaskId)) || pTasks[0] || null;
        setActiveTaskId(chosenTask ? chosenTask.id : null);
        if (chosenTask) {
          await refreshTaskDetail(chosenTask.id);
        } else {
          setTaskState(null);
        }
      } else {
        setActiveTaskId(null);
        setTaskState(null);
      }
    },
    [activeProjectId, activeTaskId, refreshTaskDetail]
  );

  // Initial bootstrap
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const boot = await api.bootstrap();
        if (!alive) return;
        setWorkspaceMode(boot.workspace_mode);
        setDataDir(boot.data_dir || '');
        const ui = boot.ui_state || {};
        if (ui.theme === 'light' || ui.theme === 'dark' || ui.theme === 'system') {
          setThemePref(ui.theme);
        }
        if (ui.close_behavior === 'tray_when_active' || ui.close_behavior === 'always_tray') {
          setCloseBehavior(ui.close_behavior);
        }
        if (typeof ui.notifications_enabled === 'boolean') {
          setNotificationsEnabled(ui.notifications_enabled);
        }
        if (ui.active_agent_id) setActiveAgentId(ui.active_agent_id);
        if (typeof ui.right_width === 'number') setRightWidth(Math.max(280, Math.min(480, ui.right_width)));
        if (typeof ui.worklog_open === 'boolean') setWorklogOpen(ui.worklog_open);

        await refreshWorkspace(ui.project_id || null, ui.task_id || null);
        if (!alive) return;

        if (ui.active_tab) {
          setActiveView(ui.active_tab);
        } else if (boot.projects.length > 0) {
          setActiveView('dispatch');
        } else {
          setActiveView('overview');
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : '初始化 AIRVA 失败');
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // Keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && !e.shiftKey && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        setRailOpen((o) => !o);
      } else if (mod && e.shiftKey && e.key.toLowerCase() === 'd') {
        e.preventDefault();
        setThemePref((prev) => {
          const next: ThemePreference = resolveTheme(prev) === 'dark' ? 'light' : 'dark';
          persistUi({ theme: next });
          return next;
        });
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [persistUi]);

  // Right inspector drag resize (in figure review view)
  useEffect(() => {
    const onMouseMove = (e: MouseEvent) => {
      if (draggingRef.current !== 'right') return;
      setRightWidth(Math.max(280, Math.min(480, window.innerWidth - e.clientX)));
    };
    const onMouseUp = () => {
      if (draggingRef.current === 'right') {
        persistUi({ right_width: rightWidth });
      }
      draggingRef.current = null;
      document.body.style.cursor = '';
    };
    window.addEventListener('mousemove', onMouseMove);
    window.addEventListener('mouseup', onMouseUp);
    return () => {
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', onMouseUp);
    };
  }, [rightWidth, persistUi]);

  const activeProject = useMemo(
    () =>
      projects.find((p) => p.id === activeProjectId) ||
      archivedProjects.find((p) => p.id === activeProjectId) ||
      null,
    [projects, archivedProjects, activeProjectId]
  );

  const activeProjectTasks = activeProject ? tasksByProject[activeProject.id] || [] : [];
  const activeTask = useMemo(
    () => activeProjectTasks.find((t) => t.id === activeTaskId) || activeProjectTasks[0] || null,
    [activeProjectTasks, activeTaskId]
  );

  const currentArtifact: ArtifactData | undefined = useMemo(() => {
    if (!taskState) return undefined;
    return taskState.artifacts.find((a) => a.id === selectedArtifactId) || taskState.artifacts[0];
  }, [taskState, selectedArtifactId]);

  const currentRevision = useMemo(() => {
    if (!currentArtifact) return undefined;
    return (
      currentArtifact.revisions.find((r) => r.id === selectedRevisionId) ||
      currentArtifact.revisions.find((r) => r.id === currentArtifact.current_revision_id) ||
      currentArtifact.revisions[0]
    );
  }, [currentArtifact, selectedRevisionId]);

  const navigateView = (view: PrimaryView) => {
    setActiveView(view);
    persistUi({ active_tab: view });
    if (isNarrow) setRailOpen(false);
  };

  const handleOpenProjectTask = async (proj: ProjectSummary, task?: ProjectTaskItem, targetView: PrimaryView = 'dispatch') => {
    setActiveProjectId(proj.id);
    setExpandedProjects((prev) => ({ ...prev, [proj.id]: true }));
    let list = tasksByProject[proj.id];
    if (!list) {
      list = await refreshProjectTasks(proj.id);
    }
    let chosen = task || list[0];
    if (!chosen) {
      const created = await api.createProjectTask(proj.id, {
        title: `${proj.name} · 主协作任务`,
        research_question: proj.research_question,
      });
      list = await refreshProjectTasks(proj.id);
      chosen = list.find((x) => x.id === created.task.id) || list[0];
    }
    if (chosen) {
      setActiveTaskId(chosen.id);
      await refreshTaskDetail(chosen.id);
      persistUi({ project_id: proj.id, task_id: chosen.id, active_tab: targetView });
    }
    setActiveView(targetView);
    if (isNarrow) setRailOpen(false);
  };

  const handleSwitchWorkspaceMode = async (nextMode: WorkspaceMode) => {
    try {
      await api.switchWorkspaceMode(nextMode);
      await refreshWorkspace(null, null);
      const boot = await api.bootstrap();
      setDataDir(boot.data_dir || '');
      if (nextMode === 'demo' && boot.projects.length > 0) {
        setActiveView('dispatch');
      } else {
        setActiveView('overview');
      }
      showToast(
        nextMode === 'demo'
          ? '已切换到独立离线示例空间（与真实本地项目目录完全隔离）'
          : '已切换回本地真实工作区'
      );
    } catch (err) {
      showToast(err instanceof Error ? err.message : '切换工作区失败');
    }
  };

  const handlePickNewProjectDir = async () => {
    const bridge = getDesktopBridge();
    if (bridge) {
      const picked = await bridge.pickDirectory('选择本地科研项目目录');
      if (picked.ok && picked.path) {
        setNewProjRoot(picked.path);
        if (!newProjName.trim()) {
          const base = picked.path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || '';
          if (base) setNewProjName(base);
        }
      }
    }
  };

  const handleCreateProject = async () => {
    if (!newProjName.trim() || !newProjRoot.trim()) return;
    try {
      const res = await api.createProject({
        name: newProjName.trim(),
        authorized_root: newProjRoot.trim(),
        research_question: newProjRq.trim(),
      });
      setAddProjectOpen(false);
      setNewProjName('');
      setNewProjRoot('');
      setNewProjRq('');
      await refreshWorkspace(res.project.id, null);
      await handleOpenProjectTask(res.project, undefined, 'dispatch');
      showToast(`已打开本地项目“${res.project.name}”`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '添加项目失败');
    }
  };

  const handleCreateNewTask = async () => {
    if (!newTaskProjectId || !newTaskTitle.trim()) return;
    try {
      const res = await api.createProjectTask(newTaskProjectId, {
        title: newTaskTitle.trim(),
      });
      const proj = projects.find((p) => p.id === newTaskProjectId);
      setNewTaskProjectId(null);
      setNewTaskTitle('');
      const tasks = await refreshProjectTasks(newTaskProjectId);
      const created = tasks.find((t) => t.id === res.task.id);
      if (proj && created) {
        await handleOpenProjectTask(proj, created, 'dispatch');
      }
      showToast(`已新建研究任务“${res.task.title}”`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '创建任务失败');
    }
  };

  const handleSelectArtifact = (nextArtifact: ArtifactData, explicitRevId?: string) => {
    const nextRevId = explicitRevId || nextArtifact.current_revision_id;
    const nextRev =
      nextArtifact.revisions.find((r) => r.id === nextRevId) || nextArtifact.revisions[0];
    let nextObjectId: string | null = null;
    if (
      selectedObjectId &&
      currentArtifact &&
      nextArtifact.scene_id === currentArtifact.scene_id &&
      nextRev?.anchors.some((a) => a.object_id === selectedObjectId)
    ) {
      nextObjectId = selectedObjectId;
    }
    setSelectedArtifactId(nextArtifact.id);
    setSelectedRevisionId(nextRevId);
    setSelectedObjectId(nextObjectId);
    setHighlightedFindingId(null);
    persistUi({
      artifact_id: nextArtifact.id,
      revision_id: nextRevId,
      selected_object_id: nextObjectId,
    });
  };

  const handleCreateFindingSubmit = async (data: {
    severity: 'blocking' | 'major' | 'minor' | 'question';
    title: string;
    body: string;
    basis: string;
    revision_requirement: string;
  }) => {
    if (!taskState || !currentArtifact || !currentRevision || !pendingFindingAnchor) return;
    try {
      await api.postAction(taskState.task.id, {
        action_type: 'post_finding',
        expected_snapshot_id: taskState.task.review_snapshot_id,
        run_id: 'run_reviewer_sim_1',
        payload: {
          artifact_id: currentArtifact.id,
          target_revision_id: currentRevision.id,
          anchor_snapshot: pendingFindingAnchor,
          ...data,
        },
      });
      await refreshTaskDetail(taskState.task.id);
      showToast(`已提交审图意见“${data.title}”`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '提交意见失败');
    }
  };

  const handlePauseResume = async () => {
    if (!taskState) return;
    const isPaused = taskState.task.state === 'PAUSED';
    try {
      await api.postAction(taskState.task.id, {
        action_type: isPaused ? 'resume' : 'pause',
        actor_role: 'human',
        payload: isPaused ? { target_state: 'REVIEW' } : { reason: '研究者手动暂停审核流程' },
      });
      await refreshTaskDetail(taskState.task.id);
      showToast(isPaused ? '已恢复审图流程' : '已暂停审图流程');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '切换状态失败');
    }
  };

  const resolvedTheme = resolveTheme(themePref);
  const inTaskView =
    activeView === 'dispatch' ||
    activeView === 'results' ||
    activeView === 'chat' ||
    activeView === 'history' ||
    activeView === 'project_settings';

  const currentFindings = useMemo(() => {
    if (!taskState || !currentArtifact || !currentRevision) return [];
    return taskState.findings.filter(
      (f) => f.artifact_id === currentArtifact.id && f.target_revision_id === currentRevision.id
    );
  }, [taskState, currentArtifact, currentRevision]);

  const historicalFindings = useMemo(() => {
    if (!taskState || !currentArtifact || !currentRevision) return [];
    return taskState.findings.filter(
      (f) => f.artifact_id === currentArtifact.id && f.target_revision_id !== currentRevision.id
    );
  }, [taskState, currentArtifact, currentRevision]);

  const artifactChecks = useMemo(() => {
    if (!taskState || !currentArtifact) return [];
    return taskState.checks.filter((c) => c.artifact_id === currentArtifact.id);
  }, [taskState, currentArtifact]);

  if (loading) {
    return (
      <div className="airva-frame" style={{ alignItems: 'center', justifyContent: 'center', color: 'var(--text-muted)' }}>
        正在启动 AIRVA 科研核验工作台…
      </div>
    );
  }

  const showCleanOnboarding =
    workspaceMode === 'real' &&
    projects.length === 0 &&
    activeView !== 'settings' &&
    activeView !== 'inbox';

  return (
    <div className="airva-frame">
      {/* Persistent Left Navigation Rail (Solid #101010 Dark / #F4F4F3 Light) */}
      {railOpen && (
        <aside className={`airva-rail ${isNarrow ? 'drawer-open' : ''}`} data-testid="main-nav-rail">
          <div className="airva-rail-header">
            <div className="airva-brand">
              <span className="airva-brand-mark">A</span>
              <span>AIRVA</span>
            </div>
            <button
              type="button"
              className="btn btn-icon btn-ghost"
              title="折叠左侧导航 (Ctrl+B)"
              onClick={() => setRailOpen(false)}
            >
              <LayoutPanelLeft size={15} />
            </button>
          </div>

          <div className="airva-rail-scroll">
            {/* Primary Navigation */}
            <div className="rail-nav-group">
              <button
                type="button"
                className="rail-item"
                data-testid="nav-new-task"
                onClick={() => {
                  if (activeProject) {
                    setNewTaskProjectId(activeProject.id);
                  } else {
                    setAddProjectOpen(true);
                  }
                }}
              >
                <span className="rail-item-left">
                  <Plus size={15} />
                  <span className="rail-item-text">{t('nav.newTask')}</span>
                </span>
              </button>

              <button
                type="button"
                className={`rail-item ${activeView === 'overview' ? 'active' : ''}`}
                data-testid="nav-overview"
                onClick={() => navigateView('overview')}
              >
                <span className="rail-item-left">
                  <LayoutDashboard size={15} />
                  <span className="rail-item-text">{t('nav.overview')}</span>
                </span>
              </button>

              <button
                type="button"
                className={`rail-item ${activeView === 'inbox' ? 'active' : ''}`}
                data-testid="nav-inbox"
                onClick={() => {
                  setInboxFocusId(null);
                  navigateView('inbox');
                }}
              >
                <span className="rail-item-left">
                  <Inbox size={15} />
                  <span className="rail-item-text">{t('nav.inbox')}</span>
                </span>
                {pendingApprovals.length > 0 && (
                  <span className="rail-badge" data-testid="inbox-count-badge">
                    {pendingApprovals.length}
                  </span>
                )}
              </button>

              <button
                type="button"
                className={`rail-item ${activeView === 'records' ? 'active' : ''}`}
                data-testid="nav-records"
                onClick={() => navigateView('records')}
              >
                <span className="rail-item-left">
                  <BookOpen size={15} />
                  <span className="rail-item-text">{t('nav.records')}</span>
                </span>
              </button>
            </div>

            {/* Projects & Main Tasks Only (Sub-agent sessions stay folded inside tasks!) */}
            <div>
              <div className="rail-section-header">
                <span>{t('nav.projects')}</span>
                <button
                  type="button"
                  className="btn btn-icon btn-ghost"
                  style={{ width: 22, height: 22 }}
                  title={t('nav.openProjectTitle')}
                  data-testid="rail-add-project-btn"
                  onClick={() => setAddProjectOpen(true)}
                >
                  <FolderPlus size={13} />
                </button>
              </div>

              {projects.length === 0 ? (
                <div style={{ padding: '6px 10px', fontSize: 12, color: 'var(--text-muted)' }}>
                  {t('nav.noProjects')}
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                  {projects.map((proj) => {
                    const isExpanded = Boolean(expandedProjects[proj.id]);
                    const pTasks = tasksByProject[proj.id] || [];
                    const isActiveProj = proj.id === activeProjectId && inTaskView;
                    return (
                      <div key={proj.id} className="rail-project-card">
                        <button
                          type="button"
                          className={`rail-project-row ${isActiveProj ? 'active' : ''}`}
                          data-testid={`rail-project-${proj.id}`}
                          onClick={() => {
                            setExpandedProjects((prev) => ({ ...prev, [proj.id]: !isExpanded }));
                            if (!isActiveProj) {
                              void handleOpenProjectTask(proj);
                            }
                          }}
                        >
                          <span className="rail-item-left">
                            {isExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                            <span className="rail-item-text">{proj.name}</span>
                          </span>
                          <span
                            className={`status-dot ${
                              proj.pending_approvals > 0
                                ? 'dot-open'
                                : proj.running_count > 0
                                ? 'dot-blocking'
                                : 'dot-pass'
                            }`}
                            title={proj.status_label}
                          />
                        </button>

                        {isExpanded && (
                          <div className="rail-task-list">
                            {pTasks.map((t) => {
                              const isSelTask = t.id === activeTaskId && inTaskView;
                              return (
                                <button
                                  key={t.id}
                                  type="button"
                                  data-testid={`rail-task-${t.id}`}
                                  className={`rail-task-btn ${isSelTask ? 'active' : ''}`}
                                  onClick={() => void handleOpenProjectTask(proj, t, 'dispatch')}
                                >
                                  <span className="rail-item-text">{t.title}</span>
                                  {t.artifact_count > 0 && (
                                    <ImageIcon size={12} style={{ opacity: 0.6, flexShrink: 0 }} />
                                  )}
                                </button>
                              );
                            })}
                            <button
                              type="button"
                              className="rail-task-btn"
                              style={{ color: 'var(--text-muted)', fontSize: 12 }}
                              onClick={() => setNewTaskProjectId(proj.id)}
                            >
                              + 新建任务
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Archived Projects Toggle */}
              {archivedProjects.length > 0 && (
                <div style={{ marginTop: 8 }}>
                  <button
                    type="button"
                    className="rail-item"
                    style={{ fontSize: 12, color: 'var(--text-muted)' }}
                    onClick={() => setShowArchived((s) => !s)}
                  >
                    <span className="rail-item-left">
                      <Archive size={13} />
                      <span>已归档项目 ({archivedProjects.length})</span>
                    </span>
                    {showArchived ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                  </button>
                  {showArchived && (
                    <div className="rail-task-list">
                      {archivedProjects.map((ap) => (
                        <button
                          key={ap.id}
                          type="button"
                          className="rail-task-btn"
                          onClick={() => {
                            setActiveProjectId(ap.id);
                            navigateView('project_settings');
                          }}
                        >
                          <span className="rail-item-text">{ap.name}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Rail Footer: Settings + 6-Language Switcher + Quiet Workspace Mode Switch */}
          <div className="airva-rail-footer">
            <button
              type="button"
              className={`rail-item ${activeView === 'settings' ? 'active' : ''}`}
              data-testid="nav-settings"
              onClick={() => navigateView('settings')}
            >
              <span className="rail-item-left">
                <Settings size={15} />
                <span className="rail-item-text">{t('nav.settings')}</span>
              </span>
            </button>

            <div className="workspace-mode-switch" style={{ paddingTop: 2, paddingBottom: 2 }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                <Globe size={12} />
                {t('nav.language')}
              </span>
              <select
                className="select-clean"
                data-testid="rail-language-select"
                aria-label={t('nav.language')}
                style={{ padding: '1px 6px', fontSize: 11.5, minWidth: 84 }}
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

            <div className="workspace-mode-switch">
              <span>{workspaceMode === 'demo' ? t('nav.demoSpace') : t('nav.realSpace')}</span>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                style={{ padding: '2px 7px', fontSize: 11.5 }}
                data-testid="workspace-mode-toggle"
                onClick={() =>
                  void handleSwitchWorkspaceMode(workspaceMode === 'demo' ? 'real' : 'demo')
                }
              >
                {workspaceMode === 'demo' ? t('nav.switchToReal') : t('nav.enterDemo')}
              </button>
            </div>
          </div>
        </aside>
      )}

      {/* Right Main Stage */}
      <main className="airva-stage">
        {/* Minimal Solid Stage Header (NO duplicated model/effort switcher!) */}
        <header className="stage-header">
          <div className="stage-header-left">
            {!railOpen && (
              <button
                type="button"
                className="btn btn-icon btn-ghost"
                title="展开导航栏 (Ctrl+B)"
                onClick={() => setRailOpen(true)}
              >
                <LayoutPanelLeft size={16} />
              </button>
            )}
            {inTaskView && activeProject ? (
              <>
                <span className="stage-crumb">{activeProject.name}</span>
                <span className="stage-crumb">/</span>
                <span className="stage-title">{activeTask?.title || '主对话'}</span>
              </>
            ) : (
              <span className="stage-title">
                {activeView === 'overview'
                  ? t('overview.kicker')
                  : activeView === 'inbox'
                  ? t('nav.inbox')
                  : activeView === 'records'
                  ? t('nav.records')
                  : t('nav.settings')}
              </span>
            )}
          </div>

          {/* Contextual Task Tabs when inside a project task */}
          {inTaskView && activeProject && activeTask && (
            <nav className="topbar-tabs" aria-label="任务视图切换">
              <button
                type="button"
                data-testid="task-tab-dispatch"
                className={`tab-btn ${activeView === 'dispatch' ? 'active' : ''}`}
                onClick={() => navigateView('dispatch')}
              >
                <Sparkles size={13} />
                {t('tab.dispatch')}
              </button>
              <button
                type="button"
                data-testid="task-tab-results"
                className={`tab-btn ${activeView === 'results' ? 'active' : ''}`}
                onClick={() => navigateView('results')}
              >
                <ImageIcon size={13} />
                {t('tab.results')}
                {activeTask.artifact_count > 0 && (
                  <span className="pill" style={{ padding: '0 5px', fontSize: 10.5 }}>
                    {activeTask.artifact_count}
                  </span>
                )}
              </button>
              <button
                type="button"
                data-testid="task-tab-chat"
                className={`tab-btn ${activeView === 'chat' ? 'active' : ''}`}
                onClick={() => navigateView('chat')}
              >
                <MessageSquare size={13} />
                {t('tab.chat')}
              </button>
              <button
                type="button"
                data-testid="task-tab-history"
                className={`tab-btn ${activeView === 'history' ? 'active' : ''}`}
                onClick={() => navigateView('history')}
              >
                <History size={13} />
                {t('tab.history')}
              </button>
              <button
                type="button"
                data-testid="task-tab-project-settings"
                className={`tab-btn ${activeView === 'project_settings' ? 'active' : ''}`}
                onClick={() => navigateView('project_settings')}
              >
                <Settings2 size={13} />
                {t('tab.projectSettings')}
              </button>
            </nav>
          )}

          {/* Quiet Right Controls */}
          <div className="stage-header-right">
            {activeView === 'results' && taskState && (
              <>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => {
                    const next = !worklogOpen;
                    setWorklogOpen(next);
                    persistUi({ worklog_open: next });
                  }}
                >
                  <Terminal size={13} />
                  {t('topbar.activityLog')}
                </button>
                <button type="button" className="btn btn-sm" onClick={() => void handlePauseResume()}>
                  {taskState.task.state === 'PAUSED' ? <Play size={13} /> : <Pause size={13} />}
                  {taskState.task.state === 'PAUSED' ? t('topbar.resume') : t('topbar.pause')}
                </button>
              </>
            )}

            <button
              type="button"
              className="btn btn-icon btn-ghost"
              data-testid="theme-toggle-btn"
              title={`切换外观（当前：${resolvedTheme === 'dark' ? '深色' : '浅色'}）`}
              onClick={() => {
                const next: ThemePreference = resolvedTheme === 'dark' ? 'light' : 'dark';
                setThemePref(next);
                persistUi({ theme: next });
              }}
            >
              {resolvedTheme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
            </button>
          </div>
        </header>

        {/* Active Stage Body */}
        {showCleanOnboarding ? (
          <div className="onboarding-stage" data-testid="clean-onboarding">
            <div className="onboarding-card">
              <div className="airva-brand" style={{ fontSize: 18 }}>
                <span className="airva-brand-mark" style={{ width: 28, height: 28, fontSize: 14 }}>
                  A
                </span>
                <span>AIRVA · {t('onboard.badge')}</span>
              </div>
              <div style={{ fontSize: 15, color: 'var(--text-secondary)', lineHeight: 1.7 }}>
                {t('onboard.subtitle')}
              </div>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', paddingTop: 4 }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  data-testid="onboarding-open-project-btn"
                  onClick={() => setAddProjectOpen(true)}
                >
                  <FolderOpen size={15} />
                  {t('onboard.openLocal')}
                </button>
                <button
                  type="button"
                  className="btn"
                  data-testid="onboarding-setup-agents-btn"
                  onClick={() => navigateView('settings')}
                >
                  <Settings size={15} />
                  {t('onboard.setupAgents')}
                </button>
                <button
                  type="button"
                  className="btn"
                  data-testid="onboarding-enter-demo-btn"
                  onClick={() => void handleSwitchWorkspaceMode('demo')}
                >
                  <Sparkles size={15} />
                  {t('onboard.enterDemo')}
                </button>
              </div>
            </div>
          </div>
        ) : activeView === 'overview' ? (
          <OverviewView
            workspaceMode={workspaceMode}
            projects={projects}
            pendingApprovals={pendingApprovals}
            onOpenProject={(proj) => void handleOpenProjectTask(proj, undefined, 'dispatch')}
            onOpenProjectSettings={(proj) => {
              setActiveProjectId(proj.id);
              navigateView('project_settings');
            }}
            onOpenInboxItem={(aid) => {
              setInboxFocusId(aid || null);
              navigateView('inbox');
            }}
            onOpenAddProject={() => setAddProjectOpen(true)}
            onSwitchToDemo={() => void handleSwitchWorkspaceMode('demo')}
          />
        ) : activeView === 'inbox' ? (
          <InboxView
            projects={projects}
            initialSelectedId={inboxFocusId}
            onChanged={async () => {
              await refreshInboxSummary();
              await refreshWorkspace(activeProjectId, activeTaskId);
            }}
            onToast={showToast}
          />
        ) : activeView === 'records' ? (
          <RecordsView
            projects={projects}
            activeProjectId={activeProjectId}
            onToast={showToast}
          />
        ) : activeView === 'settings' ? (
          <SettingsAgentsView
            taskId={activeTaskId}
            agents={agents}
            themePref={themePref}
            closeBehavior={closeBehavior}
            notificationsEnabled={notificationsEnabled}
            dataDir={dataDir}
            onChangeTheme={(pref) => {
              setThemePref(pref);
              persistUi({ theme: pref });
            }}
            onChangeCloseBehavior={(b) => {
              setCloseBehavior(b);
              persistUi({ close_behavior: b });
            }}
            onChangeNotifications={(enabled) => {
              setNotificationsEnabled(enabled);
              persistUi({ notifications_enabled: enabled });
            }}
            onRefreshAgents={refreshAgents}
            onRefreshAll={async () => {
              await refreshWorkspace(activeProjectId, activeTaskId);
            }}
            onToast={showToast}
          />
        ) : activeView === 'project_settings' && activeProject ? (
          <ProjectSettingsView
            project={activeProject}
            allProjects={[...projects, ...archivedProjects]}
            activeTask={activeTask}
            agents={agents}
            onRefreshProjects={async () => {
              await refreshWorkspace(activeProjectId, activeTaskId);
            }}
            onToast={showToast}
          />
        ) : activeView === 'dispatch' && activeProject && activeTask ? (
          <MainDispatchView
            workspaceMode={workspaceMode}
            project={activeProject}
            task={activeTask}
            agents={agents}
            activeAgentId={activeAgentId}
            onSelectAgent={(aid) => {
              setActiveAgentId(aid);
              persistUi({ active_agent_id: aid });
            }}
            onRefreshAgents={refreshAgents}
            onRefreshAll={async () => {
              await refreshInboxSummary();
              await refreshWorkspace(activeProject.id, activeTask.id);
            }}
            onOpenResults={() => navigateView('results')}
            onOpenInboxItem={(aid) => {
              setInboxFocusId(aid);
              navigateView('inbox');
            }}
            onToast={showToast}
          />
        ) : activeView === 'chat' && activeTask ? (
          <ChatView
            task={activeTask}
            agents={agents}
            activeAgentId={activeAgentId}
            onSelectAgent={(aid) => {
              setActiveAgentId(aid);
              persistUi({ active_agent_id: aid });
            }}
            currentArtifact={currentArtifact}
            currentRevision={currentRevision}
            onRefreshAgents={refreshAgents}
            onRefreshTask={async () => {
              if (activeProject) await refreshProjectTasks(activeProject.id);
            }}
            onToast={showToast}
          />
        ) : activeView === 'history' && taskState ? (
          <HistoryView
            taskState={taskState}
            onInspectRevision={(artId, revId) => {
              const found = taskState.artifacts.find((a) => a.id === artId);
              if (found) {
                handleSelectArtifact(found, revId);
                navigateView('results');
              }
            }}
            onRefresh={async () => {
              await refreshTaskDetail(taskState.task.id);
            }}
            onToast={showToast}
          />
        ) : activeView === 'results' && taskState && currentArtifact && currentRevision ? (
          /* Figure-First Review Workspace (Compact top artifact selector strip + Figure above the fold) */
          <div className="results-shell" data-testid="results-workspace">
            {/* Compact Single-Row Figure Selector Strip (replaces redundant second left sidebar) */}
            <div className="figure-selector-bar" data-testid="figure-selector-bar">
              <div className="figure-selector-pills">
                {taskState.artifacts.map((art) => {
                  const isActive = art.id === currentArtifact.id;
                  const artFindings = taskState.findings.filter(
                    (f) => f.artifact_id === art.id && f.status !== 'resolved'
                  );
                  const hasBlocking = artFindings.some((f) => f.severity === 'blocking');
                  const hasOpen = artFindings.length > 0;
                  return (
                    <button
                      key={art.id}
                      type="button"
                      data-testid={`artifact-item-${art.id}`}
                      className={`figure-pill-btn ${isActive ? 'active' : ''}`}
                      onClick={() => handleSelectArtifact(art)}
                    >
                      <span className="artifact-code" style={{ marginRight: 2 }}>{art.code}</span>
                      <span>{art.title}</span>
                      <span
                        className={`status-dot ${
                          hasBlocking ? 'dot-blocking' : hasOpen ? 'dot-open' : 'dot-pass'
                        }`}
                      />
                    </button>
                  );
                })}
              </div>

              <div className="figure-selector-meta">
                <div className="signoff-mini-strip" title="三轨签收状态">
                  <span>图件：{taskState.task.signoff_tracks.figure_approved ? '已确认' : '待确认'}</span>
                  <span>·</span>
                  <span>数值：{taskState.task.signoff_tracks.numeric_approved ? '已通过' : '待核验'}</span>
                  <span>·</span>
                  <span>讲稿：{taskState.task.signoff_tracks.ppt_updated ? '已同步' : '未同步'}</span>
                </div>
                {isNarrow && (
                  <button
                    type="button"
                    className={`btn btn-sm ${inspectorDrawerOpen ? 'btn-primary' : ''}`}
                    data-testid="toggle-inspector-drawer-btn"
                    onClick={() => setInspectorDrawerOpen((o) => !o)}
                  >
                    <PanelRight size={13} />
                    图件备注
                  </button>
                )}
              </div>
            </div>

            <div className="workspace-body">
              {/* Center Formal Output — Figure IMMEDIATELY under 1-line conclusion */}
              <section className="center-column">
                <div className="formal-scroll">
                  <div className="formal-header">
                    <div className="eyebrow-row">
                      <span className="eyebrow-label">
                        <BookOpen size={13} />
                        <span>正式输出 · {currentArtifact.code}</span>
                        <span>·</span>
                        <span>{currentArtifact.title}</span>
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={() => setShowPlainGuide((v) => !v)}
                      >
                        <HelpCircle size={13} />
                        {showPlainGuide ? '收起通俗导读' : '通俗导读'}
                      </button>
                    </div>

                    <h1 className="claim-statement" data-testid="formal-claim-statement">
                      {currentRevision.claim?.statement || currentArtifact.title}
                    </h1>

                    {showPlainGuide && currentRevision.claim?.plain_language_guide && (
                      <div className="plain-guide-box">
                        {currentRevision.claim.plain_language_guide}
                      </div>
                    )}
                  </div>

                  {/* Scientific Plot IMMEDIATELY visible above the fold (wide & 960x700 narrow) */}
                  <FigureViewer
                    artifact={currentArtifact}
                    revision={currentRevision}
                    selectedObjectId={selectedObjectId}
                    highlightedFindingId={highlightedFindingId}
                    currentFindings={currentFindings}
                    onSelectRevision={(revId) => {
                      setSelectedRevisionId(revId);
                      setHighlightedFindingId(null);
                      persistUi({ revision_id: revId });
                    }}
                    onSelectObject={(oid) => {
                      setSelectedObjectId(oid);
                      persistUi({ selected_object_id: oid });
                    }}
                    onSelectFinding={(fid) => setHighlightedFindingId(fid)}
                    onCreateAnchoredFinding={(anchor) => setPendingFindingAnchor(anchor)}
                    onToast={showToast}
                  />

                  {/* Scope & Limitations placed cleanly BELOW the Figure */}
                  {currentRevision.claim && (
                    <div className="scope-strip">
                      <div className="scope-card">
                        <div className="scope-card-title" style={{ color: 'var(--pass-fg)' }}>
                          <CheckCircle2 size={13} />
                          已核验范围
                        </div>
                        <div style={{ color: 'var(--text-secondary)' }}>
                          {currentRevision.claim.verified_scope.join('；') || '暂未完成全部核验'}
                        </div>
                      </div>
                      <div className="scope-card">
                        <div className="scope-card-title" style={{ color: 'var(--warn-fg)' }}>
                          未核实缺口与限制
                        </div>
                        <div style={{ color: 'var(--text-secondary)' }}>
                          {[
                            ...currentRevision.claim.unverified_gaps,
                            ...currentRevision.claim.limitations,
                          ].join('；') || '无'}
                        </div>
                      </div>
                    </div>
                  )}

                  <details className="tech-details">
                    <summary>审核快照与轮次信息（第 {taskState.task.confirmation_round} 轮）</summary>
                    <div className="mono" style={{ fontSize: 11.5, marginTop: 4, wordBreak: 'break-all' }}>
                      review_snapshot_id: {taskState.task.review_snapshot_id}
                    </div>
                  </details>
                </div>

                <WorklogDrawer
                  open={worklogOpen}
                  onToggle={() => {
                    const next = !worklogOpen;
                    setWorklogOpen(next);
                    persistUi({ worklog_open: next });
                  }}
                  events={events}
                  artifact={currentArtifact}
                  revision={currentRevision}
                  taskState={taskState.task.state}
                  pauseReason={taskState.task.pause_reason}
                  escalationReason={taskState.task.escalation_reason}
                  onQuickAsk={() => navigateView('chat')}
                />
              </section>

              {/* Right Resizer (wide screen only) */}
              {!isNarrow && (
                <div
                  className="resizer"
                  onMouseDown={() => {
                    draggingRef.current = 'right';
                    document.body.style.cursor = 'col-resize';
                  }}
                />
              )}

              {/* Right Inspector Panel: inline on wide screens, solid toggle drawer on narrow (<1100px) */}
              {(!isNarrow || inspectorDrawerOpen) && (
                <aside
                  className={`right-inspector ${isNarrow ? 'drawer-open' : ''}`}
                  style={{ width: isNarrow ? 340 : rightWidth }}
                >
                  {isNarrow && (
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        padding: '8px 14px',
                        borderBottom: '1px solid var(--border)',
                        background: 'var(--bg-elevated)',
                      }}
                    >
                      <strong style={{ fontSize: 13 }}>图件备注与公式</strong>
                      <button
                        type="button"
                        className="btn btn-icon btn-ghost"
                        onClick={() => setInspectorDrawerOpen(false)}
                      >
                        <X size={15} />
                      </button>
                    </div>
                  )}
                  <InspectorPanel
                    taskId={taskState.task.id}
                    snapshotId={taskState.task.review_snapshot_id}
                    artifact={currentArtifact}
                    revision={currentRevision}
                    selectedObjectId={selectedObjectId}
                    highlightedFindingId={highlightedFindingId}
                    currentFindings={currentFindings}
                    historicalFindings={historicalFindings}
                    artifactChecks={artifactChecks}
                    onSelectObject={(oid) => {
                      setSelectedObjectId(oid);
                      persistUi({ selected_object_id: oid });
                    }}
                    onSelectRevision={(revId) => {
                      setSelectedRevisionId(revId);
                      persistUi({ revision_id: revId });
                    }}
                    onSelectFinding={(fid) => setHighlightedFindingId(fid)}
                    onCreateAnchoredFinding={(anchor) => setPendingFindingAnchor(anchor)}
                    onActionSuccess={async (msg) => {
                      await refreshTaskDetail(taskState.task.id);
                      showToast(msg);
                    }}
                    onErrorToast={showToast}
                  />
                </aside>
              )}
            </div>
          </div>
        ) : (
          <div className="page-container">
            <div className="page-inner">
              <div className="card" style={{ textAlign: 'center', padding: '42px 24px' }}>
                <strong>当前任务尚未附带审图图件</strong>
                <div style={{ color: 'var(--text-secondary)', fontSize: 13.5 }}>
                  可在“主对话”直接下发研究目标，或切到“离线示例空间”的响应研究项目查看 N1 / N2 / B0 三图联动审图体验。
                </div>
                <div style={{ display: 'flex', justifyContent: 'center', gap: 8 }}>
                  <button type="button" className="btn btn-primary" onClick={() => navigateView('dispatch')}>
                    返回主对话
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}
      </main>

      {/* Add Project Modal */}
      {addProjectOpen && (
        <div className="modal-backdrop" onClick={() => setAddProjectOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <strong>打开本地项目目录</strong>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setAddProjectOpen(false)}>
                关闭
              </button>
            </div>
            <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
                任意本地文件夹均可作为独立科研项目（不要求是 Git 仓库）。不同项目的会话、草稿、检索与权限均严格隔离。
              </div>
              <div>
                <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>本地文件夹路径</label>
                <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
                  <input
                    className="input-clean mono"
                    data-testid="new-project-root-input"
                    value={newProjRoot}
                    onChange={(e) => setNewProjRoot(e.target.value)}
                    placeholder="例如：D:\Research\ProjectA"
                  />
                  {getDesktopBridge() && (
                    <button type="button" className="btn" onClick={() => void handlePickNewProjectDir()}>
                      浏览…
                    </button>
                  )}
                </div>
              </div>
              <div>
                <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>项目名称</label>
                <input
                  className="input-clean"
                  data-testid="new-project-name-input"
                  style={{ marginTop: 4 }}
                  value={newProjName}
                  onChange={(e) => setNewProjName(e.target.value)}
                  placeholder="例如：响应曲线核验"
                />
              </div>
              <div>
                <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>研究问题（可选）</label>
                <input
                  className="input-clean"
                  style={{ marginTop: 4 }}
                  value={newProjRq}
                  onChange={(e) => setNewProjRq(e.target.value)}
                  placeholder="简述本项目关注的核心物理量或结论口径"
                />
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, paddingTop: 4 }}>
                <button type="button" className="btn" onClick={() => setAddProjectOpen(false)}>
                  取消
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  data-testid="confirm-add-project-btn"
                  disabled={!newProjName.trim() || !newProjRoot.trim()}
                  onClick={() => void handleCreateProject()}
                >
                  打开项目
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* New Task Modal */}
      {newTaskProjectId && (
        <div className="modal-backdrop" onClick={() => setNewTaskProjectId(null)}>
          <div className="modal-card" style={{ width: 460 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <strong>新建研究任务</strong>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setNewTaskProjectId(null)}>
                关闭
              </button>
            </div>
            <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>任务标题</label>
                <input
                  className="input-clean"
                  style={{ marginTop: 4 }}
                  value={newTaskTitle}
                  onChange={(e) => setNewTaskTitle(e.target.value)}
                  placeholder="例如：核对 B0 双窗占用率并整理组会讲稿"
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void handleCreateNewTask();
                  }}
                />
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                <button type="button" className="btn" onClick={() => setNewTaskProjectId(null)}>
                  取消
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!newTaskTitle.trim()}
                  onClick={() => void handleCreateNewTask()}
                >
                  创建并进入主对话
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Anchored Finding Modal (for Figure Review) */}
      {pendingFindingAnchor && currentArtifact && currentRevision && (
        <FindingModal
          artifactCode={currentArtifact.code}
          revisionId={currentRevision.id}
          anchor={pendingFindingAnchor}
          onClose={() => setPendingFindingAnchor(null)}
          onSubmit={handleCreateFindingSubmit}
        />
      )}

      {toast && (
        <div className="toast" role="status" data-testid="toast-banner">
          {toast}
        </div>
      )}
    </div>
  );
}
export default App;
