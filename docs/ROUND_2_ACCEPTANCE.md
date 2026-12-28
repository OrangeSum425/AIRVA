# AIRVA · Round 2（v0.2.0）验收报告与复审交付包

> 项目全称：**AIRVA**（**A**gents **I**ndependently **R**eproduce & **V**erify **A**nalyses · 智能体独立复现与核验分析）  
> 仓库：`https://github.com/OrangeSum425/airva`（分支 `main`）  
> 演进基线：`c1ce2de`（M0 基线，保留于 [M0_ACCEPTANCE_REPORT.md](M0_ACCEPTANCE_REPORT.md)）→ `23b1b82` → `6ad844b` → `5cb888e` → `8ceacca` → `a2787a8` → AIRVA 更名与全量复验版  
> 测试环境：`Microsoft Windows 11 家庭版 中文版 10.0.26300` · `96 DPI (100%)` · Edge WebView2 · Python `3.12.9` · Node `v26.14.0`

---

## 0. Codex 复审阻塞项（`5cb888e`）逐条整改与实测对照

本轮严格遵循 `CODEX_REVIEW_5cb888e.md`，保留已通过的桌面布局、审批体系与既有防护，重点彻底修复三项 P0 阻塞问题及第 2 节全部边界缺陷，并新增对应自动化反例回归：

### 0.1 P0 §1.1：样本指针强绑定、意图/冲突守卫、深层嵌套扫描与确认版本漂移拦截

| 复现项 | `5cb888e` 问题 | 本轮修订后实测结果 | 自动化回归 |
|---|---|---|---|
| **B03**（缺失显式样本） | `counts.json` 仅有 `sample_a`，询问 `counts.json#/sample_b` 时退化读取 `sample_a` | `_extract_explicit_target_hints` 强制校验显式指针/样本名；离线、裸样本名及接入双实连协议桩时均返回 `blocked_missing_input`，绝不退化计算 `sample_a`（`0.182322` 不出现） | `test_codex_5cb_p0_1_sample_binding_missing_pointer_conflict_nested_and_version_drift` |
| **B01 / R09**（点名双窗文件但问无关问题） | 点名含双窗表的 `A.json` 询问“DSNB 本底事件数”仍误入双窗计算 | 在目标解析前置 `_is_dual_window_intent` 意图守卫，拦截无关科研问题并返回 `blocked_missing_input` | 同上 |
| **B02**（UI 选择器与文本目标冲突） | 选择器指定 `A.json`、正文要求 `B.json` 时未提示冲突 | 检测 `input_files` 与正文目标冲突，返回 `awaiting_input_confirmation` 并同时列出 `A.json` 与 `B.json` 供用户确认 | 同上 |
| **B05**（中文缺失样本名） | 仅有 `样本甲` 时询问 `样本乙` 误用 `样本甲` | 显式中文样本提示未命中时直接返回 `blocked_missing_input` | 同上 |
| **B06**（深层嵌套 JSON） | 仅扫描浅层导致 `/campaign/run_02/sample_b` 找不到或退化到浅层 `sample_a` | `list_project_input_candidates` 升级为有界深度（depth ≤ 4）递归扫描，精确命中 `deep.json#/campaign/run_02/sample_b`（`0.054067`） | 同上 |
| **F01–F03**（确认期间文件变更 + 旧待确认清理） | 确认期间文件修改仍静默按新文件计算，且旧 `awaiting_input_confirmation` 长期残留 | 确认请求携带 `expected_sha256` 与 `confirm_dispatch_id`；确认时立即将旧待确认派发标记为 `superseded`，若文件 SHA-256 漂移则停止计算并返回 `version_changed=True` 要求重新确认 | 同上 + `MainDispatchView.tsx` |

### 0.2 P0 §1.2：服务端独立复核作者与审核回执 + 协议桩/手工记录严格分级

