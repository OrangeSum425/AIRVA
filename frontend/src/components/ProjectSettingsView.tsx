import { useEffect, useState } from 'react';
import { AlertTriangle, Archive, Link2, RotateCcw, Save, Trash2 } from 'lucide-react';
import { api } from '../api/client';
import type {
  AgentProfile,
  CrossProjectRef,
  ProjectSummary,
  ProjectTaskItem,
  ResearchRecordItem,
} from '../types/workbench';

interface ProjectSettingsViewProps {
  project: ProjectSummary;
  allProjects: ProjectSummary[];
  activeTask: ProjectTaskItem | null;
  agents: AgentProfile[];
  onRefreshProjects: () => Promise<void>;
  onToast: (msg: string) => void;
}

export function ProjectSettingsView({
  project,
  allProjects,
  activeTask,
  agents,
  onRefreshProjects,
  onToast,
}: ProjectSettingsViewProps) {
  const [name, setName] = useState(project.name);
  const [rq, setRq] = useState(project.research_question);
  const [outputDir, setOutputDir] = useState(project.output_dir);
  const [readonlyStr, setReadonlyStr] = useState(project.readonly_inputs.join('\n'));
  const [defaultAgentId, setDefaultAgentId] = useState(project.default_agent_id);
  const [allowExternal, setAllowExternal] = useState(Boolean(project.outbound_scope?.allow_external_send));
  const [saving, setSaving] = useState(false);

  // Cross-project references
  const [refs, setRefs] = useState<CrossProjectRef[]>([]);
  const [sourceProjId, setSourceProjId] = useState('');
  const [sourceRecords, setSourceRecords] = useState<ResearchRecordItem[]>([]);
  const [selectedSourceRecId, setSelectedSourceRecId] = useState('');

  const otherProjects = allProjects.filter((p) => p.id !== project.id && !p.is_archived);
  const realAgents = agents.filter((a) => a.id !== 'replay');

  useEffect(() => {
    setName(project.name);
    setRq(project.research_question);
    setOutputDir(project.output_dir);
    setReadonlyStr(project.readonly_inputs.join('\n'));
    setDefaultAgentId(project.default_agent_id);
    setAllowExternal(Boolean(project.outbound_scope?.allow_external_send));
  }, [project.id, project.config_version]);

  const loadRefs = async () => {
    if (!activeTask) return;
    try {
      const res = await api.listTaskReferences(activeTask.id);
      setRefs(res.references);
    } catch {
      setRefs([]);
    }
  };

  useEffect(() => {
    void loadRefs();
  }, [activeTask?.id]);

  useEffect(() => {
    if (!sourceProjId) {
      setSourceRecords([]);
      setSelectedSourceRecId('');
      return;
    }
    void api
      .listRecords(sourceProjId)
      .then((res) => {
        setSourceRecords(res.records);
        setSelectedSourceRecId(res.records[0]?.id || '');
      })
      .catch(() => setSourceRecords([]));
  }, [sourceProjId]);

  const handleSave = async () => {
    setSaving(true);
    try {
      const readonly_inputs = readonlyStr
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean);
      await api.patchProject(project.id, {
        name: name.trim() || project.name,
        research_question: rq,
        output_dir: outputDir.trim(),
        readonly_inputs,
        default_agent_id: defaultAgentId,
        outbound_scope: {
          ...project.outbound_scope,
          allow_external_send: allowExternal,
        },
      });
      await onRefreshProjects();
      onToast('项目设置已保存（严格隔离于本项目）');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存项目设置失败');
    } finally {
      setSaving(false);
    }
  };

  const handleToggleArchive = async () => {
    setSaving(true);
    try {
      await api.patchProject(project.id, { is_archived: !project.is_archived });
      await onRefreshProjects();
      onToast(
        project.is_archived
          ? '项目已恢复到活跃列表'
          : '项目已归档（本地磁盘文件保持原样，不会删除）'
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : '归档受阻：项目存在进行中任务');
    } finally {
      setSaving(false);
    }
  };

  const handleAddCrossRef = async () => {
    if (!activeTask || !sourceProjId || !selectedSourceRecId) return;
    try {
      await api.addTaskReference(activeTask.id, {
        source_project_id: sourceProjId,
        source_record_id: selectedSourceRecId,
        recipient_agent_id: defaultAgentId,
      });
      await loadRefs();
      onToast('已显式授权跨项目只读引用（记录来源版本并支持随时撤销）');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '添加跨项目引用失败');
    }
  };

  const handleRevokeRef = async (refId: string) => {
    try {
      await api.revokeReference(refId);
      await loadRefs();
      onToast('已撤销该跨项目共享引用，后续将停止读取来源材料');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '撤销失败');
    }
  };

  return (
    <div className="page-container" data-testid="project-settings-view">
      <div className="page-inner">
        <div className="page-header-row">
          <div>
            <h1 className="page-h1">项目设置 · {project.name}</h1>
            <div className="page-sub">工作目录边界、跨项目只读引用与归档保护（不要求目录必须是 Git 仓库）</div>
          </div>
          <button type="button" className="btn btn-primary" disabled={saving} onClick={() => void handleSave()}>
            <Save size={14} />
            保存设置
          </button>
        </div>

        {/* Physical Path Conflicts Banner (T16) */}
        {project.path_conflicts.length > 0 && (
          <div
            className="card"
            style={{ background: 'var(--warn-bg)', borderColor: 'var(--warn-border)', color: 'var(--warn-fg)' }}
          >
            <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <AlertTriangle size={15} />
              检测到物理目录重叠或链接别名提示
            </strong>
            {project.path_conflicts.map((c, idx) => (
              <div key={idx} style={{ fontSize: 13 }}>
                · [{c.kind}] 与项目“{c.other_project_name}”：{c.message}
              </div>
            ))}
          </div>
        )}

        {/* Basic Project Settings */}
        <div className="card">
          <strong style={{ fontSize: 14.5 }}>目录边界与默认配置</strong>
          <div className="grid-2">
            <div>
              <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>项目名称</label>
              <input className="input-clean" style={{ marginTop: 4 }} value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div>
              <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>默认主 Agent</label>
              <select
                className="select-clean"
                style={{ width: '100%', marginTop: 4 }}
                value={defaultAgentId}
                onChange={(e) => setDefaultAgentId(e.target.value)}
              >
                {realAgents.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.display_name} ({a.model_id})
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>授权工作目录（会话硬绑定目录）</label>
            <input className="input-clean mono" style={{ marginTop: 4 }} value={project.authorized_root} readOnly />
          </div>

          <div>
            <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>研究问题说明</label>
            <textarea className="textarea-clean" style={{ marginTop: 4 }} value={rq} onChange={(e) => setRq(e.target.value)} />
          </div>

          <div className="grid-2">
            <div>
              <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>额外只读输入目录（每行一个路径）</label>
              <textarea
                className="textarea-clean mono"
                style={{ marginTop: 4, fontSize: 12 }}
                value={readonlyStr}
                onChange={(e) => setReadonlyStr(e.target.value)}
                placeholder="可选：公共数据或共享参考目录（只读）"
              />
            </div>
            <div>
              <label style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>指定输出目录</label>
              <input
                className="input-clean mono"
                style={{ marginTop: 4, fontSize: 12 }}
                value={outputDir}
                onChange={(e) => setOutputDir(e.target.value)}
                placeholder="默认写入受控工作区"
              />
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 14, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={allowExternal}
                  onChange={(e) => setAllowExternal(e.target.checked)}
                />
                允许本项目显式外发（默认关闭，未开启时严格本地隔离）
              </label>
            </div>
          </div>
        </div>

        {/* Authorized Cross-Project Read-Only References (T15) */}
        {activeTask && (
          <div className="card">
            <div className="section-title-row">
              <strong style={{ fontSize: 14.5, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Link2 size={15} />
                跨项目只读引用（默认严格隔离，仅允许显式授权条目）
              </strong>
              <span className="pill">当前任务：{activeTask.title}</span>
            </div>

            {otherProjects.length > 0 && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <select
                  className="select-clean"
                  value={sourceProjId}
                  onChange={(e) => setSourceProjId(e.target.value)}
                >
                  <option value="">选择来源项目…</option>
                  {otherProjects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
                <select
                  className="select-clean"
                  style={{ flex: 1, minWidth: 220 }}
                  value={selectedSourceRecId}
                  onChange={(e) => setSelectedSourceRecId(e.target.value)}
                  disabled={sourceRecords.length === 0}
                >
                  {sourceRecords.length === 0 ? (
                    <option value="">来源项目暂无科研记录</option>
                  ) : (
                    sourceRecords.map((r) => (
                      <option key={r.id} value={r.id}>
                        [{r.status_label}] {r.question}
                      </option>
                    ))
                  )}
                </select>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={!sourceProjId || !selectedSourceRecId}
                  onClick={() => void handleAddCrossRef()}
                >
                  授权只读引用
                </button>
              </div>
            )}

            {refs.length === 0 ? (
              <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>
                当前任务未引用其他项目的任何材料，保持 100% 项目上下文隔离。
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {refs.map((ref) => (
                  <div
                    key={ref.id}
                    style={{
                      padding: '10px 12px',
                      borderRadius: 'var(--radius-sm)',
                      background: 'var(--bg-canvas)',
                      border: '1px solid var(--border)',
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: 10,
                    }}
                  >
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <span
                          className={`pill ${
                            ref.status === 'revoked'
                              ? 'pill'
                              : ref.source_changed
                              ? 'pill-warn'
                              : 'pill-pass'
                          }`}
                        >
                          {ref.status === 'revoked'
                            ? '已撤销共享'
                            : ref.source_changed
                            ? '原项目依据已更新'
                            : '已授权只读'}
                        </span>
                        <span style={{ fontSize: 13, fontWeight: 500 }}>{ref.visible_summary}</span>
                      </div>
                      <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        来源项目 {ref.source_project_id} · 版本摘要 {ref.source_sha256 || 'n/a'}
                      </div>
                    </div>
                    {ref.status !== 'revoked' && (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        onClick={() => void handleRevokeRef(ref.id)}
                      >
                        <Trash2 size={12} />
                        撤销共享
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Archive / Restore */}
        <div className="card">
          <div className="section-title-row">
            <div>
              <strong style={{ fontSize: 14.5 }}>项目归档管理</strong>
              <div style={{ fontSize: 12.5, color: 'var(--text-muted)', marginTop: 2 }}>
                归档仅将项目移出默认侧边栏列表，绝不会删除或修改您的本地文件夹；存在进行中任务时系统会先阻止归档。
              </div>
            </div>
            <button
              type="button"
              className={`btn ${project.is_archived ? 'btn-primary' : 'btn-danger'}`}
              disabled={saving}
              onClick={() => void handleToggleArchive()}
            >
              {project.is_archived ? <RotateCcw size={14} /> : <Archive size={14} />}
              {project.is_archived ? '恢复项目' : '归档项目'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
