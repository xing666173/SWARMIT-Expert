# SWARM_IT

面向 Codex 的多代理协作 Skill，隔离候选版 `0.4.0-rc1`。先把原始要求整理成可确认的任务图，再为各项交付物匹配本地工具。主代理派发独立任务和同题不同方案，跟进纠偏、复验与集成。你可以在同一张本机看板上查看每轮工作。

**本轮变化**　新线程默认使用独立上下文和本轮输入。常规查看用全局选项 `--brief`。同批完成的复验与择优可各自批量登记，逐件提供依据。普通工具摘要去重，四文件检查和事件回执照常执行。横向和纵向交流沿用 0.3.0，未新增消息要求。详见[运行手册](skills/swarm-it/references/operations.md)。

**参与下限**　正式计划至少使用 8 名不同原生子代理，主代理不占这 8 个名额。实际并发受宿主容量约束。任务拆不开就安排同题多案，按同一标准复验后择优或另建合并稿。只有启动记录不能满足交付要求。

用户级并发设置为 `[agents]` 下的 `max_concurrent_threads_per_session = 8`。当前对话若仍按旧值运行，须在新对话中复核。用[单题八案](skills/swarm-it/assets/plan.single.json)查看不能拆分时的安排。实际交付核对当前确认版本的独立子代理、提交和复验记录。

**按需澄清**　需求明确时直接出图，`grill-me` 和 `grilling` 均可跳过，`clarifications` 可省略或留空列表。有影响交付、范围或权限的歧义时，再就具体问题询问。派工前仍须确认任务图并核实持久模式。

**关系图**　[独立协作模块](docs/coordination.md)把计划里的分工、实际登记的消息和当前应答人分开。树上点选一名代理查看关联消息，蓝色为上行和下行，青绿色为横向，橙色为纠偏。点消息展开文件指纹、回执与复验。点击主代理恢复全部。树只显示本版，跨版本追溯请展开协作记录。

先读[交互与纠偏设计](docs/interaction.md)和[八人计划](skills/swarm-it/assets/plan.eight.json)。对等协作在确认图中双向声明 `peers`。有先后依赖的工作使用 `depends`。关键消息与文件交接有独立编号，收件人核对后签收或拒收。主代理登记纠偏，工作者亲自回执，复验绑定提交指纹。看板可区分以上事件。旧四分工示例保留作历史回归，不能在本版确认。

**桌面端用户版**　先读[用户级安装与隔离验收](docs/user-scope.md)。目标是在新项目、普通目录和未选项目的对话中直接输入 `$swarm-it 任务内容`。用户入口跟随对话的实际工作目录，无需逐个安装项目包。旧项目同名入口请按路径选择。以下项目安装示例是独立选项。

**验证范围**　RC2 在隔离桌面项目验证过八路并发、横纵通信与纠偏。0.3.0 另将每个确认版的最低参与人数提升至 8，并在四文件发布过程中短暂重试读取。完整性检查继续生效。[历史联测](docs/test-report.md)属于首版。参见[接手指南](HANDOFF.md)。

![真实联测看板，含纠偏记录和返工历史](docs/evidence/live-review.png)

在发行包目录运行 `python -B tools/verify_evidence.py --view`，核验归档后打开终端返回的本机链接，即可查看历史联测。按 Ctrl+C 关闭。要观察新任务持续更新，请按下节启动自己的看板。

## 从发行包试用

运行时需要 Python 3.11+，无需安装第三方 Python 包。使用正式工作流还要有可登录的 Codex 客户端、同机 `codex` CLI 和本机浏览器。以下命令均在解压后的项目根目录以 PowerShell 7 执行。

### 1. 在新目录预览

使用普通终端可以先查看计划和看板，不修改 Codex 配置，不发起模型调用。每次示例都创建一个独立项目，容量 3 仅用于样例。

