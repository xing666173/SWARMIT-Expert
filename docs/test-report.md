# SWARM_IT 0.1.0 测试与证据

> 下列次数、覆盖率、脚本指纹、宿主观测和截图对应原始 0.1.0 归档。第一轮 `tests/test_review_*.py` 和第二轮 `tests/test_r2_*.py` 在临时目录复核行为。整批登记的新增接口另见 `tests/test_batch*.py`。合成事件不能证明真实授权或触发。第二轮的 `REVIEW.md`、`replay.py` 与 `results.json` 位于归档旁。

验证日期为 2026-12-17。Windows、PowerShell 7、Codex CLI `0.178.0-alpha.5`。原生通知采用 UTC 记录，看板按浏览器时区显示。主机实验、原生协作联测与模拟门禁分别判定，不能拼接成一次已授权的完整运行。

## 结论

- **自动回归**　Python 3.11.8、3.13.11、3.14.9 开启两项可选检查后各通过 152 项，无跳过。3.13.11 的 `coverage.py` 统计测试主进程的 `skills/swarm-it/scripts`，执行 2,240 条 Python 语句中的 2,096 条，覆盖率四舍五入为 94%。该指标不涉及前端、实际模型判断或其他子进程。见[逐项输出](evidence/tests.txt)。
- **现场验证**　真实 Codex 观察到并行、在途联系、同一代理续派、压缩、主动中断和跨进程恢复。实际联测文件通过独立哈希复核，真实浏览器记录同一展开行的状态变化。
- **尚未通过的验收**　未取得新项目和 12 个自有 hook 的用户信任，不具备真实正向触发及模型回读证据。未完成本人确认和真实持久模式开关变化下的全流程。程序在缺少必要条件时拒绝正式派工，见[实机检测](evidence/host-discovery.json)。

## 用户要求的十类测试

