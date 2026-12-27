# MIRA · Round 2（v0.2.0）验收报告与 Codex 审核包

> 依据：`NEON_HANDOFF.md`（v0.3.1 · 第二轮研发执行稿）  
> 仓库：`https://github.com/OrangeSum425/mira`（分支 `main`）  
> 基线提交：`c1ce2de`（M0 验收基线，历史报告完整保留于 [M0_ACCEPTANCE_REPORT.md](M0_ACCEPTANCE_REPORT.md)）  
> 测试环境：`Microsoft Windows 11 家庭版 中文版 10.0.26300` · `96 DPI (100%)` · Edge WebView2 · Python `3.12.9` · Node `v26.14.0`

---

## 1. 第一验收标准（T29 端到端完整演示记录，置顶）

**验收目标**：用户在主窗口主对话中**只陈述一次研究目标**，后台自动规划、分派、独立复算、捕获错误后自动修订、再次独立复算并在主窗口统一汇总交付；全流程手动打开子 Agent 会话次数 = `0`，人工复制转述次数 = `0`。

### 实测全链路记录（后端 `test_t29_to_t33_main_window_dispatch_suite` + 独立打包版 `MIRA.exe` 实窗验收）

1. **输入目标（主窗口单次提交）**：`核算 B0 双窗占有数并校对公式，核对通过后汇总组会结论`（模式：`auto_dispatch`）。
2. **后台自动执行 6 步 DAG（默认折叠为一行可核实进展，点击“展开分工 (6)”可见）**：
   - `1. inspect_counts`（`codex / reviewer`）：读取 `counts_v1#/example_1`，确认 `N_trig = 2000` 配对触发（观测窗未过阈 `1720`，参考窗未过阈 `1900`）。
   - `2. author_draft_v1`（`antigravity / author`）：初版草稿刻意引入错分母 `2500`（`P₀^on = 0.688`, `P₀^off = 0.760`）。
   - `3. independent_review_r1`（`codex / reviewer`）：调用真实独立复算器 `recompute_dual_window_occupancy`（不预见目标值）**当场拦截**：`报告分母 2500 与证据 2000 不符；报告观测窗概率 0.688 与证据独立复算 0.860000 不符；报告参考窗概率 0.76 与证据独立复算 0.950000 不符`。状态标为 `rejected_revision`。
   - `4. auto_revision_v2`（`antigravity / author`）：后台自动退回作者修订分母为 `2000`、`P₀^on = 0.860`、`P₀^off = 0.950`（零人工复制转述）。
   - `5. independent_re_review`（`codex / reviewer`）：第二轮独立复算通过，`μ_corr = 0.099530`，与报告值偏差 `4.05e-07 ≤ 5.0e-6`。
   - `6. synthesize_delivery`（主对话统一汇总）：输出组会可用结论、KaTeX 公式 `μ_corr = -ln(P₀^on / P₀^off)`、完整自动修正追踪、已核实与未核实缺口边界，以及快捷动作（`查看关联图件与公式`、`保存到科研记录`、`追问：只更新讲稿，图不要动`）。
3. **关键量化指标（实测值）**：
   - `subsession_opened_count`：**`0`**
   - `manual_relay_count`：**`0`**
   - T29 必要人工决定数：**`0`**（T30 支线决策场景下为 **`1`**，且主对话内联卡片与“待我处理”审批中心共享同一 `approval_id`，另一独立支线并行完成不受阻塞）
4. **实窗证据（实测桌面端截取）**：
   - 深色主对话交付：[03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png)
   - 展开分工后的树状/修订分支脉络图：[03b_main_dispatch_tree_dark.png](evidence/round2/03b_main_dispatch_tree_dark.png)
   - 浅色主对话交付：[08_main_dispatch_light.png](evidence/round2/08_main_dispatch_light.png)

---

## 2. 相对 `c1ce2de` 的变更摘要与 Windows 安装包交付

### 核心架构变更

