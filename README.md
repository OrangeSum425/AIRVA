# MIRA

**M**ulti-agent **I**nspection for **R**esearch **A**rtifacts · 本地优先的科研图件审阅与多 Agent 协作桌面工作台

> Windows Native Desktop（PyWebView / Edge WebView2 + React / TypeScript / KaTeX + FastAPI / SQLite）· MIT License

当前版本为 **M0 里程碑**（离线合成数据与确定性回放）。无需安装外部模型客户端、无需登录账号或配置 API 密钥，即可直接启动桌面端体验图件、公式、正式输出、独立复算与审核意见的全链路联动。

---

## 设计目标

1. **让非本方向合作者看懂一张图**：选中图件即同屏呈现研究问题、一句话可核实结论、公式与变量定义、适用样本、误差来源与限制，并提供“给非本方向成员的讲法”。
2. **让分析者从同一页追到数据并复算**：点击图上数据点双向定位对应读数行与证据表；独立复算校验触发配对、分母一致性与容差，拦截“结果碰巧正确”。
3. **严格分离执行过程与正式输出**：聊天记录、工具调用摘要、进度与报错默认收起于底部抽屉，不占据正式结论位置；绝不保存或展示模型内部原始思维链（CoT）。
4. **多 Agent 架构从第一版即开放**：统一适配器契约，原生保留 **Codex**、**Neon (Antigravity ACP)**、**DeepSeek (Harness ACP)**、**Kimi (Code CLI ACP)** 四种 Agent 的注册定义、模型与思考强度切换、能力矩阵与独立回放适配器。

---

## 核心特性（M0 已实现）

- **原生 Windows 桌面端**：单进程内嵌回环本地服务（`127.0.0.1` 随机空闲端口 + 每次启动独立会话令牌），基于系统 Edge WebView2 渲染，支持系统标题栏深浅主题联动、原生“另存为”保存纯净原图与导出文件、系统剪贴板、窗口尺寸位置与阅读状态跨重启恢复、键盘快捷键（`Ctrl+1..4`、`Ctrl+B`、`Ctrl+J`、`Ctrl+Shift+D`、`Esc`）。
- **Codex 风格三栏工作台**：左栏项目与图件树（默认 `216 px`）、中间正式输出与交互式图件区、右栏备注与审核检查栏（默认 `340 px`），支持拖拽调宽并持久化，`< 1100 px` 自动收起左栏，`< 760 px` 备注自动移至图下。
- **图件、公式、结论与意见双向联动**：
  - `N2` 与 `N1` 同场景按稳定 `object_id`（`pmt_1`、`pmt_2`）自动跨图定位，切换至无关场景 `B0` 时清除定位；行序打乱不影响对象 ID 绑定。
  - 支持内容区域归一化框选提意见、全屏放大保留选中点读数与单位、保存不含界面标记的纯净原图；历史无快照版本严格提示“旧版不可用”，禁止以新版冒充旧版。
  - KaTeX 离线渲染（字体本地打包，零外网 CDN），支持排版 / LaTeX 源码切换、一键复制 LaTeX 与汇报备注。
- **独立复算、双轮确认与脱敏导入导出**：
  - `B0` 双窗占有数基于 `counts_v1.json` 独立复算，拦截双分母同比例错误、缺计数、零分母与未配对触发。
  - 同名换图、仅改输入表、仅改样本选择三类变更均更新 `review_snapshot_id` 并使受影响检查失效；支持连续两轮确认结案、`图件通过 / 数值通过 / PPT 已换图` 三独立签核轨道、可选 MCP 同核入口、旧 `AGENT_SYNC.md` 只读导入与脱敏导出（不含图像字节）。
- **四 Agent 架构与模型 / 思考强度切换**：支持在顶栏快捷浮层、对话输入框与“设置 → Agent”三处即时切换模型与思考强度（`关闭 / 低 / 中 / 高 / 极高`），支持动态添加自定义模型 ID，严格按模型能力校验并禁止静默换模型或静默降档；离线回放持续标注“模拟”。

---

## 路线图

| 里程碑 | 目标范围 | 当前状态 |
|---|---|---|
| **M0 · 桌面端与离线回放** | 原生桌面窗口、合成数据、SQLite 持久化、图件/公式/意见联动、独立复算、四 Agent 注册与契约回放 | **已完成**（18/18 pytest + 12/12 实窗冒烟通过） |
| **M1 · 双 Agent 实审** | Codex App Server JSON-RPC、Antigravity ACP 实连、本地任务队列、真实只读隔离沙箱与断线恢复 | 规划中 |
| **M2 · 扩展接入** | DeepSeek Harness ACP、Kimi Code CLI ACP 实连、可选外部 MCP 客户端接入 | 规划中 |

---

## 目录结构

```text
.
├── desktop/               # 原生 Windows 桌面壳（PyWebView + Edge WebView2 + 嵌入式本地服务）
├── frontend/              # React + TypeScript + Vite + KaTeX 界面
├── backend/               # FastAPI + SQLite + 独立复算引擎 + 审核状态机 + 四 Agent 适配器 + MCP 入口
│   ├── app/
│   │   ├── adapters/      # base, acp_shared, codex/, antigravity/, deepseek/, kimi/, replay/
│   │   ├── api/           # REST + SSE 增量事件流
│   │   ├── mcp/           # 可选 MCP 工具封装（复用同一审核内核）
│   │   └── services/      # recompute, review_engine, import_export
│   └── tests/             # M0 验收、适配器契约与桌面壳 pytest 测试套件
├── config/                # 无密钥配置模板（agents.template.json）
├── data/synthetic/        # 100% 合成演示图件（N1/N2/B0）、counts_v1.json、legacy_agent_sync.md
├── scripts/               # 合成图件与数据确定性生成脚本
├── docs/                  # M0 验收报告与审核说明
├── start-desktop.ps1      # PowerShell 一键启动桌面端
└── start-desktop.bat      # 双击启动桌面端（无终端黑窗）
```

---

## 快速启动（Windows）

前置要求：Windows 10/11（内置 Edge WebView2 Runtime）、Python 3.11+、Node.js 18+。

```powershell
# 1. 初始化后端与桌面端运行环境
python -m venv backend\.venv
backend\.venv\Scripts\pip install -e "backend[dev]"

# 2. 构建前端离线静态资源（含本地 KaTeX 字体）
cd frontend
npm install
npm run build
cd ..

# 3. 启动 MIRA 原生桌面端（或直接双击 start-desktop.bat）
.\start-desktop.ps1
```

---

## 运行自动化验证

```powershell
# 后端、四 Agent 适配器与桌面壳契约测试（18 项）
cd backend
.\.venv\Scripts\pytest.exe -v

# 原生 Windows 桌面窗口端到端冒烟与截图验证（12 项）
cd ..
backend\.venv\Scripts\python.exe desktop\launcher.py --smoke-test --runtime-dir runtime\smoke_check --capture-dir runtime\smoke_captures
```

详细验收结果见 [docs/M0_ACCEPTANCE_REPORT.md](docs/M0_ACCEPTANCE_REPORT.md)。

---

## 隐私与开源规范

- 仓库内所有示例图件均标注“合成示例”，不含任何真实实验数据、个人路径、未公开图件、日志或凭据。
- 运行期产生的 SQLite 数据库（`runtime/workbench.db`）、只读快照、导出文件及本地覆盖配置（`config/agents.local.json`）均已纳入 `.gitignore`。
- 许可证：[MIT](LICENSE)