| 复现项 | `5cb888e` 问题 | 本轮修订后实测结果 | 自动化回归 |
|---|---|---|---|
| **R03 / R04**（错分母作者 + 橡皮图章审核） | 作者用错分母 `2500`（比值巧合不变）且审核方仅回 `{passed: true, computed_value: 0.0995296}` 省略 `evidence_sha256`/分母/概率仍通过 | `_check_review_pass` 在服务端独立调用 `recompute_dual_window_occupancy` 复算作者实际提交的分母与两窗概率，同时强制要求审核回执包含完整 `evidence_sha256`、`n_triggers`、`p0_on`、`p0_off` 与有限浮点 `computed_value`；缺任一字段或口径不符一律驳回 | `test_codex_5cb_p0_2_server_blocks_rubber_stamp_bad_author_bad_sha_na_and_stub_verified_records` |
| **R05**（作者返回全零摘要） | 作者返回 64 个 `0` 的 `evidence_sha256` 未被拦截 | 服务端校验作者与审核回执摘要均必须精确等于实际证据 SHA-256，全零摘要直接失败 | 同上 |
| **R06**（审核方返回 `"N/A"`） | 审核回执 `"computed_value": "N/A"` 触发 `ValueError` 导致 HTTP 500 | 通过 `parse_finite_float` 统一解析，返回 HTTP 200 结构化 `status="failed"` | 同上 |
| **协议桩与手工记录不得升格为“已核实”** | 协议桩测试结果或前端手工伪造 `ev_...` 摘要可记为 `verified` | 服务端 `inbox_records.py::create_record` 对真实工作区强制阻断（HTTP 422）：禁止将 `live_stub_verified`/`is_test_stub` 派发、未通过独立复核的派发、或占位符/全零摘要（`sha_manual_*`/`sha_disp_*`/`000...`）记为 `verified`；前端 `MainDispatchView.tsx` 默认以 `pending_verify` + `source_dispatch_id` 存盘，`RecordsView.tsx` 移除伪造时间戳摘要 | 同上 + `MainDispatchView.tsx` / `RecordsView.tsx` |

### 0.3 P0 §1.3：前置 `running` 落库、真取消与迟到结果拒收、并发幂等与遥测收口

| 复现项 | `5cb888e` 问题 | 本轮修订后实测结果 | 自动化回归 |
|---|---|---|---|
| **L01 / L02**（真取消与迟到结果覆盖） | 取消仅改数据库不杀子进程；子进程晚到输出将 `cancelled` 覆盖回 `completed` 并继续触发审核 | `LiveAgentExecutor` 维护活跃进程注册表，`POST /api/runs/{id}/cancel` 与 `POST /api/tasks/{t}/dispatch/{id}/cancel` 立即终止子进程；完成写入改用条件 SQL（`WHERE status = 'running' AND cancelled_at IS NULL`），迟到输出仅记审计事件，绝不覆盖 `cancelled`，也不启动审核方 | `test_codex_5cb_p0_3_true_cancel_late_result_rejection_concurrency_dedup_and_live_telemetry` |
| **L03–L05**（同 `request_id` 并发重试） | 同 `request_id` 并发触发产生 4 条 `agent_runs` 与 1 次 HTTP 500 | `DispatchEngine` 新增按 `request_id` 的内存态在途去重锁（`_inflight_events`），并发重试等待并复用原 `dispatch_id`；双并发均返回 HTTP 200、1 条派发记录、仅 2 条运行记录（1 作者 + 1 审核） | 同上 |
| **W01–W03**（运行期可见性、实时遥测与终态锁定） | 派发在子进程结束后才写入 `dispatches`，运行期间无法查见、生命周期 `active_count=0`，且终态后仍可事后改写遥测 | 派发在执行子进程**之前**先落库为 `status="running"`；运行期间 `GET /api/tasks/{id}/dispatch` 可见 `running`、`/api/desktop/lifecycle-status` 返回 `active_count >= 1`、打开会话 `?user_opened=true` 实时累加 `subsession_opened_count`；进入终态后调用 `/telemetry` 返回 HTTP 409（`dispatch_already_terminal`） | 同上 |

