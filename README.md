# MIRA

**M**ulti-agent **I**nspection for **R**esearch **A**rtifacts · 本地优先的 Windows 原生多 Agent 科研协作与审图桌面工作台

> Windows Native Desktop（PyWebView / Edge WebView2 + React / TypeScript / KaTeX + FastAPI / SQLite）· MIT License · 当前版本 **`v0.2.0`（Round 2）**

MIRA 面向多项目科研协作与结果审图复核：用户在**主对话中一次说明目标**，由后台完成规划分派、独立数值复算、问题自动修订与统一汇总交付；同时保留多项目硬隔离、统一审批中心、长期科研记录影响链与三栏图件联动审阅能力。

---

## 核心特性（v0.2.0）

- **主窗口目标自动分派与零人工转述**：在主对话下发目标后，系统自动拆解分工、执行独立数值复算，捕获错分母等问题后自动退回修订并复核，最终在同一窗口输出结论、KaTeX 公式、修订追踪与未核实边界（支持一键追问“只更新讲稿，图不要动”且保持图件不动）。
- **多项目硬隔离与干净冷启动**：
  - 正常冷启动默认进入干净的**本地真实工作区**（`%LOCALAPPDATA%\MIRA\real\`），**零预置假项目**；任意本地文件夹均可直接作为项目打开（不要求是 Git 仓库）。
  - 独立的**离线示例空间**（`%LOCALAPPDATA%\MIRA\demo\`）与真实数据物理隔离，一键切换即可体验完整多项目、审批、科研记录影响链与 N1/N2/B0 审图流程。
  - 支持物理目录重合/嵌套/联接冲突检测、项目内严格隔离检索、显式授权且可随时撤销的跨项目只读引用，以及存在进行中任务时的归档保护。
- **统一审批中心（待我处理）**：清晰区分**执行授权**（经专用接口 `/api/runs/{run_id}/permissions/{id}` 仅允许本次，不授全局权限）、**科研裁决**与**结果发布**（仅记决定不自动改写本地文件/PPT），与主对话内联决策卡片共享同一审批 ID，支持多窗口乐观并发冲突拦截（`409`）。
- **长期科研记录与依赖影响传播**：维护项目级结论、假设、限制与证据版本（`已核实 / 待验证 / 已否决 / 待复核`）；上游计数表变更时，自动沿依赖链精确标出受影响下游结论与讲稿，无关图件保持不变。
- **经典纯色桌面界面（零毛玻璃）**：深色（`#101010` / `#141414` / `#1D1D1D` + `#F1BC59` / `#6ACEB0`）、浅色（`#F4F4F3` / `#FFFFFF` / `#FAFAF9`）与跟随系统三态切换，深色启动无白闪，白底科研图件深色模式不反色；模型与思考强度切换收敛至底部输入框内。
- **三栏图件联动与独立复算（M0 完整保留）**：支持 `object_id` 跨图定位、行序无关读数绑定、框选区域锚定意见、离线 KaTeX 渲染、独立复算拦截“结果碰巧正确”、双轮确认、三独立签核轨道、`AGENT_SYNC.md` 只读导入与无图字节脱敏导出。
- **Windows 原生桌面交付**：单实例锁（二次启动唤醒已有窗口）、自定义 `.ico` 图标、系统托盘驻留（有活跃任务或待审批时关闭窗口不中断后台运行）、可配置非敏感系统通知、独立打包 `MIRA.exe` 与免管理员单用户安装包 `MIRA-Setup-0.2.0.exe`（升级与卸载均保留用户数据）。
- **四 Agent 原生架构与诚实能力状态**：统一接入 **Codex App Server**、**Neon (Antigravity ACP)**、**DeepSeek (Harness ACP)**、**Kimi (Code CLI ACP)** 协议客户端（真实 stdio JSON-RPC 2.0）及离线 **Replay**，支持动态自定义模型与思考强度，清晰区分“已验证 / 待验证 / 原生端专用 / 策略禁用 / 不支持”，绝不伪造实连状态。

---

## 普通用户使用方式（Windows 10/11）

无需安装 Python、Node.js 或命令行工具（Windows 10/11 内置 Edge WebView2 Runtime）：

