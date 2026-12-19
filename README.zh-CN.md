<div align="right">

**简体中文** · [English](README.md) · [DeepSeek Harness 预览版](dsh/README.zh-CN.md)

</div>

![游戏主播 xQc 对着麦克风喊话，声波在右侧汇成 SWARMIT EXPERT 的蜂巢标志和 $swarm-it 命令](docs/assets/swarmit-expert.png)

<div align="center">

# SWARMIT (Expert)

🐝 **让 Codex 子代理主动联系同伴，直接对话。**

</div>

`$swarm-it` 是一款 Codex 多代理协作 Skill。子代理分头尝试不同解法，主代理按你确认的标准纠偏、复验。

- ↕️ **纵向协作**　子代理向主代理报告进展和阻塞，收到纠偏意见后提交修订稿和验证结果。
- ↔️ **横向协作**　子代理自己找同伴。需要及时回应时，就用 Codex 原生 `send_message` 直接联系。

我们基于 Planning with Files 开发了**共享账本**，记录每次文件交接。代理按需读取四份 Markdown 文件中的更新，减少重复沟通、输入 token 和等待时间。**实时看板**同步展示每个子代理的进展、项目走到哪一步，以及哪些工作还在等验收。

https://github.com/user-attachments/assets/5de1dd8f-afa2-4989-b582-6bf137866b33

<div align="center">

