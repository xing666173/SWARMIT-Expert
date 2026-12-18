# SWARM_IT 0.4.0-rc1 接手指南

隔离候选版，未部署。通信契约沿用 0.3.0。新增独立上下文派工提示、`--brief`、`review` 与 `select` 的 `--also` 批量选项，以及同版摘要去重。恢复和异常时应使用完整记录。历史验证记录对应各自标注的版本。

新版按每个确认版核实至少八名不同原生子代理，支持[单题八案](skills/swarm-it/assets/plan.single.json)与[依赖分工](skills/swarm-it/assets/plan.eight.json)。旧任务不足八人时保留记录，修订任务图并重新确认。已结束的历史任务不必重跑。

用户级升级前用原版本预览检查、备份并卸载，按[安装说明](docs/user-scope.md)安装新版。安装器不设置宿主并发，不代替用户信任变更后的命令。核对脚本和看板时使用当前发行包，避免混用旧项目副本。看板对发布中状态增加短暂重读，持续不同步时仍须检查。

## 当前验收范围

RC2 新增[横纵向交互分析](docs/coordination.md)和可筛选的实时分工树。需求清楚可跳过访谈。五名原生工作者在隔离任务中核对消息计数，独立两稿各通过 24 个共同用例，B 入选。故意漏掉的来源字段经历拒收、关联纠偏、换版、签收和复验。真实子线程发现进度回显含全队详情，修复后由原线程验证。新版不替用户批准计划、hooks 或持久模式。真实登记使用隔离夹具，详见发行目录的 REPORT.md。

## 上一候选版记录

RC1 五名真实原生工作者，峰值三名，分批执行当时版本的五人示例。字段与样本双方互发，首版含有意引入的负时间差。拒收后完成 C1 本人回执、换版、签收及独立复验。两份统计脚本按相同十组用例验证，B 入选。第五人对三份已选来源逐一签收并复跑。试验在独立录入任务图和派工状态的夹具中进行，实际收发、文件、工作者 CLI、HTTP 和浏览器均为实测。保留在集成阶段，未伪造宿主回执或正式交付。详见[交互设计](docs/interaction.md)。

上述 RC1/RC2 记录保留历史人数与当时的验证范围。


2026-12-18 · Windows · 用户级隔离候选版

1. 先看[用户级安装与验收](docs/user-scope.md)。用户版由 `install_user.py` 部署，项目版仍使用 `install.py`。两种安装均先预览，已有同名项目时先核实当前任务。不要同时对同一会话使用两种入口。
2. 解压后运行 `python -I -S -B -X utf8 skills/swarm-it/scripts/swarm.py --version` 核对 `0.4.0-rc1`。用 `python -I -S -B -X utf8 tools/probe_user_turns.py` 重做隔离宿主实验，查看每个用例的正文与来源标记。负对照同样需要符合预期。
3. 这份包没有部署到日常环境。默认用户目录写入有额外开关。新 hooks 未获授权，桌面端实际点选、真实事件回调、持久模式与新派工仍需另验。用户级 hooks 会作用于所有工作区，审阅前请核对影响。发行目录旁的报告与证据对应本候选版。
4. 以下为第二轮及首版的项目级交接资料。历史截图、测试数量和原生实验仍归原始版本。另见[项目安装](docs/installation.md)、[恢复及交付检查](docs/contract.md)和[操作说明](skills/swarm-it/references/operations.md)。

## 第二轮复查重点

1. 已安装旧版时先用旧发行包核对和卸载。保留数据库、项目 hooks 原件和四份记录。建议在新临时项目检验，避免混用不同版本的看板和安装器。
2. 复核 `watch` 与并行回报，留意 `state_changed`、冲突备份、回读故障和迟到文件。先核对回执和原生线程，再处理未结束的轮次。
3. `active` 阶段多人乱序回报时，先检查许可、回执和工作目录。消息唤醒的旧线程先单独用 `--via-message` 登记，其余显式派工收齐实际标识后用 `start --also` 整批登记。若已 `paused`，先逐项核实剩余的预留已停工并记录普通 `stop`，再恢复和改派有效任务。主库繁忙时若出现回读故障，按[事件手册](skills/swarm-it/references/hooks.md)核对待处理标记。
4. 在隔离项目运行 `python -I -S -B -X utf8 -m unittest discover -s tests`。另附的第二轮交付目录提供三版复核脚本、差异补丁和结果。