- **多项目硬隔离与主窗口调度内核**：新增 `projects`（置顶/归档/路径重叠检测/只读输入/外发边界）、`sessions` + `session_views`（草稿与视图状态按会话隔离）、`dispatches` + `dispatch_steps`（主窗口自动分工与重启幂等恢复）、`approvals`（三类审批分流 + 乐观并发 `version`）、`research_records` + `record_dependencies`（上游变更影响传播）、`cross_project_refs`（跨项目只读显式授权与撤销）、`inbox_events`。
- **数据目录与安装目录物理分离**：默认用户数据落盘于 `%LOCALAPPDATA%\MIRA\`，并在内部严格区分为 `real/`（默认干净冷启动，零假项目）与 `demo/`（离线合成示例空间），两套 SQLite 数据库互不污染；新增安全备份迁移引擎 `backend/app/services/migration.py`（T23）。
- **纯色经典桌面界面重构（零毛玻璃）**：全量替换为不透明纯色 Surface（深色侧栏 `#101010` / 主区 `#141414` / 卡片 `#1D1D1D` / 金色强调 `#F1BC59` / 薄荷强调 `#6ACEB0`；浅色侧栏 `#F4F4F3` / 主区 `#FFFFFF` / 卡片 `#FAFAF9`）；支持深色 / 浅色 / 跟随系统三态与首帧前主题注入（消除深色启动白闪）；模型与思考强度切换收敛至底部输入框，移除顶栏重复控件；完整保留三栏图件联动审图（白底科研图件深色不反色）。
- **Windows 原生桌面生命周期与打包**：自定义多分辨率 `MIRA.ico`、单实例 Win32 互斥锁与二次启动唤醒前置、`pystray` 系统托盘（有活跃任务或待审批时关闭窗口最小化到托盘，托盘显式退出再清理后端与锁）、原生目录选择对话框、可读诊断错误弹窗。
- **M1 原生协议层（实连未验如实标注）**：新增真实 `stdio` JSON-RPC 2.0 引擎 `backend/app/adapters/stdio_rpc.py`（`shell=False`、环境变量最小化、权限拦截与 CoT 过滤），覆盖 Codex App Server 与 ACP 生命周期，并通过受控 Python 子进程桩 `backend/tests/mock_stdio_agents.py` 实测协议闭环。

### Windows 交付物与隔离验证（T20）

> 注：大型二进制包目录 `release/` 已加入 `.gitignore`，不提交至 Git 仓库，可在本地通过单条命令确定性复现构建。

| 交付物 | 本地产物路径 | 大小 | SHA-256 | 签名状态 |
|---|---|---|---|---|
| 独立可执行程序 | `release/MIRA/MIRA.exe`（含 `_internal/`） | 10,004,892 B | `f1e992da21d7775e42a6f0a9586985360b9ab5ddd98e33c2cdbe466255b52c0f` | 未签名（开源未购证书） |
| 单用户安装包 | `release/MIRA-Setup-0.2.0.exe` | 49,198,931 B | `b1fe05178a7c5a1f5e113d71630f9140e868f7862bcb3ad644e04097b40fe917` | 未签名（首次运行 SmartScreen 提示属预期） |

- **复现构建命令**：
  ```powershell
  cd frontend; npm run build; cd ..
  backend\.venv\Scripts\python.exe scripts\build_windows_release.py
  ```
- **独立隔离验证结果（脱离 `e:\MultiAgent` 与 `.venv`）**：
  1. 执行 `MIRA-Setup-0.2.0.exe --silent --no-register --install-dir E:\MIRA_CleanVerify\Programs\MIRA`，成功释放 `MIRA.exe` 与 `Uninstall-MIRA.exe`。
  2. 将环境变量 `PATH` 裁剪为仅含 `C:\Windows\System32;C:\Windows`（无 Python、无 Node、无 `.venv`），运行 `MIRA.exe --smoke-test --runtime-dir E:\MIRA_CleanVerify\UserData --capture-dir E:\MIRA_CleanVerify\Captures`，**8/8 桌面实窗断言通过，0 JS 报错**，生成 11 张实测截图。
  3. 验证用户数据落盘于 `UserData\real\mira.db` 与 `UserData\demo\mira.db`（与程序目录分离）。
  4. 再次运行安装程序执行覆盖升级，升级前后 `real\mira.db` 的 SHA-256 **完全一致**。
  5. 执行 `--uninstall --silent`，验证 `Programs\MIRA` 已完整移除，而 `UserData\real\mira.db` **100% 保留**。