| 范围 | 测试类型和观察 | 证据 |
| --- | --- | --- |
| 1. Skill 加载和触发 | 真实 App Server 返回唯一启用的仓库级技能。首次显式调用能解释流程，Windows 只读沙箱中 8 次命令失败。新装终版再次显式调用，只读问答准确说明建档、出图、确认、派工和取消，无工具调用。未验证隐式自动命中。 | [首次事件](evidence/skill-activation.json)、[首次答复节选](evidence/skill-response.txt)、[终版指纹与事件](evidence/skill-final.json)、[终版答复](evidence/skill-final.txt) |
| 2. 四文件创建、更新和恢复 | 真实进程和文件。4 写进程各写 8 条，另有 2 个读进程，最终 32 条独立记录，序号 33。写完两份投影后强退，退出码 73，重启重建四份并验证。另覆盖删除、冲突备份、硬链接和 Windows 联接。 | [存储报告](evidence/store.json)、[测试代码](../tests/test_store.py) |
| 3. hooks 注册、触发与回读 | 真实安装、独立 App Server 发现及未授权拒绝。12 类已安装命令使用合成标准输入，首轮 13 次，换主后另测 1 次。实查前置拒绝、暂停、摘要和身份。真实原生项目事件待授权。 | [发现](evidence/host-discovery.json)、[命令回放](../tests/test_install.py)、[实际能力与限制](research/hooks.md) |
| 4. 原生并行 | 两轮各 3 个独立对话，分别完成存储方案比较、纠偏分析、DAG 返工分析。第二轮两个子回合有 16.680 秒重叠。另有真实 3 路联测。 | [第一轮比较](evidence/native-compare.json)、[第二轮活动](evidence/trace-compare.json) |
| 5. 同题多案 | 真实工作者分别使用标准库函数和排序计算。手算独立进行。合并稿单列，重新计算后选 C，保留 A、B。 | [A](evidence/field/work/P01-A-1/compute.py)、[B](evidence/field/work/P01-B-1/compute.py)、[手算](evidence/field/work/P02-A-1/reference.md)、[C](evidence/field/work/P01-C-1/compute.py) |
| 6. 在途纠偏 | 真实任务故意截断 B 版 JSON。代理报告解析错误，主代理修复输入、发送保留项和复验要求，代理回执并重做。独立探针也记录到子回合结束前的 `interacted`。 | [错误现场](evidence/field/work/P01-B-1/parse_failure.txt)、[联测事件](evidence/field.json)、[首次干预](evidence/native-steer.json)、[二次干预](evidence/trace-steer.json) |
| 7. 看板自动刷新 | 真实浏览器一次导航、386 次轮询、25 个采样，观察到 P01-B-1 同一展开行从执行中、受阻、修正中到待复验。另用构造数据测焦点、过期、断线、回退、跨任务错误和 320–1366 像素窗口。 | [真实页面日志](evidence/field-browser.json)、[真实截图](evidence/live-review.png)、[界面回归](evidence/tests-browser.json)、[规划图检查](evidence/plan-browser.json) |
| 8. 异常、失败与改派 | 真实 P03-A-1 写入检查点后被主代理主动中断，核对中断状态，换代理以 A-2 接手。原生续派另见同线程两轮活动。 | [检查点](evidence/field/work/P03-A-1/checkpoint.txt)、[接手稿](evidence/field/work/P03-A-2/verification.md)、[续派](evidence/trace-resume.json) |
| 9. 压缩、中断和恢复 | 两次真实压缩后均复述随机标记。临时线程在回答中断后显式恢复返回 `-32600`，同线程下一轮仍准确复述。普通持久线程关闭第一个 App Server 后，第二个进程恢复同一线程并读回标记，只归档此次新建的测试线程。项目压缩事件配对使用合成输入。 | [第一次压缩](evidence/native-resume.json)、[第二次压缩](evidence/trace-resume.json)、[中断](evidence/native-interrupt.json)、[冷恢复](evidence/native-restart.json)、[缺失回执测试](../tests/test_controls.py) |
| 10. 最终合并与验收失败返工 | 故意改动首版集成副本 `P03/verification.md`，`accept R2` 检出哈希漂移。保留 P01、P02，重新派发 P03-A-3，再次集成并重验两项需求。 | [拒绝证据](evidence/field-failure.json)、[失败副本](evidence/field/releases/34-88a34f6b20/P03/verification.md)、[最终复验](evidence/field/releases/42-36c3a9d324/P03/verification.md) |

## 如何解读联测

主代理通过本次开发会话的原生工具派工、发消息、主动中断、改派，并依据真实文件和回报更新隔离的领域层试验。联测直接调用状态、存储和质量模块，独立于面向用户的正式执行入口。`confirmed=true` 仅表示试验使用固定计划，`phase=delivered` 仅表示业务复验结束。`gates.hooks` 和 `gates.persistent` 在归档中均为 `unknown`。没有向生产控制器注入信任凭据或让用户代为确认。

[联测归档](evidence/field/)保留 13 份工作文件、4 份最终副本和 1 份故障副本。`P01-C-1` 的样本 `[2, 8, 2, 4]` 输出计数 4、和 16、均值 4、中位数 3。[校验器](../tools/verify_evidence.py)核对 8 份核心 JSON 的规范化摘要、实际文件、代理时间线及看板样本。它不会执行归档脚本，也不提供外部签名。归档反映当时的实现，后续新增的分工列和指令编号见当前回归。

## 回归重点

