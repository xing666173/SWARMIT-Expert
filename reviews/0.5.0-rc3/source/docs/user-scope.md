# SWARM_IT 用户级安装与桌面端验收

适用版本 `0.5.0-rc3`，在第二轮修复版上独立开发。适用于本机 Windows、PowerShell 7、Python 3.11+ 和 Codex。实测组合与证据见发行目录中的 REPORT.md。项目版继续使用[项目安装器](installation.md)。

## 绑定互斥与历史版本

两个 0.3 入口在同一工作目录争用同一会话时，建档和接管串行处理。两个不同会话可以分别使用用户版和项目版。旧入口没有参与新锁，混用旧版本时仍可能双重建档。此时新版阻止冲突会话正式派工。不要在同一会话同时启用两种入口。保留原始数据库并核对版本，在原入口安全停工、解除错误绑定。不要通过重写索引规避冲突。

## 安装后如何调用

在 Codex 桌面端新建对话，有项目时选目标项目，没有项目时保持未选择。输入 `$swarm-it`，选中用户级 Skill，接着写任务。例如 `$swarm-it 设计并验证一个离线文本去重工具`。首次回复应核对作用域和工作目录，随后按[工作流](../skills/swarm-it/SKILL.md)规划。图的确认、持久模式和正式派工检查保持不变。

- 工作区取宿主分配的实际初始目录。未选项目的对话也要有本机可写工作目录。不能写时先说明权限限制。不要猜测上个项目、切换到用户配置目录或临时关闭沙箱。
- 普通项目无需创建项目 Skill 或配置。工作区内用户任务写入 `.swarm-it-user/runs/<任务号>/`，以建档命令返回的 `directory` 为准。保留该目录以便恢复，勿提交账本、产物、看板地址等私有数据。
- 已有同名项目版时，裸文本可能无法自动展开正文。优先从候选中点选用户路径 `<CODEX_HOME>/skills/swarm-it/SKILL.md`。若界面无法区分，可使用显式路径形式 `[$swarm-it](C:/实际用户目录/.codex/skills/swarm-it/SKILL.md)`，需替换示例路径。路径消歧已在 App Server 验证。经本人信任的用户级 UserPromptSubmit 也会为以独立 `$swarm-it` 开头的未绑定提示提供条件性入口提示，已有绑定或已选路径优先。
- 旧项目版可能要求所有已启用的同名 Skill 只有一个。用户版启用后旧版的 `doctor` 可能不通过。先收尾旧任务，或继续在独立环境保留旧版。新版本只允许另一作用域中路径明确的已知副本共存。不要在同一会话混用两个入口。

## 在隔离环境复现

从解压后的发行包根目录运行。首个脚本为每个场景创建临时用户和 Codex 配置，启动实际本机 Codex App Server，以回环固定响应检查发送的模型请求中是否包含完整正文。它不登录、不审批、不使用付费模型，不复用日常会话。

```powershell
python -I -S -B -X utf8 tools/probe_user_turns.py
python -I -S -B -X utf8 -m unittest discover -s tests -p 'test_user*.py' -v
```

要复核 12 类命令和本机看板，使用一次性测试终端，在第二条命令前设置 `$env:SWARM_IT_TEST_HOOK_REPLAY='1'`。这组命令接收合成事件。不可将它们注入真实会话补回执。普通对话负对照应只列出名称，未插入 Skill 正文。

若只想验证文件变化，可使用全新的临时目录。下列命令不切换当前桌面端的配置目录。

```powershell
$testHome = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString()))).FullName
python -I -S -B -X utf8 install_user.py --home $testHome
python -I -S -B -X utf8 install_user.py --home $testHome --apply
python -I -S -B -X utf8 install_user.py --home $testHome --uninstall --apply
```

## 部署、信任与撤销

1. 核对 ZIP 摘要和安装源。安装器要求指定已有本地目录的绝对路径。默认只预览。遇到现有 `hooks.json` 必须显式加 `--merge-hooks`，先审阅冲突与备份。写入默认用户目录还需要 `--allow-profile` 与 `--apply`。本次测试没有对日常目录执行这些操作。
2. 安装器写入 `skills/swarm-it/`、`hooks.json` 及 `.swarm-it/install-user/` 中的安装和恢复信息。它不改 `config.toml`、登录、权限、代理上限或信任选择。已有未知 Skill、清单不符或 hooks 有冲突时拒绝覆盖。
3. 用户级 hooks 影响所有项目。仅在决定部署后，由本人在桌面端设置中逐项审阅 12 条 `SWARM_IT User /` 命令，包括固定解释器、脚本绝对路径、脚本摘要和末尾 `user-hook`。不要沿用项目版授权。即使无任务，命令启动与完整性校验仍有耗时，桌面端可能显示运行状态。解释器和安装目录须长期稳定。
4. 新对话中用相同的绝对解释器执行 `doctor`，检查 `scope=user`、Skill 路径和各项信任。建档后执行正常工具调用，核对 `receipts`、`verify`、`preflight`。也可在原环境用 `python -I -S -B -X utf8 tools/verify_host.py --user --root <工作区> --run <任务号> --json` 只读复核。退出码 2 表示阻塞，3 表示尚缺证据。详见[事件手册](../skills/swarm-it/references/hooks.md)。
5. 撤销前停止派工、确认在途工作已结束、停看板、备份任务并关闭使用中的会话。用原安装器及同一解释器预览 `--uninstall` 后按相同目标执行卸载。默认用户目录写入仍需双开关。检测到后续编辑时先保留现场，避免自动回退覆盖。卸载保留工作区任务和由宿主管理的信任记录。

## 路由与恢复

入口由实际安装路径和活动 CODEX_HOME 确定。工作区内另设 `.swarm-it-user/control.sqlite3`，不迁移项目版 `.swarm-it/`。两份空索引以配置目录、工作区和会话摘要定位绑定。用户 hook 仅在事件目录与实际本机进程目录一致时，逐级查找当前目录及祖先的索引，再核对控制库所有者。不会从工作区动态加载另一份脚本。无关的未绑定会话不写账本，不回显提示词、命令内容或模型输出。

- 主代理和工作者沿用同一入口、初始工作区和任务编号。切到无关目录时不自动追踪。嵌套工作区发生多重有效绑定时暂停，核实原所有者后安全解绑。
- 一份索引损坏时停止派工。两份都缺失时独立 hook 可能无法区别未绑定会话，主代理的就绪检查仍会失败。回原工作区核实 `CODEX_HOME`、`status` 和 `verify`，按需由原主线程执行 `--run <任务号> recover --preserve`，重新取得工具前后回执。异常的非空文件、链接或权限错误需先保留现场并处理。
- 恢复任务时复核四文件、确认版、未完成轮次和实际代理。终验后可在无在途工作时 `unbind`。绑定检查用于防止误写，不能隔离同一系统账号下的其他进程。

宿主行为以本机验证为准。参考 [OpenAI Skills](https://learn.chatgpt.com/docs/build-skills) 与 [OpenAI Hooks](https://learn.chatgpt.com/docs/hooks)。
