# DSH 插件与核心约定

仅由隔离工作区的插件桥调用。DSH 工具接收 `args: string[]`，桥锁定工作区并从真实插件上下文填充进程变量 `SWARM_IT_HOST=dsh`、`SWARM_IT_DSH_ROOT_ID`、`SWARM_IT_DSH_AGENT_ID`，根代理两项 ID 相同。工具参数不能指定身份、宿主或事件。项目账本在 `.swarm-it`，任务记录 `host=dsh`，与 Codex 会话和任务分开。原始宿主 ID 用 `store.dsh_identity(host_id)` 映射为内部 64 位摘要，`identify` 仅输出前 16 位。

## 事件

插件桥传 `runtime.dsh_event(root, event)`。字段为 `root_id`、`agent_id`、`event`，工具事件另传 `tool_name`，原始 ID 使用真实宿主值。事件名为 `start`、`tool_start`、`tool_end`、`stop`。子代理启动和停止按 ID 区分。仅在宿主有对应证据时可额外传 `interrupt`、`compact_start`、`compact_end`、`restore`。仅传已发生事件，同一事件只处理一次。原生插件日志由桥保存，核心 receipts 表示四文件回读时刻，不能用历史重放刷新回执。

桥仅提交已绑定任务的事件，附带 `run`、`uid`（64 位十六进制摘要）及 `at`（原生毫秒时间戳）。插件在 `subagent`、`subagent_fork` 执行前同步调用 `tool_start`。正式派工只允许独立的 `subagent`，避免继承未授权的竞争方案。非空 `deny` 或拦截执行出错时拒绝派工。正常返回可含 `context`、`warning`、`deny`。普通消息并非派工。受管计费入口需要相应工具执行前的可审计参数，`tool_input` 不落盘。

## 核验

`dsh.EVENTS = ('start', 'tool_start', 'tool_end', 'stop')`。由 `dsh.inspect(root)` 提供 `ok`、`skill`、`errors`、`hooks[event].ok`、`version`、`capacity`、`persistent` 和 `profile`。后者含 `source='dsh'`、`model`、`effort`。缺少模型或用量证据时不读取 Codex。持续状态为 true、false 或 null，明确不可持续时拒绝，不能观测时只能通过本次会话真实的用户确认记录。DSH 不宣称已开启 Codex Persistent。

预检核实插件注册、主会话近期工具前后回执、已确认方案、持续状态、容量、看板。每个正式任务至少四名不同原生代理。主代理先 reserve 再真实派工，子代理 identify，主代理以 start 绑定对应回执。交付须核对实际停止或已核实的中断、本人提交、独立复验和完整验收。子代理可以凭根会话找到当前任务，保留原来的授权读取、横向交接和竞争隔离。

## 事件时序与身份握手

- 建档时，插件可以在真实启动事件上标注 `source=activation`。冷启动事件晚于建档入队时，未派工草稿保留原状态。会话恢复、压缩和中断仍须重新核验。启动前的请求不能替代建档后的工具回读。
- 主代理预留后派出独立子代理。子代理通过 `identify` 报告短标识。主代理用 `start KEY W1 --subject ID` 登记，也可以用 `--also KEY2 W2 ID2` 同时登记本批剩余全部预留。每位子代理在登记后自行 `read KEY --host-profile`。
- 子代理在身份交换后过早停止时，仍应先关联真实启动和停止回执。主代理随后用 `stop` 说明原因，`retry` 创建新轮次，再为新轮次预留。优先改派独立代理。
- 如果宿主可以唤醒原代理，应在新预留后唤醒，并取得当事人的新 `start` 或 `tool_start` 回执。主代理保留原别名和标识，用 `start NEW_KEY W1 --subject ID --via-message` 重新绑定。只有主代理发出的 `send_message` 不构成唤醒证据。新一轮需重新读取四份记录。
- 核心在同一 SQLite 事务中登记事件摘要和状态变更。过期、重复、与当前任务或执行身份不符的事件不能更新门禁。读取历史事件不能延长回执有效期。
- 压缩完成后，主会话必须通过新的工具前后事件重新核对四份文件。成对的压缩事件连续且回读成功时，无需再等一次独立的会话恢复通知。任务保持暂停，重新核实持续执行依据、在途工作并 `resume` 后才可派工。
