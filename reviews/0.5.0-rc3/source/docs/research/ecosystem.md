# SWARM_IT 工具选型与复用边界

2026-12-17 以 [设计正文](../../SWARM_IT.md) 01–05、[原图](../../设计稿.png) 的流程标签和[补充提醒](../../SWARM_IT_Notes.md) ①–⑤ 为准。图中 01 的挂载检查对应正文 02。下文区分本机观察、上游说明与实现建议。只读调查未安装插件、调用第三方脚本或移植其代码。

## 本机观察

| 候选 | 可核对的证据 | 取舍 |
| --- | --- | --- |
| planning-with-files | 用户技能标注 3.23.0，带 `codex-plan-selection-2026-10-07` 补丁。模板包括前三份记录。该会话确实收到有界计划注入。 | 沿用三个文件的职责，独立实现四文件读回和状态校验。技能头部使用 Claude 环境变量，现有注入无法证明新 hooks 已获信任，亦无法证明读到了 `subExcel.md`。 |
| grill-me / grilling | 前者只有转发指令，`agents/openai.yaml` 禁止隐式调用。本会话可见后者。 | 按决策依赖分轮澄清，能查明的事实先查。现有 grilling 会为查证派工，与设计的确认前限制冲突，采用独立澄清流程。 |
| brainstorming | 本地版与 Superpowers 7.1.0 插件版的 `SKILL.md` SHA-256 前缀分别为 `61a7ef91`、`76fc1645`。插件目录确认 Superpowers 已安装。 | 用来源和版本消除同名歧义。借鉴方案比较，避免叠加两套写计划、确认和派工流程。 |
| archify | 所查技能目录、插件缓存及插件目录精确名称检索未命中。本地有 markdown-mermaid-writing 和 context-diagram，PATH 未找到 mmdc 或 dot。 | 单一系统边界图不表达任务依赖。直接从确认候选计划生成可离线打印的 HTML，保留多方案和验收信息。 |
| 产物工具 | 有 Remotion 4.0.544 插件、Node 和 FFmpeg。PATH 未找到 Blender。技能清单未见 canvas-design、design-taste-frontend。插件目录查 kanban 返回 Trello、Miro，均未安装。 | Remotion 技能存在不能保证项目依赖或渲染成功。先试最小样片。保持本地状态看板，避免把用户任务发到外部服务。 |

这些结论只覆盖本次环境。技能缓存、宿主公开能力、依赖就绪与实测通过应分别记录。插件目录模糊搜索会命中不相关应用，须复核名称、工具和权限。

## 两层发现

1. **设计任务。** 按目标、决策难点和约束找规划或领域技能。先列需求编号、交付物、可并行项、备选路线、依赖及统一验收条件。把需用户决策的问题和可自行查明的事实分开。
2. **按产物匹配。** 对每项任务单独查找，先筛输入输出、运行依赖、权限和数据边界，再比较本地验证记录。保留候选来源、选用理由、验证样例、替代成本和未核实项。例如视频工具不可用时，先验证其他编码路径是否满足分辨率、时长和音轨，不能把静帧当作成片。
3. 出图并取得用户明确确认。若替代改变格式、质量或安排，修订受影响项并重新出图确认。工具清单不授予执行权限，也不能代替确认。

[Codex 技能规范](https://learn.chatgpt.com/docs/build-skills)说明同名技能可并存、初始清单可能省略项及显式调用策略。[Agent Skills 规范](https://agentskills.io/specification)中的兼容性为自由文本，不能当命令执行。宿主可用时核对 [App Server](https://learn.chatgpt.com/docs/app-server) 的 `skills/list`，收到 `skills/changed` 后重新查询。该文档仍将 `plugin/list` 和 `plugin/read` 标为开发中，首版不强依赖。核验 [hooks](https://learn.chatgpt.com/docs/hooks) 时分开记录配置、信任和实际事件。

## 上游许可和同类设计

| 来源 | 可借鉴的部分与边界 |
| --- | --- |
| [Planning with Files](https://github.com/OthmanAdi/planning-with-files/blob/master/LICENSE)、[Matt Pocock Skills](https://github.com/mattpocock/skills/blob/main/LICENSE)、[Superpowers](https://github.com/obra/superpowers/blob/main/LICENSE) | 上游为 MIT。无法仅凭同名推定本地补丁的来源和许可。若后续需要修改，先确认具体版本及权利，再另建独立命名副本，保留适用的版权和许可声明。 |
| [Archify](https://github.com/tt-a1i/archify) | 借鉴架构图可检查性。当前主许可为 [Apache-2.0](https://github.com/tt-a1i/archify/blob/main/LICENSE)，[NOTICE](https://github.com/tt-a1i/archify/blob/main/NOTICE) 列有旧版 MIT 和组件例外。未打包其模板、字体或运行时。 |
| [OpenAI Symphony 规范](https://github.com/openai/symphony/blob/main/SPEC.md) §§8、13 和[仓库](https://github.com/openai/symphony) | Apache-2.0。参考并发余量、重新核对运行状态、分工作区与只读状态视图。这里由主代理按确认版审核，保留同题多案和拒选历史，无需外部工单系统。 |
| [Agent Orchestrator](https://github.com/OrchestratorInc/agent-orchestrator)、[Vibe Kanban](https://github.com/BloopAI/vibe-kanban) | 仓库标示 Apache-2.0。前者展示按任务隔离工作区，后者展示看板与评审，README 已公告逐步停止。首版用分目录和本地看板，不要求 Git 分支、云账号或常驻第三方服务。 |

以上为选型依据。实际发布若纳入第三方材料，须重新核对对应版本的许可、修改标记、归属与 NOTICE。插件包声明不能替代下游引擎、服务及素材本身的授权。
