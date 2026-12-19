# SWARM_IT 0.5.0-rc3 数据接口

运行时只依赖 Python 3.11+ 标准库。安装前从仓库根使用 `python -B skills/swarm-it/scripts/swarm.py`，安装后从目标项目根使用 `python -B .agents/skills/swarm-it/scripts/swarm.py`。全局选项 `--root <目录> --run <编号>` 放在子命令之前。普通命令输出 UTF-8 JSON。输入不合法、门禁拒绝或 `ok=false` 时退出码为 2。应同时核对状态、证据及实际产物。

主代理可以对已逐项核验的同批结果使用 `review KEY pass --evidence 证据 --also KEY2 证据2` 或 `select KEY --reason 理由 --also KEY2 理由2`。同一操作中的任一项不符时整体回滚。失败复验单独登记。`--brief` 放在子命令前，保留当前轮次与待处理事项，完整历史用默认格式查询。

主代理用 `--brief pulse` 获取游标，之后用 `--brief pulse --since <cursor>` 读取变更，省略的未决项在 pending_changed 为 false 时沿用。仅在已确认的执行阶段、门禁正常、有在途工作且无待处置时使用 `--brief pulse --since <cursor> --wait 60`，最长 120 秒。返回后主动核查静默提交、超时和可补派项。批量 `--brief reserve` 返回当次预检摘要。存在 shared 时按[运行手册](../skills/swarm-it/references/operations.md)还原每张派工单。

## 计划输入

每个确认版至少 4 条独立路线，额外分工按需决定。只有实际提交并经主代理复验的不同原生线程才计入最终下限。并发槽位可少于 4。状态中的 `participation` 区分登记数、已复验数、累计在途峰值及尚缺人数。`init` 与 `revise` 允许先保存短缺的草稿，`validate`、`confirm` 和 `reserve` 检查下限。

预定横向互查可填双向 `peers`。未填时，同一需求或共同直接上游或下游也可自主联系。双方均须为在途的不同单案，彼此无直接或间接依赖，禁止竞争或合并者参与。正式输入仍来自 `depends`。详见[交接、拒收与纠偏](interaction.md)。

直接参考[可校验的完整 JSON](../skills/swarm-it/assets/plan.eight.json)。用 `validate plan.json` 获取规范化后的 SHA-256。UTF-8 可带 BOM。同名字段、额外字段、未知或重复引用、依赖环、无任务负责的需求均会被拒绝。

