# MIRA · Round 2（v0.2.0）验收报告与 Codex 复审交付包

> 依据：`NEON_HANDOFF.md`（v0.3.1）、`CODEX_REVIEW_23b1b82.md` 及 `CODEX_REVIEW_6ad844b.md`  
> 仓库：`https://github.com/OrangeSum425/mira`（分支 `main`）  
> 演进基线：`c1ce2de`（M0 基线，保留于 [M0_ACCEPTANCE_REPORT.md](M0_ACCEPTANCE_REPORT.md)）→ `23b1b82` → `8f8c8f4` → `6ad844b` → 本次修订版  
> 测试环境：`Microsoft Windows 11 家庭版 中文版 10.0.26300` · `96 DPI (100%)` · Edge WebView2 · Python `3.12.9` · Node `v26.14.0`

---

## 0. Codex 复审阻塞项（`6ad844b`）逐条整改与实测对照

本轮严格遵循 `CODEX_REVIEW_6ad844b.md`，冻结已获认可的界面与审批结构，集中修复科研核心调度、样本绑定、严格输入校验及真实执行链（M1）：

### 0.1 P0-1：主窗口文件与样本节点精确绑定（顺序无关 + 任务意图守卫）

| 对照场景 | 基线 `6ad844b` 问题 | 本轮修订后实测结果 | 自动化回归 |
|---|---|---|---|
| 目录含 `A.json`（`0.182322`）与 `B.json`（`0.054067`），主对话问“请只复核 B.json 的双窗占有数”（不传 `input_files`） | 按文件名排序误选 `A.json`，返回 `0.182322` | 精确绑定 `B.json`，本地算术核验 `0.054067`（`evidence_ref="B.json"` + 对应 SHA-256），绝不读取 `A.json` | `test_codex_6ad_p0_1_target_binding_order_independence_and_intent_guard` |
| 交换文件名字母序（`Z_sample.json` vs `A_sample.json`） | 依赖文件排序 | 问 `Z_sample.json` 仍精确绑定 `Z_sample.json`（`0.182322`），与排序无关 | 同上 |
| 单份 `counts.json` 嵌套 `sample_a` 与 `sample_b`（及交换键顺序） | 只取首个节点 `sample_a` | 问 `sample_b` 精确绑定 `counts.json#/sample_b`；交换 JSON 键顺序后问 `sample_a` 精确绑定 `counts.json#/sample_a` | 同上 |
| 目录存在多个候选但提问未指明（“请核算双窗占有数”） | 静默选取第一份 | 返回 `status="awaiting_input_confirmation"` 并列出全部候选 `{rel_path, pointer, evidence_ref, sha256}`，主对话原处一键点选确认（无需开子会话） | 同上 |
| 目录恰好有 `A.json` / `B.json`，提问无关问题“请核对DSNB本底样本的事件数” | 误入双窗计算 | 意图守卫拦截，返回 `status="blocked_missing_input"`，绝不套用双窗文件 | 同上 |
| 前端显式选择支持 | 主对话未传文件/指针 | 新增 `GET /api/projects/{id}/inputs` 与主输入框证据选择器（实盘项目自动列出文件及样本指针） | `MainDispatchView.tsx` + 同上 |

### 0.2 P0-2 与 M1：禁止名称伪造独立复核 + 统一真实执行服务（`LiveAgentExecutor`）

- **客户端名单仅限缩小范围**：真实工作区中服务端仅信任满足 `probe_status == "verified_ready"` 且 `verified_isolation == 1` 且 `is_simulated == 0` 的 Agent。客户端传入 `available_agent_ids` 仅与服务端已验证集合取交集（缩小范围），绝不允许通过传名字伪造作者或审核通过。
- **离线实测对照（未连接任何外部模型，固定 `B.json`）**：
  - 省略或 `[]` → `blocked`，`agents_invoked=[]`，`independent_review_passed=False`，独立给出 `local_arithmetic_check = 0.054067`。
  - 传入 `["codex"]` → 仍为 `blocked`，`agents_invoked=[]`（未验证名称被服务端拒绝）。
  - 传入 `["antigravity", "codex"]` → 仍为 `blocked`，`agents_invoked=[]`，`independent_review_passed=False`（不再出现虚假“独立复核通过”）。
