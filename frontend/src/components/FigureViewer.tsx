import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Crosshair,
  Download,
  Eye,
  EyeOff,
  Maximize2,
  Minimize2,
  MousePointerClick,
  SquareDashed,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { getDesktopBridge } from '../api/desktopBridge';
import type {
  AnchorData,
  AnchorSnapshot,
  ArtifactData,
  DataRow,
  FindingData,
  RevisionData,
} from '../types/workbench';

interface FigureViewerProps {
  artifact: ArtifactData;
  revision: RevisionData;
  selectedObjectId: string | null;
  highlightedFindingId: string | null;
  currentFindings: FindingData[];
  onSelectRevision: (revisionId: string) => void;
  onSelectObject: (objectId: string | null) => void;
  onSelectFinding: (findingId: string) => void;
  onCreateAnchoredFinding: (anchor: AnchorSnapshot) => void;
  onToast?: (msg: string) => void;
}

interface DraftBox {
  startX: number;
  startY: number;
  curX: number;
  curY: number;
}

function pickTagPlacement(
  anc: AnchorData,
  allAnchors: AnchorData[]
): 'bottom-left' | 'top-right' | 'bottom-right' | 'top-left' {
  // Estimate label box center offsets (in normalized [0,1] figure coordinates) and pick the candidate
  // farthest from neighboring anchor pins while staying well inside the plot frame!
  const ax = anc.geometry.x ?? 0.5;
  const ay = anc.geometry.y ?? 0.5;
  const others = allAnchors.filter((o) => o.id !== anc.id);
  const candidates: Array<{ name: 'bottom-left' | 'top-right' | 'bottom-right' | 'top-left'; dx: number; dy: number }> = [
    { name: 'bottom-left', dx: -0.14, dy: 0.11 },
    { name: 'top-right', dx: 0.14, dy: -0.11 },
    { name: 'bottom-right', dx: 0.14, dy: 0.11 },
    { name: 'top-left', dx: -0.14, dy: -0.11 },
  ];
  let best = candidates[0].name;
  let bestScore = -1e9;
  for (const c of candidates) {
    const cx = ax + c.dx;
    const cy = ay + c.dy;
    const outPenalty =
      (cx < 0.18 || cx > 0.84 ? -1.0 : 0) + (cy < 0.12 || cy > 0.88 ? -1.0 : 0);
    let minDist = 1.0;
    for (const o of others) {
      const ox = o.geometry.x ?? 0.5;
      const oy = o.geometry.y ?? 0.5;
      // Approximate rectangular clearance between label pill (~0.24 wide, ~0.07 tall) and neighbor marker
      const dist = Math.hypot((cx - ox) * 0.75, (cy - oy) * 1.4);
      if (dist < minDist) minDist = dist;
    }
    const score = minDist + outPenalty;
    if (score > bestScore) {
      bestScore = score;
      best = c.name;
    }
  }
  return best;
}

