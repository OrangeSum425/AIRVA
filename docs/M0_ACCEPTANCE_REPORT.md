# MIRA → AIRVA · M0 基线验收记录

> 历史说明：本项目在 M0 阶段曾暂用名称 MIRA，现已正式更名为 **AIRVA**（**A**gents **I**ndependently **R**eproduce & **V**erify **A**nalyses · 智能体独立复现与核验分析）。

- **项目名称**：AIRVA（M0 基线期曾用名 MIRA）
- **交付阶段**：M0（原生桌面端界面、合成数据、持久化、图件联动、四 Agent 架构与离线确定性回放）
- **日期**：2026-12-27
- **运行形态**：Windows 原生桌面应用（PyWebView 6.2.1 + 系统 Edge WebView2 Chromium 内核，内嵌回环 FastAPI + SQLite 本地服务）
- **本机环境实测版本**：
  - Python `3.12.9` / FastAPI `0.168.5` / Uvicorn `0.58.0` / Pydantic `2.14.4` / PyWebView `6.2.1`
  - Node.js `26.14.0` / React `18.3.1` / Vite `5.4.11` / KaTeX `0.16.11`（离线打包字体，无外网 CDN）
  - Edge WebView2 Runtime `159.0.4402.78`

---

## 1. 如何启动

1. **直接启动原生桌面端**（无需账号、无需密钥、无需外网、不打开浏览器）：
   - 双击根目录 `start-desktop.bat`，或在 PowerShell 中执行：
     ```powershell
     .\start-desktop.ps1
     ```
   - 或直接运行 Python 入口：
     ```powershell
     backend\.venv\Scripts\python.exe desktop\launcher.py
     ```
2. **重新运行全部自动化验证**：
   ```powershell
   # 后端、四 Agent 适配器与桌面壳契约测试（18 项）
   cd backend
   .\.venv\Scripts\pytest.exe -v

   # 原生桌面窗口端到端冒烟与截图验证（12 项）
   cd ..
   backend\.venv\Scripts\python.exe desktop\launcher.py --smoke-test --runtime-dir runtime\smoke_check --capture-dir runtime\smoke_captures
   ```

---

## 2. 验证使用的数据（100% 合成数据）

所有验证均使用确定性脚本 `scripts/generate_synthetic_data.py` 生成的合成图件与计数表（均标注“合成示例 · Synthetic Demo”，不含任何真实实验数据、科研目录、个人路径或凭据）：

| 合成资产 | 路径 | 说明 |
|---|---|---|
| N1 几何定义 | `data/synthetic/figures/N1_geometry_v1.png` | 二维光学示意，与 N2 共享 `scene_pmt_response` 与对象 ID `pmt_1`、`pmt_2`、`pmt_3` |
| N2 单管响应 v1 / v2 | `data/synthetic/figures/N2_pmt_response_v1.png`、`v2.png` | 6 个合成开角点及 1σ 误差带；v2 用于同名替换修订与旧版意见隔离验证 |
| B0 双窗校正 | `data/synthetic/figures/B0_dual_window_v1.png` | 独立场景 `scene_dual_window_b0`；另含无快照历史占位版本 `rev_b0_v0_missing` |
| 复算输入表 | `data/synthetic/evidence/counts_v1.json` | 含 `/example_1`（`n_triggers=2000`、`n_on_below=1720`、`n_off_below=1900`、配对触发编号 `1..2000`）与 `/pmt_response_v1` |
| 历史同步样例 | `data/synthetic/legacy_agent_sync.md` | 含标准时间戳段落、历史同意票及不可解析自由文本段，用于 T10 只读导入 |

---

## 3. 验收测试结果矩阵（T01–T11）

### 3.1 后端、适配器与桌面壳验收（`pytest -v`：18/18 通过）

