# MIRA · Round 2（v0.2.0）验收报告与 Codex 复审交付包

> 依据：`NEON_HANDOFF.md`（v0.3.1）及 Codex 独立复核意见（基线 `23b1b82` 修订版）  
> 仓库：`https://github.com/OrangeSum425/mira`（分支 `main`）  
> 历史基线：`c1ce2de`（M0 基线，保留于 [M0_ACCEPTANCE_REPORT.md](M0_ACCEPTANCE_REPORT.md)）→ `23b1b82`（Round 2 初版）→ `8f8c8f4`（2026 模型与树状分工）→ 本次修订版  
> 测试环境：`Microsoft Windows 11 家庭版 中文版 10.0.26300` · `96 DPI (100%)` · Edge WebView2 · Python `3.12.9` · Node `v26.14.0`

---

## 0. Codex 独立复核退回项逐条整改对照（相对基线 `23b1b82`）

本轮针对 Codex 复核提出的 5 项严重/中等问题、4 组代码定位（A/B/C/D）及 3 项界面信息分级问题已完成逐条整改，并补充 7 组自动化反例回归测试（`backend/tests/test_codex_review_regressions.py`）与 1 组双项目通知深链测试（`backend/tests/test_desktop_shell.py`）：

### 0.1 真实工作区 vs 离线示例空间对照结果（整改 A · P0）

| 场景 / 输入 | 基线 `23b1b82` 行为 | 本轮修订后实测结果 | 自动化反例测试 |
|---|---|---|---|
| 空白真实项目问“请核对DSNB本底样本的事件数” | 误路由到内置 `counts_v1.json`，返回 `0.09953` 与“独立复算已通过” | 返回 `status="blocked_missing_input"`、`provenance_status="blocked_missing_input"`、`review_status="unverified"`；严禁读取内置示例数据，尝试保存为 `verified` 科研记录返回 `422` | `test_codex_p0_empty_real_projects_never_get_synthetic_results` |
| 真实工作区传入演示专用 `scenario` | 允许执行预设演示脚本 | 服务端返回 `403`（`demo_scenario_forbidden_in_real_workspace`） | `test_codex_p0_empty_real_projects_never_get_synthetic_results` |
| 两个独立真实项目各自持有不同计数表（`counts_a.json` vs `counts_b.json`） | 无差别返回同一合成值 `0.09953` | 严格按各自授权目录内文件独立计算：`0.182322` vs `0.054067`，并携带各自输入文件 `evidence_sha256`；对同一文件换种问法仍指向完全相同的 `evidence_sha256` | `test_codex_p0_real_projects_compute_from_own_inputs_and_track_version` |
| 可用 Agent 数为 `0` | 仍显示 Neon 与 Codex 已协作完成 | 返回 `status="blocked"`、`agents_invoked=[]`、`review_status="unverified"` | `test_codex_p0_zero_and_single_agent_reviewer_independence` |
| 仅有 `codex` 一个可用 Agent | Codex 同时充当作者与审核者且通过 | 仅执行作者初算，状态挂起为 `status="pending_independent_review"`、`independent_review_passed=False`，严禁同 Agent 自审通过 | `test_codex_p0_zero_and_single_agent_reviewer_independence` |
| 真实工作区单人直答 `What is 23 plus 19?`（Codex 未实连） | 返回 `completed` 并复述提问 | 返回 `status="blocked_unavailable"`、`live_response=False` | `test_codex_p1_real_direct_answer_blocks_when_unconnected` |
| 旧版历史派发记录兼容性 | 未区分来源状态 | 数据库新增 `provenance_status` / `execution_status` / `review_status` / `release_status`，既有旧记录自动标注为 `unverified_legacy`（`来源待核实`），保留历史不静默删除或改写 | `backend/app/db.py` 迁移逻辑 |

### 0.2 审批暂缓恢复、裁决后交付与执行回执分离（整改 B · P0）

