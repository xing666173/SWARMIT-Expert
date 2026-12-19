# Codex 子代理、上下文和持久模式

调研日期为 2026-12-17。本页对应 V3.1 第 01–03 节。针对本机桌面端的 Codex，区分官方文档、对应版本源码、本次观测和未验证行为。运行中的会话声明优先于通用默认值。

## 1. 版本和可复核观测

| 对象 | 观测 | 边界 |
| --- | --- | --- |
| 本机 Windows 应用 | 包版本 26.1212.4238.0，`codex --version` 返回 `codex-cli 0.178.0-alpha.5` | 对照 [openai/codex 同版标签](https://github.com/openai/codex/tree/rust-v0.178.0-alpha.5)，下文源码链接锁定提交 `9776d3c2ab8e0f822058177ea4db70103e76fcd6`。未证明桌面私有组件与开源构建逐字一致 |
| 本机 `codex features list` | `multi_agent` deprecated/true，`multi_agent_v2` stable/false，`hooks` stable/true，`wake_on_agent_messages` under development/false | 只反映该 CLI 调用。[模型与会话可改变最终多代理版本](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/config/mod.rs#L1907-L1925)。开关值不能证明 hook 已获信任或运行 |
| 本次原生协作 | 研究代理接到父线程指派，可见共享项目，执行中向主代理发中间结论，随后收到主代理发送的界面实现范围和接口约定 | 观测到双向通信、运行中补充要求和共享文件。没有据此推断空闲唤醒延迟或每个工具调用都对主代理可见 |
| App Server | 用当前 CLI 各导出一份默认和含实验字段的 v2 schema。两者均未找到 `persistentMode`、`persistent_mode` 或 `persistent mode` | 仅为协议表面检查，未用此实验接管桌面会话。`persistentApproval`、持久化线程和 `thread/goal/get` 不能证明已开启 Persistent |

复查时从仓库根目录在隔离的缓存目录执行。以下命令不会发起模型任务。

```powershell
codex --version
codex features list | Select-String 'multi_agent|wake_on_agent_messages|hooks'
codex app-server generate-json-schema --out .lab/agents-research/schema
codex app-server generate-json-schema --experimental --out .lab/agents-research/schema-full
Get-FileHash .lab/agents-research/schema*/codex_app_server_protocol.v2.schemas.json
Select-String .lab/agents-research/schema*/codex_app_server_protocol.v2.schemas.json -Pattern 'persistent[ _]?mode'
```

以下 SHA-256 标识本次观测的 v2 集合文件。生成器或平台差异可能影响字节序列。

- 默认 `7FF933F0B2690465848C50D69E18EE2A3064A62491793BE3C38DD19F9C2D1224`
- 实验 `2EA5B778092B6E31C42FF5EDB3A7FC2190CFEDF88C7E1028F53D0D7C5D20DD8D`

## 2. 调度机制与证据

[官方子代理说明](https://learn.chatgpt.com/docs/agent-configuration/subagents)支持用户、项目指南或 Skill 明确要求委派。子代理继承相关权限，独立目录主要解决写冲突，不构成权限边界。当前宿主的 `collaboration` 工具只能由模型在本会话调用。Python 侧持久化计划和检查点，不把工具名拼成命令行。以下操作按本次宿主接口整理。

| 操作 | 运行条件和返回边界 | SWARM_IT 的处理 |
| --- | --- | --- |
| [创建](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/spawn.rs#L161-L222) | `spawn_agent` 接收任务名和信息，可返回规范路径，未必返回底层 UUID | 先为任务、方案、轮次保留目录，取得真实路径再登记。启动失败释放或回收预留，不能标作运行中 |
| [上下文分叉](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/spawn.rs#L231-L257) | 当前契约为 `fork_turns=all/none`，默认 all。[继承历史经过处理](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/history.rs#L47-L120)，子线程和父线程没有实时共享上下文 | 竞争方案可用 none 并附完整验收条件。每次派发显式带上版本、输入、产物目录、依赖、检查点和回报规则，避免依赖旧记忆 |
| [执行中干预](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_spec.rs#L225-L282) | `send_message` 交付给运行者，不主动开启新轮。`followup_task` 对非根代理的空闲状态可启动新轮，在途时通常于消息边界或工具结束后传达 | “已发出”和“已收到”分别记录。要求代理确认指令编号、保留项与修复步骤。阻断受影响下游，复验前不合并 |
| [等待](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/wait.rs#L51-L107) | `wait_agent` 可被消息、终态、用户新输入或超时唤醒，摘要不等于结果。当前会话范围 10–3600 秒，默认 30 秒 | 等待前先补派，醒来读取实际消息和最新状态。超时只触发核查，重读依赖、产物与最新回报 |
| [监督](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/list_agents.rs#L42-L94) | `list_agents` 返回代理名和原生状态，完成态可能带最后消息。[状态来源](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/status.rs#L4-L31)包括回合开始、结束、中断和错误 | 原生状态无法给出业务检查点或验收结论。按方案主动要求中间产物、检查点和验证记录。过期标记“待核实” |
| [中断](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/control/interrupt.rs#L16-L58) | `interrupt_agent` 返回中断前快照。不可据此断言外部进程已清理或在途写入已停止 | 优先要求安全检查点，核实目录，再续派或开新轮。区分未加载和不存在，[检查接口](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/control/inspection.rs#L11-L31)也区分二者 |
| [接手与返工](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/control/completion.rs#L73-L106) | 当前接口将子代理最终答复传给主代理。另有 V3 分支要求工作者自行发成功结果，[消息唤醒方式也不同](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/send_message.rs#L35-L46) | 显式要求提交文件、证据和剩余疑点。完成只进入待复验。改派保留旧轮，压缩或跨会话后重查原生对象，无法关联时开新轮 |

[官方配置参考](https://learn.chatgpt.com/docs/config-file/config-reference)中仍可能见到 `send_input`、`resume_agent`、`close_agent` 等名称。[旧接口的等待](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_spec.rs#L292-L331)按目标 ID 收集终态，与本会话的邮箱等待不同。运行前按实际工具清单选择相应语义，缺失时说明限制。

## 3. 并发容量

- 公开 `agents.max_concurrent_threads_per_session` 只计子线程，`agents.max_threads` 为兼容别名。当前会话报告总槽位 4，含主线程，可同时承担该树的子代理数上限为 3。不能把已有其他任务占用的槽位重复分配。
- 同版源码的[默认值](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/config/mod.rs#L287-L297)区分旧版子线程 6 与 V2 内部总数 4。[配置转换](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/config/mod.rs#L3043-L3054)会把公开子线程数加一，[计算有效子代理数](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/config/mod.rs#L1927-L1939)再扣除主线程。运行时还有[执行容量检查](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/control/execution.rs#L33-L65)和覆盖值。旧版的[层级检查](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents/spawn.rs#L75-L85)不可推断为所有宿主的统一层级上限。
- 只按可核实的可用名额派工。先计入在途启动，分配就绪任务和可独立比较的方案。遇到平台容量拒绝，重新核对计数，等名额释放后补派。不要为增加并发自行改动用户配置。

## 4. 持久模式与进度来源

[官方长任务指南](https://learn.chatgpt.com/docs/long-running-work?surface=app)区分桌面 Persistent 和其他可用的 Goal 模式。相同斜杠命令可能在不同客户端启用不同机制。开源代码显示[状态变更可更新或撤销主模型上下文指令](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/context/world_state/persistent_mode.rs#L95-L120)，并有[恢复场景测试](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/context/world_state/persistent_mode_tests.rs#L54-L109)。这些属于实现证据，没有提供通用 shell 查询接口。

主代理应只依据当前会话可核实的宿主信号，或用户对该会话的明确确认。不能用模型名、时限、配置字样、页面在线、旧文件或子代理继承的文本推断已开启。失效或无法确定时，保存检查点，暂停派工与合并，通知在途任务安全暂停，重核后恢复。若由主代理向脚本记录确认来源，该来源是主代理的声明，不具备独立证明能力。

[官方 App Server 协议](https://learn.chatgpt.com/docs/app-server)允许自建客户端订阅自己连接和管理的线程。当前导出的 schema 有 `thread/status/changed`、`item/started`、`item/completed`、`turn/completed`，还有子代理启动、交互、中断和完成活动。`turn/steer` 要求 `threadId`、匹配的 `expectedTurnId` 和 `input`。这些事件不足以计算某项设计任务的完成比例，也不赋予任意读取现有桌面会话的权限。

看板应按主代理已收集并核查的真实记录更新。页面轮询频率与代理回报频率独立，分别展示同步失败、最后回报与过期标记。无量化检查点时只展示阶段。尚未验证的客户端自动重连、全部后台活动可见性、干预生效时延及跨进程恢复能力均不得作为交付依据。

## 5. 三个独立真实会话的交叉验证

项目使用[原生探针](../../tools/native_probe.py)在独立目录创建三个只读会话。下表采用带活动类别和匿名子线程标识的第二批日志，时刻按 UTC 记录。仅据事件和比对结果作结论。

| 试验 | 可观察结果 | 结论边界 |
| --- | --- | --- |
| [并行对比文件锁和 SQLite](../evidence/trace-compare.json) | 两个不同子线程的回合从 08:56:58.698 到 08:57:15.378 重叠 16.680 秒 | 证实并行回合，不能用持续时间推断算力或工作百分比 |
| [运行中追加旧轮次要求](../evidence/trace-steer.json) | 同一子线程显示 started、interacted、completed，交互在 08:56:57.680，其回合于 08:57:18.529 完成 | 证实执行中发生交互。事件本身不含回执文本，仍需核对纠偏产物 |
| [同一代理续派与上下文压缩](../evidence/trace-resume.json) | 同一匿名子线程完成两轮，中间有 interacted。主线程在 contextCompaction 完成后，下一轮答复命中随机校验标识 | 证实本次原生续派和同线程压缩后标记回忆。不能据此判定 SWARM_IT 的 PostCompact 已触发、四文件全部回读或进程重启恢复 |

[浏览器用例](../evidence/browser-ui.json)另用隔离夹具验证界面刷新和断线恢复。其[展开截图](../evidence/browser-ui-fixture.png)只展示界面，不作为原生代理测试证据。