- **回滚方式**：如新版本异常，直接执行 `Uninstall-MIRA.exe` 卸载程序文件（不删 `%LOCALAPPDATA%\MIRA\`），再安装上一版本或切回基线提交 `c1ce2de` 即可恢复。

---

## 3. 验收矩阵（T01–T33，如实记录状态与缺口）

自动化测试统计：
- Windows 完整测试套件：`pytest -v` → **30/30 通过**（6.00s，含 `test_m0_acceptance.py`、`test_adapter_contracts.py`、`test_desktop_shell.py`、`test_round2_acceptance.py`）
- Linux CI 对等测试集：`pytest -q --ignore=tests/test_desktop_shell.py` → **27/27 通过**（5.69s）
- 独立打包版 `MIRA.exe --smoke-test`（无 Python/Node PATH）：**8/8 通过**，证据见 [desktop_smoke_report.json](evidence/round2/desktop_smoke_report.json)

| 编号 | 验收项 | 结论 | 最短复现 / 证据路径 | 缺口与说明 |
|---|---|---|---|---|
| **T01** | 正常干净冷启动（零假项目）+ 离线示例隔离 + 4 Agent 注册 | **实测通过** | `test_t01_real_workspace_clean_and_isolated_demo_mode`、`R2_01`、[01_clean_cold_start_dark.png](evidence/round2/01_clean_cold_start_dark.png) | 真实冷启动默认 0 项目，切换至 `demo` 后才加载合成项目 |
| **T02** | N2/N1 稳定 `object_id` 跨图联动、B0 清除与行序不变性 | **实测通过** | `test_t02_cross_figure_linkage_and_row_order_invariance`、`R2_05`、[05_results_figure_dark.png](evidence/round2/05_results_figure_dark.png) | 无 |
| **T03** | 重启持久化与 CoT / 原始图像清洗 | **实测通过** | `test_t03_ui_persistence_across_restart_and_scrubbing` | 无 |
| **T04** | 同名换图 / 改表 / 改样本失效与无快照旧版拦截 | **实测通过** | `test_t04_invalidation_scenarios_and_missing_snapshot`、`test_desktop_api_missing_snapshot_guard_and_info` | 无 |
| **T05** | 独立复算拦截“结果碰巧正确”（双分母 2500 / 缺计数 / 零分母） | **实测通过** | `test_t05_recompute_coincidentally_right_and_edge_cases` | 无 |
| **T06** | 连续两轮确认结案与三独立签核轨道 | **实测通过** | `test_t06_two_round_confirmation_and_independent_tracks` | 无 |
| **T07** | 路径穿越 / 符号链接越界 / CSRF / 回环 Host 安全策略 | **实测通过** | `test_t07_sandbox_policy_and_security` | 本机 OS 级强沙箱待真实外部 CLI 接入时实测 |
| **T08** | 取消运行幂等与事件游标断点续传 | **实测通过** | `test_t08_cancel_run_idempotency_and_cursor_resume` | 无 |
| **T09** | 四 Agent 契约回放与会话上下文隔离 | **实测通过** | `test_t09_four_adapters_replay_and_chat_isolation`、`test_adapter_contracts.py` | 离线契约回放，持续标注模拟 |
| **T10** | 旧 `AGENT_SYNC.md` 只读导入与无图像字节脱敏导出 | **实测通过** | `test_t10_legacy_import_readonly_and_sanitized_export` | 无 |
| **T11** | 非本方向合作者 10 分钟真实审图可用性检验 | **未测** | 需真实合作者人工试用 | 诚实保留为“未测”，不可用自动测试替代 |
| **T12** | 多项目同名隔离与单会话视图/草稿持久化 | **实测通过** | `test_t12_multi_project_same_names_and_per_session_views` | 无 |
| **T13** | 后台项目权限挂起、跨项目防错批与全局待处理计数 | **实测通过** | `test_t13_t14_background_approval_and_single_run_cancel` | 无 |
| **T14** | 精准取消单次运行（不影响其他项目与兄弟会话） | **实测通过** | `test_t13_t14_background_approval_and_single_run_cancel` | 无 |
| **T15** | 项目内严格隔离检索 + 跨项目只读显式授权、漂移提示与撤销 | **实测通过** | `test_t15_project_scoped_search_and_cross_project_reference` | 无 |
| **T16** | 物理目录重合/嵌套/联接冲突检测、非 Git 目录支持与归档保护 | **实测通过** | `test_t16_path_conflicts_non_git_and_archive_protection` | 无 |
| **T17** | 真实只读隔离验证（真实外部 Agent 客户端） | **部分通过** | 协议客户端与策略层已实现并通过子进程桩测试（T28） | **功能已实现，实连未验（本机未检测到 `codex`/`agy`/`kimi`/`dsh`）** |
| **T18** | 单 Agent 直接会话绑定项目目录与冲突阻断 | **实测通过** | `test_t18_t19_direct_session_and_three_resume_modes` | 无 |
| **T19** | 三类诚实会话恢复模式（`live_resume` / `history_only` / `manual_handoff`） | **实测通过** | `test_t18_t19_direct_session_and_three_resume_modes` | 外部厂商原生会话重连待安装真实 CLI 后复验 |
| **T20** | 独立 Windows 安装包脱离源码树安装、冷启动、升级与卸载保数据 | **实测通过** | `E:\MIRA_CleanVerify` 隔离验证 + System32-only PATH 跑通 `MIRA.exe --smoke-test` | 商业代码签名证书未购置（已注明） |
| **T21** | Windows 单实例锁、系统托盘驻留与关闭/退出语义 | **部分通过** | `test_single_instance_mutex_blocks_duplicate_launch`（Win32 Mutex 实测通过）；托盘与关闭拦截实现于 `desktop/launcher.py` | 托盘右键交互与关闭最小化实操建议人工点验 |
| **T22** | 可配置系统通知（默认隐藏敏感正文与路径，不抢焦点不代批） | **部分通过** | 设置开关与 `DesktopApi.notify` 已实现并接入 `pystray.notify` | 通知点击唤醒定位需在交互桌面手动点验 |
| **T23** | 旧版 `runtime/` 安全迁移（先备份、中断不损原库、演示与真实分流、幂等） | **实测通过** | `test_t23_legacy_migration_backup_isolation_and_idempotency` | 无 |
| **T24** | 统一审批中心三类分流（执行授权专用路由、双窗并发 `409`、发布不改文件） | **实测通过** | `test_t24_three_approval_categories_and_two_window_conflict`、`R2_04`、[04_inbox_approval_dark.png](evidence/round2/04_inbox_approval_dark.png) | 无 |
| **T25** | 长期项目科研记录与上游改动影响传播（`counts -> occupancy -> note` vs 无关几何） | **实测通过** | `test_t25_research_records_dependency_impact_propagation`、`R2_06`、[06_records_impact_dark.png](evidence/round2/06_records_impact_dark.png) | 无 |
| **T26** | 主界面纯色高对比与无重复控件（移除顶栏重复模型器、隐藏技术 ID、白底科研图不反色） | **实测通过** | `R2_01`、`R2_03`、`R2_05`、`R2_07`，`glassRules === 0` | 无 |
| **T27** | 深浅/跟随系统三态、零毛玻璃、无深色启动白闪与 1366/窄窗适配 | **实测通过** | `R2_01`、`R2_07`、`R2_08`、[11_narrow_960_dark.png](evidence/round2/11_narrow_960_dark.png) | 125%/150% DPI 缩放受限于本机当前 100% DPI，建议高分屏实机目视复核 |
| **T28** | Codex App Server 与 ACP 真实 stdio JSON-RPC 2.0 协议生命周期 | **部分通过** | `test_t28_real_stdio_codex_and_acp_protocol_lifecycles`（通过受控子进程桩实测通过） | **真实外部厂商程序实连未验（本机未安装程序）** |
| **T29** | 主窗口自动分派、错分母拦截、自动修订与统一交付（0 子会话 / 0 转述） | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite`、`R2_03`、[03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png) | 当前使用本地合成证据 + 确定性调度闭环 |
| **T30** | 支线审批在主对话与待我处理同源共享，兄弟支线并行不受阻 | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite` | 无 |
| **T31** | 双 Agent 协作、指定不可用 Agent 诚实阻塞不静默替换、单 Agent 直答 | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite` | 无 |
| **T32** | 重启恢复不重复派单 + 追问“只更新讲稿，图不要动”保持图件原样 | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite` | 无 |
| **T33** | 反对意见与执行失败如实呈现 + 取消后迟到结果返回 `409` 拦截 | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite` | 无 |