- **未知选项严格拦截**：向 `/api/inbox/{id}/decisions` 传入不在 `options` 中的非法选项返回 `400`，原审批状态保持 `pending` 不变。
- **暂缓后可查可恢复**：选择 `defer` 后，审批变为 `status="deferred"`、`can_decide=True`，继续出现在“待处理”（`pending` 与 `deferred`）列表中；主任务保持 `awaiting_decision`（而非误标 `running`），独立兄弟支线保持 `completed`。随后针对**同一个 `approval_id`** 再次提交 `split_report`，返回 `200` 并完整记录 `decision_history: ["defer", "split_report"]`。
- **裁决后实际交付 / 补证步骤**：
  - 选择 `split_report` 后触发真实汇总步骤（`step_kind="synthesize"`），写入非空、关联审批与版本的 `final_summary`（含 `ruling_receipt.approval_id`）后才标为 `completed`。
  - 选择 `request_more_evidence` 后主任务标为 `awaiting_evidence`（而非 `completed`），并创建具体跟进步骤（`step_kind="evidence_followup"`, `status="pending_evidence"`）。
- **执行授权与实际执行分离**：调用 `POST /api/runs/{run_id}/permissions/{request_id}` 批准 `allow_once` 时，仅记录 `permission_granted=True, executed=False`（等待执行器回执）；实际执行结果由独立回执接口 `POST /api/runs/{run_id}/permissions/{request_id}/receipt` 写入后才变为 `executed=True`。
- **过期审批只读**：超过 `expires_at` 的审批尝试操作返回 `409`，状态锁定为只读 `expired`（`can_decide=False`）。
- 完整自动化验证：`test_codex_p0_approval_defer_resume_post_ruling_delivery_and_receipt`。

### 0.3 实测遥测统计与外部人工转述诚实披露（整改 C · P1）

- 已移除 `dispatch_engine.py` 和 `MainDispatchView.tsx` 中所有硬编码的 `0` 统计以及正式回复弹窗中的计数宣称。
- 新增数据库事件表 `dispatch_telemetry_events`，按真实发生的 `subsession_opened`、`user_relay_requested`、`human_decision_required`、`human_decision_resolved` 事件实时统计。
- **正向与对照实测（`test_codex_c_real_dispatch_telemetry_control`）**：
  - 正向（主窗口自动完成且未打开子会话）：实测 `subsession_opened_count = 0`。
  - 对照（调用 `POST /api/tasks/{task_id}/sessions` 主动开启一次 `sub_agent` 子会话）：实测计数自动递增为 `subsession_opened_count = 1`。
  - 应用外部人工复制转述系统无法自动观测，字段显式标为 `external_manual_relay_status = "unobserved"`（界面显示为 `应用外手动复制：未测`），仅折叠于技术详情与验收报告中。

### 0.4 官方 Codex App Server JSON-RPC 2.0 对齐、4 阶段本地探测与通知深链（整改 D · P1）

- **协议对齐**：`backend/app/adapters/stdio_rpc.py` 与受控子进程桩 `backend/tests/mock_stdio_agents.py` 已对齐官方 Codex App Server 生命周期：`initialize` → 显式发送 `initialized` 通知（缺失时拒绝 `thread/start`）→ `thread/start` 返回嵌套 `thread.id` 与 `thread/started` 通知 → `turn/start` 发送结构化 `input: [{"type": "text", "text": ...}]` → 异步 `item/commandExecution/requestApproval` 审批回调与 `turn/completed` 事件。见 `test_codex_d_strict_codex_app_server_requires_initialized_notification` 与 `test_t28_real_stdio_codex_and_acp_protocol_lifecycles`。
- **4 阶段本地 CLI 就绪状态区分**：`AgentRegistry.probe_agent()` 显式区分 `path_detected`（当前进程 PATH 可解析）、`desktop_launchable`（打包版独立桌面环境可启动）、`handshake_verified`（协议握手通过）、`real_task_verified`（真实目录只读隔离任务通过）。本机复核时注意：当前普通 Windows PowerShell 进程与 System32-only 打包环境均未在全局 `PATH` 中检测到 `codex`、`agy`、`kimi`、`pnpm`、`dsh`（部分内部客户端二进制仅位于用户目录隐藏子目录，未注册全局 `PATH`），故打包版下真实外部 CLI 仍诚实标注为未实连。
- **可点击通知深链（T22）**：`DesktopApi.notify(title, body, target_json)` 保存结构化目标 `{project_id, task_id, approval_id, view}`，托盘新增“查看最新待处理”入口调用 `window.__miraNavigateTarget(...)` 精确定位回原项目原审批（过期项仅只读），且到达时不抢占前台焦点。已通过 `test_desktop_notification_target_deeplink`（双项目 + 过期项只读）及打包实窗 `R2_09_notification_deeplink` 验证。