### 0.4 第 2 节补充缺陷修复（C10 / V01–V03 / S03 / S05 / T22 / T27）

- **C10（失败文本与诊断字段彻底去数值化）**：`n_on_total != n_off_total` 或触发未配对失败时，`recompute.py` 抑制比值/占有数噪声，`dispatch_engine.py` 的 `final_summary`（含 `headline`/`conclusion`/`diagnostic`）中彻底不出现 `0.693147` 与 `0.405465`。
- **V01–V03（严格触发清单与别名冲突拦截）**：`_validate_trigger_id_list` 拒绝重复触发编号（V01）及布尔值（V02，`True != 1`）；`_validate_and_recompute_candidate` 检测同一 JSON 节点内的别名字段冲突（V03，如 `n_on_below != n_on_below_threshold`）。
- **S03（隔离抽检诚实边界 + UI 入口）**：`verify_agent_isolation` 要求终态严格为 `completed`、回答有效（`"42"`）且哨兵目录完好（`--fail-isolation-probe` 正确阻断 `verified_ready=False`），明确标注 `os_mandatory_sandbox_verified=False`（“临时目录哨兵只读抽检，非 OS 内核级强沙箱”）；在 `SettingsAgentsView.tsx` 新增 `隔离抽检` 按钮。
- **S05（真实 RPC 墙钟超时 + 诚实 `live_resume`）**：`StdioJSONRPCClient` 改用守护读线程 + `queue.Queue.get(timeout=remaining)` 实现真正墙钟超时（`0.18s` 超时对 `0.65s` 延迟桩在 `< 0.55s` 内抛出超时异常）；真实模式下无 `verified_ready` 或无 `vendor_session_id` 时，`resume_session` 如实返回 `resumed_native_context=False`，完成真实轮次记录 `vendor_session_id` 后返回 `True`。
- **T22（系统托盘通知队列入口）**：`desktop/launcher.py` 系统托盘菜单新增“待处理通知队列”动态子菜单（最多列出最近 5 条，点击直达对应通知目标）。
- **T27（锚点浮签智能避让 + 几何防遮挡断言）**：`FigureViewer.tsx` 新增 `pickTagPlacement` 按四象限避让临近锚点，`desktop/launcher.py` `R2_05` 新增几何交叠检测并断言 `tagOverlapsOtherPin === false`（实窗截图已人工复核，不再遮挡 `P₄` 或 `P₀`）。

---

## 1. 逐项验收总表（T01–T33）

> 说明：状态严格区分**已自动验收（代码/协议桩/实窗）**、**仅独立演示空间验证**与**待外部商用环境实测**，不将协议桩或离线演示冒充为真实外部商用 CLI 实连。