export function FigureViewer({
  artifact,
  revision,
  selectedObjectId,
  highlightedFindingId,
  currentFindings,
  onSelectRevision,
  onSelectObject,
  onSelectFinding,
  onCreateAnchoredFinding,
  onToast,
}: FigureViewerProps) {
  const [zoom, setZoom] = useState<number>(1);
  const [mode, setMode] = useState<'inspect' | 'annotate'>('inspect');
  const [showOverlays, setShowOverlays] = useState<boolean>(true);
  const [lightboxOpen, setLightboxOpen] = useState<boolean>(false);
  const [imgError, setImgError] = useState<string | null>(null);
  const [draftBox, setDraftBox] = useState<DraftBox | null>(null);

  const frameRef = useRef<HTMLDivElement | null>(null);

  // Reset image error state whenever revision changes
  useEffect(() => {
    setImgError(null);
    setDraftBox(null);
  }, [revision.id]);

  // Close lightbox on Escape
  useEffect(() => {
    if (!lightboxOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setLightboxOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [lightboxOpen]);

  const pointAnchors = revision.anchors.filter(
    (a) => a.anchor_type === 'data_point' && a.geometry.x !== undefined && a.geometry.y !== undefined
  );

  const regionFindings = currentFindings.filter(
    (f) =>
      f.anchor_snapshot?.anchor_type === 'region' &&
      f.anchor_snapshot?.geometry?.x !== undefined &&
      f.anchor_snapshot?.geometry?.y !== undefined
  );

  const selectedRow: DataRow | undefined = revision.claim?.data_rows.find(
    (r) => r.object_id === selectedObjectId
  );
  const selectedAnchor = pointAnchors.find((a) => a.object_id === selectedObjectId);

  const getNormPoint = (e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const y = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
    return { x, y };
  };

  const handleOverlayMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if (mode !== 'annotate' || e.button !== 0) return;
    e.preventDefault();
    const pt = getNormPoint(e);
    setDraftBox({ startX: pt.x, startY: pt.y, curX: pt.x, curY: pt.y });
  };

  const handleOverlayMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!draftBox) return;
    const pt = getNormPoint(e);
    setDraftBox((prev) => (prev ? { ...prev, curX: pt.x, curY: pt.y } : null));
  };

  const handleOverlayMouseUp = () => {
    if (!draftBox) return;
    const x = Math.min(draftBox.startX, draftBox.curX);
    const y = Math.min(draftBox.startY, draftBox.curY);
    const w = Math.abs(draftBox.curX - draftBox.startX);
    const h = Math.abs(draftBox.curY - draftBox.startY);
    setDraftBox(null);

    if (w < 0.02 || h < 0.02) {
      return; // ignore accidental tiny click
    }

    onCreateAnchoredFinding({
      anchor_type: 'region',
      label: `局部区域 (${Math.round(x * 100)}%, ${Math.round(y * 100)}%)`,
      geometry: {
        x: Number(x.toFixed(4)),
        y: Number(y.toFixed(4)),
        w: Number(w.toFixed(4)),
        h: Number(h.toFixed(4)),
      },
    });
    setMode('inspect');
  };

  const renderContentCanvas = (inLightbox: boolean) => {
    if (!revision.snapshot_available || imgError) {
      return (
        <div className="missing-snapshot-card" data-testid="missing-snapshot-notice">
          <AlertTriangle size={26} />
          <div style={{ fontWeight: 600, fontSize: 15 }}>旧版不可用</div>
          <div style={{ fontSize: 12.5, lineHeight: 1.6 }}>
            {imgError ||
              revision.missing_reason ||
              '原文件已被替换且没有历史快照，系统拒绝以新版冒充旧版。'}
          </div>
          <div className="mono" style={{ fontSize: 11.5, opacity: 0.8 }}>
            版本 ID: {revision.id} · 引用: {revision.relative_ref}
          </div>
          {revision.id !== artifact.current_revision_id && (
            <button
              className="btn btn-sm"
              style={{ marginTop: 6 }}
              onClick={() => onSelectRevision(artifact.current_revision_id)}
            >
              返回当前可用版本 ({artifact.current_revision_id})
            </button>
          )}
        </div>
      );
    }

    const effectiveWidthPct = inLightbox ? Math.round(zoom * 100) : Math.round(zoom * 100);
    const imgUrl = `/api/revisions/${encodeURIComponent(revision.id)}/content`;

    return (
      <div
        ref={frameRef}
        className={`figure-content-frame ${mode === 'annotate' ? 'annotate-mode' : ''}`}
        style={{
          width: zoom === 1 ? 'auto' : `${effectiveWidthPct}%`,
          maxWidth: zoom === 1 ? (inLightbox ? '860px' : '760px') : 'none',
        }}
      >
        <img
          src={imgUrl}
          alt={`${artifact.code} ${artifact.title} (${revision.id})`}
          className="figure-img"
          style={{ width: zoom === 1 ? '100%' : '100%' }}
          onError={() =>
            setImgError('旧版不可用：服务端返回快照缺失或校验未通过，系统不会以新版替代旧版。')
          }
        />

        {/* Overlay layer strictly matched to rendered image content dimensions */}
        <div
          className="figure-overlay-layer"
          onMouseDown={handleOverlayMouseDown}
          onMouseMove={handleOverlayMouseMove}
          onMouseUp={handleOverlayMouseUp}
          onMouseLeave={handleOverlayMouseUp}
        >
          {/* Region finding boxes for CURRENT revision only */}
          {showOverlays &&
            regionFindings.map((f) => {
              const g = f.anchor_snapshot.geometry!;
              const isHighlighted = highlightedFindingId === f.id;
              return (
                <div
                  key={f.id}
                  className={`region-box ${f.severity === 'blocking' ? 'blocking' : ''} ${
                    isHighlighted ? 'highlighted' : ''
                  }`}
                  style={{
                    left: `${(g.x ?? 0) * 100}%`,
                    top: `${(g.y ?? 0) * 100}%`,
                    width: `${(g.w ?? 0.1) * 100}%`,
                    height: `${(g.h ?? 0.1) * 100}%`,
                  }}
                  title={`${f.title} (${f.severity})`}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    onSelectFinding(f.id);
                  }}
                />
              );
            })}

          {/* Draft selection rectangle while dragging */}
          {draftBox && (
            <div
              className="region-draft"
              style={{
                left: `${Math.min(draftBox.startX, draftBox.curX) * 100}%`,
                top: `${Math.min(draftBox.startY, draftBox.curY) * 100}%`,
                width: `${Math.abs(draftBox.curX - draftBox.startX) * 100}%`,
                height: `${Math.abs(draftBox.curY - draftBox.startY) * 100}%`,
              }}
            />
          )}

          {/* Data-point anchor pins */}
          {showOverlays &&
            mode === 'inspect' &&
            pointAnchors.map((anc) => {
              const isSelected = selectedObjectId === anc.object_id;
              const tagPos = isSelected ? pickTagPlacement(anc, pointAnchors) : 'bottom-left';
              return (
                <button
                  key={anc.id}
                  type="button"
                  data-testid={`anchor-pin-${anc.object_id}`}
                  className={`anchor-pin ${isSelected ? 'selected' : ''}`}
                  style={{
                    left: `${(anc.geometry.x ?? 0) * 100}%`,
                    top: `${(anc.geometry.y ?? 0) * 100}%`,
                  }}
                  title={`${anc.label} (对象 ID: ${anc.object_id})`}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    onSelectObject(isSelected ? null : anc.object_id);
                  }}
                >
                  <span className="anchor-pin-dot" />
                  {isSelected && (
                    <span className={`anchor-pin-tag pos-${tagPos}`}>
                      {anc.label}
                      {selectedRow
                        ? ` · ${selectedRow.value}${
                            selectedRow.uncertainty ? ` ± ${selectedRow.uncertainty}` : ''
                          } ${selectedRow.unit}`
                        : ''}
                    </span>
                  )}
                </button>
              );
            })}
        </div>
      </div>
    );
  };

  const renderSelectedHud = () => {
    if (!selectedObjectId || (!selectedRow && !selectedAnchor)) return null;
    return (
      <div className="selected-hud-bar" data-testid="selected-point-hud">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <span className="pill pill-accent">
            <Crosshair size={12} />
            已定位：{selectedRow?.label || selectedAnchor?.label}
          </span>
          <span className="mono" style={{ fontSize: 12 }}>
            object_id: <strong>{selectedObjectId}</strong>
          </span>
          {selectedRow && (
            <span>
              读数：
              <strong className="mono">
                {selectedRow.value}
                {selectedRow.uncertainty != null ? ` ± ${selectedRow.uncertainty}` : ''}
              </strong>{' '}
              ({selectedRow.unit})
              {selectedRow.theta_deg !== undefined && ` · θ = ${selectedRow.theta_deg}°`}
              {selectedRow.distance_m !== undefined && ` · d = ${selectedRow.distance_m} m`}
            </span>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <button
            className="btn btn-sm"
            onClick={() =>
              onCreateAnchoredFinding({
                anchor_type: 'data_point',
                object_id: selectedObjectId,
                label: `${selectedRow?.label || selectedAnchor?.label} (${selectedObjectId})`,
                geometry: selectedAnchor?.geometry,
              })
            }
          >
            针对此点提意见
          </button>
          <button
            className="btn btn-ghost btn-sm"
            onClick={() => onSelectObject(null)}
            title="取消定位"
          >
            <X size={13} />
          </button>
        </div>
      </div>
    );
  };

  return (
    <>
      <div className="figure-card">
        {/* Figure Control Bar */}
        <div className="figure-toolbar">
          <div className="toolbar-group">
            <select
              aria-label="切换图件版本"
              className="select-clean mono"
              value={revision.id}
              onChange={(e) => onSelectRevision(e.target.value)}
            >
              {artifact.revisions.map((r) => (
                <option key={r.id} value={r.id}>
                  v{r.version_number} · {r.id}
                  {r.id === artifact.current_revision_id ? ' (当前)' : ''}
                  {!r.snapshot_available ? ' [无快照]' : ''}
                </option>
              ))}
            </select>

            <div className="topbar-tabs" style={{ padding: 2 }}>
              <button
                type="button"
                className={`tab-btn ${mode === 'inspect' ? 'active' : ''}`}
                style={{ padding: '2px 8px', fontSize: 12 }}
                onClick={() => setMode('inspect')}
              >
                <MousePointerClick size={13} />
                点选定位
              </button>
              <button
                type="button"
                className={`tab-btn ${mode === 'annotate' ? 'active' : ''}`}
                style={{ padding: '2px 8px', fontSize: 12 }}
                onClick={() => setMode('annotate')}
                disabled={!revision.snapshot_available}
              >
                <SquareDashed size={13} />
                框选提意见
              </button>
            </div>
          </div>

          <div className="toolbar-group">
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => setShowOverlays((s) => !s)}
              title="切换界面定位标记显示（下载原图始终不带标记）"
            >
              {showOverlays ? <Eye size={13} /> : <EyeOff size={13} />}
              {showOverlays ? '隐藏标记' : '显示标记'}
            </button>

            <button
              type="button"
              className="btn btn-sm btn-icon"
              onClick={() => setZoom((z) => Math.max(0.75, Number((z - 0.25).toFixed(2))))}
              title="缩小"
            >
              <ZoomOut size={13} />
            </button>
            <span className="mono" style={{ fontSize: 11.5, minWidth: 38, textAlign: 'center' }}>
              {Math.round(zoom * 100)}%
            </span>
            <button
              type="button"
              className="btn btn-sm btn-icon"
              onClick={() => setZoom((z) => Math.min(2, Number((z + 0.25).toFixed(2))))}
              title="放大"
            >
              <ZoomIn size={13} />
            </button>
            {zoom !== 1 && (
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setZoom(1)}>
                适应
              </button>
            )}

            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setLightboxOpen(true)}
              disabled={!revision.snapshot_available}
              title="放大查看（仍保留选中点读数与单位）"
            >
              <Maximize2 size={13} />
              放大
            </button>

            {revision.snapshot_available && (
              <button
                type="button"
                className="btn btn-sm"
                title="保存纯净原图到本地（不含界面定位标记）"
                onClick={async () => {
                  const bridge = getDesktopBridge();
                  if (bridge) {
                    const res = await bridge.saveRevisionImage(
                      revision.id,
                      `${artifact.code}_${revision.id}.png`
                    );
                    if (res.ok && res.filePath) {
                      onToast?.(`已保存纯净原图：${res.filePath}`);
                    } else if (!res.canceled && res.detail) {
                      onToast?.(res.detail);
                    }
                  } else {
                    const a = document.createElement('a');
                    a.href = `/api/revisions/${encodeURIComponent(revision.id)}/content?download=1`;
                    a.download = `${artifact.code}_${revision.id}.png`;
                    a.click();
                  }
                }}
              >
                <Download size={13} />
                保存原图
              </button>
            )}
          </div>
        </div>

        {mode === 'annotate' && (
          <div
            style={{
              padding: '6px 12px',
              background: 'var(--accent-soft)',
              borderBottom: '1px solid var(--accent-ring)',
              fontSize: 12,
              color: 'var(--accent)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <span>在图件内容区域按住鼠标左键拖拽框选局部区域，松开后即可绑定审核意见（归一化坐标自动排除留白）。</span>
            <button className="btn btn-sm btn-ghost" onClick={() => setMode('inspect')}>
              取消框选
            </button>
          </div>
        )}

        {/* Image Stage */}
        <div className="figure-viewport">{renderContentCanvas(false)}</div>

        {/* Selected Point HUD (also shown inside Lightbox!) */}
        {renderSelectedHud()}
      </div>

      {/* Fullscreen Lightbox Modal (Section 2.1: zoomed view MUST keep selected point value & unit visible!) */}
      {lightboxOpen && (
        <div className="modal-backdrop" onClick={() => setLightboxOpen(false)}>
          <div
            className="modal-card"
            style={{ width: 'min(1120px, 95vw)', height: '90vh' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-header">
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <strong>
                  {artifact.code} · {artifact.title}
                </strong>
                <span className="pill mono">{revision.id}</span>
                <span className="pill">合成示例</span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <button
                  className="btn btn-sm"
                  onClick={() => setZoom((z) => Math.max(0.75, Number((z - 0.25).toFixed(2))))}
                >
                  <ZoomOut size={13} />
                </button>
                <span className="mono" style={{ fontSize: 12 }}>
                  {Math.round(zoom * 100)}%
                </span>
                <button
                  className="btn btn-sm"
                  onClick={() => setZoom((z) => Math.min(2.25, Number((z + 0.25).toFixed(2))))}
                >
                  <ZoomIn size={13} />
                </button>
                <button className="btn btn-sm" onClick={() => setLightboxOpen(false)}>
                  <Minimize2 size={13} />
                  关闭
                </button>
              </div>
            </div>
            <div
              className="modal-body"
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                background: 'var(--bg-subtle)',
              }}
            >
              {renderContentCanvas(true)}
            </div>
            {renderSelectedHud()}
          </div>
        </div>
      )}
    </>
  );
}