## 先看结果

在解压后的根目录使用 Python 3.11+ 和 PowerShell 7。以下检查不消耗模型额度。`smoke.py` 要在临时项目建档和管理看板，请从普通终端或 Codex 主会话运行。子线程没有建档权限。

```powershell
python -B tools/verify_evidence.py --json
python -B tools/smoke.py
python -B tools/verify_evidence.py --view
```

1. 核验器应报告 13 份工作文件、4 份集成副本、检测到故意改坏的旧版，以及两条原生子回合重叠 16,680 毫秒。
2. `smoke.py` 在临时目录实际安装，检查四文件和看板从受理、草稿到取消的变化，然后卸载。加 `--with-host` 可核对真实 Codex 发现结果。新项目未获信任时，应看到 `registration.ok=false` 和派工被拒。
3. 打开 `--view` 输出的本机地址。展开 `P01-B-1` 查看坏输入与纠偏，检查 `P01-C-1` 的整合依据，比较 `P03-A-1` 至 `A-3` 的中断、接手和返工。此处显示已结束的归档。按 Ctrl+C 停止。检查[最终 JSON](docs/evidence/field/releases/42-36c3a9d324/P01/summary.json)和[逐项复验](docs/evidence/field/releases/42-36c3a9d324/P03/verification.md)。

按 [使用指南的预览步骤](GUIDE.md#1-在新目录预览)启动草稿，在保持页面打开的同时写一条发现，观察序号和时间。

开发机原工作区另保留了真实联测目录。仅当本机存在 `.lab/field` 时，在该工作区根目录的普通 PowerShell 或原绑定主会话中运行下列命令。第一条查询地址，最后一条在审阅完再执行。其他 Codex 主会话只能查询该任务的地址。停止后地址失效。随机地址及任务数据库不随 ZIP 分发。

```powershell
$Cli = 'skills/swarm-it/scripts/swarm.py'
python -B $Cli --root .lab/field --run live board url
python -B $Cli --root .lab/field --run live board stop
```

## 第一次正式验收

按[安装说明](docs/installation.md)选择独立项目，先预览改动。下列步骤需在目标项目的真实 Codex 会话核对，未观察到的事件保持待验证。

- [ ] 审阅项目、安装包、解释器和 12 条命令。只有你决定信任后，才在新会话检查 `doctor` 的路径、命令、唯一性、启用与信任。不要手工写信任或补发回执。
- [ ] 用 [使用指南的统计任务](GUIDE.md#3-在-codex-中使用)显式调用 `$swarm-it`。检查 `intake` 即建四文件、两层选型、按需澄清、生成 `plan.html` 和重新出图。确认前不得派工。确认后核对版本和完整指纹。
- [ ] 核实本会话持久模式、主线程工具前后事件、回读摘要和真实看板。`preflight` 通过后再预留名额。首批派工后核对 `SubagentStart` 与 `identify`、工作目录和实际产物。跟踪一条指令、对应回执和复验。
- [ ] 在可中断测试任务中写入新的检查点，再触发真实压缩。观察 `PreCompact → PostCompact → SessionStart(compact)`。让模型复述确认版、待办和纠偏项。恢复后重核模式、在途对象与四文件。
- [ ] 复核 `SubagentStop`、择优、集成和每条需求的交付证据。按[事件清单 B11](docs/requirements.md#b11-各类事件的验收差额)另查中断、正常退出和恢复。若待办未清或临时配置未还原，保留现场查因。

在发行包根目录只读复查，替换 `$Project` 和实际任务编号。退出码 3 表示仍有未观察项，2 表示存在阻塞或错误。即使返回 0，也要对照模型回答和实际交付物。

```powershell
python -B tools/verify_host.py --root $Project --run case-1
```

## 后续修缮

先看[十类实测与回归](docs/test-report.md)、[逐项对照](docs/requirements.md)和[已知限制](docs/limitations.md)。重点复核不同宿主的事件覆盖和在途恢复。调度与门禁见[架构决策](docs/architecture.md)和[运行手册](skills/swarm-it/references/operations.md)。本地脚本无法直接操纵当前原生代理树或持续查询持久模式，派工与纠偏通信由主代理执行。

源码改动后按 [AGENTS.md](AGENTS.md)运行测试并重建发行包。升级前用原发行版预览卸载，保留完整任务库。新脚本树会改变校验依据，重新审阅后再使用。
