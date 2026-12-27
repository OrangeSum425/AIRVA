import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BookOpen,
  ChevronDown,
  ChevronRight,
  History,
  LayoutPanelLeft,
  MessageSquare,
  Moon,
  Pause,
  Play,
  Settings,
  Sun,
  CheckCircle2,
  HelpCircle,
} from 'lucide-react';
import { api } from './api/client';
import { getDesktopBridge } from './api/desktopBridge';
import { ChatView } from './components/ChatView';
import { FigureViewer } from './components/FigureViewer';
import { FindingModal } from './components/FindingModal';
import { HistoryView } from './components/HistoryView';
import { InspectorPanel } from './components/InspectorPanel';
import { ModelEffortPopover } from './components/ModelEffortBar';
import { SettingsAgentsView } from './components/SettingsAgentsView';
import { WorklogDrawer } from './components/WorklogDrawer';
import type {
  AgentProfile,
  AnchorSnapshot,
  ArtifactData,
  EventData,
  TaskStateResponse,
  ThemeMode,
  WorkbenchTab,
} from './types/workbench';

export function App() {
  const [loading, setLoading] = useState(true);
  const [taskId, setTaskId] = useState('task-demo-01');
  const [taskState, setTaskState] = useState<TaskStateResponse | null>(null);
  const [agents, setAgents] = useState<AgentProfile[]>([]);
  const [events, setEvents] = useState<EventData[]>([]);

  // Persisted UI state
  const [activeTab, setActiveTab] = useState<WorkbenchTab>('results');
  const [theme, setTheme] = useState<ThemeMode>('light');
  const [selectedArtifactId, setSelectedArtifactId] = useState<string>('N2');
  const [selectedRevisionId, setSelectedRevisionId] = useState<string>('rev_n2_v1');
  const [selectedObjectId, setSelectedObjectId] = useState<string | null>(null);
  const [leftWidth, setLeftWidth] = useState<number>(216);
  const [rightWidth, setRightWidth] = useState<number>(340);
  const [worklogOpen, setWorklogOpen] = useState<boolean>(false);
  const [activeAgentId, setActiveAgentId] = useState<string>('codex');

  // Ephemeral UI state
  const [isNarrow, setIsNarrow] = useState<boolean>(window.innerWidth < 1100);
  const [leftOpen, setLeftOpen] = useState<boolean>(window.innerWidth >= 1100);
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});
  const [showPlainGuide, setShowPlainGuide] = useState<boolean>(false);
  const [highlightedFindingId, setHighlightedFindingId] = useState<string | null>(null);
  const [pendingFindingAnchor, setPendingFindingAnchor] = useState<AnchorSnapshot | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const eventCursorRef = useRef<number>(0);
  const draggingRef = useRef<'left' | 'right' | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((cur) => (cur === msg ? null : cur));
    }, 3600);
  }, []);

  const persistUi = useCallback((partial: Record<string, unknown>) => {
    void api.saveUiState(partial).catch(() => {
      // Ignore transient persist errors
    });
  }, []);

  const refreshTask = useCallback(async (tid = taskId) => {
    const st = await api.getTask(tid);
    setTaskState(st);
    const evRes = await api.getEventsJson(tid, 0);
    setEvents(evRes.events);
    eventCursorRef.current = evRes.last_seq;
    return st;
  }, [taskId]);

  const refreshAgents = useCallback(async () => {
    const ag = await api.getAgents();
    setAgents(ag.agents);
  }, []);

  // Initial bootstrap + restore last persisted project/figure/revision/point (Section 2 Step 6)
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const boot = await api.bootstrap();
        if (!alive) return;
        const ui = boot.ui_state || {};
        const tid = ui.task_id || boot.tasks[0]?.id || 'task-demo-01';
        setTaskId(tid);
        if (ui.theme === 'dark' || ui.theme === 'light') setTheme(ui.theme);
        if (ui.active_tab) setActiveTab(ui.active_tab);
        if (typeof ui.left_width === 'number') setLeftWidth(Math.max(176, Math.min(320, ui.left_width)));
        if (typeof ui.right_width === 'number') setRightWidth(Math.max(280, Math.min(480, ui.right_width)));
        if (typeof ui.worklog_open === 'boolean') setWorklogOpen(ui.worklog_open);
        if (typeof ui.active_agent_id === 'string' && ui.active_agent_id) {
          setActiveAgentId(ui.active_agent_id);
        }

        const [st] = await Promise.all([refreshTask(tid), refreshAgents()]);
        if (!alive) return;

        const targetArt =
          st.artifacts.find((a) => a.id === ui.artifact_id) ||
          st.artifacts.find((a) => a.id === 'N2') ||
          st.artifacts[0];
        if (targetArt) {
          setSelectedArtifactId(targetArt.id);
          const targetRev =
            targetArt.revisions.find((r) => r.id === ui.revision_id)?.id ||
            targetArt.current_revision_id;
          setSelectedRevisionId(targetRev);
          if (ui.selected_object_id) {
            setSelectedObjectId(ui.selected_object_id);
          }
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : '初始化工作台失败');
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // Apply light/dark theme to document root and native desktop titlebar
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    const syncNative = () => {
      void getDesktopBridge()?.setTheme(theme);
    };
    syncNative();
    window.addEventListener('pywebviewready', syncNative);
    return () => window.removeEventListener('pywebviewready', syncNative);
  }, [theme]);

  // Native desktop keyboard shortcuts (Ctrl+1..4, Ctrl+B, Ctrl+J, Ctrl+Shift+D, Esc)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && !e.shiftKey && e.key === '1') {
        e.preventDefault();
        setActiveTab('results');
      } else if (mod && !e.shiftKey && e.key === '2') {
        e.preventDefault();
        setActiveTab('chat');
      } else if (mod && !e.shiftKey && e.key === '3') {
        e.preventDefault();
        setActiveTab('history');
      } else if (mod && !e.shiftKey && e.key === '4') {
        e.preventDefault();
        setActiveTab('settings');
      } else if (mod && !e.shiftKey && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        setLeftOpen((o) => !o);
      } else if (mod && !e.shiftKey && e.key.toLowerCase() === 'j') {
        e.preventDefault();
        setWorklogOpen((prev) => {
          const next = !prev;
          persistUi({ worklog_open: next });
          return next;
        });
      } else if (mod && e.shiftKey && e.key.toLowerCase() === 'd') {
        e.preventDefault();
        setTheme((prev) => {
          const next: ThemeMode = prev === 'light' ? 'dark' : 'light';
          persistUi({ theme: next });
          return next;
        });
      } else if (e.key === 'Escape' && !pendingFindingAnchor && selectedObjectId) {
        setSelectedObjectId(null);
        persistUi({ selected_object_id: null });
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [persistUi, pendingFindingAnchor, selectedObjectId]);

  // Listen to native desktop menu accelerators (Ctrl+1..4, Ctrl+B, Ctrl+J, Ctrl+Shift+D)
  useEffect(() => {
    const bridge = window.workbenchDesktop;
    if (!bridge?.onMenuCommand) return;
    return bridge.onMenuCommand((cmd) => {
      if (cmd === 'tab:results') setActiveTab('results');
      else if (cmd === 'tab:chat') setActiveTab('chat');
      else if (cmd === 'tab:history') setActiveTab('history');
      else if (cmd === 'tab:settings') setActiveTab('settings');
      else if (cmd === 'toggle:sidebar') setLeftOpen((o) => !o);
      else if (cmd === 'toggle:worklog') {
        setWorklogOpen((prev) => {
          const next = !prev;
          persistUi({ worklog_open: next });
          return next;
        });
      } else if (cmd === 'toggle:theme') {
        setTheme((prev) => {
          const next: ThemeMode = prev === 'light' ? 'dark' : 'light';
          persistUi({ theme: next });
          return next;
        });
      }
    });
  }, [persistUi]);

  // Responsive sidebar auto-collapse (<1100px)
  useEffect(() => {
    const onResize = () => {
      const narrow = window.innerWidth < 1100;
      setIsNarrow(narrow);
      setLeftOpen(!narrow);
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  // Live SSE incremental event subscription with automatic cursor resume
  useEffect(() => {
    if (loading || !taskId) return;
    const url = `/api/tasks/${encodeURIComponent(taskId)}/events?after=${eventCursorRef.current}`;
    const es = new EventSource(url);

    const handleIncoming = (e: MessageEvent) => {
      try {
        const parsed = JSON.parse(e.data) as EventData;
        if (parsed.seq > eventCursorRef.current) {
          eventCursorRef.current = parsed.seq;
          setEvents((prev) =>
            prev.some((x) => x.event_id === parsed.event_id) ? prev : [...prev, parsed]
          );
        }
      } catch {
        // ignore keepalive
      }
    };

    const eventTypes = [
      'progress',
      'tool',
      'permission',
      'artifact',
      'answer',
      'finding',
      'check',
      'vote',
      'error',
      'completed',
    ];
    eventTypes.forEach((t) => es.addEventListener(t, handleIncoming));

    return () => {
      eventTypes.forEach((t) => es.removeEventListener(t, handleIncoming));
      es.close();
    };
  }, [loading, taskId]);

  // Drag resize handlers for left/right panes
  useEffect(() => {
    const onMouseMove = (e: MouseEvent) => {
      if (!draggingRef.current) return;
      if (draggingRef.current === 'left') {
        const w = Math.max(176, Math.min(320, e.clientX));
        setLeftWidth(w);
      } else {
        const w = Math.max(280, Math.min(480, window.innerWidth - e.clientX));
        setRightWidth(w);
      }
    };
    const onMouseUp = () => {
      if (draggingRef.current === 'left') {
        persistUi({ left_width: leftWidth });
      } else if (draggingRef.current === 'right') {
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
  }, [leftWidth, rightWidth, persistUi]);

  // Current artifact & revision derived cleanly
  const currentArtifact: ArtifactData | undefined = useMemo(() => {
    if (!taskState) return undefined;
    return (
      taskState.artifacts.find((a) => a.id === selectedArtifactId) ||
      taskState.artifacts[0]
    );
  }, [taskState, selectedArtifactId]);

  const currentRevision = useMemo(() => {
    if (!currentArtifact) return undefined;
    return (
      currentArtifact.revisions.find((r) => r.id === selectedRevisionId) ||
      currentArtifact.revisions.find((r) => r.id === currentArtifact.current_revision_id) ||
      currentArtifact.revisions[0]
    );
  }, [currentArtifact, selectedRevisionId]);

  // Group artifacts for left sidebar
  const groupedArtifacts = useMemo(() => {
    if (!taskState) return [];
    const groups: Array<{ name: string; items: ArtifactData[] }> = [];
    for (const art of taskState.artifacts) {
      let g = groups.find((x) => x.name === art.group_name);
      if (!g) {
        g = { name: art.group_name, items: [] };
        groups.push(g);
      }
      g.items.push(art);
    }
    return groups;
  }, [taskState]);

  // Cross-figure selection rule (Section 2 Step 2 & Section 4.3):
  // Keep selected_object_id ONLY when switching within same scene_id AND target has explicit anchor for that object_id;
  // Clear cleanly when switching to unrelated figure (e.g., B0)!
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
    if (isNarrow) {
      setLeftOpen(false);
    }
    persistUi({
      artifact_id: nextArtifact.id,
      revision_id: nextRevId,
      selected_object_id: nextObjectId,
    });
  };

  const handleSelectRevision = (revId: string) => {
    setSelectedRevisionId(revId);
    setHighlightedFindingId(null);
    persistUi({ revision_id: revId });
  };

  const handleSelectObject = (oid: string | null) => {
    setSelectedObjectId(oid);
    persistUi({ selected_object_id: oid });
  };

  const handleSwitchTab = (tab: WorkbenchTab) => {
    setActiveTab(tab);
    persistUi({ active_tab: tab });
  };

  const handleSelectActiveAgent = (agentId: string) => {
    setActiveAgentId(agentId);
    persistUi({ active_agent_id: agentId });
  };

  const handleToggleTheme = () => {
    const next: ThemeMode = theme === 'light' ? 'dark' : 'light';
    setTheme(next);
    persistUi({ theme: next });
  };

  const handleToggleWorklog = () => {
    setWorklogOpen((prev) => {
      const next = !prev;
      persistUi({ worklog_open: next });
      return next;
    });
  };

  const handlePauseResume = async () => {
    if (!taskState) return;
    const isPaused = taskState.task.state === 'PAUSED';
    try {
      await api.postAction(taskId, {
        action_type: isPaused ? 'resume' : 'pause',
        actor_role: 'human',
        payload: isPaused ? { target_state: 'REVIEW' } : { reason: '研究者手动暂停审核流程' },
      });
      await refreshTask();
      showToast(isPaused ? '任务已恢复' : '任务已暂停');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '切换状态失败');
    }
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
      await api.postAction(taskId, {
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
      await refreshTask();
      showToast(`已提交意见“${data.title}”并绑定到 ${currentArtifact.code}/${currentRevision.id}`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '提交意见失败');
    }
  };

  if (loading || !taskState || !currentArtifact || !currentRevision) {
    return (
      <div
        className="app-shell"
        style={{ alignItems: 'center', justifyContent: 'center', color: 'var(--text-muted)' }}
      >
        正在加载科研工作台合成示例…
      </div>
    );
  }

  const currentFindings = taskState.findings.filter(
    (f) => f.artifact_id === currentArtifact.id && f.target_revision_id === currentRevision.id
  );
  const historicalFindings = taskState.findings.filter(
    (f) => f.artifact_id === currentArtifact.id && f.target_revision_id !== currentRevision.id
  );
  const artifactChecks = taskState.checks.filter((c) => c.artifact_id === currentArtifact.id);

  const getArtifactDotClass = (art: ArtifactData) => {
    const openF = taskState.findings.filter(
      (f) => f.artifact_id === art.id && f.status !== 'resolved'
    );
    if (openF.some((f) => f.severity === 'blocking')) return 'dot-blocking';
    if (openF.length > 0) return 'dot-open';
    const artChecks = taskState.checks.filter((c) => c.artifact_id === art.id);
    if (artChecks.some((c) => c.is_stale || c.status === 'fail' || c.status === 'pending_reverify')) {
      return 'dot-open';
    }
    return 'dot-pass';
  };

  const claim = currentRevision.claim;

  const isDesktopWin =
    Boolean(window.workbenchDesktop?.isDesktop) && window.workbenchDesktop?.platform === 'win32';

  return (
    <div className="app-shell">
      {/* Top Bar (Integrated Native Desktop Titlebar) */}
      <header className={`topbar ${isDesktopWin ? 'desktop-win' : ''}`}>
        <div className="topbar-left">
          {activeTab === 'results' && (
            <button
              type="button"
              className="btn btn-ghost btn-icon"
              onClick={() => setLeftOpen((o) => !o)}
              title="展开/收起项目图件栏"
            >
              <LayoutPanelLeft size={15} />
            </button>
          )}
          <span
            className="mono"
            style={{
              fontWeight: 700,
              fontSize: 12.5,
              letterSpacing: '0.06em',
              color: 'var(--text-primary)',
              padding: '2px 6px',
              borderRadius: 5,
              background: 'var(--bg-subtle)',
              border: '1px solid var(--border)',
              flexShrink: 0,
            }}
            title="MIRA — Multi-agent Inspection for Research Artifacts"
          >
            MIRA
          </span>
          <span className="project-title" title={taskState.project?.name}>
            {taskState.project?.name || 'MIRA 科研审图工作台'}
          </span>
          <span className="pill" style={{ fontSize: 11 }}>
            合成示例
          </span>
        </div>

        {/* Navigation Tabs: 结果 (default) | 对话 | 历史 | 设置 */}
        <nav className="topbar-tabs" aria-label="主视图切换">
          <button
            type="button"
            className={`tab-btn ${activeTab === 'results' ? 'active' : ''}`}
            data-testid="tab-results"
            onClick={() => handleSwitchTab('results')}
          >
            结果
          </button>
          <button
            type="button"
            className={`tab-btn ${activeTab === 'chat' ? 'active' : ''}`}
            data-testid="tab-chat"
            onClick={() => handleSwitchTab('chat')}
          >
            <MessageSquare size={13} />
            对话
          </button>
          <button
            type="button"
            className={`tab-btn ${activeTab === 'history' ? 'active' : ''}`}
            data-testid="tab-history"
            onClick={() => handleSwitchTab('history')}
          >
            <History size={13} />
            历史
          </button>
          <button
            type="button"
            className={`tab-btn ${activeTab === 'settings' ? 'active' : ''}`}
            data-testid="tab-settings"
            onClick={() => handleSwitchTab('settings')}
          >
            <Settings size={13} />
            设置
          </button>
        </nav>

        <div className="topbar-right">
          {/* Codex-style Model & Reasoning Effort Quick Switcher */}
          <ModelEffortPopover
            agents={agents}
            activeAgentId={activeAgentId}
            onSelectAgent={handleSelectActiveAgent}
            onAgentsUpdated={refreshAgents}
            onToast={showToast}
          />
          {/* Persistent Replay Mode Marker (never masquerading as online!) */}
          <span className="pill pill-sim" data-testid="replay-mode-badge" title={taskState.mode_notice}>
            模拟回放
          </span>
          <span
            className={`pill ${
              taskState.task.state === 'CLOSED'
                ? 'pill-pass'
                : taskState.task.state === 'PAUSED' || taskState.task.state === 'ESCALATED'
                ? 'pill-warn'
                : ''
            }`}
          >
            {taskState.task.state}
          </span>
          <button
            type="button"
            className="btn btn-sm"
            onClick={handlePauseResume}
            title={taskState.task.state === 'PAUSED' ? '恢复任务' : '暂停任务'}
          >
            {taskState.task.state === 'PAUSED' ? <Play size={12} /> : <Pause size={12} />}
            {taskState.task.state === 'PAUSED' ? '恢复' : '暂停'}
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-icon"
            onClick={handleToggleTheme}
            title={theme === 'light' ? '切换深色主题' : '切换浅色主题'}
          >
            {theme === 'light' ? <Moon size={15} /> : <Sun size={15} />}
          </button>
        </div>
      </header>

      {/* Main Workspace Area */}
      {activeTab === 'results' && (
        <div className="workspace-body">
          {/* Left Project & Figures Sidebar */}
          {leftOpen && (
            <>
              <aside
                className={`left-sidebar ${isNarrow ? 'drawer-open' : ''}`}
                style={{ width: leftWidth }}
              >
                <div className="sidebar-section">
                  <div className="sidebar-heading">
                    <span>项目与图件</span>
                    <span className="mono">{taskState.artifacts.length}</span>
                  </div>

                  {groupedArtifacts.map((grp) => {
                    const isCollapsed = collapsedGroups[grp.name];
                    return (
                      <div key={grp.name} style={{ marginBottom: 6 }}>
                        <button
                          type="button"
                          className="group-header"
                          onClick={() =>
                            setCollapsedGroups((prev) => ({
                              ...prev,
                              [grp.name]: !prev[grp.name],
                            }))
                          }
                        >
                          {isCollapsed ? <ChevronRight size={13} /> : <ChevronDown size={13} />}
                          {grp.name}
                        </button>
                        {!isCollapsed &&
                          grp.items.map((art) => {
                            const active = art.id === currentArtifact.id;
                            const dotCls = getArtifactDotClass(art);
                            return (
                              <button
                                key={art.id}
                                type="button"
                                data-testid={`nav-artifact-${art.id}`}
                                className={`artifact-item ${active ? 'active' : ''}`}
                                onClick={() => handleSelectArtifact(art)}
                              >
                                <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                  <span className="artifact-code">{art.code}</span>
                                  {art.title}
                                </span>
                                <span
                                  className={`status-dot ${dotCls}`}
                                  title={
                                    dotCls === 'dot-pass'
                                      ? '暂无未解意见'
                                      : '存在待处理意见或待复核检查'
                                  }
                                />
                              </button>
                            );
                          })}
                      </div>
                    );
                  })}
                </div>

                {/* Compact Snapshot & Independent Signoff Summary */}
                <div className="sidebar-footer">
                  <div className="snapshot-mini">
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <span style={{ color: 'var(--text-muted)' }}>待审快照</span>
                      <span className="mono" style={{ fontWeight: 600 }}>
                        {taskState.task.review_snapshot_id.slice(0, 12)}
                      </span>
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                      <span style={{ color: 'var(--text-muted)' }}>连续两轮确认</span>
                      <span className="mono">{taskState.task.confirmation_round} / 2</span>
                    </div>
                    <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginTop: 2 }}>
                      <span className={`pill ${taskState.task.signoff_tracks.figure_approved ? 'pill-pass' : ''}`} style={{ fontSize: 10.5 }}>
                        图件 {taskState.task.signoff_tracks.figure_approved ? '✓' : '·'}
                      </span>
                      <span className={`pill ${taskState.task.signoff_tracks.numeric_approved ? 'pill-pass' : ''}`} style={{ fontSize: 10.5 }}>
                        数值 {taskState.task.signoff_tracks.numeric_approved ? '✓' : '·'}
                      </span>
                      <span className={`pill ${taskState.task.signoff_tracks.ppt_updated ? 'pill-pass' : ''}`} style={{ fontSize: 10.5 }}>
                        PPT {taskState.task.signoff_tracks.ppt_updated ? '✓' : '·'}
                      </span>
                    </div>
                  </div>
                </div>
              </aside>

              <div
                className="resizer"
                onMouseDown={() => {
                  draggingRef.current = 'left';
                  document.body.style.cursor = 'col-resize';
                }}
              />
            </>
          )}

          {/* Center Stage: Formal Output (top independent scroll) + Collapsible Worklog Dock (bottom) */}
          <main className="center-column">
            <div className="formal-scroll" data-testid="formal-output-stage">
              {/* Formal Conclusion Header */}
              <div className="formal-header">
                <div className="eyebrow-row">
                  <span className="eyebrow-label">
                    <span>正式输出</span>
                    <span>·</span>
                    <span className="mono">{currentArtifact.code}</span>
                    <span>{currentArtifact.title}</span>
                    <span>·</span>
                    <span>{taskState.task.research_question}</span>
                  </span>

                  <button
                    type="button"
                    className={`btn btn-sm ${showPlainGuide ? 'btn-primary' : ''}`}
                    data-testid="plain-guide-toggle"
                    onClick={() => setShowPlainGuide((s) => !s)}
                  >
                    <BookOpen size={12} />
                    给非本方向成员的讲法
                  </button>
                </div>

                <h1 className="claim-statement" data-testid="claim-statement">
                  {claim?.statement || '当前版本暂无正式结论陈述。'}
                </h1>

                {showPlainGuide && claim?.plain_language_guide && (
                  <div className="plain-guide-box" data-testid="plain-guide-box">
                    <strong style={{ color: 'var(--text-primary)' }}>面向非本方向合作者的简明讲解：</strong>
                    {claim.plain_language_guide}
                  </div>
                )}

                {/* Revision Impact Banner when viewing revised version or historical revision */}
                {currentRevision.version_number > 1 && currentRevision.impact_summary && (
                  <div
                    style={{
                      padding: '8px 12px',
                      borderRadius: 8,
                      background: 'var(--accent-soft)',
                      border: '1px solid var(--accent-ring)',
                      fontSize: 12.5,
                      display: 'flex',
                      justifyContent: 'space-between',
                      gap: 10,
                      flexWrap: 'wrap',
                    }}
                    data-testid="revision-impact-banner"
                  >
                    <div>
                      <strong>v{currentRevision.version_number} 修订影响范围：</strong>
                      {currentRevision.impact_summary}
                    </div>
                    <span className="pill pill-warn">受影响检查已标待复核</span>
                  </div>
                )}
              </div>

              {/* Primary Interactive Figure Viewer */}
              <FigureViewer
                artifact={currentArtifact}
                revision={currentRevision}
                selectedObjectId={selectedObjectId}
                highlightedFindingId={highlightedFindingId}
                currentFindings={currentFindings}
                onSelectRevision={handleSelectRevision}
                onSelectObject={handleSelectObject}
                onSelectFinding={setHighlightedFindingId}
                onCreateAnchoredFinding={(anc) => setPendingFindingAnchor(anc)}
                onToast={showToast}
              />

              {/* Verified Scope vs Unverified Gaps Strip (Section 5.2) */}
              {claim && (
                <div className="scope-strip">
                  <div className="scope-card">
                    <div className="scope-card-title" style={{ color: 'var(--pass-fg)' }}>
                      <CheckCircle2 size={13} />
                      本次通过 / 覆盖范围
                    </div>
                    <div style={{ color: 'var(--text-secondary)' }}>
                      {claim.verified_scope.join('；') || '待审核确认'}
                    </div>
                  </div>
                  <div className="scope-card">
                    <div className="scope-card-title" style={{ color: 'var(--warn-fg)' }}>
                      <HelpCircle size={13} />
                      仍无证据 / 边界限制
                    </div>
                    <div style={{ color: 'var(--text-secondary)' }}>
                      {claim.unverified_gaps.join('；') || '无'}
                    </div>
                  </div>
                </div>
              )}
            </div>

            {/* Strictly Separated Execution Process Drawer (Collapsed by default) */}
            <WorklogDrawer
              open={worklogOpen}
              onToggle={handleToggleWorklog}
              events={events}
              artifact={currentArtifact}
              revision={currentRevision}
              taskState={taskState.task.state}
              pauseReason={taskState.task.pause_reason}
              escalationReason={taskState.task.escalation_reason}
              onQuickAsk={() => handleSwitchTab('chat')}
            />
          </main>

          {/* Right Resizer + Inspector Panel */}
          <div
            className="resizer"
            onMouseDown={() => {
              draggingRef.current = 'right';
              document.body.style.cursor = 'col-resize';
            }}
          />
          <aside className="right-inspector" style={{ width: rightWidth }}>
            <InspectorPanel
              taskId={taskId}
              snapshotId={taskState.task.review_snapshot_id}
              artifact={currentArtifact}
              revision={currentRevision}
              selectedObjectId={selectedObjectId}
              highlightedFindingId={highlightedFindingId}
              currentFindings={currentFindings}
              historicalFindings={historicalFindings}
              artifactChecks={artifactChecks}
              onSelectObject={handleSelectObject}
              onSelectRevision={handleSelectRevision}
              onSelectFinding={setHighlightedFindingId}
              onCreateAnchoredFinding={(anc) => setPendingFindingAnchor(anc)}
              onActionSuccess={async (msg) => {
                await refreshTask();
                showToast(msg);
              }}
              onErrorToast={showToast}
            />
          </aside>
        </div>
      )}

      {activeTab === 'chat' && (
        <ChatView
          taskId={taskId}
          taskTitle={taskState.task.title}
          agents={agents}
          activeAgentId={activeAgentId}
          onSelectAgent={handleSelectActiveAgent}
          currentArtifact={currentArtifact}
          currentRevision={currentRevision}
          onRefreshAgents={refreshAgents}
          onRefreshTask={async () => {
            await refreshTask();
          }}
          onToast={showToast}
        />
      )}

      {activeTab === 'history' && (
        <HistoryView
          taskState={taskState}
          onInspectRevision={(artId, revId) => {
            const art = taskState.artifacts.find((a) => a.id === artId);
            if (art) {
              handleSelectArtifact(art, revId);
              handleSwitchTab('results');
            }
          }}
          onRefresh={async () => {
            await refreshTask();
          }}
          onToast={showToast}
        />
      )}

      {activeTab === 'settings' && (
        <SettingsAgentsView
          taskId={taskId}
          agents={agents}
          onRefreshAgents={refreshAgents}
          onRefreshTask={async () => {
            await refreshTask();
          }}
          onToast={showToast}
        />
      )}

      {/* Anchored Finding Composer Modal */}
      {pendingFindingAnchor && (
        <FindingModal
          artifactCode={currentArtifact.code}
          revisionId={currentRevision.id}
          anchor={pendingFindingAnchor}
          onClose={() => setPendingFindingAnchor(null)}
          onSubmit={handleCreateFindingSubmit}
        />
      )}

      {/* Subtle Toast */}
      {toast && (
        <div className="toast" role="status">
          {toast}
        </div>
      )}
    </div>
  );
}