1. 运行单用户安装包 **`MIRA-Setup-0.2.0.exe`**（默认安装至 `%LOCALAPPDATA%\Programs\MIRA\`，无需管理员权限，自动创建开始菜单与可选桌面快捷方式），或直接双击独立包中的 **`MIRA.exe`**。
2. 首次启动进入干净本地工作区：点击 **“打开本地项目目录”** 选择任意研究文件夹，或点击 **“体验离线示例”** 试用内置合成算例。
3. 您的个人配置、项目数据库与快照均保存于 `%LOCALAPPDATA%\MIRA\`，覆盖升级或卸载程序均不会删除个人数据。

> 未签名提示：开源阶段未购买商业代码签名证书，Windows SmartScreen 首次拦截时选择“更多信息 → 仍要运行”即可；构建产物均附带 `RELEASE_MANIFEST.json` SHA-256 校验值。

---

## 开发者构建与打包（Windows）

前置要求：Python 3.11+、Node.js 18+。

```powershell
# 1. 安装后端、桌面壳与打包依赖
python -m venv backend\.venv
backend\.venv\Scripts\pip install -e "backend[dev]" pyinstaller pystray

# 2. 构建前端离线资源（含本地 KaTeX 字体）
cd frontend
npm install
npm run build
cd ..

# 3. 本地开发运行（start-desktop.ps1 / start-desktop.bat 仅作开发辅助脚本）
.\start-desktop.ps1

# 4. 打包独立 MIRA.exe 与单用户安装包 MIRA-Setup-0.2.0.exe（输出至 release/）
backend\.venv\Scripts\python.exe scripts\build_windows_release.py
```

---

## 自动化验证

```powershell
# 完整后端、协议桩、多项目/审批/记录/主对话调度与桌面壳单测（30 项）
cd backend
.\.venv\Scripts\pytest.exe -v

# 独立打包版 MIRA.exe 实窗端到端验证与深/浅/窄窗截图（8 项）
cd ..
release\MIRA\MIRA.exe --smoke-test --runtime-dir runtime\smoke_rt --capture-dir runtime\smoke_caps
```

完整验收记录与实窗截图证据见：
- Round 2（v0.2.0）验收报告：[docs/ROUND_2_ACCEPTANCE.md](docs/ROUND_2_ACCEPTANCE.md)
- M0（v0.1.0）基线报告：[docs/M0_ACCEPTANCE_REPORT.md](docs/M0_ACCEPTANCE_REPORT.md)

---

## 目录结构

```text
.
├── desktop/               # Windows 原生桌面壳（PyWebView + pystray 托盘 + 单实例锁）、安装器与图标资源
├── frontend/              # React + TypeScript + Vite + KaTeX 纯色工作台界面
├── backend/               # FastAPI + SQLite + 主对话调度 + 多项目 + 审批中心 + 科研记录 + 四 Agent 协议层
│   ├── app/
│   │   ├── adapters/      # base, acp_shared, stdio_rpc, codex, antigravity, deepseek, kimi, replay, registry
│   │   ├── api/           # REST + SSE 事件流
│   │   ├── mcp/           # 可选 MCP 工具封装
│   │   └── services/      # dispatch_engine, project_service, inbox_records, migration, recompute, review_engine, import_export
│   └── tests/             # M0、Round 2、适配器契约、stdio 桩与桌面壳测试套件
├── config/                # 无密钥配置模板（agents.template.json）
├── data/synthetic/        # 100% 合成演示图件（N1/N2/B0）、counts_v1.json、legacy_agent_sync.md
├── scripts/               # 合成数据生成、图标生成与 Windows 打包构建脚本
├── docs/                  # M0 / Round 2 验收报告与实窗截图证据
├── start-desktop.ps1      # 开发者辅助启动脚本（PowerShell）
└── start-desktop.bat      # 开发者辅助启动脚本（批处理）
```

---

## 隐私与开源规范

- 仓库仅包含合成示例数据与测试，不含任何真实实验数据、个人路径、未公开图件、运行期日志或凭据。
- `runtime/`、`release/`、`build/`、`*.db`、`config/agents.local.json` 等运行与构建产物均已纳入 `.gitignore`。
- 许可证：[MIT](LICENSE)