### 0.5 界面信息分级与窄窗首屏审图重构（整改 §4 · P1）

- **主对话交付卡片（[03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png)）**：消除重复的完成徽标与完成浮层弹窗；移除“可直接用于组会汇报”等未经范围确认的保证表述；将绿色纠错记录收为默认折叠的 `▸ 查看自动核验与修正记录`；拍平卡片内嵌套边框；技术 ID 与统计移入折叠的 `▸ 技术详情与统计`。
- **结果审图与窄窗 `960×700` 首屏全图可见（[05_results_figure_dark.png](evidence/round2/05_results_figure_dark.png) / [11_narrow_960_dark.png](evidence/round2/11_narrow_960_dark.png)）**：移除多余的第二层左侧图件栏，改为顶部单行选择器（`N1 几何定义 | N2 单管响应 | B0 双窗校正`）；将科研图件紧贴一句核心结论下方展示，把“已核验范围 / 未核实缺口与限制”移至图下；窄窗（`<1100px`）自动收起右侧检查栏并提供“图件备注”抽屉按钮。打包实窗 `R2_08_narrow_window_layout` 断言实测：`946×663` 视口下图件 `imgTop=246`、`imgWidth=551`、`imgVisibleHeight=358`、`imgBottomFitsViewport=true`，完整坐标轴（含横轴 `开角 θ (deg)`）与全部数据点首屏可见。
- **审批详情（[04_inbox_approval_dark.png](evidence/round2/04_inbox_approval_dark.png)）**：将原始 JSON 证据对照折叠为按需展开项 `▸ 查看关联证据与差异对照（原始 JSON）`，首屏突出项目、发起方、具体命令、受影响文件、外发对象、预期副作用与决定按钮。

---

## 1. 离线示例主流程演示记录（T29 · 仅限独立离线示例空间）

> 说明：本节记录**独立离线示例空间（`workspace_mode="demo"`）**下的确定性自动纠错闭环，不代表真实工作区行为；真实工作区遵循第 0.1 节的无输入阻断与项目输入实算规则。

1. **输入目标**：`核算 B0 双窗占有数并校对公式，核对通过后汇总结论`（离线示例项目 `proj-demo-01`）。
2. **后台 6 步树状 DAG（默认折叠，点击“分工流程 (6)”展开树状与修订分支视图）**：
   - `1. inspect_counts`（`codex / reviewer`）：读取 `counts_v1#/example_1`（`N_trig = 2000`，观测窗未过阈 `1720`，参考窗未过阈 `1900`）。
   - `2. author_draft_v1`（`antigravity / author`）：初版草稿引入错分母 `2500`。
   - `3. independent_review_r1`（`codex / reviewer`）：调用独立复算器 `recompute_dual_window_occupancy` 当场拦截分母 `2500 ≠ 2000` 与两窗概率偏差。
   - `4. auto_revision_v2`（`antigravity / author`）：后台自动退回作者修订分母为 `2000`（`P₀^on = 0.860`, `P₀^off = 0.950`）。
   - `5. independent_re_review`（`codex / reviewer`）：第二轮独立复算通过，`μ_corr = 0.099530`（偏差 `4.05e-07 ≤ 5.0e-6`）。
   - `6. synthesize_delivery`：输出点估计结论、KaTeX 公式、默认折叠的纠错记录与边界限制。
