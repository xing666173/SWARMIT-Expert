# SWARM_IT

面向 Codex 的多代理协作 Skill，隔离候选版 `0.5.0-rc3`。先把原始要求整理成可确认的任务图，再为各项交付物匹配本地工具。主代理派发独立任务和同题不同方案，跟进纠偏、复验与集成。你可以在同一张本机看板上查看每轮工作。

**先看计划再开工**　首轮展示任务图、验收标准和有限次评估的预算。用户明确确认本版后才开始执行。发出确认请求后保留草稿，等待时不派工、不制作候选、不跑实验、不消耗评估额度。用户提出修改时，更新任务图并重新确认。

**至少四人，更多按需安排**　每个确认版本至少使用 4 名不同原生子代理，主代理另计。由主代理根据工作量、风险和预算决定是否增加人手。实际并发受宿主容量约束，可分批执行。任务拆不开时，可安排同题多案，按相同标准独立复验后择优或另建合并稿。

**可选样例**　[四人分工](skills/swarm-it/assets/plan.example.json)由两人各写一个实现，一人独立手算，第四人核对选定结果。同题独立求解可参考[单题四案](skills/swarm-it/assets/plan.four.json)。需要更多路线时可参考[八人协作](skills/swarm-it/assets/plan.eight.json)或[单题八案](skills/swarm-it/assets/plan.single.json)。无需为这些样例调整全局并发设置。

**按需澄清**　需求明确时直接出图，`grill-me` 和 `grilling` 均可跳过，`clarifications` 可省略或留空列表。有影响交付、范围或权限的歧义时，再就具体问题询问。派工前仍须确认任务图并核实持久模式。

**关系图**　[独立协作模块](docs/coordination.md)把计划里的分工、实际登记的消息和当前应答人分开。树上点选一名代理查看关联消息，蓝色为上行和下行，青绿色为横向，橙色为纠偏。点消息展开文件指纹、回执与复验。点击主代理恢复全部。树只显示本版，跨版本追溯请展开协作记录。

子代理先查共享发现，用 `contacts` 查找相关在途同伴。无上下游关系的单案分工如有相同需求或共同直接上游或下游，按需联系，无需预填 `peers` 或逐次审批。无交流需要时独立工作。竞争稿禁止相互查看、交流或分享解法。正式依赖用 `depends`。看板分列可联系对象、实际横纵向消息和签收交接，同时保留纠偏、本人回执与主代理复验。详见[交互与纠偏设计](docs/interaction.md)。

**桌面端用户版**　先读[用户级安装与隔离验收](docs/user-scope.md)。目标是在新项目、普通目录和未选项目的对话中直接输入 `$swarm-it 任务内容`。用户入口跟随对话的实际工作目录，无需逐个安装项目包。旧项目同名入口请按路径选择。以下项目安装示例是独立选项。

**验证范围**　历史 RC2 在隔离桌面项目验证过八路并发、横纵通信与纠偏。0.3.0 当时的参与下限为 8 人。[历史联测](docs/test-report.md)属于首版。各次实测只对应当时的版本，当前验收方法见[接手指南](HANDOFF.md)。

![真实联测看板，含纠偏记录和返工历史](docs/evidence/live-review.png)

在发行包目录运行 `python -B tools/verify_evidence.py --view`，核验归档后打开终端返回的本机链接，即可查看历史联测。按 Ctrl+C 关闭。要观察新任务持续更新，请按下节启动自己的看板。

## 从发行包试用

运行时需要 Python 3.11+，无需安装第三方 Python 包。使用正式工作流还要有可登录的 Codex 客户端、同机 `codex` CLI 和本机浏览器。以下命令均在解压后的项目根目录以 PowerShell 7 执行。

### 1. 在新目录预览

使用普通终端可以先查看计划和看板，不修改 Codex 配置，不发起模型调用。每次示例都创建一个独立项目。四人样例将容量设为 3，前三个分工可并行，第四个等待上游结果。