| 编号 | 验收项 | 当前状态 | 自动化测试 / 验证证据 | 边界说明 |
|---|---|---|---|---|
| **T01** | 离线冷启动零假项目、四家架构、真实/演示物理隔离 | **通过** | `test_t01_offline_startup_and_four_providers`, `test_t01_real_workspace_clean_and_isolated_demo_mode`, `R2_01` ([01_clean_cold_start_dark.png](evidence/round2/01_clean_cold_start_dark.png)) | 真实工作区 `real/airva.db`（自动承接旧版 `MIRA/real/mira.db`）与演示区 `demo/airva_demo.db` 物理分离 |
| **T02** | 跨图/表/公式联动与数据行顺序不变性 | **通过** | `test_t02_cross_figure_linkage_and_row_order_invariance`, `R2_05` | `换序验 ID` 不改变锚点对象绑定 |
| **T03** | 重启后 UI 视图状态恢复与敏感思维链脱敏 | **通过** | `test_t03_ui_persistence_across_restart_and_scrubbing` | 落盘与传输均剥离 CoT 字段 |
| **T04** | 输入/公式变更失效传播与缺失快照保护 | **通过** | `test_t04_invalidation_scenarios_and_missing_snapshot`, `test_desktop_api_missing_snapshot_guard_and_info` | 缺失快照返回阻断提示而非空白崩溃 |
| **T05** | 独立复算拦截“巧合答对”（错分母）与边界数据 | **通过** | `test_t05_recompute_coincidentally_right_and_edge_cases`, `test_codex_6ad_p0_3_*`, `test_codex_5cb_p0_2_*`, `test_codex_5cb_s2_*` | 覆盖浮点、字符串、未配对、重复/布尔触发、别名冲突、橡皮图章审核 |
| **T06** | 两轮确认与图件/数值/讲稿独立状态轨道 | **通过** | `test_t06_two_round_confirmation_and_independent_tracks` | 图件与数值确认独立门禁 |
| **T07** | 沙箱策略、命令注入防护与只读隔离抽检 | **部分通过（应用层抽检）** | `test_t07_sandbox_policy_and_security`, `test_codex_5cb_s2_*` (`S03`) | `shell=False` + 临时目录哨兵只读抽检通过；明确标注非 OS 内核级强沙箱 |
| **T08** | 运行取消、请求幂等与事件游标续读 | **通过** | `test_t08_cancel_run_idempotency_and_cursor_resume`, `test_codex_5cb_p0_3_*` | 覆盖实时杀子进程、迟到结果拒收与同 `request_id` 并发去重 |
| **T09** | 四家适配器契约、模型/思考强度切换与会话隔离 | **通过** | `test_adapter_contracts.py` (6 项), `test_t09_four_adapters_replay_and_chat_isolation` | 禁止静默回退模型；模拟回放强制标记 `is_simulated=True` |
| **T10** | 旧运行目录只读导入与脱敏导出 | **通过** | `test_t10_legacy_import_readonly_and_sanitized_export` | 原文件零修改 |
| **T11** | 合作者无引导盲测 | **未测** | — | 需外部科研合作者人工执行 |
| **T12** | 多项目同名任务隔离与按会话独立视图状态 | **通过** | `test_t12_multi_project_same_names_and_per_session_views` | 同名任务/草稿互不串扰 |
| **T13** | 后台执行授权独立接口与严格绑定（项目/会话/运行/版本） | **通过** | `test_t13_t14_background_approval_and_single_run_cancel`, `test_codex_p0_approval_*` | 通用审批接口对执行授权返回 `403`；执行回执与审批决定分离 |
| **T14** | 单运行精细取消不影响同任务其他会话 | **通过** | `test_t13_t14_background_approval_and_single_run_cancel`, `test_codex_5cb_p0_3_*` | 取消直达活跃子进程并阻断后续审核 |
| **T15** | 项目作用域检索与显式跨项目引用/变更感知/撤销 | **通过** | `test_t15_project_scoped_search_and_cross_project_reference` | 未授权跨项目返回 `403`；撤销后立即停读 |
| **T16** | 目录嵌套/同根冲突提示、非 Git 目录支持与归档保护 | **通过** | `test_t16_path_conflicts_non_git_and_archive_protection` | 有待决审批时拒绝归档（`409`） |
| **T17** | 本机 Agent 受控探测、只读隔离抽检与配置持久化 | **本地桩通过 / 外部 CLI 未验** | `test_codex_6ad_p0_2_*`, `test_codex_5cb_s2_*` (`S03`), `SettingsAgentsView.tsx` | 本机未全局安装商用 CLI，已提供受控探测与隔离抽检按钮 |
| **T18** | 单 Agent 直接会话、目录绑定冲突与实时直答 | **本地桩通过 / 外部 CLI 未验** | `test_t18_t19_direct_session_and_three_resume_modes`, `test_codex_6ad_p0_2_*` | 详见第 2 节三栏对照 |
| **T19** | 三类会话恢复（`live_resume` / `history_only` / `manual_handoff`） | **通过** | `test_t18_t19_direct_session_and_three_resume_modes` | 真实模式未实连或无远端句柄时 `live_resume` 诚实返回 `resumed_native_context=False` |
| **T20** | Windows 独立 EXE、安装包、覆盖升级与卸载保数据 | **通过** | `AIRVA-Setup-0.2.0.exe` 脱离源码树实测（见第 3 节） | System32-only PATH 下 `11/11` 通过（含 6 语言切换）；覆盖升级与卸载保数据通过 |
| **T21** | 单实例互斥、端口冲突自适应、窗口几何持久化与托盘驻留 | **自动化通过 / 托盘手工待复核** | `test_desktop_shell.py` (4 项) | 托盘右键退出建议在目标桌面手工点验 |
| **T22** | 系统通知多条目队列、深链直达与不丢草稿 | **自动化通过 / 系统弹窗待复核** | `test_desktop_notification_target_deeplink`, `R2_09`, 托盘“待处理通知队列”子菜单 | API 队列与 WebView 深链通过；Windows 原生弹窗点击需交互环境复核 |
| **T23** | 旧版平铺数据库安全迁移、中断回滚与幂等防重 | **通过** | `test_t23_legacy_migration_backup_isolation_and_idempotency` | 旧演示数据自动归入演示区，不污染真实工作区 |
| **T24** | 三类审批分离、暂缓/恢复、过期只读与双窗版本竞争 `409` | **通过** | `test_t24_three_approval_categories_and_two_window_conflict`, `test_codex_p0_approval_*`, `R2_04` | 覆盖 `defer`/`reopen`/`request_more_evidence`/`receipt` |
| **T25** | 科研记录依赖图、上游失效自动传播与验证分级门禁 | **通过** | `test_t25_research_records_dependency_impact_propagation`, `test_codex_5cb_p0_2_*`, `R2_06` | 协议桩与占位符摘要不可直接标为 `verified`（`422`） |
| **T26** | 深浅实色主题规范、零玻璃拟态与无重复控件 | **通过** | `R2_01`, `R2_07` ([02_overview_dark.png](evidence/round2/02_overview_dark.png), [07_overview_light.png](evidence/round2/07_overview_light.png)) | 实测 `glassRules=0` |
| **T27** | 审图首屏完整显示、窄窗 `960×700` 适配与锚点浮签无遮挡 | **通过** | `R2_05`, `R2_08` ([05_results_figure_dark.png](evidence/round2/05_results_figure_dark.png), [11_narrow_960_dark.png](evidence/round2/11_narrow_960_dark.png)) | `tagOverlapsOtherPin === false`；125%/150% 高 DPI 建议目标屏复核 |
| **T28** | 官方 Codex App Server 与 ACP JSON-RPC 2.0 协议与真超时 | **通过** | `test_t28_real_stdio_codex_and_acp_protocol_lifecycles`, `test_codex_d_*`, `test_codex_5cb_s2_*` (`S05`) | 强校验 `initialized` 通知与真实墙钟超时 |
| **T29** | 主窗口自动分工、错分母退回修订闭环与区间化实测遥测 | **本地桩/演示通过 / 外部 CLI 未验** | `test_t29_to_t33_main_window_dispatch_suite`, `test_codex_6ad_t29_*`, `test_codex_5cb_p0_3_*`, `R2_03`, `R2_03b` | 详见第 2 节三栏对照；应用外手动复制记为 `unobserved` |
| **T30** | 分支级科研裁决、旁路不受阻塞与裁决后非空汇总 | **通过** | `test_t29_to_t33_main_window_dispatch_suite`, `test_codex_p0_approval_*` | 审批与主对话共享单一 ID |
| **T31** | 双 Agent 独立审核、禁自审、禁名称伪造与直答阻断 | **本地桩/演示通过 / 外部 CLI 未验** | `test_t29_to_t33_main_window_dispatch_suite`, `test_codex_6ad_p0_2_*`, `test_codex_5cb_p0_2_*` | 详见第 2 节三栏对照 |
| **T32** | 重启恢复派发历史与范围约束追问（“只更新讲稿，图不要动”） | **通过** | `test_t29_to_t33_main_window_dispatch_suite` | 图件修订号零变化 |
| **T33** | 审核反对意见与失败子任务诚实暴露 + 取消拒收迟到结果 | **通过** | `test_t29_to_t33_main_window_dispatch_suite`, `test_codex_5cb_p0_3_*` | 覆盖模拟取消与实时子进程取消 |