| 编号 | 验收项 | 状态 | 实际验证方式与结果 |
|---|---|---|---|
| T01 | 无账号、断网启动 M0 | **通过** | 独立空 runtime 目录冷启动，3 张合成图可用，4 个真实提供方 + Replay 状态真实，回放持续标注“模拟” |
| T02 | N2 选 `P₁` → N1 → B0 跨图联动 | **通过** | `N2` 与 `N1` 均通过稳定 `object_id=pmt_1` 联动定位；`B0` 无残留；倒序打乱 `N2` 读数行后仍精确命中 `pmt_1 (0.842)` |
| T03 | 复制公式、折叠日志、重启恢复 | **通过** | 排版/LaTeX 切换、原生剪贴板复制、工作记录默认折叠不侵占正式输出；过滤 `thinking`/思维链字段；重启后恢复图件、版本、选中点、主题与栏宽 |
| T04 | 同名新图替换 / 仅改输入表 / 仅改样本选择 + 无快照旧版 | **通过** | 三类独立变更均更新 `review_snapshot_id` 并使对应检查失效；旧版保留可追溯；`rev_b0_v0_missing` 严格返回 HTTP 410“旧版不可用” |
| T05 | B0 独立复算与“结果碰巧正确”拦截 | **通过** | 正确计数复算 `0.0995295953`（偏差 ≤ `5e-6`）通过；双分母改 `2500` 且概率改 `0.688/0.76` 被拦截并报“报告分母 2500 与证据 2000 不符”；缺参考计数、零分母、错误结论、未配对触发均拦截 |
| T06 | 阻断意见、重复投票、旧快照投票、连续两轮结案与独立签核 | **通过** | 阻断意见/未通过检查/作者自决/角色冒用/旧快照/同轮重复投票/抢跑第 2 轮均被拒绝；完成连续两轮同意后在约定范围结案；`figure_approved` 不自动推断 `numeric_approved` 与 `ppt_updated`；MCP `vote_stop` 与 HTTP 共享同一结案规则 |
| T07 | 审核只读与隔离策略 | **部分验证（仅服务端策略，本机 OS 隔离未测）** | 服务端策略拦截审核身份试写受保护目录（403 并明示“本机隔离未验证”）；Host/Origin/会话令牌及路径穿越（`..`/绝对路径/UNC）均拦截；**真实进程/文件系统沙箱隔离留待 M1 实测** |
| T08 | 取消/断流后迟到回复、幂等与游标续读 | **部分验证（服务端与回放层，真实网络断连未测）** | 已取消 `run_id` 的迟到写入返回 409 并记入事件；`request_id` 幂等重放不重复写库；`events?after=N` 精确增量续读；**真实外部 CLI 断线重连留待 M1 实测** |
| T09 | 四种适配器回放 4 类契约场景、模型/思考强度切换与会话隔离 | **通过（离线模拟）** | `codex`（默认 `gpt-6.3-astra`）、`antigravity`（默认 `gemini-neon`）、`deepseek`（默认 `deepseek-pro-4`）、`kimi`（默认 `kimi-k3`）均完成 4 类契约场景回放；支持自定义添加/编辑模型 ID，模型与思考强度（`off/low/medium/high/xhigh`）按模型支持档位严格校验（如 `gemini-carbon` 拒绝 `xhigh` 并禁止静默降档）且跨重启持久化；Kimi 迟到后台更新按 `run_id` 隔离；回放绝不改写实连探测状态 |
| T10 | 旧 `AGENT_SYNC.md` 只读导入与脱敏导出 | **通过** | 原文件 SHA-256 与内容零改动；保留源行号与不可解析段落；历史同意票仅展示不计入有效票；Markdown/JSON/汇报备注导出至新目录，区分 `[已核验]`/`[未核验]`/`[人工裁决]` 且不含图像字节 |
| T11 | 非本方向合作者独立阅读结果页复述结论 | **未测（留待真实研究者与合作者验收）** | 界面已提供“给非本方向成员的讲法”、变量全称及“本次通过范围 / 仍无证据问题”双栏说明，待人工阅读实测 |

