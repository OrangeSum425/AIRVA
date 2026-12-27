# Research Workbench · 科研工作台（M0）

本地优先的科研图件审阅与多 Agent 协作桌面应用（Windows Native Desktop · PyWebView / Edge WebView2 + React / TypeScript / KaTeX + FastAPI / SQLite）。

> 当前交付为 **M0 里程碑**（离线合成数据与确定性回放）。无需安装任何模型客户端、无需登录账号或配置 API 密钥，即可直接启动桌面端完整体验图件、公式、正式输出、独立复算与审核意见的联动。

## 核心特性（M0 已实现）

- **原生桌面端窗口（非浏览器网页）**：单进程内嵌回环本地服务（`127.0.0.1` 随机空闲端口 + 每次启动独立会话令牌），基于 Windows Edge WebView2 渲染，支持深浅主题与系统标题栏联动、原生“另存为”保存纯净原图与导出文件、系统剪贴板、窗口尺寸/位置及上次阅读状态跨重启恢复、键盘快捷键（`Ctrl+1..4`、`Ctrl+B`、`Ctrl+J`、`Ctrl+Shift+D`、`Esc`）。
- **Codex 简洁阅读布局**：可拖拽调整并记忆宽度的三栏工作台（默认左栏 `216 px`、右栏 `340 px`；`< 1100 px` 自动收起左栏、`< 760 px` 备注移至图下），提供“给非本方向成员的讲法”与“本次通过范围 / 仍无证据问题”双栏摘要。
- **图件、公式、正式输出、审核意见联动**：
  - 点击图上数据点（如 `P₁`）双向高亮对应读数行与单位；`N2 → N1` 同场景按稳定 `object_id`（`pmt_1`）自动跨图定位，切换至无关场景 `B0` 时清除定位。
  - 图件支持版本切换、归一化内容区域框选提意见、全屏放大（仍保留选中点读数与单位）、纯净原图保存（不含界面标记）。
  - 历史无快照版本严格显示“旧版不可用”，禁止以新版冒充旧版。
  - KaTeX 离线渲染公式，支持排版 / LaTeX 源码切换、一键复制 LaTeX 与汇报备注。
- **执行过程与正式输出分离**：底部“工作记录”抽屉默认折叠，展开/折叠不改动正式输出内容或阅读位置；等待授权、需要裁决、失败与暂停通过顶部/底部异常条保持可见；过滤模型内部思维链（CoT）与原始协议流。
- **严谨的独立复算与审核规则**：
  - `B0` 双窗占有数从证据表 `counts_v1.json` 独立复算，校验同批触发配对、分母一致性、两窗零计数概率与最终占有数，能够拦截“结果碰巧正确”（双分母同比例错误）以及缺计数、零分母等异常。
  - 替换同名图件、仅改输入表、仅改样本选择三类变更均独立触发受影响检查项失效，同时保留旧版本与旧版意见。
  - 服务端绑定运行角色身份，支持连续两轮确认结案、`图件通过 / 数值通过 / PPT 已换图` 三条独立签核轨道、可选 MCP 同核入口、旧版 `AGENT_SYNC.md` 只读导入与脱敏导出（不含图像字节）。
- **四 Agent 接入架构与模型 / 思考强度切换（M1/M2 就绪）**：完整保留 `Codex`（App Server JSON-RPC）、`Neon (Antigravity ACP)`、`DeepSeek (Harness ACP)`、`Kimi (Code CLI ACP)` 四个真实注册定义及独立 `Replay` 离线回放适配器。支持在顶栏快捷浮层、对话输入框与“设置 → Agent”三处即时切换模型（`model_id`）与思考强度（`reasoning_effort`：`关闭 / 低 / 中 / 高 / 极高`，严格按所选模型支持档位校验，禁止静默换模型或静默降档），并将运行记录与消息溯源落盘，同时继续过滤内部原始思维链；回放模式始终标注“模拟”。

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
│   └── tests/             # M0 验收与适配器契约 pytest 测试套件
├── config/                # 无密钥配置模板（agents.template.json）
├── data/synthetic/        # 100% 合成演示图件（N1/N2/B0）、counts_v1.json、legacy_agent_sync.md
├── scripts/               # 合成图件与数据确定性生成脚本
├── docs/                  # M0 验收报告与交接说明
├── start-desktop.ps1      # PowerShell 一键启动桌面端
└── start-desktop.bat      # 双击启动桌面端（无终端黑窗）
```

## 快速启动（Windows）

### 方式一：直接启动（已就绪环境）

- 双击 `start-desktop.bat`，或在 PowerShell 中运行：

```powershell
.\start-desktop.ps1
```

### 方式二：从源码初始化环境

前置要求：Windows 10/11（自带 Edge WebView2 Runtime）、Python 3.11+、Node.js 18+。

```powershell
# 1. 创建后端与桌面运行环境
python -m venv backend\.venv
backend\.venv\Scripts\pip install -e "backend[dev]"

# 2. 构建前端离线静态资源（含本地 KaTeX 字体）
cd frontend
npm install
npm run build
cd ..

# 3. 启动原生桌面端
.\start-desktop.ps1
```

## 运行自动化验证

```powershell
# 1. 后端与四 Agent 适配器契约测试（覆盖 T01–T10）
cd backend
.\.venv\Scripts\pytest.exe -v

# 2. 原生桌面窗口端到端冒烟验证（自动启动真实桌面窗口、执行交互校验并截图）
backend\.venv\Scripts\python.exe desktop\launcher.py --smoke-test --runtime-dir runtime\smoke_check --capture-dir runtime\smoke_captures
```

## 隐私与开源规范

- 所有演示图件均标注“合成示例”，不含任何真实科研数据、个人路径、未公开图件、日志或凭据。
- 运行期产生的数据库（`runtime/workbench.db`）、只读快照、导出文件及本地覆盖配置（`config/agents.local.json`）均已纳入 `.gitignore`。
- 许可证：[MIT](LICENSE)
