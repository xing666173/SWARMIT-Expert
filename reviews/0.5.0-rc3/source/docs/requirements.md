# SWARM_IT V3.1 需求与验收对照

## 0.5.0-rc3 当前要求

原图按标签追踪。本版更新“用户确认需求与任务安排”“尽可能多地启动子代理”“持续监督并行任务”和“验收通过，向用户交付”的执行条件。0.3.0 的八人下限、旧版联测人数与截图保留为历史资料。以下列出当前验收方法，实际宿主通过情况需另附对应版本证据。

| 检查点 | 当前条件 | 复核方法 |
| --- | --- | --- |
| 首轮确认 | 先做必要的只读核查、建档和规划，用户明确确认本版后才开始执行。等待时不派工、不制作候选、不跑实验、不消耗评估额度。 | 比对任务图、确认依据、原生调用、文件时间和外部评估记录。未回复、请求修改或旧版确认都不能放行。 |
| 分工与增派 | 每个确认版至少四名不同原生子代理。更多人手由主代理按需要安排，可分批执行。 | 计划少于四个分工应拒绝确认。用[四人样例](../skills/swarm-it/assets/plan.example.json)核对三人并行后再派第四人。另可选[八人分工](../skills/swarm-it/assets/plan.eight.json)或[单题八案](../skills/swarm-it/assets/plan.single.json)。 |
| 参与证据 | 计费评估、集成和交付均要求当前确认版至少四名不同原生子代理本人提交且提交物有独立复验记录。 | 核对 `participation` 的 `distinct`、`reviewed` 和 `peak`。仅启动、代交、同一身份重复工作、旧版提交不能补足人数。失败稿可证明参与，不能作为通过稿使用。 |
| 四份授权正文 | 本版新任务中，绑定子代理开工前及压缩、中断、暂停恢复后用 `read KEY`。关键检查点、受阻、变更和提交前核对 `read KEY --delta`。 | 本轮隔离实测八人。逐人查四份授权正文、本人、轮次、版本、时间与读取范围，核查漏读、过期、错身份及恢复。只查 `inbox`、摘要、哈希均不足。旧账本不得补记。 |
| 共享工作表 | 主代理标明范围、依赖、验收。本人 `report`、`submit` 入账，主代理查变化和原件。 | 对照工作、完成说明、检查点、下一步、求助、产物和证据，追溯拒收、纠偏、本人回执、换版与独立复验。 |
| 自主联系 | 先查共享发现。未预填 `peers` 的相关在途单案可经 `contacts` 自主联系，正式输入仍按 `depends`。 | 核实同需求或共同直接上游或下游的按需联系、文件实读和签收。另验零交流、竞争隔离、上下游越权与轮次失效。不得通过公共发现泄露候选解法。 |
| 增量监督 | 绑定主代理先用 `--brief pulse` 保存游标。门禁正常且无待处置时用 `--brief pulse --since <上次游标> --wait 60`，最长 120 秒。 | 对照静默提交、发现、复验和补派时间。核查无变化、超时、未结项保留、游标失效、换版、过期、文件漂移和超量省略。紧急阻塞、纠偏、暂停和必要唤醒仍需原生通知。 |
| 看板与用量 | 区分可联系对象、实际横纵向消息、已签收交接。主代理可显式用 `usage` 刷新本机匹配线程累计用量。 | 核实读取时间、版次、工作说明、阻塞和纠偏复验。按线程去重并取差值，缺失记未知。分别标注真实宿主、模拟事件和历史证据。 |
| 评估预算 | 有限次评估须在计划中登记入口和总限额。满足本版人数要求后，仅绑定主代理可用 `trial` 评估已通过复验的候选文件。 | 检查提前执行、未通过候选、重复编号或内容、超额、入口变化和未结实验。先扣额度后启动，异常中断核实进程和外部记录再用 `settle` 结清。改版保留已用额度，重新核实本版人数。 |