3. **应用内实测指标**：`subsession_opened_count = 0`、`manual_relay_requested_count = 0`（对照组打开一次子会话时递增为 `1`），`external_manual_relay_status = "unobserved"`（未测）。
4. **实窗证据**：
   - 深色主对话交付：[03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png)
   - 展开树状分工与修订分支：[03b_main_dispatch_tree_dark.png](evidence/round2/03b_main_dispatch_tree_dark.png)
   - 浅色主对话交付：[08_main_dispatch_light.png](evidence/round2/08_main_dispatch_light.png)

---

## 2. Windows 交付物与脱离源码树隔离验证（T20）

> 大型二进制包目录 `release/` 已加入 `.gitignore`，不提交至 Git 仓库，可在本地通过单条命令确定性复现构建。

| 交付物 | 本地产物路径 | 大小 | SHA-256 | 签名状态 |
|---|---|---|---|---|
| 独立可执行程序 | `release/MIRA/MIRA.exe`（含 `_internal/`） | 10,034,684 B | `cc7fa2016582b20f1fd2d459a3f2023029087ba68b40f686a9c658e38d0275f8` | 未签名（开源未购证书） |
| 单用户安装包 | `release/MIRA-Setup-0.2.0.exe` | 49,231,134 B | `2f76e424c57488539840cbaf11a6e1f850def4407ec32620ed3a5afc5481917e` | 未签名（首次运行 SmartScreen 提示属预期） |

- **复现构建命令**：
  ```powershell
  cd frontend; npm run build; cd ..
  backend\.venv\Scripts\python.exe scripts\build_windows_release.py
  ```
- **独立隔离验证结果（脱离 `e:\MultiAgent` 与 `.venv`，System32-only PATH）**：
  1. `MIRA-Setup-0.2.0.exe --silent --no-register --install-dir E:\MIRA_CleanVerify\Programs\MIRA` 成功释放 `MIRA.exe` 与 `Uninstall-MIRA.exe`。
  2. 在 `PATH=C:\Windows\System32;C:\Windows`（无 Python、无 Node、无 `.venv`）下运行 `MIRA.exe --smoke-test`，**10/10 桌面实窗断言通过，0 JS 报错**，证据归档于 [desktop_smoke_report.json](evidence/round2/desktop_smoke_report.json)。
  3. 验证数据落盘于 `UserData\real\mira.db` 与 `UserData\demo\mira.db`（与安装目录物理分离）。
  4. 覆盖升级前后 `UserData\real\mira.db` 的 SHA-256 **完全一致**（`UPGRADE_PRESERVED=True`）。
  5. 执行 `Uninstall-MIRA.exe --uninstall --silent --no-register`，验证 `MIRA.exe` 与 `Programs\MIRA` 安装目录**完整清除**（`PROG_REMOVED=True, DIR_REMOVED=True`），同时 `UserData\real\mira.db` **100% 保留**（`DATA_KEPT=True`）。

---

## 3. 自动化测试与验收矩阵（T01–T33 + Codex 反例回归）

自动化测试统计：
- Windows 完整后端测试套件：`pytest -v` → **38/38 通过**（含 7 组 Codex 复核反例回归与双项目通知深链测试）
- Linux CI 对等测试集：`pytest -q --ignore=tests/test_desktop_shell.py` → **34/34 通过**
- 独立打包版 `MIRA.exe --smoke-test`（System32-only PATH）：**10/10 通过**（见 [desktop_smoke_report.json](evidence/round2/desktop_smoke_report.json)）