| 用例 | 验证内容 |
| --- | --- |
| [状态](../tests/test_model.py)、[质量](../tests/test_quality.py) | 非法依赖、过时版本、遗漏回执、合并退步回退、受影响下游和定制交付变更 |
| [控制](../tests/test_controls.py)、[异常窗口](../tests/test_adversarial.py)、[完整工作流](../tests/test_runtime.py) | 使用模拟宿主配真实磁盘和 HTTP。覆盖反序登记、旧主线程、迟到停止、许可失效、回读冲突、恢复与取消。 |
| [调度](../tests/test_scheduling.py) | 12 张固定种子依赖图，领域层测试使用模拟文件证据。真实 7 个进程争抢 3 个预留名额，未重复或超额。 |
| [混合派工](../tests/test_reuse.py) | 6 项合成宿主事件用真实 SQLite 和 HTTP。另在内存枚举两种协作接口下各 560 种有效顺序，核对两个新线程和一个续派线程的许可归属。 |
| [看板](../tests/test_board.py)、[发现](../tests/test_discovery.py)、[依赖图](../tests/test_diagram.py) | 地址与访问约束、服务重启、工具与限制识别、渲染与内容转义 |
| [Hooks](../tests/test_hooks.py)、[安装](../tests/test_install.py)、[归档](../tests/test_evidence.py)、[发行](../tests/test_package.py) | 信任状态识别、命令回放、备份与回滚、归档篡改、实际解压和安装 |

### 跨版本复查

在 Windows 下，3.11 最初没有找到缺少扩展名的可执行程序，另有一次看板关闭时读进程正占用 `board.url`。现按受限的 `PATHEXT` 列表检查候选文件，删除标识前核对服务令牌，短暂共享冲突时重试。3.11 随后独立跑完五轮看板套件，每轮 11 项，包含两进程竞争、强制结束和重启。三版本总表统计相同测试集，不重复计入这些轮次。

### 交叉审查后的复验

正序、倒序的严格串行计划走同一套依赖分层。先串行再分叉的任务不能全程本地执行。Windows 多行内容按页面原始字节确认，改动换行符会被拒绝。首次绑定普通终端草稿后恢复同一指纹。已启动的子线程不能改成本地执行，已提交但尚未停止的线程不能立即复用或通过修订消除待查回执。取消时核对每一条独立停工依据，不补写原生回执。这些均为模拟宿主的控制测试。

## 本地复跑

先解压，进入发行包根目录。普通终端即可运行以下命令。

```powershell
python -B -X utf8 -m unittest discover -s tests -v
python -B tools/verify_evidence.py --json
python -B tools/smoke.py
```

默认跳过需显式启用的宿主目录探测和命令回放。要运行这两项及新项目拒绝试验，使用已安装的 Codex CLI 与 PowerShell 7，在单独终端执行。仅检测安装目录，不发起模型轮次。

```powershell
$env:SWARM_IT_TEST_CODEX = '1'
$env:SWARM_IT_TEST_HOOK_REPLAY = '1'
python -B -X utf8 -m unittest discover -s tests -v
python -B tools/smoke.py --with-host
```

`smoke.py` 的顶层 `ok` 只表示试验断言通过。用 `--with-host` 时应分开查看 `registration.ok`、`gate_issues`、`denied_reservation`。终端未绑定 Codex 线程时会另报缺少主会话。浏览器回归另需 Python Playwright 与可用的 Chromium、Chrome 或 Edge，复跑使用新的输出目录。 第二轮起存储报告和浏览器输出遇到同名文件即停止，请使用新路径。文件逐一独占创建，若中途写入失败，请保留现场并另选空目录复测。

```powershell
python -B tests/browser_board.py --out .lab/browser-local
python -B tests/browser_diagram.py --out .lab/diagram-local
python -B tests/test_store.py --evidence .lab/store-local.json
```

### 真实对话探针

**以下命令会使用当前账户和模型额度。** 只在确认允许后执行。使用全新的输出路径，保持当前客户端权限和信任设置。`$Project` 须指向已按说明安装的独立项目。激活探针将保存模型答复，发布前须检查其中的个人信息。

```powershell
python -B tools/native_probe.py --run-live --output .lab/new-native
python -B tools/interruption_probe.py --run-live --output .lab/new-interrupt
python -B tools/restart_probe.py --run-live --output .lab/new-restart
python -B tools/activation_probe.py --run-live --root $Project --instructions-only --output .lab/new-skill.json
```

模型行为和版本可能变化。检查事件中的实际子线程、时间重叠、交互前后次序、压缩记录与召回结果。命令退出成功不保证满足以上条件。受信任项目的人工验收步骤见 [HANDOFF.md](../HANDOFF.md)。