| 对象 | 必填字段及约束 |
| --- | --- |
| 计划 | `version`、`goal`、`planner`、`clarifications`、`requirements`、`tasks`。目标限 16,000 字符。需求和任务为非空列表。需求清楚时可省略 `clarifications` 或用空列表。仅记录真实澄清，按原字段计算计划指纹。 |
| 可选预算 | 顶层 `budget` 含正整数 `limit` 和工作区相对路径 `evaluator`。同任务跨版本共用已扣次数。使用[受管实验](../skills/swarm-it/references/operations.md#实验预算)时先核实脚本。 |
| 需求 | `id`、`text`、`acceptance`。用可观察的结果描述通过条件。 |
| 任务 | `id`、`title`、`requirements`、`depends`、`acceptance`、`variants`。依赖填前置任务编号，无依赖用 `[]`。 |
| 方案 | `id`、`tool`、`reason`、`checks`。检查点可为空，此时仅显示阶段。 |

编号使用 1 至 48 位 ASCII 字母、数字、点、下划线和短横线，以字母或数字开头，不以点结尾，避开 Windows 保留设备名。同组编号忽略大小写判重，引用要精确匹配。每份新方案使用独立版本号。任务、方案与轮次组成 `P01-A-1` 等唯一键。

## 新任务的授权读取和共享工作表

- `read KEY` 由已绑定的原生子代理本人运行。首次开工及压缩、中断、暂停恢复后读取四文件授权正文。`documents` 按文件名给出授权段，有更新时 `ranges` 给出各文件从 1 开始的行号。核对 `key`、`version` 和 `read_seq`。关键检查点、受阻、变更和提交前执行 `read KEY --delta`。未变部分沿用上次正文。`changed=false` 时不增加重复的读取记录，核查这次调用要对照宿主日志。丢失上下文时重新完整读取。仅查 `inbox`、哈希或 hook 摘要均无效。公共发现、相关同伴分享、新收件和纠偏会使已有读取失效。`contacts`、常规 `report`、`send`、`receipt`、`submit` 提示过期时先重读，暂停时的 `report --hold` 仍可回报。旧账本保留原有记录，新建任务启用授权段。
- `report KEY --current 工作 --completed 完成项及说明 --next 下一步` 更新本人工作表。可选 `--done`、`--file`、`--evidence`。求助用 `--blocker 原因 --help-request 所需协助`。最终用 `submit KEY --file 文件 --evidence 证据`。SQLite 串行写入，四文件和看板统一生成，禁止手改 Markdown。
- 主代理用 `finding public 事实` 发布本版全员可见的发现。子代理先查授权发现，`contacts` 查询本轮可联系对象，按需在 `report` 中加 `--share 非敏感发现`。竞争候选不得共享解法。点对点用 `send`、`receipt`，没有需求无需交流。共享目录不隔绝本机访问，禁止翻阅未授权内容。
- 绑定主代理可显式用 `usage` 刷新本机匹配线程的累计 token。`cached`、`input`、`output` 分别表示缓存输入、未缓存输入和输出。不可观测按未知处理。

## 状态与写入

- `intake` 记录原始请求，建立四文件。此时容量为 0，未生成任务图。`revise` 或直接 `init` 生成 `draft`。`confirm` 需当前完整指纹、用户明确确认和对应依据。每次修订都会撤销旧确认。
- `phase` 可为 `intake`、`draft`、`active`、`paused`、`integrating`、`delivered`、`cancelled`。后两项为终态。`plans` 可查看历史设计，`status` 可读取当前任务及全部轮次。`updated_at` 等时间使用带时区的 UTC。
- `seq` 标识任务状态提交顺序。已建任务的控制操作可在子命令前加 `--expect <序号>`。过期时应重读现场。每次回执不一定推进任务序号。`verify` 核对四文件，`receipts` 按事件和主体列出最近回读摘要及次数。需要纯只读检查时用 [verify_host.py](../tools/verify_host.py)。
- `watch` 返回一次调度建议。`dependency_ready` 反映依赖，`ready` 还考虑空位和已有门禁信息，`queued` 表示等待空位，`checks` 提醒主代理复核异常。`preflight` 和 `reserve` 都会重新检查实际环境。`reserve` 生成含验收、工具、输入和独立目录的派工单。原生调用由主代理完成。
- `watch` 和 `verify` 核查计划页期间若有新提交，通常会重新读一次。持续变化、已指定 `--expect` 或已有恢复备份时，返回 `state_changed=true`。这时 `watch` 清空建议，`verify` 返回 `ok=false` 和空 `verified`。请保留备份，重读状态和对应检查结果。
- 若 `init`、`revise`、`confirm` 或 `bind` 的写后摘要遇到更新，仍保留本次提交的 `seq` 和指纹，隐藏计划页链接。提交后无法核对序号时也隐藏链接。重读 `status` 和 `verify`，不要自动重放已提交的写入。
- 用 `start KEY AGENT --subject ID --also KEY2 AGENT2 ID2` 一次登记全部有效原生预留，更多项可重复 `--also`。各项须有独立的实际线程标识和显式许可。任一项不能匹配就不登记整批。消息续派单独登记。正式任务不能以本地串行代理替代原生分工。
- 单项原生续派带 `--subject ID`，用 `--via-message` 指明普通消息唤醒，用 `--via-followup` 指明显式许可。两者互斥。有空白预留和显式续派许可时，若有多名可复用线程，或失效合并稿仍持有续派许可，须明确标明方式。消息唤醒需要空目录，不认领登记前新增的停止回执。
- `stop KEY --not-started --reason <依据>` 仅限活动阶段，经主代理独立核实确实未启动、持有新建许可、尚未登记且目录为空的预留。其余线程的回执只允许在符合许可与启动时序的待登记项之间调整。无法确认时拒绝操作。来源失效时，`active` 阶段先登记同批有效线程，再为失效项核停并记录普通 `stop`。若已 `paused`，逐项核实所有保留预留已停工并记录普通 `stop`，再 `resume`。失效合并稿自动归档，仅对仍需推进的有效任务执行 `retry`。

### 恢复及交付检查

- `recover`、`bind`、`verify`、`watch` 在重建前检查 `--expect`。`backup` 给出首份差异副本，若还有 `backups` 则逐一核对。`diagram_issue` 表示计划页或序号需单独核实，写后摘要中的 `diagram` 暂为空。仅在最新序号稳定且页面确实不同或缺失时考虑恢复。`verified` 只包含四份记录。
- `watch.checks` 提示工作目录冲突和已登记交付物变化。`_final/` 下所有文件都须列入定制清单。`progress.md` 保留定制文件路径、长度和摘要。返工再重试时，`previous_sources_for_reference_only` 仅指向旧稿，不赋予其上游采用资格。
- 终态解绑后用 `--run` 查阅历史回执。此时 `verify_host.py` 按 `unattributed` 统计，不能判定主会话核验通过。

## 看板数据

`board start` 创建随机本机地址。浏览器每秒 GET 相对路径 `state`。由 [runtime.snapshot](../skills/swarm-it/scripts/swarm_it/runtime.py) 读取一致快照。页面无写入接口。只把文本当作数据处理。 `HEAD state` 校验同一快照、响应类型和 `X-Swarm-Run` 对应关系，用于发现目录混用。该摘要不能证明访问者身份。

| 字段 | 含义 |
| --- | --- |
| `id`、`seq`、`plan`、`fingerprint`、`confirmed` | 任务与确认版本。过期标记和门禁时效可能在序号不变时变化。 |
| `gates` | `hooks` 为 `unknown/blocked/verified`，`persistent` 为 `unknown/off/user/host`。另有 `board`、`issues`。页面不能证明未来事件已触发。 |
| `rows` | 历史轮次与当前轮次并存。每行含 `key`、`version`、`agent`、`directory`、`status`、`current`、`next`、`reported_at`、`blocker`、`stale`，未指派或未回报时相关字段可为空。 |
| 工作表与联系 | 对照 `completed`、`help`、`readback`、`contacts` 核实完成说明、求助、本人读取版本与时间、可联系对象。实际消息和已签收的文件交接另看 `coordination` 与消息记录。 |
| 进度与纠偏 | `done/total` 只统计实际检查点。`correct` 返回 `ack_id`。`corrections` 记录各条指令、编号、回执和复验。工作者按序 `report --ack-id C1 --ack "实际复述"`。 |
| 证据与选择 | `artifacts` 含相对路径、大小和 SHA-256。`evidence`、`review`、`history` 和 `sources` 记录证据、复验、行历史和来源。`selected` 将任务编号映射到唯一采用轮次。`integration` 和 `acceptance` 记录集成与逐项验收。 |

页面省略原始请求副本、确认原文、发现清单、临时配置、派工许可和底层身份字段。`events` 仅显示筛选后的最近 150 条。计划、代理显示名及产物证据仍可能含敏感信息。仅在本机查看，勿转发地址。完整动作和边界见[运行手册](../skills/swarm-it/references/operations.md)和[已知限制](limitations.md)。