[**普通话版**](https://github.com/user-attachments/assets/5de1dd8f-afa2-4989-b582-6bf137866b33)　·　[**English version**](https://github.com/user-attachments/assets/34bdd673-da84-48fd-a583-a4d6549badab)

[**安装**](#安装到-codex)　·　[快速上手](#第一次使用)　·　[核心卖点](#核心卖点)　·　[实测看板](#实测看板)　·　[架构图](#详细架构图)

</div>

## “Swarm it!”之后，谁验收？

加拿大游戏主播 xQc [直播用 AI 做游戏](https://www.datacamp.com/zh/blog/lessons-from-xqc-vibe-coding-sessions)时，想让一群智能体一起上，就对着麦克风喊一声“Swarm it!”

我们把这句口头禅做成了 `$swarm-it`。可 xQc 毕竟是游戏主播。做工程，总不能指望喊一声“Swarm it!”，一群 agent 就能实现我们的 *big dream*。

比如，两个子代理各写了一份补丁，测试都过了。你想用 A 的修法，又想保留 B 对旧版本的兼容。合在一起，你手里就有了第三份补丁。**这一份，还没人测过。** 👀

这就是名字里 **Expert** 的来由。主代理按你确认的标准逐份复验，合并后再跑同一组测试。它还会把合并稿和原先的最佳方案放在一起比，告诉你选了哪一版、为什么。

## 核心卖点

### 横向协作 · 子代理用 `send_message` 直接对话

**谁发现问题，谁决定要不要问、该问谁。** SWARMIT 根据当前分工、共同需求和依赖关系，给子代理列出可以直接联系的同伴。主代理不用提前把它们两两配对，也不用逐条批准或来回传话。

假设两个子代理在并行检查同一个接口。一个负责回归测试，另一个负责核对接口文档。测试卡在了 `timeout = 30`，共享记录里也没写单位。负责测试的子代理用 `contacts` 找到正在核对文档的同伴，直接发起求助。

> **测试 → 文档**　旧客户端传的是毫秒。新版示例里的 30 还是毫秒吗？这个值决定了超时断言怎么写。
>
> **文档 → 测试**　我查了新版接口，30 表示秒。两版调用样例都发给你了，帮我核对一下旧客户端的行为。

**Codex 负责把消息直接发给同伴，SWARMIT 负责把交接记清楚。** 需要对方马上处理时，子代理用原生 `send_message` 直接提醒。双方把约定和样例记入[共享账本](reviews/0.5.0-rc3/source/docs/coordination.md)，接收方核对实际文件再签收。样例改过，哪怕文件名没变，也得重新签收。

### 纵向协作 · 主代理跟进纠偏，独立复验

如果新版把旧客户端传来的 30 毫秒也当成了 30 秒，测试代理就带着复现用例找主代理。主代理对照你确认的兼容要求，指出哪些行为必须保留，跟进修复并独立复验。其他分工照常推进。

同伴之间按需联系。能独立做完的任务可以全程零交流。同题竞争的子代理互不看稿，由主代理按同一标准择优，合并稿另行复验。

### 共享账本 · 只读新增内容，减少重复沟通

我们在 [Planning with Files](https://github.com/OthmanAdi/planning-with-files) 的计划、发现和进度三份记录上，加了一张共享分工表 `subExcel.md`。子代理自己更新进度、阻塞和交接情况。主代理按变化跟进，日常进展和正常提交只需记一次，省去逐个追问和重复发消息。

比如，前面两名子代理核实了超时单位，把结论和样例位置写进共享记录。接下来负责迁移指南的子代理读到这条更新，就能接着写。**少等一轮问答，也少在多个对话里反复输入同一段背景、文档和样例。** 开工或恢复时读全四份记录中获准查看的内容，之后用 `read KEY --delta` 只读变化的部分。

**共享账本与实时看板。** 树枝表示谁负责什么，箭头表示谁和谁在账本里交换过消息。点开交接记录，能查到发了哪份文件、谁签收、哪次修改替换了旧稿。

**规划时还借鉴了两个 Skill。** 用 `grill-me` 的追问方法找出关键分歧，用 Superpowers 的 `brainstorming` 比较方案。这些都是[设计参考](reviews/0.5.0-rc3/source/docs/research/ecosystem.md)，不用逐个安装。

## 从一条命令到一套工程

SWARMIT 先规划整件事，再按每项工作核实本机有哪些工具可用。

在 Codex 里，你可以这样交代一次回归修复。

```text
$swarm-it 找出这次回归的原因，独立尝试两种修法，用同一组测试选出更可靠的版本。
```

### 01 · 两份补丁，共用一套验收标准

“更可靠”指什么？如果接口文档写明要兼容旧版，主代理就把兼容性列进验收条件。如果两种修法分别牺牲了性能和兼容性，项目里又找不到取舍依据，才需要问你。这里借鉴了 Matt Pocock 的 [grill-me](https://github.com/mattpocock/skills/blob/main/skills/productivity/grill-me/SKILL.md) 和 [grilling](https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md)，顺着影响决策的问题往下问。两者都可选，需求清楚就直接规划。

[Superpowers 的 brainstorming](https://github.com/obra/superpowers/blob/main/skills/brainstorming/SKILL.md) 给了我们另一个思路，动手前先把可行方案和各自的代价摆出来。要是两条路都值得试，SWARMIT 可以把它们同时交给两名子代理。第三名负责复现崩溃，把触发故障的输入交给第四名写回归测试。

我们还参考了 [Archify](https://github.com/tt-a1i/archify) 用图审阅方案的做法。SWARMIT 自己生成一份离线的 `plan.html`，你在同一张图上就能检查谁做什么、谁等谁、两份补丁怎么比。即使省去了访谈，也要等你确认任务图才派工。

```mermaid
flowchart LR
    accTitle: 两份补丁如何通过同一组测试
    accDescr: 确认计划并通过派工检查后，两个子代理独立修复，另外两人复现问题并编写测试。主代理独立复验，合并后再测。
    ready([确认计划并通过检查]) --> fix_a[独立修复 A]
    ready --> fix_b[独立修复 B]
    ready --> reproduce[复现崩溃]
    reproduce --> tests[编写回归测试]
    fix_a --> review[同一组测试复验]
    fix_b --> review
    tests --> review
    review -->|择优| integrate([集成验收])
    review -->|合并| merge[合并后重测]
    merge --> integrate
    classDef checks fill:#dbeafe,stroke:#2563eb,color:#1e3a5f
    classDef result fill:#dcfce7,stroke:#16a34a,color:#14532d
    class tests,review checks
    class integrate result
```

两名写补丁的子代理各用自己的目录，互不看稿。主代理要能用同一个输入复现旧问题，再拿它检验 A 和 B。假如两版都修好了崩溃，只有 B 保留了旧接口，那就选 B。两版都没通过，就保留有效的部分，退回去改。换一种修法可以自己决定，改掉你确认过的兼容要求则要重新征得你同意。

正式派工前，主代理还要核对 Persistent 模式、四份工作记录、hooks 和可用名额。每份计划至少需要 4 名不同的原生子代理各自提交成果。只要还有可以并行的工作，一有空位就能继续派工。

**派工时，少写一句没来由的“必须”。** 我们参考了 [codex-orchestrate](https://github.com/harnessmachine/codex-orchestrate/blob/main/SKILL.md) 对分工和验收证据的写法，也借鉴了 [codex-agents-lab 的对照案例](https://github.com/Small-tailqwq/codex-agents-lab/blob/main/research/gpt-6.2-migration.md)。一种常见的防御性提示词，是主代理怕子代理走错路，提前把自己的猜测写成了硬性要求。

| 写法 | 给补丁 A 的派工示例 | 如果问题出在解析器里 |
| --- | --- | --- |
| 限定修法 | “必须在入口加一层校验。要换做法，先回来问我。” | 找到了原因，也得停下来等回复。 |
| SWARMIT | “你负责解析模块和回归测试。保留旧接口，交出复现样例和修复前后的结果。可以先查入口校验。” | 能直接在解析器里修。若要放弃旧接口兼容性，须重新确认。 |

#### 实测看板

📊 **8 个子代理，4 份预测方案，3 次评分机会。** 在[这次隔离实测](reviews/0.5.0-rc3/REPORT.md)中，我们用合成数据预测 32 个站点未来六周的用电量。4 名子代理各自训练一个模型，另外 4 名分别负责数据核查、报告、基准和提交校验。

[![用电预测任务的集成快照，四份预测候选中采用 C，核查和报告之间有两条横向消息，校验收到一次纠偏](docs/assets/energy/overview.png)](docs/assets/energy/overview.png)

*图 1　顺着青绿色箭头看 P02 和 P03 怎么交接数据，沿橙色箭头看主代理给 P05 的纠偏指令。*

我们用 B 组任务库的副本重新打开原版看板。图 1 至图 5 都来自集成时的快照 #77，点击图片可查看原图。

先看图左边四个同名分工。我们借鉴了 [autoresearch](https://github.com/karpathy/autoresearch/blob/master/program.md) 用同一指标比较实验的做法，又给限次任务加了全组共用的评分额度。派工前不动正式额度，子代理各自在本地探索，主代理统一送评，提前留出最后一次复验的机会。

这次正式评分只有三次，四个模型不能挨个送评。主代理先在本地复算每个模型的 2,688 行回测结果，选出误差最小的 C 和 D 各评一次。C 胜出，最后一次评分就用来检验它在 672 行留出数据上的表现。[评分记录](reviews/0.5.0-rc3/evidence/multi-b/decision.json)保留了四份本地成绩和最终选用的文件指纹。

看板上“已提交并复验 8 名”指的是八份成果都经过检查。“集成与最终验收 0 / 4”则表示合在一起的成品还有四项没验。这次实测按固定计划跑到集成，图中的“计划已确认”指这份测试计划。用户确认、主线程 Persistent、hooks 授权和正式交付都没有在这次实测中验证。

### 02 · 共享账本，八个人怎么更新同一张工作表？

前三份 Markdown 的分工来自 [Planning with Files（planning-with-files）](https://github.com/OthmanAdi/planning-with-files)。把计划写进 `task_plan.md`，把查到的事实放进 `findings.md`，用 `progress.md` 记录做过什么、验证过什么。换了会话，接手的人也知道从哪里继续。

可一旦八个人同时开工，光知道“报告已经写完”就不够了。报告用的是哪一版数据？核查方后来又改过吗？我们为此加了第四份记录 **`subExcel.md`**。每项分工按方案和轮次单独记录，沿着分工编号就能查到本人回报、文件交接和主代理的复验结论。

数据核查刚交了文件，报告作者也在更新进度。要是两个人各自打开同一份 Markdown，改完再整份写回，后保存的人就可能把前一个人的更新盖掉。

在 SWARMIT 里，子代理用 `report` 记录当前工作和下一步，用 `submit` 提交文件和证据。脚本先核对身份、计划版本和分工轮次，再用 SQLite 事务记下这次变更。提交成功后，脚本从账本生成四份 Markdown。主代理和看板都从这里读，不用谁再把消息抄一遍。

```mermaid
flowchart LR
    accTitle: 一次提交如何同步到三处
    accDescr: 进度和成果经事务写入 SQLite。提交后生成四份记录，看板读取快照，主代理按游标获取变化。
    report[更新进度] --> ledger[(SQLite 共享账本)]
    submit[提交成果与证据] --> ledger
    ledger -->|生成| records[四份工作记录]
    ledger -->|读取快照| board[本地只读看板]
    ledger -->|按游标查变化| lead[主代理待办]
    classDef data fill:#dbeafe,stroke:#2563eb,color:#1e3a5f
    class ledger data
```

| 要查什么 | 这次实测的工作记录 |
| --- | --- |
| 哪些要求已经确定，谁负责哪一块？ | [task_plan.md](reviews/0.5.0-rc3/evidence/multi-b/task_plan.md) 记录分工、依赖和验收标准。 |
| 同伴已经核实过什么，做过哪些取舍？ | [findings.md](reviews/0.5.0-rc3/evidence/multi-b/findings.md) 保存共享发现、约束和依据。 |
| 哪一步出了问题，后来怎么修的？ | [progress.md](reviews/0.5.0-rc3/evidence/multi-b/progress.md) 按时间记录检查点、异常和复验。 |
| 具体是谁读过、交过、签收过哪一版？ | [subExcel.md](reviews/0.5.0-rc3/evidence/multi-b/subExcel.md) 按分工列出工作说明、读取范围、交接和验收。 |

子代理开工时会读四份记录中自己有权查看的正文。上下文压缩或任务恢复后，再读一次。到检查点、遇到阻塞、收到变更或准备提交时，可以只看有变化的部分。比如，数据核查的子代理会用 `read P02-A-1 --delta` 查看上次读取以来的更新。

<table>
<tr>
<td width="39%" valign="middle">
<strong>图 2　展开数据核查这一行</strong>
<p>在「任务与方案」里搜 <code>P02-A-1</code>。展开后，左边是它负责的要求，右边是它交的三个文件、验收意见和状态历史。</p>
<p>看中间的「本人阅读」。这次读的是 V1 的快照 #38，时间是 12:27:44。点开原图，能查到四份文件各读了哪几行。</p>
</td>
<td width="61%" valign="middle">
<a href="docs/assets/energy/audit.png"><img src="docs/assets/energy/audit.png" width="100%" alt="数据核查 P02 的任务依据、四文件读取版本与行号、提交文件和状态历史"></a>
</td>
</tr>
</table>

### 03 · 持续监控，出了问题该停哪一部分？

监控这部分参考了 [OpenAI Symphony](https://github.com/openai/symphony/blob/main/SPEC.md) 核对运行状态和剩余名额的方式，也看了 [Vibe Kanban](https://github.com/BloopAI/vibe-kanban) 怎样把任务和评审放在一起。我们在本地看板上把“子代理交稿了”“主代理验过了”“这一版被采用了”分开显示。四个模型都能通过检查，最后只会选一个。

首批子代理开工后，你就能打开本机的只读看板。页面约每秒取一次快照。主代理用 `pulse` 跟进任务，每次记下读到了哪里。下次带上这个位置，就能查到哪些分工有变化、哪些提交待复验、哪里遇到了阻塞。正常提交记入账本，子代理不用再补一句“我做好了”。紧急阻塞、暂停和纠偏仍要及时发通知。

<table>
<tr>
<td width="39%" valign="middle">
<strong>图 3　先看待办，再看进度</strong>
<p>「需关注」用来找受阻或回报过期的工作。「待复验」列出已经交稿、还等主代理检查的方案。想看刚刚发生了什么，可以打开右上角的「动态记录」。</p>
<p>实测结束时，八行的检查点都是 2 / 2，只有五行标着「已采用」。四份预测稿只选了一份，另外三份仍能回看。</p>
</td>
<td width="61%" valign="middle">
<a href="docs/assets/energy/worklist.png"><img src="docs/assets/energy/worklist.png" width="100%" alt="八人工作表，所有分工完成两个检查点，四个预测版本中采用 C，其他版本保留原稿"></a>
</td>
</tr>
</table>

[当时的浏览器记录](reviews/0.5.0-rc3/evidence/native-board.json)显示，页面只打开了一次，自动收到了 42 个快照。[观察程序的日志](reviews/0.5.0-rc3/evidence/multi-b/events.json)也记下了全部 8 次提交。程序能发现新提交，判断文件是否合格还得靠主代理检查。

这次，旧校验器放过了一份有问题的预测文件。负责校验的 P05 把它和测试集逐行对照，发现第 202、203 行的 ID 6024 和 6025 对调了。两份文件都是 1,344 行，一个 ID 都没少。只查行数和缺失值，根本发现不了这个错误。

```mermaid
sequenceDiagram
    accTitle: 校验任务的纠偏与独立复验
    accDescr: P05 报告错序，主代理发出纠偏指令。P05 回执后修复副本并提交，主代理独立复验。其他分工在此期间继续工作。
    participant worker as P05 校验
    participant lead as 主代理
    participant other as 其他分工
    worker->>lead: 报告阻塞，旧校验器放过错序
    lead->>worker: C1 保留原件，按测试集顺序修正副本
    worker-->>lead: 确认只调整行序，保留逐条预测值
    other-->>lead: P04 提交基准，P02 和 P03 陆续交稿
    worker->>lead: 提交修复件、校验器和测试证据
    lead->>lead: 独立复验通过，采用修复稿
```

<table>
<tr>
<td width="39%" valign="middle">
<strong>图 4　沿着 C1 查一次纠偏</strong>
<p>展开「协作记录」，选择「纠偏」。12:26:44 主代理发出 C1，12:27:00 P05 回执，12:28:35 交回修复件。主代理另测了 2 个正例和 15 个负例，12:29:51 复验通过。</p>
<p>修复过程中，P04 照常交了基准，P02 和 P03 也完成了文件交接。</p>
</td>
<td width="61%" valign="middle">
<a href="docs/assets/energy/correction.png"><img src="docs/assets/energy/correction.png" width="100%" alt="协作记录筛选纠偏，显示主代理指令、P05 本人回执、提交材料和复验通过标记"></a>
</td>
</tr>
</table>

主代理用 `correct` 写明偏离了哪条要求、要保留什么、怎么复验。P05 在 `report` 里用 `--ack-id C1` 指明收到哪条指令，用 `--ack` 说明自己打算怎么改。等它用 `submit` 交回修正稿和证据，主代理才独立复验。整个过程中，只有依赖错误结果的后续工作需要等。

如果连主会话的持久模式都无法确认，或者四份记录不一致、hooks 检查失败，影响的就是整个任务。主代理会保存进度，暂停派工和合并，等运行条件恢复后复查。

[P05 的首检记录](reviews/0.5.0-rc3/evidence/multi-b/submitted/P05-A-1/checks.md)保留了错序原件的指纹。沿着[状态变化](reviews/0.5.0-rc3/evidence/multi-b/pulse.json)可以从快照 #13 的阻塞追到 #69 的[复验通过](reviews/0.5.0-rc3/evidence/multi-b/verify.json)。

**防御性决策有两种常见表现。** 一种是遇到小问题就停下来请示，另一种是怕漏掉什么，把条件没变的测试一遍遍重跑。我们参考了 [oh-my-codex 的执行提示](https://github.com/Yeachan-Heo/oh-my-codex/blob/main/prompts/executor.md)，派工时写清完成标准和停止条件，再结合[模型指南与项目实测](reviews/0.5.0-rc3/REPORT.md#证据边界)，给不同角色和模型配上[简短的提醒](reviews/0.5.0-rc3/source/skills/swarm-it/scripts/swarm_it/guidance.py)。只有获准读取的本轮记录能核实型号和模式时，才启用分版提示。

| 当前模型 | 重点提醒 |
| --- | --- |
| GPT-6.2 Astra / Sol | 一条路受阻，先找权限范围内的替代办法。能独立完成的部分继续做，不必反复请示。 |
| GPT-6.3 Astra | 重试前说清故障、条件变化或要检验的新假设。没新依据就结束这条路线，预算耗尽就说明还缺什么。 |
| GPT-6.3 Astra · Persistent | 状态没变就不反复查询、汇报。计划中的统计复测和独立验收照常进行。 |
| 型号或模式无法核实 | 使用通用规则。正式派工仍须另行确认主会话已开启 Persistent。 |

我们用一道[周报题](reviews/0.5.0-rc3/evidence/method/single/a1/TASK.md)测过这条边界。主数据源停用，可以换同批次的镜像继续算。原始签收单缺失，就只能交核算结果，不能签发正式周报。[八次对照](reviews/0.5.0-rc3/evidence/single.json)都守住了这条线。单凭这道题，还看不出分版提示能否稳定提高质量或节省 token。

### 04 · 纵向分工与纠偏，横向直联与交接

P03 接的是主代理派的活，数据却来自 P02。只画一棵树，你能看出谁派了活，却看不到这份数据是怎么交到 P03 手里的。

我们借鉴了 [OpenTelemetry](https://opentelemetry.io/docs/specs/otel/trace/data-model/) 区分父子关系和额外关联的做法。回到图 1，树枝表示分工，箭头表示账本里实际发生的联系。蓝色箭头表示普通上下行消息，橙色箭头指向收到纠偏指令的分工，青绿色箭头连接直接协作的同伴。

**纵向**看主代理和子代理怎么处理分歧。子代理可以向上报告阻塞、求助，或者拿出证据质疑原来的判断。主代理向下说明哪些成果要保留、哪里要改，再检查修正稿。刚才的 C1 就是一个例子。

**防御性协作**也会浪费时间。主代理怕子代理做不好，自己又写一份备用补丁，或者隔几分钟就催一次。我们借鉴了 [Anbeeld 的分工规则](https://github.com/Anbeeld/AGENTS.md/blob/main/AGENTS.md)，让主代理把这段时间用来准备验收、处理其他依赖。子代理换了算法，照同一套测试比结果就行。出现需求偏差、接口冲突、预算风险、实际阻塞或失联，主代理再[介入处理](reviews/0.5.0-rc3/source/skills/swarm-it/references/operations.md#判断与干预)。

**横向**看同伴之间怎么把工作接起来。写报告的 P03 要画每个站点的受限天数。某个站点一天也没受限，图上该留一个零，还是干脆不画？最清楚数据口径的是负责核查的 P02。两人可以直接商量，不用你在对话之间传话。

```mermaid
sequenceDiagram
    accTitle: 两个子代理直接交接数据
    accDescr: 报告作者先询问统计口径。核查方确认后交付数据和字段约定，接收方核对文件并签收。
    participant report as P03 报告
    participant audit as P02 核查
    report->>audit: M1 零天站点也列出，比例保留完整精度？
    audit-->>report: 确认，保留全部 32 个站点
    audit->>report: M2 交接 audit.json 和 contract.json
    report-->>audit: 核对文件指纹和站号，生成报告后签收
```

子代理先查共享发现。如果还没找到答案，就用 `contacts` 查看同一版计划里可以联系的同伴。P02 和 P03 都负责需求 R2，能各自开发，互相也没有正式依赖，所以可以直接联系。那四名同题竞争的子代理则不会出现在彼此的联系人里。

**需要对方马上处理时，用 Codex 原生 `send_message`。** 遇到阻塞，子代理可以直接把任务编号、轮次和待核对的问题发给同伴。当前会话无法直达时，再请主代理转达。[早期桌面实测](reviews/desktop8-rc2-20261218/observed/matching.json)里，预先配对的 P04 和 P05 就有双向收发记录，发送时间能和 [Codex 工具调用](reviews/desktop8-rc2-20261218/observed/physical-start.json)对上。

**要确认交了哪一版，用 SWARMIT 账本。** 发送方用 `send` 留言，接收方用 `inbox` 查看，用 `receipt` 签收或拒收。交文件时，发送方还要标明 `--kind handoff`，接收方核对文件内容和指纹。同名文件如果改过，得重新交接、重新签收。计划里有正式上下游依赖的工作，仍要等上游版本选定。

交接记录还参考了 [A2A 的任务续接方式](https://a2a-protocol.org/v0.2.4/topics/life-of-a-task/) 和 [Lamport 对事件先后关系的分析](https://lamport.azurewebsites.net/pubs/time-clocks.pdf)。如果一份文件被退回，重发时要指明替换了哪条消息。这样即使同一分钟来了两份同名文件，也能从[本地账本](reviews/0.5.0-rc3/source/docs/coordination.md)查清签收的是哪一份。

<table>
<tr>
<td width="39%" valign="middle">
<strong>图 5　两条消息，一次交接</strong>
<p>选择「横向」，从下往上读。M1 约定统计口径，M2 附上数据和字段说明。P03 核对两份文件的指纹，确认 32 个站号各出现一次、受限天数合计 123 天，再用这份数据生成报告并签收。</p>
<p>两条消息都有回执，只有 M2 附带文件，所以看板显示「横向消息 2」「已签收交接 1」。</p>
</td>
<td width="61%" valign="middle">
<a href="docs/assets/energy/handoff.png"><img src="docs/assets/energy/handoff.png" width="100%" alt="横向协作记录，上方 M2 附带两份文件和签收回执，下方 M1 记录双方确认的统计口径"></a>
</td>
</tr>
</table>

快照 #77 里，八人都已提交，“可联系分工对”已经降到 0。P03 和 P02 自主联系时留下的 [M1、M2 和双方回执](reviews/0.5.0-rc3/evidence/multi-b/subExcel.md)仍能查到。“纵向消息”也是 0，因为看板把 C1 单独计入“纠偏”。图中的两条横向消息来自账本。另看[本次原生调用记录](reviews/0.5.0-rc3/evidence/usage.json)，主代理和子代理各发过一次 `send_message`。

## 详细架构图

### 01 · 总体架构与工作流程

沿上排看计划怎么确认、什么时候能派工，再沿下排看候选方案怎么复验。底部用三次评分的例子解释为什么派工前要保留额度。

![从任务规划、用户确认到并行执行、复验与交付](docs/assets/architecture/zh-CN/01-workflow.png)

### 02 · 关键配置、共享账本与看板

左侧区分最低参与人数和本机并发上限。中间是一次提交后四份记录和看板各自的更新路径，底部列出 12 项 hooks。

![派工条件、四份记录、本地看板和 12 项 hooks](docs/assets/architecture/zh-CN/02-configuration.png)

### 03 · 持续监控与实时纠偏

从左侧读到新变化后，主代理要判断工作能否继续、是否只需局部返工，或者整个任务的运行条件都需要复查。

![正常推进、局部纠偏和全局暂停的三条处理路径](docs/assets/architecture/zh-CN/03-monitoring.png)

### 04 · 并行分工与横纵协作

左边是彼此隔离的同题候选，右边是可以直接联系的跨任务同伴。底部说明哪些文件需要签收，交接被拒后又该找谁处理。

![主代理与子代理的双向反馈、独立竞争和同伴交接](docs/assets/architecture/zh-CN/04-collaboration.png)

候选版 `0.5.0-rc3` · [安装包](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip) · [操作指南](reviews/0.5.0-rc3/source/GUIDE.md) · [实测看板](reviews/0.5.0-rc3/evidence/native-collaboration.png) · [验收报告](reviews/0.5.0-rc3/REPORT.md)

并行处理这类任务时，每个子代理都需要自己的上下文，彼此协调也要花时间。实际耗时和 token 用量取决于任务。简单问答或小改动，交给一个代理通常更省事。

## 第一次使用

🚀 装好 Skill 后，在 Codex 桌面端新建对话，选择 Persistent，输入 `$swarm-it` 并选中对应的 Skill。可以先试试下面这个例子，所有数据都在提示词里。

```text
$swarm-it 用 Python 标准库统计 [2, 8, 2, 4] 的个数、总和、均值和中位数，保留重复值。
让两名子代理独立实现，一名子代理手算，另一名在选定实现后逐项核对。
交付可运行的脚本、JSON 结果和核对记录。
```

1. 打开主代理给出的 `plan.html`，检查分工和验收标准。想怎么改，直接告诉它。你确认当前这版计划后，它才会派工。
2. 首批子代理开工时，打开主代理发来的本地看板链接。两名子代理各写一份脚本，第三名可以同时手算。等脚本和手算结果都选定后，第四名才能开始核对。
3. 检查交付的 JSON。预期结果是 `count=4`、`sum=16`、`mean=4`、`median=3`。再看核对记录，确认所选脚本的输出与手算结果是否逐项一致。

这里的 4 名按不同的原生子代理计数，同一线程接手多轮工作也只算一名。实测机器的并发上限是 8，名额较少时也可以分批执行。

## 安装到 Codex

本指南使用 **0.5.0-rc3**。请在候选版解压目录中执行下列命令。仓库根目录的脚本对应 0.4.0-rc1。

下面的命令适用于 Windows、PowerShell 7 和 Python 3.11+。脚本只依赖 Python 标准库。请确认你能登录 Codex 桌面端，并且在同一台电脑上能使用 `codex` CLI 和浏览器。

下载[候选版压缩包](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip)，核对 [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip.sha256) 后解压。在包含 `install.py` 和 `install_user.py` 的目录打开 PowerShell。两种安装方式选一种即可。

| 使用范围 | 安装方式 | 任务记录位置 |
| --- | --- | --- |
| 任意项目或未选项目的新对话 | [用户级安装](reviews/0.5.0-rc3/source/docs/user-scope.md) | 工作区内的 `.swarm-it-user/runs/<任务号>/` |
| 只在指定项目中使用 | [项目级安装](reviews/0.5.0-rc3/source/docs/installation.md) | 项目内的 `.swarm-it/runs/<任务号>/` |

### 用户级安装

以默认目录 `$HOME\.codex` 为例，先运行预览，核对安装路径、Python 解释器和将要写入的文件。

```powershell
$CodexHome = Join-Path $HOME '.codex'
python -I -S -B install_user.py --home $CodexHome
```

如果目录里已有 `hooks.json`，请在预览和安装命令末尾都加上 `--merge-hooks`。先预览合并结果，确认后再安装。

```powershell
python -I -S -B install_user.py --home $CodexHome --allow-profile --apply
```

如果使用自定义的 `CODEX_HOME`，请先把示例路径换成该目录的绝对路径，确认目录已存在。安装时去掉仅适用于默认目录的 `--allow-profile`。

<details>
<summary>只安装到一个项目</summary>

把示例路径换成已有的项目目录。先预览，核对后再执行带 `--apply` 的安装命令。如果项目里已有 `.codex/hooks.json`，预览和安装两条命令都要加上 `--merge-hooks`。

```powershell
$Project = 'D:\Projects\my-project'
python -B install.py --root $Project
python -B install.py --root $Project --apply
```

</details>

---

### 审阅 hooks

安装器不会替你批准 hooks，也不会调整并发上限。打开 Codex 桌面端的 Hooks 设置，找到这次安装的 12 条命令。用户版以 `SWARM_IT User /` 开头，项目版以 `SWARM_IT /` 开头。逐条核对 Python 解释器和脚本路径，确认来源可信后再批准。

重新打开 Codex，在新对话里调用 Skill。如果主代理停在派工前，先确认你已同意当前任务图，主会话也已开启 Persistent，再检查 [hooks 的信任状态和实际触发记录](reviews/0.5.0-rc3/source/skills/swarm-it/references/hooks.md)。

## 继续上次的任务

回到原工作区，选用上次的 Skill 入口，告诉 Codex 任务编号。例如，`$swarm-it 恢复任务 demo，先核对已确认的计划、在途分工和待复验项。`

请通过 Skill 更新记录。备份前先停止写入，再保存完整的任务库。如果只复制四份 Markdown，备份里就没有数据库、候选方案的原件和交接证据。

[四人分工示例](reviews/0.5.0-rc3/source/skills/swarm-it/assets/plan.example.json) · [八人协作示例](reviews/0.5.0-rc3/source/skills/swarm-it/assets/plan.eight.json) · [运行手册](reviews/0.5.0-rc3/source/skills/swarm-it/references/operations.md) · [已知限制](reviews/0.5.0-rc3/source/docs/limitations.md)

## 致谢

💛 特别感谢 Ahmad Othman Ammar Adi（OthmanAdi）和 [Planning with Files](https://github.com/OthmanAdi/planning-with-files) 的贡献者。我们沿用了 [`planning-with-files`](https://github.com/OthmanAdi/planning-with-files/blob/master/skills/planning-with-files/SKILL.md) 把计划、发现和进度分开记录的做法，再加上多人共用的分工表 `subExcel.md`，做成了 SWARMIT 的共享账本。

也感谢以下作者和项目公开分享他们的方法。

- **澄清需求、比较方案**　Matt Pocock 的 [`grill-me`](https://github.com/mattpocock/skills/blob/main/skills/productivity/grill-me/SKILL.md) 调用 [`grilling`](https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md)，按决策的先后关系追问。Jesse Vincent（obra）的 [Superpowers · `brainstorming`](https://github.com/obra/superpowers/blob/main/skills/brainstorming/SKILL.md) 启发我们在动手前比较不同方案的得失。
- **分工与执行**　Ivan 的 [codex-orchestrate · `orchestrate`](https://github.com/harnessmachine/codex-orchestrate/blob/main/SKILL.md) 和 [Anbeeld 的 AGENTS.md](https://github.com/Anbeeld/AGENTS.md/blob/main/AGENTS.md) 帮助我们明确谁负责实现、谁独立验收。我们还参考了 Yeachan-Heo 的 [oh-my-codex](https://github.com/Yeachan-Heo/oh-my-codex/blob/main/prompts/executor.md) 和 Small-tailqwq 的 [codex-agents-lab](https://github.com/Small-tailqwq/codex-agents-lab/blob/main/research/gpt-6.2-migration.md)，精简派工提示，写清何时继续、何时停手。
- **任务图与看板**　[Archify](https://github.com/tt-a1i/archify)（[tt-a1i、Cocoon AI](https://github.com/tt-a1i/archify/blob/main/NOTICE)）、[OpenAI Symphony](https://github.com/openai/symphony/blob/main/SPEC.md) 和 [BloopAI 的 Vibe Kanban](https://github.com/BloopAI/vibe-kanban) 分别启发了图上审阅计划、核对运行状态和跟踪评审的设计。
- **文件交接**　我们参考 [OpenTelemetry](https://opentelemetry.io/docs/specs/otel/trace/data-model/) 区分分工和联系，借鉴 [A2A](https://a2a-protocol.org/v0.2.4/topics/life-of-a-task/) 的任务续接方式和 [Leslie Lamport 对事件顺序的研究](https://lamport.azurewebsites.net/pubs/time-clocks.pdf)，保留退回、换版和签收之间的关联。
- **实验比较**　Andrej Karpathy 的 [autoresearch](https://github.com/karpathy/autoresearch/blob/master/program.md) 启发我们用同一项指标检验不同候选方案。

这些[设计参考](reviews/0.5.0-rc3/source/docs/research/ecosystem.md)无需另行安装。

宣传片开头 xQc 喊出“Swarm it!”的片段取自 [ClipKaboom](https://clipkaboom.com/c/xqc-swarm-it)。

## 按平台下载

| 平台 | 版本 | 安装指南 | 下载 | 校验 |
| --- | --- | --- | --- | --- |
| **Codex** | `0.5.0-rc3` | [安装说明](README.zh-CN.md#安装到-codex) | [下载 ZIP](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip) | [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip.sha256) |
| **DeepSeek Harness (DSH)** | 预览版 | [安装说明](dsh/README.zh-CN.md) | [下载 ZIP](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip) | [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip.sha256) |
