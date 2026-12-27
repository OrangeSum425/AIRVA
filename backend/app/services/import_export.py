"""Read-only legacy AGENT_SYNC.md importer and sanitized snapshot exporter (T10).

Rules (Section 3 & T10):
- Legacy Markdown import is strictly READ-ONLY: original file bytes & mtime never change.
- Preserves source line ranges, timestamps, and unparseable blocks verbatim.
- Legacy approval votes are explicitly tagged as historical display only (never active votes).
- Exports generate brand-new files in runtime/exports/ (never overwriting originals),
  distinctly separating '已核验' / '未核验' / '人工裁决', scrubbing secrets, and NEVER
  embedding raw image bytes.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..db import Database, append_event, utc_now_iso
from ..security import redact_text, resolve_authorized_path, sanitize_payload, sha256_file
from .review_engine import ReviewEngine


HEADER_RE = re.compile(r"^##\s+\[(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\]\s+(.+)$")


def import_legacy_agent_sync(
    db: Database,
    task_id: str,
    authorized_root: Path,
    relative_path: str,
) -> dict[str, Any]:
    """Read-only parse of an AGENT_SYNC.md file inside authorized_root."""
    target = resolve_authorized_path(authorized_root, relative_path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"找不到历史同步记录文件: {relative_path}")

    source_sha = sha256_file(target)
    raw_text = target.read_text(encoding="utf-8")
    lines = raw_text.splitlines()

    parsed_records: list[dict[str, Any]] = []
    unparseable_segments: list[dict[str, Any]] = []

    current_block: dict[str, Any] | None = None
    in_unparseable = False
    unparseable_start = 0
    unparseable_buf: list[str] = []

    def flush_block(end_line: int) -> None:
        nonlocal current_block
        if current_block is not None:
            current_block["line_end"] = end_line
            parsed_records.append(current_block)
            current_block = None

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped == "---":
            flush_block(idx - 1)
            in_unparseable = True
            unparseable_start = idx + 1
            unparseable_buf = []
            continue

        if in_unparseable:
            unparseable_buf.append(line)
            continue

        m = HEADER_RE.match(stripped)
        if m:
            flush_block(idx - 1)
            current_block = {
                "timestamp": m.group(1),
                "heading": m.group(2).strip(),
                "line_start": idx,
                "line_end": idx,
                "entries": [],
                "historical_votes": [],
                "display_only_notice": None,
            }
            continue

        if current_block is not None and stripped.startswith("- "):
            item_text = stripped[2:].strip()
            if item_text.lower().startswith("vote:"):
                current_block["historical_votes"].append(
                    {
                        "raw": item_text,
                        "line": idx,
                        "status": "historical_display_only",
                        "counted_in_current_snapshot": False,
                    }
                )
                current_block["display_only_notice"] = "历史记录中的同意票仅作展示，不计入当前快照有效确认。"
            else:
                current_block["entries"].append({"line": idx, "text": redact_text(item_text)})
        elif current_block is None and stripped and not stripped.startswith(("#", ">")):
            unparseable_segments.append(
                {
                    "line_start": idx,
                    "line_end": idx,
                    "raw_text": redact_text(line),
                    "reason": "位于标准时间戳段落之外的自由文本",
                }
            )

    flush_block(len(lines))
    if in_unparseable and unparseable_buf:
        unparseable_segments.append(
            {
                "line_start": unparseable_start,
                "line_end": len(lines),
                "raw_text": redact_text("\n".join(unparseable_buf).strip()),
                "reason": "无法按标准字段解析的历史段落（已原样保留）",
            }
        )

    import_id = f"imp_{uuid.uuid4().hex[:10]}"
    now = utc_now_iso()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO legacy_imports (
                id, task_id, source_filename, source_sha256, imported_at,
                parsed_records_json, unparseable_segments_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                import_id,
                task_id,
                target.name,
                source_sha,
                now,
                json.dumps(parsed_records, ensure_ascii=False),
                json.dumps(unparseable_segments, ensure_ascii=False),
            ),
        )
        append_event(
            conn,
            task_id,
            "progress",
            {
                "action": "legacy_markdown_imported",
                "import_id": import_id,
                "source_filename": target.name,
                "source_sha256": source_sha,
                "parsed_count": len(parsed_records),
                "unparseable_count": len(unparseable_segments),
                "read_only": True,
            },
            role="human",
        )

    return {
        "id": import_id,
        "source_filename": target.name,
        "source_sha256": source_sha,
        "imported_at": now,
        "parsed_records": parsed_records,
        "unparseable_segments": unparseable_segments,
    }


def export_task_snapshot(
    engine: ReviewEngine,
    exports_dir: Path,
    task_id: str,
    fmt: str = "markdown",
    artifact_id: str | None = None,
) -> dict[str, Any]:
    """Generate a new sanitized export file in exports_dir (never mutating source files)."""
    state = engine.get_task_state(task_id)
    if not state:
        raise ValueError(f"任务不存在: {task_id}")

    exports_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snap_id = state["task"]["review_snapshot_id"]
    uid = uuid.uuid4().hex[:6]

    if fmt == "json":
        payload = sanitize_payload(
            {
                "export_format": "research_workbench_snapshot_v1",
                "exported_at": utc_now_iso(),
                "review_snapshot_id": snap_id,
                "contains_image_bytes": False,
                "mode": "synthetic_replay_m0",
                "task": state["task"],
                "artifacts": state["artifacts"],
                "findings": state["findings"],
                "checks": state["checks"],
                "votes": state["votes"],
                "legacy_imports": state["legacy_imports"],
            }
        )
        content = json.dumps(payload, ensure_ascii=False, indent=2)
        filename = f"export_{task_id}_{snap_id}_{ts}_{uid}.json"
    elif fmt == "presentation_note":
        content = _render_presentation_note(state, artifact_id)
        filename = f"note_{task_id}_{artifact_id or 'all'}_{ts}_{uid}.md"
    else:
        content = _render_audit_markdown(state)
        filename = f"audit_{task_id}_{snap_id}_{ts}_{uid}.md"

    content = redact_text(content)
    out_path = exports_dir / filename
    out_path.write_text(content, encoding="utf-8")

    return {
        "format": fmt,
        "filename": filename,
        "review_snapshot_id": snap_id,
        "bytes_written": len(content.encode("utf-8")),
        "contains_image_bytes": False,
        "content": content,
    }


def _render_presentation_note(state: dict[str, Any], artifact_id: str | None) -> str:
    artifacts = state["artifacts"]
    if artifact_id:
        artifacts = [a for a in artifacts if a["id"] == artifact_id]

    lines = [
        f"# 汇报备注 · {state['task']['title']}",
        f"- 快照标识：`{state['task']['review_snapshot_id']}`",
        f"- 评审状态：`{state['task']['state']}`（连续确认轮次：{state['task']['confirmation_round']}/2）",
        "",
    ]
    for art in artifacts:
        cur_rev = next((r for r in art["revisions"] if r["id"] == art["current_revision_id"]), None)
        if not cur_rev or not cur_rev.get("claim"):
            continue
        cl = cur_rev["claim"]
        lines.append(f"## {art['code']} · {art['title']}（版本 `{cur_rev['id']}`）")
        lines.append(f"- **一句话结论**：{cl['statement']}")
        if cl["formula_tex"]:
            lines.append(f"- **核心公式**：`${cl['formula_tex']}$`")
        lines.append(f"- **适用样本**：{cl['sample_scope']}")
        lines.append(f"- **给非本方向成员的讲法**：{cl['plain_language_guide']}")
        lines.append("- **已核验范围**：" + ("；".join(cl["verified_scope"]) or "无"))
        lines.append("- **未核实/限制**：" + ("；".join(cl["unverified_gaps"] + cl["limitations"]) or "无"))
        lines.append("")
    return "\n".join(lines)


def _render_audit_markdown(state: dict[str, Any]) -> str:
    task = state["task"]
    tracks = task["signoff_tracks"]
    verified_checks = [c for c in state["checks"] if c["status"] == "pass" and not c["is_stale"]]
    unverified_checks = [c for c in state["checks"] if c["status"] != "pass" or c["is_stale"]]
    human_rulings = [v for v in state["votes"] if v["is_human_override"]]
    normal_votes = [v for v in state["votes"] if not v["is_human_override"]]

    lines = [
        f"# 科研图件审核记录导出 · {task['title']}",
        "",
        f"- **任务 ID**：`{task['id']}`",
        f"- **待审快照 ID**：`{task['review_snapshot_id']}`",
        f"- **当前状态**：`{task['state']}`（连续两轮确认进度：{task['confirmation_round']}/2）",
        f"- **交付范围**：{task['delivery_scope']}",
        f"- **独立签核状态**：图件通过={'是' if tracks['figure_approved'] else '否'} ｜ 数值通过={'是' if tracks['numeric_approved'] else '否'} ｜ PPT 已换图={'是' if tracks['ppt_updated'] else '否'}",
        "- **数据说明**：合成示例数据导出；本文件不含原始图像字节与凭据。",
        "",
        "## 一、已核验项（已通过且未失效）",
    ]
    if verified_checks:
        for c in verified_checks:
            lines.append(
                f"- **[已核验]** `{c['artifact_id']}` / `{c['revision_id']}` · {c['checklist_label']}：{c['reason']}（证据：`{c['evidence_ref'] or '见图件版本'}`）"
            )
    else:
        lines.append("- 暂无已核验项。")

    lines.append("")
    lines.append("## 二、未核验 / 待复核 / 缺证据项")
    if unverified_checks:
        for c in unverified_checks:
            tag = "已失效待复核" if c["is_stale"] else c["status"]
            lines.append(
                f"- **[未核验 · {tag}]** `{c['artifact_id']}` / `{c['revision_id']}` · {c['checklist_label']}：{c['invalidated_reason'] or c['reason'] or '尚未完成核验'}"
            )
    else:
        lines.append("- 无未核验必查项。")

    lines.append("")
    lines.append("## 三、人工裁决记录（明确标识，非自动验证通过）")
    if human_rulings:
        for r in human_rulings:
            lines.append(
                f"- **[人工裁决]** {r['created_at']} · 快照 `{r['review_snapshot_id']}` · 理由：{r['override_reason']}（{r['basis']}）"
            )
    else:
        lines.append("- 无人工例外裁决。")

    lines.append("")
    lines.append("## 四、图件版本与正式结论")
    for art in state["artifacts"]:
        cur_rev = next((r for r in art["revisions"] if r["id"] == art["current_revision_id"]), None)
        if not cur_rev:
            continue
        cl = cur_rev.get("claim") or {}
        lines.append(f"### {art['code']} · {art['title']} (`{cur_rev['id']}`)")
        lines.append(f"- 内容摘要：`{cur_rev['content_sha256']}`")
        lines.append(f"- 相对引用：`{cur_rev['relative_ref']}`")
        lines.append(f"- 正式结论：{cl.get('statement', '未提供')}")
        if cl.get("formula_tex"):
            lines.append(f"- LaTeX 公式：`{cl['formula_tex']}`")
        if cl.get("unverified_gaps"):
            lines.append("- 仍无证据问题：" + "；".join(cl["unverified_gaps"]))
        lines.append("")

    lines.append("## 五、审核意见")
    for f in state["findings"]:
        lines.append(
            f"- [{f['severity'].upper()} · {f['status']}] `{f['artifact_id']}` / `{f['target_revision_id']}` · {f['title']}（提出者：{f['raised_by_role']}）"
        )
        if f["author_reply"]:
            lines.append(f"  - 作者答复：{f['author_reply']}")

    lines.append("")
    lines.append("## 六、确认投票记录")
    if normal_votes:
        for v in normal_votes:
            lines.append(
                f"- 第 {v['confirmation_round']} 轮 · {v['actor_role']} · `{v['decision']}` · 快照 `{v['review_snapshot_id']}` · {v['basis']}"
            )
    else:
        lines.append("- 尚无当前快照有效投票。")

    if state["legacy_imports"]:
        lines.append("")
        lines.append("## 七、只读导入的历史同步记录（仅作历史溯源，不计入有效票）")
        for imp in state["legacy_imports"]:
            lines.append(
                f"- 来源：`{imp['source_filename']}`（SHA-256: `{imp['source_sha256'][:16]}...`，导入于 {imp['imported_at']}），解析段落 {len(imp['parsed_records'])} 段，保留未解析段落 {len(imp['unparseable_segments'])} 段。"
            )

    return "\n".join(lines)