```powershell
$Project = (New-Item -ItemType Directory -Path (Join-Path $PWD ('try-' + [guid]::NewGuid().ToString('N')))).FullName
$Skill = 'skills/swarm-it'
$Cli = "$Skill/scripts/swarm.py"
python -B $Cli --root $Project --run demo init "$Skill/assets/plan.example.json" --capacity 3
python -B $Cli --root $Project --run demo verify
python -B $Cli --root $Project --run demo board start
```

在浏览器打开 `init` 返回的 `plan.html` 和 `board start` 返回的本机链接。前者展示任务图，后者每秒读取最新状态。样例会停在草稿阶段。运行下列命令，浏览器的快照序号和记录时间应更新。演示结束后停止该看板。

```powershell
python -B $Cli --root $Project --run demo finding observation "计划要求保留重复值，待用户确认"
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

> $swarm-it 为 [2, 8, 2, 4] 生成可复算的汇总 JSON。至少用四名不同子代理，更多人手按需决定。安排两条独立路线、手算对照和下游验收。先给我看任务图，等我确认后再开始。首批启动时给我看板链接。

已有 `demo` 可要求先核对四份文件并恢复该任务。旧账本保持兼容，新建任务才能启用四份 Markdown 授权段。确认图、开启持久模式和信任 hooks 是不同操作。执行中若无法核实模式，主代理应询问用户并暂停派工。

### 4. 跟进进度与评估额度

新线程默认使用独立上下文和本轮输入。绑定子代理首次开工及压缩、中断、暂停恢复后亲自执行 `read KEY`，一次读取四份文件授权正文。检查点、受阻、变更及提交前执行 `read KEY --delta`。收件箱、哈希或 hook 摘要不能代替。看板和工作表可核实读取版次与时间。

主代理明确分工、范围、依赖和验收。子代理本人用 `report`、`submit` 更新 `subExcel.md` 的工作、已完成说明、检查点、下一步、阻塞与求助、产物和证据。主代理用 `finding public` 发布本版全员可见的事实，子代理可用 `report --share` 向可联系同伴分享非敏感发现。

普通进度、检查点和正常提交入账即可。紧急阻塞、纠偏、暂停和必要唤醒及时发原生通知。主代理先用 `--brief pulse` 保存游标，主动核实提交、依赖和补派。仅在执行中、门禁正常且无待处置时用 `--brief pulse --since <上次游标> --wait 60` 等待，最长 120 秒。超时、遗漏或异常时用 `watch`、`status`、`inbox` 和原生状态核实。同批复验与择优可各自批量登记，逐件提供依据。详见[运行手册](skills/swarm-it/references/operations.md)。

若评估次数有限，在计划中登记限额和评估入口，先做不占额度的独立复验。**当前确认版至少四名不同原生子代理各自提交且提交物已经独立复验**，绑定主代理才能用 `trial` 评估通过复验的候选。集成和交付也要满足人数要求。单纯启动、主代理代交、同一线程重复提交或旧版记录不能补足人数。

主代理可用 `usage` 刷新本机可核实的主子线程累计缓存输入、未缓存输入和输出。缺失记未知，复用线程需按时间差值统计任务用量。评估额度按次数另计。改版不重置已用额度。出现未结评估时，先确认进程结束并核对外部记录，再用 `settle` 登记结果。详见[参与人数与有限次评估](docs/architecture.md#参与人数与有限次评估)。

## 数据和验证

项目版任务写入 `.swarm-it/runs/<id>/`，用户版写入 `.swarm-it-user/runs/<id>/`。四份 Markdown、`plan.html`、各轮 `work/` 和各版 `releases/` 同目录保存。SQLite 事务统一生成四文件与看板数据。禁止手改 Markdown 或直接翻阅无权范围。共享目录没有保密沙箱，请勿公开本机链接、安装备份或任务库。备份时停写并保留相应的完整任务库，避免只复制四份投影。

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

## 分版策略与评估额度

获准后用 `profile` 或 `read KEY --host-profile` 获取本人本轮的简短策略。未知时沿用通用规则。共用计费额度可用 `--final-reserve` 留出终评，见[操作约定](skills/swarm-it/references/operations.md#实验预算)。分版策略不改变授权、正式确认、Persistent 或最低 4 名的要求。
