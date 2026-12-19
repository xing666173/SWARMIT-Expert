# SWARMIT for DeepSeek Harness

[下载安装包](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip) · [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip.sha256) · [实测结果](docs/dsh-validation.md)

[English](README.md) · 中文 · [运行手册](skills/swarm-it/references/dsh.md) · [验证与限制](HANDOFF.md)

基于 SWARM_IT 0.5.0-rc3 的独立适配版。DSH 负责会话、派工和消息。SWARMIT 核对任务版本和身份，把分工、交接、纠偏和验收存进项目账本。建议先用空工作区检查原生插件。

## 在独立环境运行

需要 Python 3.11+、DeepSeek Harness 和可用的模型服务。本机实测宿主为 Windows 上的 0.3.0-rc.3。下面从解压后的目录用 PowerShell 7 执行。将 CLI 路径换成你的实际安装位置。

```powershell
$cli = 'C:\Apps\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd'
$lab = Join-Path $PWD '.lab\first-run'
$base = Join-Path $lab 'profile'
$project = Join-Path $lab 'work'
$homePath = Join-Path $base 'dsh'
New-Item -ItemType Directory -Path $project -Force | Out-Null
python -I -S -B install_dsh.py --home $homePath --root $project --capacity 8
python -I -S -B install_dsh.py --home $homePath --root $project --capacity 8 --apply
python -I -S -B install_dsh.py --home $homePath --check
python -I -S -B tools/launch_dsh.py --base $base --root $project --cli $cli --execute
```

最后一行启动仅监听本机的 DSH Web 会话。登录或配置 API 时请只在本机 DSH 界面输入凭据。隔离配置与日常桌面端相互独立。启动器按进程重定向 HOME、DSH_HOME、临时和应用目录，不继承日常 API 环境变量。请勿把整个 .lab 或运行日志上传。

在新会话输入「调用 swarm-it，只做 doctor 自检」。检查原生 skill 能加载正文、swarm_it 工具可见、四类事件注册完整。doctor 显示注册情况，实际触发和回读在建档后的 receipts 查验。注册成功不会自动批准任务。

## 运行任务

1. 描述目标和验收标准。主代理先规划，再查各项分工可用的工具，只追问会改变交付的歧义。
2. 审阅 plan.html 后确认当前指纹。DSH 未提供可核实的 Codex Persistent 开关时，需明确允许本次持续执行。中断或确认过期后重新核实。无有效预留不得派工。
3. 每个正式版本至少四名不同原生子代理实际提交。容量 8 是上限，按需分批。独立候选不共享解法。主代理按同一标准复验，再择优或合并。
4. 主代理用 board start 返回本机私有链接。看板显示树、工作表、账本交接、实际原生收发和可观测用量。联系人可见、消息入箱、本人签收和独立验收分别记录。用 board stop 停止。
5. 同一工作区下的 .swarm-it/control.sqlite3 负责业务记录，.swarm-it/dsh.sqlite3 保存原生事件摘要。子代理用 read 读取四份授权正文，再用 report、submit 更新个人工作表。看板、数据库和候选目录均有项目数据，工作区只向获授权的人开放。

正式评测默认关闭。仅在审阅评分脚本和限额后，在安装或明确升级时加 --allow-trials。派工前不得消耗正式额度。预算在启动评估前扣除，失败或中断后先核对回执。此选项只控制托管的评估命令，不能限制模型的 API 账单。

## 复验与移除

```powershell
python -B -X utf8 -m unittest discover -s tests -p "test_dsh*.py" -v
$env:SWARM_IT_TEST_PYTHON = (Get-Command python).Source
node --test plugin/index.test.mjs plugin/stream.test.mjs
python -B tools/native/probe.py --launcher $cli --lab "$lab\checks"
python -B tools/native/workflow.py --launcher $cli --lab "$lab\checks"
python -I -B tools/package_dsh.py
python -I -B tools/package_dsh.py --verify
```

原生探针以本机脚本回复驱动真实 DSH。真实推理对照另见[基准说明](bench/README.md)和[测量插件](tools/measure.md)。安装器移除前请关闭该隔离进程。

```powershell
python -I -S -B install_dsh.py --home $homePath --uninstall
python -I -S -B install_dsh.py --home $homePath --uninstall --apply
```

卸载仅移除经清单核对的本次安装。保留项目、凭据和会话，检测到手工修改时拒绝覆盖。升级使用同样的安装命令加 --upgrade，先预览后加 --apply。

## 按平台下载

| 平台 | 版本 | 安装指南 | 下载 | 校验 |
| --- | --- | --- | --- | --- |
| **Codex** | `0.5.0-rc3` | [安装说明](https://github.com/xing666173/SWARMIT-Expert/blob/main/README.zh-CN.md#安装到-codex) | [下载 ZIP](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip) | [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip.sha256) |
| **DeepSeek Harness (DSH)** | 预览版 | [安装说明](https://github.com/xing666173/SWARMIT-Expert/blob/main/dsh/README.zh-CN.md) | [下载 ZIP](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip) | [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip.sha256) |