| 编号 | 验收项 | 结论 | 最短复现 / 证据路径 | 缺口与说明 |
|---|---|---|---|---|
| **C-P0** | Codex 反例集：空项目禁假结论 / 项目独立输入计算 / 0 与 1 Agent 独立审核 / 暂缓恢复与裁决交付 / 执行回执分离 | **实测通过** | `backend/tests/test_codex_review_regressions.py`（7/7 通过） | 真实外部模型实连仍需本机安装配置真实 CLI |
| **T01** | 干净冷启动（零假项目）+ 离线示例硬隔离 + 4 Agent 注册 | **实测通过** | `test_t01_real_workspace_clean_and_isolated_demo_mode`、`R2_01`、[01_clean_cold_start_dark.png](evidence/round2/01_clean_cold_start_dark.png) | 真实冷启动默认 0 项目 |
| **T02** | N2/N1 稳定 `object_id` 跨图联动、B0 清除与行序不变性 | **实测通过** | `test_t02_cross_figure_linkage_and_row_order_invariance`、`R2_05`、[05_results_figure_dark.png](evidence/round2/05_results_figure_dark.png) | 无 |
| **T03** | 重启持久化与 CoT / 原始图像清洗 | **实测通过** | `test_t03_ui_persistence_across_restart_and_scrubbing` | 无 |
| **T04** | 同名换图 / 改表 / 改样本失效与无快照旧版拦截 | **实测通过** | `test_t04_invalidation_scenarios_and_missing_snapshot`、`test_desktop_api_missing_snapshot_guard_and_info` | 无 |
| **T05** | 独立复算拦截“结果碰巧正确”（双分母 2500 / 缺计数 / 零分母） | **实测通过** | `test_t05_recompute_coincidentally_right_and_edge_cases` | 无 |
| **T06** | 连续两轮确认结案与三独立签核轨道 | **实测通过** | `test_t06_two_round_confirmation_and_independent_tracks` | 无 |
| **T07** | 路径穿越 / 符号链接越界 / CSRF / 回环 Host 安全策略 | **实测通过** | `test_t07_sandbox_policy_and_security` | 本机 OS 级强沙箱待真实外部 CLI 接入时实测 |
| **T08** | 取消运行幂等与事件游标断点续传 | **实测通过** | `test_t08_cancel_run_idempotency_and_cursor_resume` | 无 |
| **T09** | 四 Agent 契约回放与会话上下文隔离 | **实测通过** | `test_t09_four_adapters_replay_and_chat_isolation`、`test_adapter_contracts.py` | 离线契约回放，持续标注模拟 |
| **T10** | 旧 `AGENT_SYNC.md` 只读导入与无图像字节脱敏导出 | **实测通过** | `test_t10_legacy_import_readonly_and_sanitized_export` | 无 |
| **T11** | 非本方向合作者 10 分钟真实审图可用性检验 | **未测** | 需真实合作者人工试用 | 诚实保留为“未测” |
| **T12** | 多项目同名隔离与单会话视图/草稿持久化 | **实测通过** | `test_t12_multi_project_same_names_and_per_session_views` | 无 |
| **T13** | 后台项目权限挂起、跨项目防错批与全局待处理计数 | **实测通过** | `test_t13_t14_background_approval_and_single_run_cancel` | 无 |
| **T14** | 精准取消单次运行（不影响其他项目与兄弟会话） | **实测通过** | `test_t13_t14_background_approval_and_single_run_cancel` | 无 |
| **T15** | 项目内严格隔离检索 + 跨项目只读显式授权、漂移提示与撤销 | **实测通过** | `test_t15_project_scoped_search_and_cross_project_reference` | 无 |
| **T16** | 物理目录重合/嵌套/联接冲突检测、非 Git 目录支持与归档保护 | **实测通过** | `test_t16_path_conflicts_non_git_and_archive_protection` | 无 |
| **T17** | 真实只读隔离验证（真实外部 Agent 客户端） | **部分通过** | 协议客户端与策略层已实现并通过严格子进程桩测试（T28） | **真实外部 CLI 实连未验（普通用户与打包环境 PATH 均未检测到程序）** |
| **T18** | 单 Agent 直接会话绑定项目目录与冲突阻断 | **实测通过** | `test_t18_t19_direct_session_and_three_resume_modes` | 无 |
| **T19** | 三类诚实会话恢复模式（`live_resume` / `history_only` / `manual_handoff`） | **实测通过** | `test_t18_t19_direct_session_and_three_resume_modes` | 外部厂商原生会话重连待安装真实 CLI 后复验 |
| **T20** | 独立 Windows 安装包脱离源码树安装、冷启动、升级与卸载清程序保数据 | **实测通过** | `E:\MIRA_CleanVerify` 隔离验证 + System32-only PATH 跑通 `MIRA.exe --smoke-test`（10/10） | 商业代码签名证书未购置（已注明） |
| **T21** | Windows 单实例锁、系统托盘驻留与关闭/退出语义 | **部分通过** | `test_single_instance_mutex_blocks_duplicate_launch`（Win32 Mutex 实测通过）；托盘与关闭拦截实现于 `desktop/launcher.py` | 托盘右键交互与关闭最小化建议人工点验 |
| **T22** | 可配置系统通知与双项目深链回跳（过期项只读、不抢焦点） | **部分通过** | `test_desktop_notification_target_deeplink`、`R2_09_notification_deeplink` | 操作系统托盘弹窗点击建议交互桌面人工复核 |
| **T23** | 旧版 `runtime/` 安全迁移（先备份、中断不损原库、演示与真实分流、幂等） | **实测通过** | `test_t23_legacy_migration_backup_isolation_and_idempotency` | 无 |
| **T24** | 统一审批中心三类分流（执行授权专用路由 + 独立回执、双窗并发 `409`、暂缓恢复） | **实测通过** | `test_t24_three_approval_categories_and_two_window_conflict`、`test_codex_p0_approval_defer_resume_post_ruling_delivery_and_receipt`、`R2_04`、[04_inbox_approval_dark.png](evidence/round2/04_inbox_approval_dark.png) | 无 |
| **T25** | 长期项目科研记录与上游改动影响传播（`counts -> occupancy -> note` vs 无关几何） | **实测通过** | `test_t25_research_records_dependency_impact_propagation`、`R2_06`、[06_records_impact_dark.png](evidence/round2/06_records_impact_dark.png) | 无 |
| **T26** | 主界面纯色高对比、信息分级收敛、无重复控件与白底科研图不反色 | **实测通过** | `R2_01`、`R2_03`、`R2_04`、`R2_05`、`R2_07`，`glassRules === 0` | 无 |
| **T27** | 深浅/跟随系统三态、零毛玻璃、无深色启动白闪与窄窗 `960×700` 首屏全图可见 | **实测通过** | `R2_01`、`R2_07`、`R2_08`（`imgBottomFitsViewport: true`）、[11_narrow_960_dark.png](evidence/round2/11_narrow_960_dark.png) | 125%/150% DPI 缩放受限于本机当前 100% DPI，建议高分屏目视复核 |
| **T28** | 官方 Codex App Server（含 `initialized` 通知与嵌套 `thread.id`）及 ACP stdio 协议生命周期 | **部分通过** | `test_t28_real_stdio_codex_and_acp_protocol_lifecycles`、`test_codex_d_strict_codex_app_server_requires_initialized_notification` | **真实外部厂商程序实连未验** |
| **T29** | 离线示例主窗口自动分派、错分母拦截、自动修订与统一交付 + 实测遥测对照 | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite`、`test_codex_c_real_dispatch_telemetry_control`、`R2_03` | 真实工作区按实际项目输入与实连 Agent 运行，绝不借用演示数据 |
| **T30** | 支线审批在主对话与待我处理同源共享，涵盖同意 / 暂缓恢复 / 退回补证 / 取消 / 过期 | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite`、`test_codex_p0_approval_defer_resume_post_ruling_delivery_and_receipt` | 无 |
| **T31** | 双 Agent 独立审核、0/1 Agent 禁自审通过、指定不可用 Agent 诚实阻断、未实连直答阻断 | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite`、`test_codex_p0_zero_and_single_agent_reviewer_independence`、`test_codex_p1_real_direct_answer_blocks_when_unconnected` | 无 |
| **T32** | 重启恢复不重复派单 + 追问“只更新讲稿，图不要动”保持图件原样 | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite` | 无 |
| **T33** | 反对意见与执行失败如实呈现 + 取消后迟到结果返回 `409` 拦截 | **实测通过** | `test_t29_to_t33_main_window_dispatch_suite` | 无 |