```powershell
$Project = (New-Item -ItemType Directory -Path (Join-Path $PWD ('try-' + [guid]::NewGuid().ToString('N')))).FullName
$Skill = 'skills/swarm-it'
$Cli = "$Skill/scripts/swarm.py"
python -B $Cli --root $Project --run demo init "$Skill/assets/plan.eight.json" --capacity 8
python -B $Cli --root $Project --run demo verify
python -B $Cli --root $Project --run demo board start
```

在浏览器打开 `init` 返回的 `plan.html` 和 `board start` 返回的本机链接。前者展示任务图，后者每秒读取最新状态。样例会停在草稿阶段。运行下列命令，浏览器的快照序号和记录时间应更新。演示结束后停止该看板。

```powershell
python -B $Cli --root $Project --run demo finding observation "已核对样本，保留重复值"
python -B $Cli --root $Project --run demo watch
python -B $Cli --root $Project --run demo board stop
```

### 2. 安装到指定 Codex 项目

继续使用上面的新目录或指定另一个已有项目。第一条命令只做预览，确认变更后再执行第二条。

```powershell
python -B install.py --root $Project
python -B install.py --root $Project --apply
```

安装目标是项目内的 `.agents/skills/swarm-it/`、`.codex/hooks.json` 和 `.swarm-it/install/`。遇到已有项目 hooks，先读[安装、合并、冲突处理与卸载](docs/installation.md)。安装器不授予信任。

由用户审阅项目及 12 条 hook 定义，按 [Codex Hooks 文档](https://learn.chatgpt.com/docs/hooks)在客户端决定是否信任。重新打开目标项目，使用安装时的解释器检查实际发现结果。

```powershell
python -B "$Project/.agents/skills/swarm-it/scripts/swarm.py" --root $Project doctor
```

`skill=true` 只表示检出技能。`ok=false` 时先核查安装路径、命令、启用状态和信任，保留草稿。对于未发生的事件，仍应检查[回读和实际触发](skills/swarm-it/references/hooks.md)。

### 3. 在 Codex 中使用

用新的任务编号，明确调用 Skill。例如在目标项目向 Codex 提交以下请求。

> $swarm-it 为 [2, 8, 2, 4] 生成可复算的汇总 JSON。至少用八名不同子代理，包含多条独立路线、手算对照和下游验收。先澄清口径并展示分工图，等我确认后再派工。首批启动时给我看板链接。

已有 `demo` 可要求先核对四份文件并恢复该任务。确认图、开启持久模式和信任 hooks 是不同操作。执行中若无法核实模式，主代理应询问用户并暂停派工。每次收到消息或空出名额后，主代理核查证据、纠偏及补派。详见[运行手册](skills/swarm-it/references/operations.md)。

## 数据和验证

每个任务写入 `.swarm-it/runs/<id>/`。四份 Markdown、`plan.html`、各轮 `work/` 和各版 `releases/` 同目录保存。请勿公开本机链接、安装备份或任务库。备份时停写并保留完整 `.swarm-it/`，避免只复制四份投影。

```powershell
python -B tools/verify_evidence.py
python -B tools/smoke.py
python -B -X utf8 -m unittest discover -s tests -v
python -B tools/package.py
python -B tools/package.py --verify
```

默认测试使用临时项目，另有需主动开启的宿主和浏览器测试。用 `python -I -S -B -X utf8 -m unittest discover -s tests -p 'test_r2_*.py'` 复核第二轮跨版本用例，完整套件还包含新增接口测试。[历史报告](docs/test-report.md)保留 0.1.0 的观测和需消耗模型额度的实验方法。第二轮对照结果见本地发行包旁的 `REVIEW.md` 和 `results.json`。

## 阅读索引

- [架构与设计取舍](docs/architecture.md) · [数据接口](docs/contract.md) · [原始需求对照](docs/requirements.md)
- [原生代理与持久模式](docs/research/agents.md) · [Hooks 调研](docs/research/hooks.md) · [已有实现](docs/research/ecosystem.md) · [双层检索试验](docs/research/discovery.md)
- [已知限制与待确认项](docs/limitations.md) · [贡献指南](AGENTS.md) · [原始设计](SWARM_IT.md) · [补充提醒](SWARM_IT_Notes.md) · [流程图](设计稿.png)