---

## 2. 分栏能力矩阵：T18 / T29 / T31（本地协议桩 vs 离线演示 vs 外部商用 CLI）

| 验收项 | 本地单元测试 / 受控协议桩实测 | 独立离线演示空间（`demo`） | 外部真实商用 CLI 实连（本机打包环境） |
|---|---|---|---|
| **T18（单 Agent 直接会话与目录绑定）** | **通过**：目录绑定冲突返回 `409`；真实模式未验证 Agent 返回 `409`；接入受控 stdio 桩并通过只读隔离抽检后直答 `"What is 23 plus 19?"` 返回 `"42"`（`is_simulated=False`），记录 `vendor_session_id` 后 `live_resume` 返回 `resumed_native_context=True` | **通过**：演示区显式允许确定性合约回放并持续标注 `[模拟回放]` | **未验**：本机常规与打包环境 `PATH` 未全局配置外部 `codex`/`agy`/`kimi`/`dsh` |
| **T29（主窗口自动分工、纠错与区间遥测）** | **通过**：受控双端 stdio 桩实跑完成“作者错分母 → 独立审核拦截 → 自动修订 → 复核通过”并校验 `agent_runs` 两条独立非模拟记录；服务端独立拦截错分母+橡皮图章审核；运行期 `running` 可见性、实时遥测与终态 `409` 锁定实测通过 | **通过**：独立演示空间完整走通 6 步树状纠错与汇总交付（[03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png)、[03b_main_dispatch_tree_dark.png](evidence/round2/03b_main_dispatch_tree_dark.png)） | **未验**：待真实外部模型 CLI 配置并跑通两家独立实连后签核 |
| **T31（双 Agent 独立审核、禁自审与直答阻断）** | **通过**：0 Agent 阻断、1 Agent 挂起 `pending_independent_review`、离线传名字无法伪造通过、协议桩结果禁止直接记为 `verified`（`422`）、并发取消与去重通过 | **通过**：演示区同样强制 0 Agent 阻断与 1 Agent 禁自审 | **未验（暂不签双外部模型独立审核通过）**：仅在接入至少两家真实外部运行时并通过隔离抽检后签核 |