### 3.2 原生桌面窗口端到端冒烟（`desktop/launcher.py --smoke-test`：12/12 通过）

在真实 Windows Edge WebView2 桌面窗口中自动执行并通过全部 12 项检查（零前端报错）：
- `D01` 原生桌面壳就绪、默认落于 `N2 单管响应`、KaTeX 渲染、工作记录默认折叠、左栏内联无遮挡
- `D02` → `D03` → `D04` `N2` 选 `P₁` → `N1` 自动同步 `P₁`（且 `N1` 公式零水平溢出）→ `B0` 自动清除选中、LaTeX 源码切换与 `2500` 错分母拦截
- `D05` `B0` 切至 `rev_b0_v0_missing` 显示“旧版不可用”且隐藏图像元素
- `D06` 展开“给非本方向成员的讲法”与底部“工作记录”抽屉，正式输出保持完整独立
- `D07` `N2` 提交修订版生成 `v2` 影响范围提示，旧版意见隔离至“关联旧版意见”
- `D08` 顶栏模型与思考强度快捷浮层切换（`gpt-6.3-astra` + `极高`）立即生效并同步至各视图
- `D08a/b/c` 对话四 Agent 列表与内联模型/思考强度控件、历史三轨道与只读导入/导出、设置页四 Agent + Replay 与 Kimi 回放
- `D09` 深色主题（含原生 Windows 标题栏深浅联动）与 `N1`/`P₁` 状态重载后完整恢复

---

## 4. 接入实连与模拟状态说明

| 提供方 | 标识 | 协议类型 | M0 当前状态 | 说明 |
|---|---|---|---|---|
| Codex | `codex` | 独立 JSON-RPC (`codex app-server`) | **仅注册定义 + 受控本地探测 + 离线模拟** | 未实连 App Server 握手与只读沙箱（M1 实施） |
| Neon | `antigravity` | 共享 ACP (`agy acp`) | **仅注册定义 + 受控本地探测 + 离线模拟** | 未实连 ACP 握手；配置校验已强制禁止静默换模型（M1 实施） |
| DeepSeek | `deepseek` | 共享 ACP (`pnpm dsh --profile acp`) | **仅注册定义（默认未配置）+ 离线模拟** | 支持独立 `runtime_cwd` 与任务授权目录分离；读图能力默认关闭（M2 实施） |
| Kimi | `kimi` | 共享 ACP (`kimi acp`) | **仅注册定义 + 受控本地探测 + 离线模拟** | 已按模型区分读图能力并隔离迟到后台更新（M2 实施） |
| Replay | `replay` | 内置离线确定性回放 | **已运行（明确标注“模拟”）** | 不启动外部 CLI、不发起网络请求 |

> **实连数量**：0（M0 按交付要求完全离线运行，不虚构任何实连成功）。

---

## 5. 已知限制与下一步（M1 / M2）

1. **桌面形态调整说明**：按用户最新要求已交付原生 Windows 桌面端（PyWebView + Edge WebView2），替代了原设计稿中的“浏览器访问”建议；同时保留完整模块化分层（`desktop/`、`frontend/`、`backend/`），后续可直接用 PyInstaller 打包独立 `.exe` 或接入 Electron 壳。
2. **本机进程与文件系统真实隔离尚未实测**：M0 仅在服务端与策略层拦截越权写入和路径穿越，真实的只读隔离沙箱与凭据剥离将在 M1 与真实 Codex / Antigravity 客户端一并实测验证。
3. **非本方向读者人工验收（T11）未测**：需交由真实合作者仅看“结果”页验证信息可读性。
4. **M1 下一步**：接入真实 `codex app-server` JSON-RPC 与 `agy acp` 握手、本地持久化任务队列、隔离临时工作区只读审核与真实断线恢复测试（补完 T07/T08 实测）。
