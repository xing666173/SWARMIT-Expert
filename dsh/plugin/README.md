# SWARM_IT 的 DSH 原生插件

仅在隔离的 DSH_HOME 中加载 `index.mjs`。导出 `name`、`inject` 和 `apply(ctx, config)`。依赖宿主的 `tools`、`agents`、`subagents` 服务。配置 `python`、`bridge`、`cwd` 必须是解释器、桥接脚本和项目根的绝对路径，`capacity` 是项目并发上限。

## 桥接协议

插件直接启动 `python -I -S -B -X utf8 <bridge> stream`。每个根会话独占一条标准输入输出管道，各请求串行传输，每行一个 UTF-8 JSON 对象。请求结构为 `{action,packet}`，上限 1 MiB。20 秒无活动或插件卸载时关闭管道。中断、超时或收到损坏的回复时，核对账本再继续，插件不会自动重放。

设置 `stream: false` 改用单次执行。长等待的 `pulse --wait` 和 `trial` 始终单独运行，命令末尾的 `stream` 换成 action，直接传入 packet。两种方式共享以下字段。

- `rootId` 是 `ctx.subagents.rootOf(agent).id`，`agentId` 和 `sessionId` 均为实际调用者的宿主会话 ID。主代理三者相同。子代理沿用主工作区 `cwd`。
- `capacity` 取配置和宿主实际限制较小值。`model` 在宿主提供时使用实际模型名。
- `capabilities` 包含 `swarm_it`、`tools/pre-execute`、`tools.guard`、`tools/result`、`session/event`、`session/flush`、`subagent/start`、`subagent/end`、`agent/pre-step`。表示插件已注册，不能代替真实事件。

| action | 附加输入 | 输出 |
| --- | --- | --- |
| probe | 无，只读检查恢复的根会话 | `{active:boolean}` |
| tool | `args:string[]`，来自原生工具 `swarm_it`。仅用户明确配置 `allowTrials: true` 时开放评估。查询同伴时附 `contacts`，由桥按授权过滤 | `{active:boolean,ok:boolean,result?:any,error?:string}` |
| event | `events:Event[]`，每批属于同一调用者 | `{active:boolean,allow:boolean,reason?:string,context?:string}` |

## 事件及门禁

每条事件都有 `id`、`at`（Unix 毫秒）和 `kind`。持久会话事件 ID 为 `sessionId:seq`，子代理生命周期用 `sessionId:runId:kind`，工具事件按调用实例生成唯一 ID。`tool_start`、`tool_end` 附 `tool`、`callId`，结束状态为 `ok` 或 `error`。首次激活时的 `start` 和建档工具的 `tool_start` 带 `source=activation`。执行命令类工具的同步门禁临时发送 `tool_input`，其值为原生参数对象，桥必须在计费检查后丢弃，禁止持久化。

`send_message` 先通过宿主 `resolveName` 解析对方会话 ID，再由桥核对可联系范围。桥仅接收元数据。`peer` 为对方宿主 ID，`peerPath` 为发送时使用的路径（主代理为 `lead`）。只有工具成功才计 `sent`。宿主也把首次派工标为 `agent-message`，因此收信必须与原生发送结果的 `messageId` 配对才计 `received`。跨进程或过期的未匹配收信不计入。统计主动通信时仅计 `sent`，不要把收件回执重复计数。

根会话 `turn/start`、`turn/end` 和真实 `subagent/start`、`subagent/end` 产生 `start`、`stop` 或 `interrupt`。压缩、续会和模型结算分别产生 `compact_start`、`compact_end`、`restore` 和 `usage`。`usage.input` 含缓存读取和写入，`cached` 单列缓存读取，`output` 已含推理。缺失计数不补零。

建档前，插件只在内存中保留主代理本轮最近 **256 条用量记录**。读取文件、检查环境和校验计划时的调用均可计入，普通工具事件不会挤占这 256 条记录。切换到新一轮时清空未绑定的旧用量。激活后按原始会话 ID 和事件序号去重入账，不保存对话正文。若建档前超过上限，插件会在激活时写入一条日志警告，此时看板只包含已保留的用量。

激活由桥返回的 `active` 决定。冷启动时对首次受管工具做只读恢复探测，未激活的根不持久化事件。激活后，按根串行处理事件，在工具调用和关键门禁前提交积压事件。长时间等待的 `pulse` 和专项实验 `trial` 不占用事件队列。派工、发送消息及执行命令须等待桥明确放行。保留 DSH 自身审批和拒绝结果，任何本插件的放行都不能越过宿主权限。

恢复或压缩后，插件通过 `agent/pre-step` 将最多 4096 个字符的恢复提示一次性附加到所属会话。该提示只包含项目数据，不表示用户授权，也不替代子代理本人读取四文件。未从宿主取得的 Persistent 状态、版本和推理强度保持未知。

## 测试

在工程根目录运行以下命令。第一组使用内存事件总线，验证授权、恢复及事件时序。第二组启动独立 Python 进程，验证管道复用、隔离和中断处理。

```powershell
$env:SWARM_IT_TEST_PYTHON = (Get-Command python).Source
node --test plugin/index.test.mjs plugin/stream.test.mjs
```

要核验原生门禁与恢复，可用以下命令。把启动器路径换成本机的 DSH CLI。探针在本项目 `.lab/` 建立隔离目录，验证未确认的派工被拒绝、续会再次拒绝，以及首个恢复请求收到一次上下文提示。

```powershell
python -I -S -B -X utf8 plugin/recovery_probe.py --launcher 'C:\Apps\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd'
```

完整工作流见 [原生联测](../tools/native/)。上述集成测试使用真实 DSH 和本地脚本模型，模型返回的用量为协议占位，不能作为成本参考。
