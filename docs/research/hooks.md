# Codex hooks 的实测边界

核对日期为 2026-12-17。对象为 Windows 桌面应用附带的 `codex-cli 0.178.0-alpha.5`。此页只覆盖 Codex，关联主设计第 02、03、05 节及图中“任务预检与并行判断”“四文件与 hooks 全程有效”“复查”“验收通过”。[原生协作与持久模式](agents.md)单独记录。

## 1. 官方明确支持的能力

[Hooks 指南](https://learn.chatgpt.com/docs/hooks)列出用户级、可信项目级、插件和受管配置源。项目在 `.codex/hooks.json` 声明，或在同级 `config.toml` 使用 `[hooks]`。多源匹配时会共同运行，同一事件的多个命令可并发启动，不能假设其他 hook 已先写完文件。非受管定义需单独通过 CLI `/hooks` 或桌面设置的 Hooks 页面审阅。项目可信和每项命令可信是两个条件。

[App Server 文档](https://learn.chatgpt.com/docs/app-server)给出 `hooks/list`、`skills/list` 及同步 hook 的 `hook/started`、`hook/completed` 通知。目录列表用于发现，通知需要客户端连接相应线程。另启检查进程不能订阅现有桌面对话的完整事件流。

## 2. 同版本源码核查

以下链接锁定与本机版本号相同的上游标签。它们解释设计选择，无法证明桌面私有构建每一条分支均已运行。

| 项目 | 核查结果及工程影响 |
| --- | --- |
| [事件名与匹配器](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/hooks/src/lib.rs#L27-L59) | 共 14 个事件，其中 9 个使用 matcher。SWARM_IT 选 12 个同步事件。两个模型请求事件只适合诊断，不能据此判断模型已读到四文件，首版也无需采集费用和模型请求信息。 |
| [配置发现与信任](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/hooks/src/engine/discovery.rs#L861-L971) | 受管策略可排除项目 hook。启用标志、来源、可信状态分别检查。命令摘要依赖[规范化后的定义](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/hooks/src/engine/discovery.rs#L1061-L1115)，项目脚本内容未自动纳入定义。因此安装时把脚本树摘要写入命令，执行前再比对，更新需用户复核。 |
| [Windows 命令](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/hooks/src/engine/command_runner.rs#L456-L523) | [会话 shell](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/session/mod.rs#L6925-L6958)决定语法。Windows 可能使用 PowerShell 或 cmd.exe，`commandWindows` 生效时取代 `command`。本机验证 PowerShell 路径。其他 Windows shell 需单独验证，不做静默切换。 |
| [上下文注入](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/hooks/src/events/session_start.rs#L218-L307) | 用合法的 `hookSpecificOutput.additionalContext` 发送有上限的摘要。`SubagentStart` 返回 `continue=false` 不能阻止启动。决策应在派工前完成，已知偏差可在 `PreToolUse` 额外禁止相应调用。工具覆盖不是完整沙箱。 |
| [压缩与恢复](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/compact.rs#L204-L242) | `PreCompact` 保存检查点，`PostCompact` 记录结果，二者的 `trigger` 可为 `manual` 或 `auto`。根线程[压缩落盘后排队](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/session/mod.rs#L5603-L5616)，下一次模型请求前由 `SessionStart` 的 `source=compact` 再注入，普通恢复为 `resume`。仅发起压缩可能失败，不能提前登记后两个事件。 |
| [子代理起点](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/hook_runtime.rs#L143-L180) | 新建或 fork 的工作线程首轮触发 `SubagentStart`。子线程自身 resume 或 compact 不应依赖根会话的 `SessionStart` 机制，可借下一次受支持的工具或用户事件重新回读。内部辅助代理并不全部暴露生命周期。 |
| [关联与停止](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/hook_runtime.rs#L442-L514) | `agent_id` 使用[线程标识](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/hook_runtime.rs#L1196-L1226)，可与模型看到的别名不同。托管场景的 `session_id` 可能指向根，不能用其推断直接父级。`SubagentStop` 可发生多轮，不能自动通过验收。 |
| [中断](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/hook_runtime.rs#L523-L618) | `Interrupt` 和 `SessionEnd` 面向主线程，默认一秒，最长三秒。`SessionEnd` 忽略 stdout。进程崩溃或断电时没有末尾事件保证，需要独立持久化和恢复校验。 |

## 3. 本机实验

独立临时目录使用空白 `CODEX_HOME`，没有复制登录凭据、变更现有信任或执行授权操作。通过 `codex app-server generate-ts --experimental --out <临时目录>` 检查 `HookMetadata`、`HookEventName`、`HooksListParams` 与 `SkillMetadata`。随后用默认非实验协议运行 `codex app-server --stdio`，发送 `initialize`、`initialized` 后查询。

| 实验 | 实际观察 | 结论范围 |
| --- | --- | --- |
| 独立探针在用户层和未可信项目层各放 14 个事件 | `hooks/list` 按 `cwds` 列出 14 个用户层定义，错误和警告均为 0，全部 `enabled=true`、`trustStatus=untrusted`、`async=false`。Windows 返回选中的 `commandWindows`。`thread/start` 创建临时只读线程后，用同服务 `threadId` 查询得到相同结果 | 未发现项目层，启用不能替代信任。探针未生成触发标志。该实验未启动模型轮次，单独创建线程也不足以证明事件应当触发 |
| 关闭临时资料中的 `features.hooks` | 两种查询均为 0 条，`skills/list` 仍发现项目测试 Skill | 可以区分发现 Skill 与发现 hook。零条还可能表示层未加载或受管策略限制 |
| [自动回归](../../tests/test_hooks.py)使用实际生成的 12 项命令和隔离 Skill 样例 | 原生 App Server 发现 12 项用户层定义，返回 12 项未信任状态，严格项目检查拒绝放行。`skills/list` 的 `forceReload=true` 得到 `scope=repo`、正确路径和启用标记。再次禁用后变成 0 项 | 证明协议和加载行为。测试样例不证明真实 Skill 被模型调用 |
| 自动回归通过真实 PowerShell 运行生成命令，输入构造的事件 | 中文、空格、单引号、`&` 和 `$()` 目录下参数原样传入。修改深层脚本后原命令拒绝启动 | 这是命令执行与输入回放，无宿主生命周期证明 |
| [完整安装包的命令回放](../../tests/test_install.py) | 首次绑定下 12 个事件共 13 次输入，`SessionStart` 两次，其余各一次。回执完整，四份投影一致。未预留时拒绝派工，压缩后回读暂停状态。真 CLI 发现完整项目 Skill，未可信项目 hook 仍不放行。另在接管后回放一次新线程的 `SubagentStart`，只读核查保留旧停止证据，提示新线程仍缺对应停止回执 | 临时工程的输入和线程身份为合成数据，命令、文件和数据库为实际执行。全量回执不授予宿主信任 |
| 本次研究子对话 | 收到多次已有 planning-with-files 的上下文数据块。父代理更新计划后，后续数据块的长度与内容摘要发生变化 | 说明本会话中既有机制有动态回读现象。不能外推新项目全部 12 项已生效 |

同一原生协作任务中的环境标识对照结果为**子线程的 `CODEX_SESSION_ID` 和主线程 `CODEX_THREAD_ID` 的摘要相同，子线程的 `CODEX_THREAD_ID` 不同**。见同版 [根会话身份初始化](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/session/session.rs#L1083-L1115) 与 [shell 会话标识](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/exec_env.rs#L30-L43)。常规工具回调[按线程来源选取可选的代理字段](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/hook_runtime.rs#L247-L263)，不能保证所有托管工作者都能仅凭工具事件完成归属判断。

在仓库根目录运行以下 PowerShell 命令可复现 12 项配置的真实发现、关闭对照、命令回放及模拟故障检查。临时上下文仅在测试进程内设置，测试不会启动模型任务。

```powershell
python -B -c "import os,unittest; os.environ['SWARM_IT_TEST_CODEX']='1'; unittest.main(module=None, argv=['unittest','discover','-s','tests','-p','test_hooks.py','-v'])"
python -B -c "import os,unittest; os.environ.update(SWARM_IT_TEST_CODEX='1',SWARM_IT_TEST_HOOK_REPLAY='1'); unittest.main(module=None, argv=['unittest','discover','-s','tests','-p','test_install.py','-v'])"
```

## 4. 尚待验证与不可替代的授权

新 hook 的用户信任、特定桌面会话的实际触发、压缩前后连续通知和模型接收结果需在授权后观察。`hooks/list` 和本地回执不能单独提供端到端证明，原始 stdin 也不带可由项目自行验证的平台签名。应结合客户端事件、回执时间与版本、四文件摘要及模型可重述的新检查点核对。没有证据的行为保持待验证。具体步骤见 [运行核验](../../skills/swarm-it/references/hooks.md)。

## 5. 原生工具覆盖与漏报边界

[官方工具覆盖](https://learn.chatgpt.com/docs/hooks#tool-coverage)描述一般行为。以下为 `0.178.0-alpha.5` 源码的可达分支，需要加载项目配置、信任对应命令、匹配事件并实际执行到该分支。SWARM_IT 还要求输入目录在项目内且会话已绑定。

| 路径 | 回调何时可达 | 不能由此推出什么 |
| --- | --- | --- |
| `functions.exec` 与 `functions.wait` | [外层 JS 执行](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/code_mode/execute_handler.rs#L221-L250)使用 `Custom`，[默认前后处理](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/registry.rs#L157-L174)只接收 `Function`，[等待也不生成回调](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/registry_tests.rs#L924-L941)。[嵌套工具](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/code_mode/mod.rs#L355-L442)按自己的运行时重新派发 | 纯 JS 计算没有这一对前后事件。不能按外层调用次数统计工具进度 |
| `tools.exec_command` | [有效命令的前置事件](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/handlers/unified_exec/exec_command.rs#L415-L444)名为 `Bash`，本地 `cwd` 可能是所选工作目录。进程结束且保留原命令时才有[后置响应](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/context.rs#L497-L547)。[轮询](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/handlers/unified_exec/write_stdin.rs#L150-L165)可交付原命令的后置事件 | 长命令首次返回时可能只有前置事件。审批拒绝、取消或工具错误可能缺后置事件。命令实际执行后非零退出也能产生后置事件，不能据此验收 |
| V2、V3 协作工具 | [V3 复用 V2 函数处理器](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/spec_plan.rs#L1789-L1975)。前置可达，[后置](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/registry.rs#L1311-L1381)还要求结果被视作成功并能编码。[默认命名空间](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/config/mod.rs#L287-L295)经[无分隔拼接](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/mod.rs#L63-L79)可产生 `collaborationspawn_agent` 和 V2 的 `collaborationfollowup_task`。派工检查覆盖这两种形式 | `Agent` 匹配别名仅由普通或 V1 的 `spawn_agent` 特殊分支提供。自定义命名空间可能改变实际名称。V3 直接通信开启时，[`send_message` 可唤醒空闲工作者](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/tools/handlers/multi_agents_v2/send_message.rs#L35-L46)，无 `followup_task`。普通通信也使用此接口，回调无法可靠判断对方是否空闲。主代理必须先核实状态，再为新工作预留 |

**子代理生命周期。** [首次运行](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/hook_runtime.rs#L143-L212)需消费 `startup` 或 `fork` 来源。仅创建线程、续派同一线程、子线程自身压缩或恢复不会保证出现新的 `SubagentStart`。首次回合在投递前取消、代理属于内部辅助类型或命令未执行也可能没有回执。[正常回合结束](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/session/turn.rs#L924-L968)或[完成分支](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/session/turn.rs#L1215-L1228)会走停止处理。其他 hook 要求继续时可再次出现停止事件。[提前返回](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/session/turn.rs#L718-L764)、[终止错误](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/core/src/session/turn.rs#L1097-L1144)、外部中断和崩溃均不能保证有 `SubagentStop`。核实原生状态并保留现场，缺证据时暂停该轮验收，按需重新派工。

**真实对照。** [比较](../evidence/native-compare.json)、[纠偏](../evidence/native-steer.json)、[恢复](../evidence/native-resume.json)中可见协作工具和子代理活动，未见对应项目回调。实验时用户层工具匹配器只覆盖 shell 和编辑，也没有注册子代理起止事件。[Skill 触发实验](../evidence/skill-activation.json)有 8 次用户层 `preToolUse`、3 次 `permissionRequest`、8 项失败的命令执行和 0 次 `postToolUse`。这些日志只能证明所列现象，不能证明自有回调已工作或协作调用不支持回调。

**授权结论。** [同版加载流程](https://github.com/openai/codex/blob/rust-v0.178.0-alpha.5/codex-rs/hooks/src/engine/discovery.rs#L940-L975)先列出定义，再决定是否加入执行队列。空白隔离环境没有对本项目命令的既有授权。遵守用户限制时，无法在未获用户信任的普通项目中完成自有 hook 的真实宿主触发。应在用户审阅后通过真实会话和 [只读核查工具](../../tools/verify_host.py)复验，保留未观察与历史回执的区别。
