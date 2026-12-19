# DSH 原生多代理验证

实测使用本机 DeepSeek Harness 0.3.0-rc.3 的 headless CLI。三次会话各用独立的工作区和 DSH_HOME。原生工具执行、派工、收信、唤醒、读文件和任务版本检查均由 DSH 完成。模型端由本机回环服务按脚本生成 Messages SSE 响应。工具参数可对照 [DSH 工具目录](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/tool-catalog.md)。

| 独立会话 | 观察依据 | 结果 |
| --- | --- | --- |
| Capacity | 保持 8 个独立子会话的首轮请求同时在途，主代理读取 `list_agents` 并尝试增派第 9 人。随后各自用 `read` 读取一个分片并返回小计。 | `running=8, limit=8`，第 9 人被拒。主代理收到 8 份小计，逐一核对，合计 240。 |
| Messaging | alpha 从 `list_agents` 获取 beta，双方用 `send_message` 往返。alpha 向 lead 汇报，收到修改指令并结束。lead 再通知 alpha 复查。 | 每次均在接收方输入中匹配发送者和完整正文。主代理 `wait_agent` 被唤醒。已结束的 alpha 收到新指令，原历史仍在。 |
| Team | 在本会话的临时 patch 开启 Agent Teams 和 `interrupt_agent`。子代理认领任务、提交过期版本、用当前版本完成。主代理中止另一个等待中的子代理。 | 版本 1 → 2 → 3，过期提交被拒。主代理通过 `team_task_get` 看到 completed 和正确 owner，同时收到另一名子代理的停止通知。 |

本机默认 headless 未提供 `interrupt_agent` 和 Agent Teams。其他配置需要按工具实际可见性选择。等待工具的 `timeout_ms` 取值为 10000 至 3600000。收到发送成功回执时，只能说明工具接受了请求，是否读到及采纳要另行核验。

## 复跑

在仓库根目录运行下列命令，将启动器替换为本机受信任的 DSH CLI。脚本只使用 Python 标准库。

```powershell
python -B -X utf8 tools/native/probe.py --launcher 'C:\Apps\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd' --lab .lab/dsh-native
```

每次在指定目录下新建 `native-*`，写入 `summary.json`，按会话保留 `root.jsonl`、`stderr.log` 和隔离宿主记录。脚本把子进程的用户、配置和临时目录重定向到本次目录，模型地址只指向 `127.0.0.1` 的临时端口。无需登录用户账号或改动全局配置。

[本轮摘要](../tools/native/evidence.json) 仅用于复核该版本的工具语义。耗时含 CLI 启动和测试同步等待。SSE 用量字段为协议占位，不作 token、费用或模型性能依据。以上三项单独验证宿主，不包含 SWARMIT 插件端到端验收、真实模型判断或桌面应用交互。

## 完整安装联测

```powershell
python -B -X utf8 tools/native/workflow.py --launcher 'C:\Apps\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd' --lab .lab/dsh-native
```

每次将本地项目通过 `install_dsh.py` 安装到新的隔离目录，再将安装器生成的 Cordis patch 交给 DSH。测试在专用合成任务中登记计划确认与持续执行确认，两次记录都显式标记为模拟。未请求或记录真实用户授权，也没有检测到 Codex Persistent。

[实测摘要](../tools/native/workflow-evidence.json) 显示，同一会话内 4 个不同的原生子代理在途，分别调用 `identify`，向主代理发送真实身份，主代理批量登记后发回开工消息。每人读取 4 份授权 Markdown 正文，对 7 条有正负号的库存数据求和，在各自目录写文件并主动回报和提交。主代理分别核对 4 份文件，按同一标准验收，经择优集成后再次调用 `read` 确认发布文件为 46。任务达到 `delivered` 并停止看板。

常驻桥版本的这次执行耗时 23.4 秒，不含安装。SQLite 共记录 5 次开始、5 次完成、8 次发信、8 次收信。早期按请求启动解释器的版本在高负载时超过外部 540 秒限时，事后账本仍有交付记录。两轮等待时长、登记方式和负载均有差异，不据此计算性能提升倍数。Windows 下启动器超时后应再核对宿主会话和看板的实际状态。

本地证据保存在 `workflow-*/work/.swarm-it/`、`run.log`、`summary.json` 和 `root.jsonl`。原始日志可能含本机目录、临时看板地址和授权范围内的任务数据，不要公开上传。

## 横向交接、隔离和纠偏

```powershell
python -B -X utf8 tools/native/interaction.py --launcher 'C:\Apps\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd' --lab .lab/dsh-native
```

另一份全新安装用同一组 7 行库存变动，安排 4 名原生子代理。[交互联测摘要](../tools/native/interaction-evidence.json) 对应的会话耗时 18.5 秒。原生记录有 13 条发信和 13 条收信，其中 2 条是同级往返。每条主动消息在接收方核对正文，避免把发信成功误算为对方签收。

- A 和 B 共享 R1，计划中没有预设 `peers`。两人调用 `contacts` 各自获取对方的宿主地址。A 用账本交接求和结果并发送原生提醒。B 自己读取交接快照，重算数值和 SHA-256 后以 `receipt` 签收 M1，向 A 直接回复。
- C 和 D 独立求最大值。两人的联系人目录为空。C 尝试向 D 发一条不含结果的探测消息，插件拒绝该操作。D 收到主代理的继续信号时，没有收到这条探测消息。
- C 第一遍故意漏掉第二行。主代理实读中间文件里的 25，登记 C1 并发原生提醒。C 回读指令、确认并重新计算，主代理复验 32，记录回执与复验结论。D 独立使用排序方案得到 32。两者均通过后选用单次扫描方案。
- 主代理逐一读取集成目录中总和、行数、最大值，对照独立计算的 46、7、32，逐条验收并交付。四名子代理均有本人提交和复验记录。

这项实验验证本机 DSH 在给定工具序列下能执行完整流程。找谁联系、如何发现错行和算法选择均由脚本预设，不能外推真实模型的判断能力。完整安装两次实验都直接调用原生 `swarm_it` 工具，未据此推断自然语言或 Skill 自动触发率。
