import React, { useState } from 'react';
import { MessageSquarePlus, X } from 'lucide-react';
import type { AnchorSnapshot } from '../types/workbench';

interface FindingModalProps {
  artifactCode: string;
  revisionId: string;
  anchor: AnchorSnapshot;
  onClose: () => void;
  onSubmit: (data: {
    severity: 'blocking' | 'major' | 'minor' | 'question';
    title: string;
    body: string;
    basis: string;
    revision_requirement: string;
  }) => Promise<void>;
}

export function FindingModal({
  artifactCode,
  revisionId,
  anchor,
  onClose,
  onSubmit,
}: FindingModalProps) {
  const [severity, setSeverity] = useState<'blocking' | 'major' | 'minor' | 'question'>('blocking');
  const [title, setTitle] = useState('分母是否为全部触发？');
  const [body, setBody] = useState('');
  const [basis, setBasis] = useState('');
  const [revisionReq, setRevisionReq] = useState('请明确分母口径并在修订版中重新触发复算检查。');
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    setBusy(true);
    try {
      await onSubmit({
        severity,
        title: title.trim(),
        body: body.trim() || title.trim(),
        basis: basis.trim(),
        revision_requirement: revisionReq.trim(),
      });
      onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card"
        style={{ width: 520 }}
        onClick={(e) => e.stopPropagation()}
        data-testid="finding-modal"
      >
        <div className="modal-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <MessageSquarePlus size={16} />
            <strong>提出审核意见</strong>
            <span className="pill mono">
              {artifactCode} · {revisionId}
            </span>
          </div>
          <button type="button" className="btn btn-ghost btn-icon" onClick={onClose}>
            <X size={15} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div
            style={{
              padding: '8px 10px',
              borderRadius: 7,
              background: 'var(--bg-subtle)',
              border: '1px solid var(--border)',
              fontSize: 12,
            }}
          >
            <strong>锚点位置：</strong>
            {anchor.label || anchor.anchor_type}
            {anchor.geometry && anchor.geometry.w !== undefined && (
              <span className="mono" style={{ marginLeft: 8, color: 'var(--text-muted)' }}>
                norm({anchor.geometry.x}, {anchor.geometry.y}, {anchor.geometry.w}×{anchor.geometry.h})
              </span>
            )}
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <label style={{ fontSize: 12, fontWeight: 600 }}>严重性</label>
            <select
              className="select-clean"
              value={severity}
              onChange={(e) => setSeverity(e.target.value as typeof severity)}
            >
              <option value="blocking">阻断（blocking · 自动撤销当前确认进度并退回修订）</option>
              <option value="major">重要（major）</option>
              <option value="minor">轻微（minor）</option>
              <option value="question">提问（question）</option>
            </select>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <label style={{ fontSize: 12, fontWeight: 600 }}>意见摘要</label>
            <input
              className="input-clean"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="例如：分母是否为全部触发？"
              required
            />
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <label style={{ fontSize: 12, fontWeight: 600 }}>详细说明（可选）</label>
            <textarea
              className="textarea-clean"
              value={body}
              onChange={(e) => setBody(e.target.value)}
              placeholder="说明具体疑问、数值差异或图表表达问题…"
            />
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <label style={{ fontSize: 12, fontWeight: 600 }}>依据与修订要求</label>
            <input
              className="input-clean"
              value={basis}
              onChange={(e) => setBasis(e.target.value)}
              placeholder="依据（如数据表指针、公式项或物理假设）"
            />
            <input
              className="input-clean"
              value={revisionReq}
              onChange={(e) => setRevisionReq(e.target.value)}
              placeholder="修订要求"
            />
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
            <button type="button" className="btn" onClick={onClose}>
              取消
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy || !title.trim()}>
              {busy ? '提交中…' : '提交意见（以审核身份记录）'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
