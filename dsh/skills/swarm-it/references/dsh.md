# DeepSeek Harness 运行手册

## 调用与发现

用 DSH 原生 `swarm_it` 工具，参数是字符串数组。下列 JSON 各调用一次，按真实目标和任务号替换。不要拼成 shell 命令。对只读诊断只执行第一行。宿主锁定工作区与身份，不传 `--root`，不跨主会话改绑。

```jsonl
{"args":["doctor"]}
{"args":["--run","latency","intake","--goal","实现时延中位数并验证边界"]}
{"args":["--run","latency","verify"]}
{"args":["--run","latency","--brief","status"]}
```

- 以当前会话实际暴露的工具及参数为准。核实 `swarm_it`、`subagent`、`list_agents`、`send_message`，需要等待或停工时检查 `wait_agent`、`interrupt_agent`。工具缺失先排查插件加载和权限，勿替用户审批。见 [DSH 工具目录](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/tool-catalog.md)。
- 先 `discover 规划 --phase plan` 选设计方法，再按各交付物用 `discover 关键词 --phase task` 筛选。对照当前会话的技能清单，按确切名称用原生 `skill` 加载，核实所需插件、依赖、可写范围和输出格式。搜索命中不代表当前可用。若缺失，可在授权内换用同等工具并记录理由。需求清楚时跳过 grill-me。见 [DSH 技能机制](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md)。
- 主代理开工或切换模型时查 `profile`，子代理首次阅读可加 `--host-profile`。仅依本人宿主证据选策略。Flash 侧重小步验证，V4 Pro 先验证关键假设。未知型号使用通用规则，强度未记录则保留 unknown。策略属于本项目建议，不能据此推断持续执行状态或授权。参见 [DeepSeek 模型名称](https://api-docs.deepseek.com/quick_start/pricing/)和[推理强度](https://api-docs.deepseek.com/guides/thinking_mode/)。

## 确认、持续执行与派工

涉及脚本执行时，先用任务实际使用的宿主工具核对工作目录、读取一个获准的样本并运行最小检查。Windows 下核对 `Get-Location`、样本内容、实际输出和退出码。原生 `read` 成功只证明能读到文件。若 `pwsh` 落在其他目录或返回访问拒绝，保留原件，报告受影响的检查，继续能独立完成的工作。不要放宽沙箱或把未执行的脚本登记为通过。

1. 用原生 `list_agents` 核对当前树、容量和在途数。确认可用上限后登记 `capacity N --evidence "观测依据"`。N 为子代理容量。若宿主已排除主代理，直接用返回的 limit，本批空位用 limit 减 running。不要从 API 服务的并发额度推算代理数。
2. 写计划，明确需求编号、每人负责范围、检查点和统一验收。正式依赖写 `depends`，互查可选双向 `peers`。用 `validate plan.json` 核查，再 `revise plan.json --reason "设计依据"`。展示计划图、指纹、预算和风险，等用户明确确认本版后再 `confirm 完整SHA256 --evidence "用户确认依据"`。
3. 当前宿主有明确持续执行信号时登记 `persistent host --evidence "信号依据"`。无法观测时请用户确认本次 DSH 会话可持续执行，收到确认后用 `persistent user --evidence "本会话依据"`。该记录不启动后台服务。未知、关闭或过期则暂停，重新核实。不得借用其他会话的确认。
4. `board start` 后将链接仅交给用户。用 `receipts` 和 `preflight` 检查四文件、插件、身份和主会话工具前后回执。分别报告 `start`、`tool_start`、`tool_end`、`stop` 注册与实际触发。尚未发生的事件保留待验证状态。核实失败暂停并处理，勿合成回执。
5. 用 `--brief reserve --slots N` 预留本批实际空位。若返回 `shared`，每单合入 `shared.fields`，目录为 `directory_prefix` 拼该单 KEY，按本单编号取 `requirements` 和 `manifests`。每单调用原生 `subagent`，传 `description`、`prompt`，可选唯一名称如 `parser-a`。任务提示包含任务号、确认版、KEY、验收和证据、授权输入、本轮目录及工作者约定。不要转发整批材料。独立候选不继承主对话，不查看彼此实现。共享文件系统下仍需遵守目录边界。
6. 工作者用原生 `send_message` 将本人 `identify` 短标识和 KEY 发给主代理（根名称通常为 `lead`），用 `wait_agent` 保持本次工作轮次直至登记。主代理核对各人短标识、宿主名称及真实启动事件。用 `start KEY 代理名 --subject 短标识` 登记。整批时追加 `--also KEY 代理名 短标识`。乱序回报逐一对应，不猜配。用原生消息通知已登记的在途者开工。

## 交接与纠偏

子代理身份调用为 `{"args":["identify"]}`，不带 KEY。主代理同批统一登记，第一人用 `start` 和 `--subject`，每名其余成员追加一组 `--also`。日常写入在子命令前加 `--brief`，如 `{"args":["--run","latency","--brief","report","P01-A-1","--done","1","--current","已核对输入","--next","验证边界"]}`。检查点数按本轮累计填写，提交时须全部完成。参数不明时用子命令的 `--help`。

- **纵向**。子代理将身份、紧急求助发给主代理，主代理发送暂停和纠偏。**横向**。先看共享发现，按需用 `contacts` 核实可联系的在途轮次及目标路径，与 `list_agents` 的名称和状态交叉核对。无需预填同伴或达到消息数量。竞争和合并候选保持隔离，正式依赖取已选定的上游版本。
- **原生提醒**。例如用 DSH `send_message` 发送 `{"agent":"parser-a","message":"V1 P02-A-1，请核实收件箱 M3 的字段单位"}`。确认送达后仍要核实收件方处理情况。若无法直达，请主代理转达必要提醒。不得用通知唤醒已停工的旧轮次。
- **账本交接**。`send P01-A-1 P02-A-1 "核对单位" --kind handoff --file schema.md` 仅用于符合联系条件的双方。接收者查看 `inbox`，核对原件内容、字节、路径并实算每份文件的 SHA-256。用 `receipt M3 --accept "实测依据" --sha256 实算值` 依次重复哈希参数，或 `receipt M3 --reject "差异"`。无附件不传哈希。一般说明和反馈同样须签收。原生通信与账本操作分别取证。
- **纠偏**。主代理用 `correct KEY --instruction "需求、偏差、保留项、修正、复验"`，因拒收纠偏另加 `--message M3`。发送者 `report KEY --ack-id C1 --ack "修正方案" --current "定位单位" --next "重算"`，修正后重新交接并加 `--replace M3`。收到新签收后再提交，主代理独立复验。方法不同且符合契约时允许保留。

## 执行与复验

- 示例中所有 KEY、编号、路径、消息与证据都替换为本轮真实值。先 `read KEY`，按检查点 `read KEY --delta`，工作表用 `report KEY --current "核对单位" --completed "检查表头" --done 1 --next "复算样本" --file schema.md` 更新。受阻附 `--blocker` 和 `--help-request`，收到全局暂停用 `--hold` 回报。完成检查点且无未结项后 `submit KEY --file schema.md --evidence "实测结果"`，多文件重复传 `--file`。
- 主代理用 `--brief pulse` 保存游标，再用 `--brief pulse --since 游标` 增量处理。无待办时可用原生 `wait_agent` 有限等待，收到输入或超时后立即查增量。空闲、超时和结束通知都需要核对账本，避免把等待结果当作成功。核实检查点、原件、超期、阻塞和依赖后及时补派。看板区分联系人、消息、签收和验收，缺少用量证据时注明未核实。
- 独立执行 `review KEY pass --evidence "复验过程与结果"` 或登记 `fail` 并按需 `retry`。合并须另列来源、分配独立目录，并和最佳单稿按同标准复验。每任务用 `select KEY --reason "择优依据"` 发布一稿。用 `integrate` 核实集成副本，定制整合文件放入返回目录的 `_final/`，用 `assemble` 登记。逐项 `accept R1 --evidence "验收依据"`，失败时 `rework P01 --reason "差异及范围"`。检查恢复和停工后 `deliver --evidence "结论"`。
- 若中断，核对原工作区和绑定，重查任务、四文件和未完交接。恢复时以 `preflight`、`resume --evidence "恢复依据"` 的实际结果为准。取消时通知自己管辖的在途者安全停工。部分宿主未开放 `interrupt_agent`，可用时发出请求后仍需逐人查验停止回执。无法核实的保留待办。恢复临时配置，再 `cancel --reason "用户取消依据"`。

## 有限评测

先核实用户预算和计费边界。仅在用户审阅评分脚本且隔离安装已显式启用 `--allow-trials` 后使用 `trial`。建档附 `--limit 3 --final-reserve 1 --evaluator judge/score.py` 等实际额度与路径，并在计划中登记相同预算。子代理只做允许的本地探索。主代理复验四名不同子代理的提交后，按计划统一评分，保留终评次数。缺少授权或执行通道时保留成果并说明未评测项。中断先核实账本和评测记录，避免重复扣费，禁止另行启动计费入口。
