# DSH 对照测量

`measure.mjs` 只监听原生事件，不注册工具、不修改会话、不调用模型。A、B 两组均可独立加载。只把实验组需要的其他插件加到该组。

在隔离项目外预建 `.lab/dsh-validation/`，每个独立 headless 进程使用一个新的输出文件。例如在单独的 `measure-A.yml` 中写入下列补丁，按实际位置替换两个绝对路径。

```yaml
- insert:
    - id: dsh-measure
      name: file:///C:/lab/SWARMIT-DSH/tools/measure.mjs
      config:
        output: C:/lab/.lab/dsh-validation/A-01.jsonl
```

从测试项目目录启动已隔离的 DSH，在现有命令中追加 `--patch C:/lab/measure-A.yml`。恢复会话时换新文件名，再按哈希关联记录。拒绝覆盖已有文件或写入当前工作目录。

## 如何读数

- `at` 采用 UTC。主代理满足 `agent == root`。会话、父子、激活轮次、调用与发送者标识均取 SHA-256。测量文件不含原文、工具参数和回复，DSH 自有会话记录仍按宿主规则保存。
- 按 `agent` 汇总每条 `assistant/message` 的 `usage`。输入 `input` 已含缓存读取 `cached` 和写入 `cache_write`，非缓存命中 `uncached` 包括写入。另列 DSH 原始 `input_tokens`、输出 `output`、原始合计 `total`。缺失值标为 `null`。只统计可观察消息，不能据此核算未上报的重试、自动标题或服务端账单。
- `send_message/call` 与 `send_message/result` 用 `call` 关联。成功只说明工具返回成功。另看 `agent-message` 收件和 `subagent-settled` 结束通知。首次派工也会产生收件，不能把收件总数当作主动通话次数或中断次数。
- `subagent/start` 与 `subagent/end` 按 `activation` 配对。同一个子代理被唤醒后可能再次激活。每个主回合结束时写一条累计 `summary`。只取最后一条，查看独立人数、激活峰值和首个主回合开始到最后一个主回合结束的 `elapsed_ms`。耗时不含进程启动、跨进程等待或清理。末行不是 `summary`、存在未结束回合或未结消息时，标记该次测量不完整。