---

## 4. 四 Agent 原生能力与 4 阶段实连状态矩阵

> 4 阶段就绪区分：`path_detected`（当前进程 PATH 解析） / `desktop_launchable`（打包桌面可启动） / `handshake_verified`（协议握手通过） / `real_task_verified`（真实目录只读隔离任务通过）。所有子进程桩测试均不计入真实实连。

| Agent | 传输协议 | 预置模型（2026-12） | 严格协议桩 | `path_detected`（常规 Shell） | `desktop_launchable`（打包版） | `handshake_verified` | `real_task_verified` |
|---|---|---|---|---|---|---|---|
| **Codex** (`codex`) | `codex_app_server_stdio` | `gpt-6.3-astra` / `gpt-6.2-astra` / `gpt-6.2-sol` | 通过（含 `initialized` 与嵌套 `thread.id`） | 否（未注册全局 PATH） | 否 | 未验 | 未验 |
| **Neon** (`antigravity`) | `acp_stdio` | `gemini-4-neon` / `gemini-4-carbon` / `gemini-4-hydrogen` / `gemini-helium` | 通过 | 否 | 否 | 未验 | 未验 |
| **DeepSeek** (`deepseek`) | `acp_stdio` | `deepseek-v4-pro`（纯文本）/ `deepseek-flash`（多模态） | 通过 | 否（默认未配置） | 否 | 未验 | 未验 |
| **Kimi** (`kimi`) | `acp_stdio` | `k3.1-pro` / `k3.2-flash` / `kimi-for-coding` / `k3` | 通过 | 否 | 否 | 未验 | 未验 |
| **Replay** (`replay`) | `local_replay` | 确定性契约回放 | 本地内嵌 | — | 本地内嵌（始终标注模拟） | 不计入实连 | 不计入实连 |