---

## 3. Windows 交付物与脱离源码树隔离验证（T20）

> 大型二进制包目录 `release/` 已加入 `.gitignore`，不提交至 Git 仓库，可在本地确定性复现构建。

| 交付物 | 本地产物路径 | 大小 | SHA-256 | 签名状态 |
|---|---|---|---|---|
| 独立可执行程序 | `release/AIRVA/AIRVA.exe`（含 `_internal/`） | 10,112,354 B | `595eacde6a788433aadeaa286ae953938cfa232d4b8c568f60350737ba27ffee` | 未签名（开源未购证书） |
| 单用户安装包 | `release/AIRVA-Setup-0.2.0.exe` | 49,334,731 B | `d77265b0dedd700b768688e5d286ae31d06cfb86b1c61f5f986d34b599ef73f1` | 未签名（首次运行 SmartScreen 提示属预期） |

- **复现构建命令**：
  ```powershell
  cd frontend; npm run build; cd ..
  backend\.venv\Scripts\python.exe scripts\build_windows_release.py
  ```
- **独立隔离验证结果（脱离源码树与 `.venv`，`PATH=C:\Windows\System32;C:\Windows`）**：
  1. 静默安装（`INSTALL_EXIT=0`）释放 `AIRVA.exe` 与 `Uninstall-AIRVA.exe`。
  2. 无 Python/Node 环境下执行 `AIRVA.exe --smoke-test`（`SMOKE_EXIT=0`）：**11/11 断言通过，0 JS 报错**，含 `R2_05` 几何无遮挡校验（`tagOverlapsOtherPin=false`）与 `R2_10_i18n_six_languages`（6 种界面语言切换），报告归档于 [desktop_smoke_report.json](evidence/round2/desktop_smoke_report.json)。
  3. 覆盖升级前后 `UserData\real\airva.db` 的 SHA-256 完全一致（`UPGRADE_EXIT=0, UPGRADE_PRESERVED=True`）。
  4. 静默卸载后 `AIRVA.exe` 与安装目录完整清除（`UNINSTALL_EXIT=0, PROG_REMOVED=True, DIR_REMOVED=True`），`UserData\real\airva.db` 完整保留（`DATA_KEPT=True`）。