具体限制见[架构说明](architecture.md#参与人数与有限次评估)、[交互规范](interaction.md)与[接手指南](../HANDOFF.md)。等待期间的工作边界要对照实际行为核查。受信任的 hook 只能拦截可识别的直接调用，无法证明所有外部进程都受控。

### 历史成本对照

2026-12-19 的 `bench-02-live` 使用 0.4.0-rc1。公交与电网两条协作主线程在首次请求确认至收到回复之间分别记录 17 和 87 次响应，合计 11,478,390 token，其中 187,356 为未缓存输入与输出之和。电网题在派工前已使用 12 次公开验证中的 10 次。原始口径见该次对照的 `audit.json`、`usage.json` 和 `RESULTS.md`。

据用户提供的该次两题历史日志核查结果，16 名子代理均本人正式提交。未找到子代理按四份文件名或 `*.md` 显式读取的调用，仍可能间接读取。原生 `send_message` 按调用计，子到主 66 次、主到子 14 次，共 80 次。无法据此推断中断或重复次数。

复测尽量同题同条件比较质量、耗时、调度开销、消息和可观测中断。分开记录提问前、等待确认、回复至首个派工和后续执行的用量。分别报告主代理与子代理、缓存输入与未缓存输入、模型输出和实际评估次数。历史用量包含重复上下文，不能直接推算本版节省金额或质量变化。

## 0.1.0 历史矩阵

审计日期为 2026-12-17，范围限于 Codex。对照[设计正文](../SWARM_IT.md)、[补充提醒](../SWARM_IT_Notes.md)和[设计图](../设计稿.png)，按图中标签追踪分支。图 01 的四文件与 hooks 检查对应正文 02，图 02 的两层选型和图 03 的用户确认对应正文 01。持久模式和四项职责见正文 03，版本选择、返工和交付见正文 04–05。

> 下表记录原始 0.1.0 的需求基线与验收差额。第二轮本地修复的跨版本结果随 `0.1.0+review.2` 发行包单独提供。参考[当前操作说明](../skills/swarm-it/references/operations.md)核对新增分支。

**目前可以复核本地规划、四文件、实际产物、看板刷新和隔离任务的返工结果。正式工作流从用户确认到受信任 hooks 触发、压缩恢复、最终交付的全程验证仍待完成。** 用户确认具体任务和信任项目命令是两个独立决定。

## 如何阅读证据

| 状态 | 判定标准 |
| --- | --- |
| 完整 | 该行限定的行为有直接证据。结论只覆盖该项和已测环境。 |
| 部分 | 有实现或可观察结果，尚有判断、人工操作或分支缺少验证。 |
| 待用户授权 | 需要真实用户确认方案或自行审阅项目、命令。授权后仍需核实实际执行。 |
| 仅演练 | 用合成事件、模拟宿主或隔离测试条件走通。正式会话表现仍未知。 |

| 证据 | 可以核实的内容 | 使用限制 |
| --- | --- | --- |
| [原生并行](evidence/trace-compare.json)、[运行中交互](evidence/trace-steer.json)、[续派与压缩](evidence/trace-resume.json) | 三个独立 App Server 主线程。两个子回合重叠 16.680 秒，运行中出现 `interacted`，同一子线程完成两轮，主线程压缩后 `recall.has_marker` 为真。 | 详见[原生调用研究](research/agents.md)。这些事件不能证明消息逐字内容、业务验收或新项目 hooks 已触发。 |
| [技能调用](evidence/skill-activation.json) | 项目级 `swarm-it` 命中一项。显式调用后的回答提及工作流、信任、持久模式和确认。 | 第一次只读 Windows 子进程未能启动 shell，8 次 `commandExecution` 完成事件均为 `failed`。项目 hooks 检出 0 项，已信任 0 项。 |
| [终版显式调用](evidence/skill-final.json)、[模型答复](evidence/skill-final.txt) | 独立新装后再次调用，技能摘要对应发行版 `SKILL.md`。模型按要求只解释流程，涵盖建档、确认图、门禁和取消。 | 无内部命令，本轮同样检出 0 项项目 hooks。尚未实测隐式命中。 |
| [联测记录](evidence/field.json)、[故障记录](evidence/field-failure.json) | 主代理驱动隔离状态机，真实子代理制作文件。7 个任务方案轮次，59 条事件。独立复核当时工作区的 13 条产物记录和 4 份最终副本，大小及 SHA-256 均匹配。 | `gates.hooks` 和 `gates.persistent` 均为 `unknown`。`confirmed=true` 与 `phase=delivered` 只描述联测状态。[原始文件](evidence/field/)另含失败副本。用 [校验器](../tools/verify_evidence.py) 离线复核。 |
| [联测页面轮询](evidence/field-browser.json)、[展开截图](evidence/live-review.png) | 一次导航，386 次轮询，25 个采样点，响应状态为 200，无页面报错。同页观察到版本选择、集成、返工及再次集成。 | 页面反映已登记的状态。刷新速度不能证明代理回报间隔，也不能证明用户收到链接。 |
| [独立界面用例](evidence/browser-ui.json)、[用例截图](evidence/browser-ui-fixture.png) | 真实浏览器加载测试数据，验证同一行与焦点、历史、过期、断线重连、错误快照、键盘和窄屏。 | 数据来源为 `fixture`，与上一行分开判定。 |

下表中 Python 模块位于 [`skills/swarm-it/scripts/swarm_it/`](../skills/swarm-it/scripts/swarm_it/)，命令由 [`swarm.py`](../skills/swarm-it/scripts/swarm.py) 提供。测试文件位于 [`tests/`](../tests/)。测试名指向可复现用例，真实宿主证据另列。

## A　总体规划与逐项选型

正文 01 对应图中“可分工并行或同题多解”“任务设计”“逐项匹配”“细化需求”“绘制架构图”和“按反馈修订方案”。具体行为见 [Skill 入口](../skills/swarm-it/SKILL.md)、[规划说明](../skills/swarm-it/references/planning.md)和[工具调查](research/ecosystem.md)。

| 编号与原始条件 | 状态 | 实现位置 | 复核方法与边界 |
| --- | --- | --- | --- |
| A1　先理解目标、场景、约束和不可接受的结果，再拆分交付物与依赖 | 部分 | `discovery.py` 的 `discover --phase plan`，`model.validate` | [计划样例](../skills/swarm-it/assets/plan.example.json)和 `test_model.py` 覆盖目标、澄清、编号、依赖、验收和循环检查。真实问题是否问全、领域方法是否合适仍由主代理判断。 |
| A2　独立任务或值得比较的路线任一成立就并行。仅严格依赖且无多案时顺序执行 | 部分 | `model.task_levels/available`，`runtime.bind_agent` 的 `--local` 分支 | `test_fair_capacity_and_dependency_selection` 和联测首批展示混合并行。[控制测试](../tests/test_controls.py)核对正序与倒序声明的单案链。有分支或多案时拒绝全程串行。已有原生许可时禁止改为本地执行。真实宿主串行路径仍待验证。 |
| A3　按每项产物查找本地 Skill、插件、命令及备选 | 完整 | [`discovery.py`](../skills/swarm-it/scripts/swarm_it/discovery.py) 的 `--phase task` | [`test_discovery.py`](../tests/test_discovery.py)覆盖同名项、调用策略、依赖、检索范围与替代。另有 [16 次本机双层检索与样本复算](research/discovery.md)。 |
| A4　核实格式、权限、依赖、样例质量与验证方法，替代影响交付时重审 | 部分 | `planning.md`，`variants.tool/reason/checks`，`findings.md` | 联测有 Python 计算、手算和输出复核。发现结果不证明插件可调用，各项格式与权限需主代理用实际样例检验。建模、动画、海报、网页均为选型示例。 |
| A5　按需澄清，grill-me 可选，答案改变拆分或工具时回退 | 部分 | `planning.md`，`model.revise` | 无歧义时可省略澄清记录或用空列表，有歧义时可记录并修订。未观察真实用户多轮追问和因答案改变选型的全过程。 |
| A6　出图展示版本、最终要求、分工、工具、并行组、多案、依赖与验收 | 完整 | [`diagram.render`](../skills/swarm-it/scripts/swarm_it/diagram.py)，`plan.html` | [`test_diagram.py`](../tests/test_diagram.py)覆盖跨层箭头、并行路线、检查点、指纹与错误图。[真实浏览器](evidence/plan-browser.json)核查 2 个计划和 7 种视口下的箭头、布局及指纹。具体集成办法需在计划中写明。 |
| A7　修改后重新出图，拒绝旧版确认，保留原始需求 | 完整 | `model.revise/confirm`，`controller.edit_action`，`Store.plans` | `test_revise_requires_safe_point_and_fresh_confirmation` 与 `test_revise_rejects_old_fingerprint_and_keeps_history` 核对 V1、V2、安全点和过期操作。 |
| A8　展示给用户，取得本版明确确认，登记版本和确认依据后才派工 | 待用户授权 | `confirm` 核对当前图、完整指纹和非空依据，`reserve` 再检查确认状态 | `test_no_auto_confirmation_or_mutable_alias` 验证错误指纹、空依据和重复确认被拒。程序无法独立证明证据文字来自用户。试用停在 `draft`。 |


## B　四文件、恢复与 hooks

正文 02 对应图顶栏的四份记录、“四份文件齐全且各 hook 生效”和“暂停并修复 → 复检”。[`records.py`](../skills/swarm-it/scripts/swarm_it/records.py) 从同一份任务状态生成 Markdown，[`store.py`](../skills/swarm-it/scripts/swarm_it/store.py) 用 SQLite 事务协调主代理和受控回报。原版三文件的职责保留，副本位于 `.swarm-it/runs/<任务编号>/`。

| 编号与原始条件 | 状态 | 实现位置 | 复核方法与边界 |
| --- | --- | --- | --- |
| B1　`task_plan.md` 保存原始目标、当前版、确认依据、任务依赖及验收 | 完整 | `records.project`，`Store.plans` | [存储测试](evidence/store.json)与 `test_revise_rejects_old_fingerprint_and_keeps_history` 检查版本和还原。任务表逐轮列出代理和采用版。`test_reverse_launch_registration_consumes_exactly_one_permit` 核查两案的实际执行者。 |
| B2　`findings.md` 记录工具、依据、假设、冲突和决策 | 完整 | `finding`，`records.project` | 校对试用写入范围、工具、容量和门禁四条观察，`verify` 与独立摘要一致。评审、选定、返工等事件可在“决策与验收依据”复查。 |
| B3　`progress.md` 记录检查点、下一步、阻塞、修正、暂停和历史 | 完整 | `model.event`，`records.project` | [`test_store.py`](../tests/test_store.py)复核事件保存、异常回滚及多行文本。联测 `events` 保留中断、改派、两次集成和失败目录索引。 |
| B4　`subExcel.md` 按任务、方案、轮次记录代理、需求、工具、目录、状态、检查点、指令、回执、证据、评审和来源 | 完整 | `model.add_row`，`records.project`，`quality.select/rework` | 可按联测 `rows` 追踪 P01 三案、P03 三轮。旧快照从 `select` 事件读取选择理由。现版另在表里列出采用理由、接替轮次及原稿来源，见下文返工复核。 |
| B5　同一任务统一写入，避免多代理覆盖或乱序 | 完整 | `Store.edit/checked`，`controller` 的 `report/submit` | [存储证据](evidence/store.json)中 4 个写进程各写 8 次，2 个读进程核查，最终 32 条互异报告、序号 33。工作者经同一程序提交，按登记身份与轮次校验。 |
| B6　建档、逐项检查可读写与一致性，缺件或外部改动先修复再用 | 完整 | `Store.verify/repair`，`recover --preserve`，`verify` | `intake` 在计划形成前即建四文件，见[安装联测](evidence/host-discovery.json)。存储证据覆盖逐份缺失、四份全缺、冲突备份及替换两份后进程异常退出。重建序号与提交状态相符。数据库本身损坏需另有备份。 |
| B7　换主线程后重读记录，核实在途、旧回执与授权 | 仅演练 | `bind --takeover`，必要时 `--preserve`，`Store.bind` | `test_rebind_with_damaged_projection_preserves_stop_receipt` 用模拟身份接管，旧停止记录保留，其他回执重新收集。真实进程重启后原生在途线程能否继续仍未知。 |
| B8　核对每项命令的来源、启用、信任、唯一性和配置漂移 | 待用户授权 | [安装器](../install.py)，[`codex.inspect`](../skills/swarm-it/scripts/swarm_it/codex.py)，`doctor` | [发现与信任测试](../tests/test_hooks.py)核对缺项、错源、禁用、未信任和版本解析。实际项目 Skill 可发现，新 hooks 未有可信正例。 |
| B9　触发时重读四文件并区分未观察项，关联任务、事件、主体与序号 | 仅演练 | `runtime.callback/context`，`Store.log_hook`，`receipts` | [安装回放](../tests/test_install.py)以真实命令首轮处理 12 类合成事件共 13 次，接管后另测 1 次。按主体和事件保留最近时间、序号、四文件摘要及次数。尚须在真实会话改变 `subExcel.md` 状态并核实下次回读。 |
| B10　调度或合并前复核确认版、挂载、时效、看板和最新指令，任一失败即停 | 仅演练 | `controller.GATED`，`runtime.preflight/dispatch_allowed` | [`test_runtime.py`](../tests/test_runtime.py)的 8 项用例通过，磁盘与 HTTP 真实，注册和事件为测试输入。[新装实测](evidence/host-discovery.json)中未获授权，派工遭拒。未受信任或未覆盖的原生调用不能依靠 hook 拦截。 |

### B11 各类事件的验收差额

[事件处理器](../skills/swarm-it/scripts/swarm_it/hooks.py)和[回调逻辑](../skills/swarm-it/scripts/swarm_it/runtime.py)配合[核验手册](../skills/swarm-it/references/hooks.md)。以下各组新 hooks 均为**仅演练**，正式触发**待用户授权**。[新项目探测](evidence/host-discovery.json)和[真实显式调用](evidence/skill-final.json)均未检出新项目的处理器。既有用户层 hook、原生协作通知或页面更新不能填补缺失回执。

| 事件 | 已实现的检查 | 获得信任后仍需观察 |
| --- | --- | --- |
| `SessionStart`、`UserPromptSubmit` | 按绑定任务生成版本、未完成项和待回执摘要 | 绑定后再触发，核对新序号、确认版和实际待办。首次建档前的事件无法补记。 |
| `PreToolUse`、`PostToolUse` | 核对四文件，预检要求主线程两类回执均在最近 5 分钟。已识别的派工调用需有效预留。 | 用普通工具调用核对前后摘要、主线程身份及一次预留只允许一次派工。 |
| `PermissionRequest` | 记录检查结果，不替用户批准或拒绝 | 仅在真实权限请求发生时查验。没有该事件则保留未观察。 |
| `PreCompact`、`PostCompact` | 压缩前记检查点，完成后暂停并使旧门禁失效 | 核对先后回执和后续 `SessionStart` 的 `compact` 来源，再要求主代理复述新检查点与纠偏项。原生标记回忆只证明该轮记住了标记。 |
| `SubagentStart`、`SubagentStop` | 对照 `identify`、本轮派工许可时间和序号。无独立许可的续派取实际登记时间和序号。停止仅提示复查。 | 首派、续派分别对照底层身份、回执时间和文件，不能把同一别名或旧停止事件当成本轮完成。 |
| `Stop`、`Interrupt`、`SessionEnd` | 回合停止时提示未验收。中断或会话关闭时尽力保存并暂停。 | 核对真实停止、恢复和重绑定顺序。强制退出可能缺少末尾事件，磁盘恢复见 B6。 |

`preflight.not_observed` 按事件类别列缺项。交付前还应按主体、时间和适用场景检查。程序只对部分事件设即时阻断条件，不能把返回成功解释成全部 12 项均真实触发。


## C　持久模式、派工与返工

正文 03–04 对应图中“主模型已开启持久模式”“尽可能多地启动子代理”“不同任务并行”“同一任务多方案并行”和“退回返工”。[运行手册](../skills/swarm-it/references/operations.md)规定主代理实际调用 Codex 工具，程序维护派工单和校验记录。

| 编号与原始条件 | 状态 | 实现位置 | 复核方法与边界 |
| --- | --- | --- | --- |
| C1　首次派工前核实持久模式，直至交付。关闭或未知时暂停并提醒 | 部分 | `runtime.persistent/preflight`，`persistent host/user/off/unknown` | 依据限当前宿主信号或用户确认，有效期 15 分钟。`test_no_approval_missing_signal_blocked_and_stale` 覆盖过期。脚本无法独立连续读取桌面开关，需主代理察觉变化并通知用户。 |
| C2　失效时保存进度，通知在途者安全暂停，回读复核后恢复 | 仅演练 | `model.pause/resume`，`report --hold` | `test_pause_releases_reservation_and_waits_for_registered_workers` 与 `test_compaction_checkpoint_and_interruption` 覆盖释放预留、拒绝提前恢复、保留待纠偏项。未实测运行中关闭持久模式后的全员通知。 |
| C3　按真实上限及当前空位分配，先覆盖独立任务，再用剩余名额尝试多案 | 完整 | [`model.available/reserve`](../skills/swarm-it/scripts/swarm_it/model.py)，`capacity`，`--slots` | [`test_model.py`](../tests/test_model.py)校验容量、零空位和公平分配。[调度压力测试](../tests/test_scheduling.py)覆盖跨波次公平与 7 进程抢 3 个名额。联测首批按 P01-A、P02-A、P01-B 预留三个名额。算法依赖主代理提供真实空位。 |
| C4　不等整批结束，任务完成、解除依赖、有空位、阻塞或返工时复查并补派 | 部分 | `watch`，`runtime.advise`，`reserve`，`finding capacity` | `dependency_ready` 与 `ready` 分列。联测先采用 P02，后增派 P01-C，再启动 P03。日志无法证明每次释放均即时补派、空闲均有说明或已穷尽所有值得比较的路线。 |
| C5　原生创建、运行中联系、等待、续派与停止后改派 | 部分 | `runtime.bind_agent`，`start --subject`，`stop/retry` | 三组原生日志证明并行、运行中交互和续派。联测 P03-A-1 中断后换人接手 A-2。[混合派工](../tests/test_reuse.py)和[停止核查](../tests/test_adversarial.py)使用模拟事件，真实挂载见 B11。 |
| C6　同题共享需求、输入与验收标准，分目录独立提交，避免覆盖 | 部分 | [`controller.brief`](../skills/swarm-it/scripts/swarm_it/controller.py)，`work/<任务>-<方案>-<轮次>`，`quality.files` | 联测两案分目录并核对同一组数值，B 的输入曾故意截断。`test_controlled_worker_and_stale_round` 检查错身份及旧轮提交。共享工作区的目录约定无法强制隔绝草稿读取。 |
| C7　只把采用稿发布给下游，交接与验收重新核对来源 | 完整 | [`quality.verify_dependencies/select`](../skills/swarm-it/scripts/swarm_it/quality.py)，`model.reserve` | [`test_quality.py`](../tests/test_quality.py)检查未选定不能交接、上游漂移被拒。联测 P03 的 `inputs` 指向唯一的 P01-C-1 与 P02-A-1。 |
| C8　改单、改派与返工均留原稿和历史，复用任务编号、升级轮次 | 完整 | `quality.retry/rework`，`replaces`，`previous_sources` | 联测保留 P03-A-1、A-2、A-3 和两次集成目录。当前代码另对合并稿返工保留旧来源索引，禁止将旧来源自动作为新输入。 |
| C9　临时并发配置先留原值，交付或取消时恢复 | 部分 | `config`、`config --restore`，`quality.deliver` | `test_real_disk_http_simulated_host_all_gates` 验证未登记恢复时拒绝交付。程序仅记录依据，无法自动还原或证明实际设置。`test_cancel_is_terminal_preserves_history_and_requires_restore` 覆盖配置未恢复时拒绝取消。联测未改全局配置，未实测还原外部改动。 |

## D　主代理四项职责

正文 03 的①和②应从首次派工持续至返工结束，③在收到成果时接手，④在发现偏差时介入。下表按图中“自动刷新”“同步监督”“成果和证据交齐”“当前工作是否偏离”分别核对。

| 编号与原始条件 | 状态 | 实现位置 | 复核方法与边界 |
| --- | --- | --- | --- |
| D1.1　首批派工主动展示可点击地址，保持同一页面至交付 | 部分 | [`board.py`](../skills/swarm-it/scripts/swarm_it/board.py)，`board start/url`，`runtime.preflight` | [服务测试](../tests/test_board.py)核对本机只读、唯一地址及重启。联测页面从待启动保持至终点。真实用户是否在首次派工时收到并可访问链接待验。 |
| D1.2　代理、任务、方案、状态、检查点、最近回报与下一步逐行更新，展开可查证据 | 完整 | [`web/app.js`](../skills/swarm-it/scripts/swarm_it/web/app.js) 的 `renderRow/details` | [展开截图](evidence/live-review.png)及[浏览器脚本](../tests/browser_board.py)核对需求、依赖、文件摘要、阻塞、纠偏、回执、复验和历史。按方案轮次留行，改派后旧行仍可查。 |
| D1.3　无需刷新，同一行依次显示执行中、受阻、修正中、待复验 | 完整 | `sync` 约每秒轮询，按 `row.key` 更新 | 联测 `P01-B-1` 对应快照 #5、#7、#8、#15，均为展开状态，#18 已通过。原因见同一行的 `history` 和 `corrections`。 |
| D1.4　无量化节点显示真实阶段，过期显示待核实，同步异常保留上次结果 | 完整 | `runtime.is_stale`，`renderRow/sync` | 独立界面用例覆盖序号不变时过期、断线恢复、旧快照和项目串线。阶段展示可在 `checks=[]` 的行核对。 |
| D2.1　逐项核查中间文件、依赖、回报时间和实际检查点 | 部分 | `watch`、`audit`，`quality.verify_row` | 运行测试核对真实中间文件。程序只能校验已登记的路径与字节，主代理仍须查阅内容、核对原生状态，并判断报告是否可信。 |
| D2.2　遇超时、阻塞或冲突即追问，其他分支继续，集成与返工持续监督 | 部分 | `runtime.advise`，`correct`、`stop`、`retry` | 联测 B 受阻时 A 继续提交，后有中断换人和集成返工。过期会提示核查，真实超时后何时追问、能否无遗漏持续监督未证实。 |
| D3.1　提交时接手文件、证据及未解决问题，停止不算验收 | 部分 | `model.submit/review`，`runtime.callback` | 文件、检查点、回执及证据缺失会阻止相应提交。联测 P03 首轮只有检查点，未直接通过。未决问题依赖主动回报，系统无法判断遗漏。 |
| D3.2　成果未齐继续执行与补派，齐备后同标准评审、择优或合并 | 完整 | `quality.merge/select`，`model.REVIEWABLE` | `test_wait_for_all_reviews_select_one_archive_other` 拒绝提前选定。联测保留全部候选、交接、合并和独立复验记录，详见 04。 |
| D4.1　对照原始需求、确认版与证据，在首稿、接口变化、交接、阻塞和提交前判断偏差 | 部分 | `status.original`、`plans`、`audit`，`SKILL.md` | 可按需求编号回溯。联测包含 R1 输入故障和 R2 集成失败，未覆盖所有检查点的实质核验。 |
| D4.2　合格则登记下步。局部偏差写明保留项、修正与复验办法，逐条回执并提交新证据 | 完整 | `model.report/correct/submit/review` | 联测 `P01-B-1.corrections` 含保留解析失败记录、修复输入、代理回执和复算结果。`test_corrections_require_individual_ack_and_review` 拒绝漏回执、重复和错序编号。 |
| D4.3　只暂停受影响的下游，修复后重验接口 | 部分 | `quality.affected/rework`，`verify_dependencies` | `test_partial_rework_preserves_unrelated_and_blocks_busy_downstream` 检查在途未停时拒绝返工。实际向受影响代理发消息、核对其停止和语义接口仍由主代理完成。 |
| D4.4　范围或安排变动先修订、重新选型、出图并再次确认 | 待用户授权 | `revise`、`confirm`、`plans` | 版本保护见 A7。实际更改须重走 A4–A8，无法从测试确认推断用户接受新条件。 |


## 04–05　评审、集成与交付

图中“同一任务有多个候选方案”两条分支最终汇入“复验选定版本，集成所有任务成果”。“集成后是否满足全部验收要求”的否分支要求保留合格部分、修正后再核验。以下各行细化 D3 与 D4。

| 正文条件 | 状态 | 实现位置 | 复核方法与边界 |
| --- | --- | --- | --- |
| 04.1　单案、多案均先检查强制内容、格式、接口及限制 | 部分 | `review pass/fail`，`quality.verify_row/verify_dependencies` | 文件内容漂移可检出。`P02-A-1` 的单案有独立复验，P01 三案各有证据。业务正确性依赖主代理按确认版复算。 |
| 04.2　按用户优先级比较效果，优势明显则采用，均未通过则退回或改派 | 部分 | `quality.select/retry` | 联测有同标准的 A、B、C 对照。`test_hash_drift_before_selection_can_be_reviewed_and_retried` 检查变更与改派。真实多案全败及多次失败后的根因分析尚未贯通。 |
| 04.3　互补时指定一名整合者，保留原稿、来源并独立复验 | 完整 | `quality.merge`，`P01-C-1.sources` | 联测 C 取 A 的标准库实现和 B 的直接复算，与 A 输出逐字节一致，与 B、手算的四项数值一致。合并版独立提交后再择优。 |
| 04.4　合并退步时回到最佳通过单版 | 仅演练 | `quality.select` | `test_rejected_merged_version_preserves_best_individual` 构造合并稿失败并采用 B。联测采用了 C，未经历真实退步。 |
| 04.5　仅发布一个采用版，写明理由，未采用稿保留且不反复派发 | 完整 | `selected`、`selection_reason`、`rejected`，`records.project` | 联测采用 P01-C-1，A、B 均标为未采用。另在内存中按联测 `select` 事件重建选择，确认现版 `subExcel.md` 含原选择理由。 |
| 04.6　已采纳版本返工时保留无关分支，重验下游及最终交付物 | 完整 | `quality.rework/integrate/assembled` | 联测首次集成的 `P03/verification.md` 被故意改动，验收拒绝。A-3 重做后重新集成，R1、R2 重新核验。登记定制文件会清空旧验收，后续改动会阻止交付，见 `test_assembly_resets_acceptance_and_detects_changes`。 |
| 05.1　每项需求有证据，每项任务唯一通过，无遗漏的纠偏、返工和下游 | 部分 | `quality.verify_selected/verify_integration/accept/deliver` | 联测 `selected` 与 `integration.sources` 一致，3 项任务、2 项需求均有对应结果。程序能检查记录齐备与字节一致，无法独立判断用户所见效果或未登记的偏差。 |
| 05.2　交付前四文件一致、所需 hooks 通过、看板呈最终状态、配置恢复 | 待用户授权 | `runtime.preflight(final=True)`，`quality.deliver`，`verify`、`receipts` | 四文件与看板分别验证，配置恢复见 C9。真实授权后还需检查适用的事件、确切代理轮次和模型恢复结果。联测终点不能视为正式交付通过。 |

**额外返工复核。** 在内存副本上用真实联测稿重新选择 P01-C-1，再让 P01 返工。新行 P01-C-2 保留原 A、B 索引，当前输入重新核对。P02 的采用结果保留，依赖 P01 的 P03 进入新轮。此项只验证记录和依赖变更，未创建新的原生代理。

## 补充提醒①–⑤

| 编号 | 状态 | 核对结果 |
| --- | --- | --- |
| ① | 完整 | 已对照三个独立原生任务，见开头三份 `trace-*.json`。另见[原生中断](evidence/native-interrupt.json)和[跨进程恢复](evidence/native-restart.json)。前者显式 `thread/resume` 返回 `-32600`，同线程下一轮仍能复述标记。后者启动第二个 App Server 后恢复测试线程并准确复述标记。在途子代理和本项目四文件能否随之恢复仍未知。 |
| ② | 部分 | 示例 Skill 作为候选，按实际产物寻找替代。关于“优先考虑有可靠使用证据且适合任务的方案”的原稿末句仍为**暂定理解**。 |
| ③ | 完整 | 首版自建独立 `swarm-it` 包，未修改所引用的原版技能。需要修改既有技能时先另建独立命名副本。`test_existing_skill_or_json_ambiguity_never_overwritten` 和 `test_explicit_merge_and_byte_for_byte_rollback` 核对安装冲突及原配置保护。 |
| ④ |  |  |
| ⑤ | 完整 | 开发、原生工具和生命周期核查限 Codex。未对其他代理平台作兼容性结论。 |

## 复核入口

从仓库根目录在 PowerShell 7 运行。前三条只读现有证据。单元测试在临时项目中执行，默认跳过需显式启用的宿主发现和全套事件回放。浏览器用例另需 Python Playwright 和可用的 Chromium 浏览器。

```powershell
python -B tools/verify_evidence.py
(Get-Content -LiteralPath docs/evidence/field.json -Raw -Encoding utf8 | ConvertFrom-Json).events | Format-Table at, key, kind, message -Wrap
(Get-Content -LiteralPath docs/evidence/field-browser.json -Raw -Encoding utf8 | ConvertFrom-Json).samples | Format-Table label, status, detail_open, phase
python -B -m unittest discover -s tests -v
python -B tests/browser_board.py
```

- 当前版校对试用可按[规划说明](../skills/swarm-it/references/planning.md)在空白项目复核。以 UTF-8 样稿和原稿摘要为输入，设 P01 两案分别逐句审读、用 Python 核对差异，P02 独立核对原稿摘要，P03 复核前两项的采用稿。运行 `validate`、`init`、`verify`、`watch`、`preflight`。未确认时应保持草稿，依赖就绪的分工不得派工。此试用不要求用户授权，也不产生正式执行证据。
- 复查 [`test_runtime.py`](../tests/test_runtime.py) 时区分真实磁盘和 HTTP 与模拟身份、信任和输入。复查 [`test_store.py`](../tests/test_store.py) 时按[存储报告](evidence/store.json)逐个核对并发、异常退出与修复项，勿在正式任务目录制造故障。
- [原生任务探针](../tools/native_probe.py)、[技能探针](../tools/activation_probe.py)、[中断探针](../tools/interruption_probe.py)和[重启探针](../tools/restart_probe.py)可核对观察方法。实际重跑会使用已登录账户和模型额度。只读现有日志即可审阅本次结果。
- [hooks 研究](research/hooks.md)给出隔离发现及回放步骤。正式核查按[安装与撤销说明](installation.md)和[事件验收手册](../skills/swarm-it/references/hooks.md)在用户审阅过的目标项目进行。[`verify_host.py`](../tools/verify_host.py)可只读复核已有证据。尚未发生的事件保留“未观察”。