---

## 5. 独立打包版 `MIRA.exe` 实测截图清单（全部由 System32-only PATH 打包版重新截取）

| 页面 / 状态 | 深色模式实测截图 | 浅色模式实测截图 |
|---|---|---|
| 干净冷启动（零假项目） | [01_clean_cold_start_dark.png](evidence/round2/01_clean_cold_start_dark.png) | — |
| 概览（至多 2 张汇总卡） | [02_overview_dark.png](evidence/round2/02_overview_dark.png) | [07_overview_light.png](evidence/round2/07_overview_light.png) |
| 主对话（信息分级收敛 + 折叠纠错记录） | [03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png) | [08_main_dispatch_light.png](evidence/round2/08_main_dispatch_light.png) |
| 主对话（树状分工 + 自动纠错修订分支） | [03b_main_dispatch_tree_dark.png](evidence/round2/03b_main_dispatch_tree_dark.png) | — |
| 审批详情（原始 JSON 默认折叠） | [04_inbox_approval_dark.png](evidence/round2/04_inbox_approval_dark.png) | [09_inbox_approval_light.png](evidence/round2/09_inbox_approval_light.png) |
| 结果审图（顶部选择器 + 结论下首屏全图） | [05_results_figure_dark.png](evidence/round2/05_results_figure_dark.png) | [10_results_figure_light.png](evidence/round2/10_results_figure_light.png) |
| 科研记录与依赖影响链（T25） | [06_records_impact_dark.png](evidence/round2/06_records_impact_dark.png) | — |
| 窄窗审图（960×700 首屏完整坐标轴与数据点） | [11_narrow_960_dark.png](evidence/round2/11_narrow_960_dark.png) | — |

---

## 6. 诚实披露的残余局限与下一阶段前置条件

1. **真实外部 CLI 实连（M1 / T17）仍未结项**：虽然协议层已严格对齐官方 Codex App Server JSON-RPC 2.0 规范并实现 4 阶段探测，但普通 Windows 用户与打包环境 `PATH` 下尚未安装/暴露可执行的 `codex` / `agy` / `kimi` / `dsh`，因此在真实外部客户端跑通握手与只读目录隔离前，不宣称完成实连验收。
2. **高 DPI 与交互桌面人工复核**：本机显示器为 `100% (96 DPI)`，`125%/150% DPI`、系统托盘右键退出与真实 Windows 通知弹窗点击唤醒（T21/T22）建议在目标使用机器上人工复核。
3. **非本方向合作者盲测（T11）**：保持 `未测`。
4. **开源未签名安装包**：未采购商业 EV 代码签名证书，首次运行可能触发 SmartScreen 提示，需对照上方 SHA-256 校验。