---

## 4. 四 Agent 原生能力矩阵（诚实区分各层状态）

> 本机环境变量 `PATH` 中均未检测到 `codex`、`agy`、`kimi`、`pnpm`、`dsh` 外部程序；所有协议逻辑均已通过受控 Python 子进程桩（`mock_stdio_agents.py`）验证，**绝不将回放或桩测试记作真实厂商在线验证**。

| Agent | 传输协议 | 注册与配置 | 协议握手（stdio） | 独立对话与模型/思考强度 | 工具与权限路由 | 本地只读隔离 | 会话恢复模式 | 真实实连状态 |
|---|---|---|---|---|---|---|---|---|
| **Codex** (`codex`) | `codex_app_server_stdio` | 已完成（`gpt-6.3-astra` / `gpt-6.2-astra` / `gpt-6.2-sol`） | 子进程桩实测通过 | 契约已验证，支持自定义模型 | 专用权限接口已接通 | 未实测（待实连） | `live_resume`（协议层支持） | 功能已实现，实连未验（本机未检测到程序） |
| **Neon** (`antigravity`) | `acp_stdio` | 已完成（`gemini-4-neon` / `gemini-4-carbon` / `gemini-4-hydrogen` / `gemini-helium`） | 子进程桩实测通过 | 契约已验证，禁静默降级 | 专用权限接口已接通 | 未实测（待实连） | `manual_handoff` / `live_resume` | 功能已实现，实连未验（本机未检测到程序） |
| **DeepSeek** (`deepseek`) | `acp_stdio` | 已完成（默认未配置，`deepseek-v4-pro` 纯文本 / `deepseek-flash` 多模态，`runtime_cwd` 独立） | 子进程桩实测通过 | 契约已验证（支持 `low/high/max` 与 `flash` 思考开关） | 专用权限接口已接通 | 未实测（待实连） | `history_only` | 未配置且实连未验 |
| **Kimi** (`kimi`) | `acp_stdio` | 已完成（`k3.1-pro` / `k3.2-flash` / `kimi-for-coding` / `k3`，K3 全系原生多模态） | 子进程桩实测通过 | 契约已验证 | 专用权限接口已接通 | 未实测（待实连） | `live_resume` | 功能已实现，实连未验（本机未检测到程序） |
| **Replay** (`replay`) | `local_replay` | 已完成（离线确定性回放） | 本地内嵌 | 始终标注“模拟” | 覆盖 4 场景契约 | 仅作用于合成数据 | `history_only` | 本地模拟（不计作实测在线） |