- **统一真实执行链路（`backend/app/services/live_executor.py`）**：
  - 主窗口直答（`mode="direct_agent"`）、主窗口双 Agent 协作（`mode="auto_dispatch"`）与直接会话（`POST /api/sessions/{id}/turns`）全部收敛到同一 `LiveAgentExecutor`。
  - 未通过实连与只读隔离验证时，真实工作区的直接会话返回 `409`（`agent_not_verified_ready`，不再静默回落模拟回放或引用演示图 N2）。
  - 新增 `POST /api/agents/{id}/verify-isolation`（在临时隔离目录中放哨兵文件、执行真实 stdio 握手与只读提问、拦截并拒绝写权限、验证哨兵未被修改且无新增文件后，才晋升 `verified_ready`）。
  - **完整 stdio 子进程双端实跑闭环验证（受控协议桩，诚实标注 `is_test_stub=True`）**：
    1. 单人直答 `What is 23 plus 19?`（主对话与直接会话双入口）→ 返回实际运行输出 `"42"` 与真实 `agent_runs` 记录（`is_simulated=0`），不落入计数表发现。
    2. 仅 1 个已验证 Agent → 实际运行作者 `author_run_id`，挂起 `pending_independent_review`（禁止自审通过）。
    3. 2 个独立已验证 Agent（作者带 `--bad-author-first`，独立审核方校验同一 `evidence_sha256`）→ 第 1 轮作者错分母被独立审核方实跑拦截（`rejected_revision`）→ 第 2 轮作者实跑修订 → 第 2 轮审核通过；校验数据库 `agent_runs` 存在两条独立非模拟记录（`author_run_id != reviewer_run_id`、`session_id` 不同、`agent_profile_id` 不同、同一 `evidence_sha256`）。
    4. 审核方拒绝（`--reject-review`）→ 主任务标为 `failed`，`independent_review_passed=False`，`computed_value=None`。
  - 自动化验证：`test_codex_6ad_p0_2_offline_names_cannot_forge_review_and_real_stdio_chain_works`。

### 0.3 P0-3：严格整数校验与失败优先汇总（杜绝算术值泄漏）