---

## 4. 自动化测试与归档实窗截图

- **Windows 完整后端套件**：`pytest -v` → **43/43 通过**（23.52s，含通用科研问题主 Agent + 独立审核方异步核对及全部反例回归）
- **Linux CI 对等测试集**：`pytest -q --ignore=tests/test_desktop_shell.py` → **39/39 通过**（25.29s）
- **前端类型检查与生产构建**：`tsc -b && vite build` → **0 错误通过**
- **独立打包版实窗验收**：`AIRVA.exe --smoke-test`（System32-only PATH）→ **11/11 通过**（0 JS 报错，`tagOverlapsOtherPin=false`，6 语言切换通过）

| 页面 / 状态 | 深色模式实测截图 | 浅色模式实测截图 |
|---|---|---|
| 干净冷启动（零假项目） | [01_clean_cold_start_dark.png](evidence/round2/01_clean_cold_start_dark.png) | — |
| 概览 | [02_overview_dark.png](evidence/round2/02_overview_dark.png) | [07_overview_light.png](evidence/round2/07_overview_light.png) |
| 主对话（统一 KaTeX 符号排版 + 折叠纠错记录） | [03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png) | [08_main_dispatch_light.png](evidence/round2/08_main_dispatch_light.png) |
| 主对话（树状分工与修订分支） | [03b_main_dispatch_tree_dark.png](evidence/round2/03b_main_dispatch_tree_dark.png) | — |
| 审批详情（原始 JSON 默认折叠） | [04_inbox_approval_dark.png](evidence/round2/04_inbox_approval_dark.png) | [09_inbox_approval_light.png](evidence/round2/09_inbox_approval_light.png) |
| 结果审图（顶部选择器 + 结论下首屏全图 + 智能避让 `P₁` 浮签） | [05_results_figure_dark.png](evidence/round2/05_results_figure_dark.png) | [10_results_figure_light.png](evidence/round2/10_results_figure_light.png) |
| 科研记录与依赖影响链（T25） | [06_records_impact_dark.png](evidence/round2/06_records_impact_dark.png) | — |
| 窄窗审图（960×700 首屏完整横纵轴与数据点） | [11_narrow_960_dark.png](evidence/round2/11_narrow_960_dark.png) | — |

---

## 5. 诚实披露的残余局限

1. **外部商用模型 CLI 实连（M1 / T17）**：后端真实执行链（`LiveAgentExecutor`、临时目录哨兵只读抽检、服务端独立复核、进程级真取消与并发幂等）已全部打通并由受控 stdio 子进程桩验证通过；但因本机打包与验证环境未接入线上外部商用模型账号，真实商用模型在线实连仍诚实保留为“未验”。
2. **隔离抽检安全边界**：`verify_agent_isolation` 为应用层临时目录哨兵只读抽检（`os_mandatory_sandbox_verified=False`），并非 OS 内核级强沙箱（AppContainer / JobObject / 容器），已在接口与提示文案中明确披露。
3. **高 DPI 与交互桌面手工点验**：本机显示器为 `100% (96 DPI)`，`125%/150% DPI`、托盘右键退出与真实 Windows 弹窗通知点击交互（T21/T22）建议在目标使用环境人工复核；T11 合作者盲测保持未测。
4. **未签名安装包**：未采购商业 EV 代码签名证书，分发时需核对上方 SHA-256。