---

## 5. 独立打包版 `MIRA.exe` 视觉与布局验收证据（零毛玻璃确认）

所有截图均由独立安装到 `E:\MIRA_CleanVerify\Programs\MIRA\MIRA.exe`（System32-only PATH）的正式打包程序实地截取：

- **样式表自动检测**：全站 CSS `backdrop-filter` 规则数 = **`0`**；深色背景 `rgb(20, 20, 20)` (`#141414`)、侧栏 `rgb(16, 16, 16)` (`#101010`)；浅色背景 `rgb(255, 255, 255)` (`#FFFFFF`)、侧栏 `rgb(244, 244, 243)` (`#F4F4F3`)；深色模式下白底科研图件容器保持 `rgb(255, 255, 255)` 不反色。

| 页面 / 状态 | 深色模式实测截图 | 浅色模式实测截图 |
|---|---|---|
| 干净冷启动（零假项目） | [01_clean_cold_start_dark.png](evidence/round2/01_clean_cold_start_dark.png) | — |
| 概览（至多 2 张汇总卡） | [02_overview_dark.png](evidence/round2/02_overview_dark.png) | [07_overview_light.png](evidence/round2/07_overview_light.png) |
| 主对话（T29 汇总 + 内嵌模型器） | [03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png) | [08_main_dispatch_light.png](evidence/round2/08_main_dispatch_light.png) |
| 主对话（树状分工 + 自动纠错修订分支） | [03b_main_dispatch_tree_dark.png](evidence/round2/03b_main_dispatch_tree_dark.png) | — |
| 审批详情（待我处理） | [04_inbox_approval_dark.png](evidence/round2/04_inbox_approval_dark.png) | [09_inbox_approval_light.png](evidence/round2/09_inbox_approval_light.png) |
| 结果审图（三栏联动 + 白底科研图） | [05_results_figure_dark.png](evidence/round2/05_results_figure_dark.png) | [10_results_figure_light.png](evidence/round2/10_results_figure_light.png) |
| 科研记录与依赖影响链（T25） | [06_records_impact_dark.png](evidence/round2/06_records_impact_dark.png) | — |
| 窄窗响应式布局（960×700） | [11_narrow_960_dark.png](evidence/round2/11_narrow_960_dark.png) | — |

---

## 6. 诚实披露的局限与下一轮前置条件

1. **M1 不可宣称完全结项**：虽然真实 `stdio` JSON-RPC 2.0 客户端与能力矩阵已落地并通过子进程桩测试，但在本机实际安装 `codex` / `agy`（及可选 `kimi` / `dsh`）并跑通真实工作目录只读隔离（T17）前，不得声称已完成实连验收。
2. **高 DPI 与人工交互复核**：本机当前显示器为 `100% (96 DPI)`，`125% / 150% DPI`、托盘右键交互退出与系统通知点击唤醒（T21/T22）建议在目标使用机器上做 2 分钟人工目视复核。
3. **非本方向合作者盲测（T11）**：保持 `未测`，留待真实合作者试用并收集反馈。
4. **未签名 Windows 二进制**：开源阶段未采购商业 EV 代码签名证书，分发给他人时需说明 SmartScreen 提示来源并提供 SHA-256 校验值。