- 新增严格整数解析器 `parse_strict_count_int`（[recompute.py](file:///e:/MultiAgent/backend/app/services/recompute.py)），在任何数学计算前校验所有计数字段，拒绝布尔值、浮点数（如 `2.5`、`800.5` 严禁静默截断）及非法字符串（如 `"N/A"`，返回可读字段错误而非 HTTP 500）。
- 在 `dispatch_engine.py` 所有 0/1/≥2 Agent 分支**之前**统一判断 `if not recomp.passed:`：
  - 触发编号未配对（`[1,2,3,4]` vs `[4,5,6,7]`）、两窗总数不符（`n_on_total=4, n_off_total=3`）、浮点计数（`2.5` / `800.5`）、字符串 `"N/A"`、越界计数（`n_on_below=5 > 4`）均返回 `status="failed"`。
  - 主标题与主结论**优先展示具体失败原因**，`final_summary["computed_value"] = None`（绝不将未配对算术值 `0.405465` 写入正式结论）；算术诊断仅按需折叠在 `diagnostic` 字段与详情抽屉中。
- 自动化验证：`test_codex_6ad_p0_3_validation_failures_never_leak_arithmetic_and_reject_floats_or_strings`（含连接 2 个实时 Agent 时仍拦截 `800.5` 与未配对触发的用例）。

### 0.4 T29 区间化遥测与 T22 多通知队列

- **T29 遥测区间绑定（`test_codex_6ad_t29_scoped_telemetry_existing_open_vs_post_completion`）**：
  - 历史已结案（`completed` / `failed` / `cancelled`）派发不再受后续新建/打开会话的反向改写。
  - 在活动派发期间，**打开预先已存在的直接会话**（`GET /api/sessions/{id}?user_opened=true`）与人工恢复（`actor="human"`）均递增该活动派发的 `subsession_opened_count`；后台恢复（`actor="background"`）单独记为 `background_session_resumed`，不污染人工计数。应用外手动复制仍如实标为 `external_manual_relay_status = "unobserved"`（未测）。
- **T22 双项目多通知队列（`test_desktop_notification_target_deeplink`）**：
  - `DesktopApi` 维护最多 20 条通知目标队列（`notification_id` 唯一标识），项目 A、B 依次触发通知后点击旧通知 A 可准确跳回项目 A 的原审批，同时项目 B 的未发送草稿保持完整；已处理/过期通知点击仅只读。

---

## 1. 分栏能力矩阵：T18 / T29 / T31（严格区分本地协议测试、离线演示与外部厂商实连）

| 验收项 | 本地单元测试 / 受控协议桩实测 | 独立离线演示空间（`demo`） | 外部真实商用 CLI 实连（本机打包环境） |
|---|---|---|---|
| **T18（单 Agent 直接会话与目录绑定）** | **通过**：目录绑定冲突返回 `409`；真实模式下未验证 Agent 返回 `409`；接入受控 stdio 桩并通过只读隔离后直答 `"What is 23 plus 19?"` 返回 `"42"`（`is_simulated=False`） | **通过**：演示区显式允许确定性合约回放并持续标注 `[模拟回放]` | **未验**：常规用户与打包环境 `PATH` 未安装全局 `codex`/`agy`/`kimi`/`dsh` |
| **T29（主窗口自动分工与纠错闭环）** | **通过**：受控双端 stdio 桩实跑完成“作者错分母 → 独立审核拦截 → 自动修订 → 复核通过”并校验 `agent_runs` 两条独立非模拟记录；遥测区间化对照实测通过 | **通过**：独立演示空间完整走通 6 步树状纠错与汇总交付（[03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png)、[03b_main_dispatch_tree_dark.png](evidence/round2/03b_main_dispatch_tree_dark.png)） | **未验**：待真实外部模型 CLI 安装配置并跑通两家独立实连后验收 |
| **T31（双 Agent 独立审核、禁自审与直答阻断）** | **通过**：0 Agent 阻断、1 Agent 挂起 `pending_independent_review`、离线传名字无法伪造通过、未实连直答 `blocked_unavailable`、双端协议桩实跑通过与拒绝用例均验证 | **通过**：演示区同样强制 0 Agent 阻断与 1 Agent 禁自审 | **未验（暂不签双外部模型独立审核通过）**：仅在接入至少两家真实外部运行时并通过隔离验证后签核 |

---

## 2. Windows 交付物与脱离源码树隔离验证（T20）

> 大型二进制包目录 `release/` 已加入 `.gitignore`，不提交至 Git 仓库，可在本地确定性复现构建。

| 交付物 | 本地产物路径 | 大小 | SHA-256 | 签名状态 |
|---|---|---|---|---|
| 独立可执行程序 | `release/MIRA/MIRA.exe`（含 `_internal/`） | 10,065,855 B | `d86170a45d86a733f246160580a4ffa7d822eba1258413947c9d20fb3f3cd448` | 未签名（开源未购证书） |
| 单用户安装包 | `release/MIRA-Setup-0.2.0.exe` | 49,263,430 B | `5c44c708f8fe504b8d1889f2440ff1bff219063c00882fdf9a2bba5d03768964` | 未签名（首次运行 SmartScreen 提示属预期） |

- **复现构建命令**：
  ```powershell
  cd frontend; npm run build; cd ..
  backend\.venv\Scripts\python.exe scripts\build_windows_release.py
  ```
- **独立隔离验证结果（脱离 `e:\MultiAgent` 与 `.venv`，`PATH=C:\Windows\System32;C:\Windows`）**：
  1. 静默安装释放 `MIRA.exe` 与 `Uninstall-MIRA.exe`。
  2. 无 Python/Node 环境下执行 `MIRA.exe --smoke-test`：**10/10 断言通过，0 JS 报错**，报告归档于 [desktop_smoke_report.json](evidence/round2/desktop_smoke_report.json)。
  3. 覆盖升级前后 `UserData\real\mira.db` 的 SHA-256 完全一致（`UPGRADE_PRESERVED=True`）。
  4. 静默卸载后 `MIRA.exe` 与安装目录完整清除（`PROG_REMOVED=True, DIR_REMOVED=True`），`UserData\real\mira.db` 完整保留（`DATA_KEPT=True`）。

---

## 3. 自动化测试与归档实窗截图

- **Windows 完整后端套件**：`pytest -q` → **38/38 通过**（12.22s，含全部 `23b1b82` 与 `6ad844b` 反例回归）
- **Linux CI 对等测试集**：`pytest -q --ignore=tests/test_desktop_shell.py` → **34/34 通过**（11.94s）
- **前端类型检查与生产构建**：`tsc -b && vite build` → **0 错误通过**
- **独立打包版实窗验收**：`MIRA.exe --smoke-test`（System32-only PATH）→ **10/10 通过**（主摘要数学符号已统一使用 KaTeX 内联排版，`P₁` 锚点标签已下移至空白处避开 `P₀` 与原注记）

| 页面 / 状态 | 深色模式实测截图 | 浅色模式实测截图 |
|---|---|---|
| 干净冷启动（零假项目） | [01_clean_cold_start_dark.png](evidence/round2/01_clean_cold_start_dark.png) | — |
| 概览 | [02_overview_dark.png](evidence/round2/02_overview_dark.png) | [07_overview_light.png](evidence/round2/07_overview_light.png) |
| 主对话（统一 KaTeX 符号排版 + 折叠纠错记录） | [03_main_dispatch_dark.png](evidence/round2/03_main_dispatch_dark.png) | [08_main_dispatch_light.png](evidence/round2/08_main_dispatch_light.png) |
| 主对话（树状分工与修订分支） | [03b_main_dispatch_tree_dark.png](evidence/round2/03b_main_dispatch_tree_dark.png) | — |
| 审批详情（原始 JSON 默认折叠） | [04_inbox_approval_dark.png](evidence/round2/04_inbox_approval_dark.png) | [09_inbox_approval_light.png](evidence/round2/09_inbox_approval_light.png) |
| 结果审图（顶部选择器 + 结论下首屏全图 + 无遮挡 `P₁` 浮签） | [05_results_figure_dark.png](evidence/round2/05_results_figure_dark.png) | [10_results_figure_light.png](evidence/round2/10_results_figure_light.png) |
| 科研记录与依赖影响链（T25） | [06_records_impact_dark.png](evidence/round2/06_records_impact_dark.png) | — |
| 窄窗审图（960×700 首屏完整横纵轴与数据点） | [11_narrow_960_dark.png](evidence/round2/11_narrow_960_dark.png) | — |

---

## 4. 诚实披露的残余局限

1. **外部商用模型 CLI 实连（M1 / T17）**：后端真实执行链（`LiveAgentExecutor` + 隔离验证 + 双端 `agent_runs` 实跑与退回修订）已全部打通并由受控 stdio 子进程桩验证通过；但因本机常规 Shell 与打包环境 `PATH` 下尚未全局安装外部 `codex` / `agy` / `kimi` / `dsh`，真实商用模型在线实连仍诚实保留为“未验”。
2. **高 DPI 与交互桌面手工点验**：本机显示器为 `100% (96 DPI)`，`125%/150% DPI`、托盘右键退出与真实 Windows 弹窗通知点击交互（T21/T22）建议在目标使用环境人工复核；T11 合作者盲测保持未测。
3. **未签名安装包**：未采购商业 EV 代码签名证书，分发时需核对上方 SHA-256。
