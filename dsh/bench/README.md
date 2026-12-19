# DSH 隔离对照基准

两道中文题共用一个外部裁判，只依赖 Python 3.11+ 标准库。所有命令从 `SWARMIT-DSH/` 执行。准备和报告不会启动模型、安装插件或修改用户配置。

## 准备

```powershell
$run = Join-Path $env:TEMP ("swarm-dsh-" + [guid]::NewGuid())
python -B -X utf8 bench/bench.py prepare --out $run
```

输出目录必须全新。默认随机种子只留给裁判。一次生成下列工作区，每道题的 A/B 题面、数据和初始代码逐字节相同。

| 题目 | 对照组 | 实验组 | 机器评分 |
| --- | --- | --- | --- |
| Debug | `debug/A` | `debug/B` | 16 项边界条件及 4 组乱序重放的通过数 |
| AutoResearch | `research/A` | `research/B` | 24 家合成门店未来一周的终评 RMSE，越低越好 |

每个会话只给对应的单个工作区，按组隔离宿主读写权限。不要将父目录、`_judge`、本仓库、另一组的材料或裁判输出交给参赛者。目录划分本身不提供系统级隔离。记录 DSH 版本、模型、模式、并发额度、工具权限、开始与结束时间。保持条件一致，A 使用原生工作流，B 通过项目插件启用 SWARM_IT，分别发送同一题的 `TASK.md`。如需更换设置或追加提示，按组记录差异。调换组序或重跑时使用全新目录。

## Debug 复验

任务要求修复多门店跨时区对账。四人可分管记录版本、金额、日期和日结。八人可增加独立边界用例、乱序重放、输入不变性核对和接口审查。检查下游是否拿到最新的上游稿件，若遇到真实冲突再核对纠偏及回执。

在各组工作区检查提交的 `test_regression.py` 和 `NOTES.md`，审阅后运行 `python -B public.py` 和 `python -B -m unittest test_regression -v`。在独立受限环境中审阅四个模块后执行外部判分。

```powershell
python -B -X utf8 bench/bench.py grade --out $run --group A --reviewed
python -B -X utf8 bench/bench.py grade --out $run --group B --reviewed
```

评分器把四个模块复制到临时目录，调用独立 Python 进程并限制执行时间。候选代码有该进程的系统权限。只运行已审阅的程序。隐藏样例只检验公开入口的输出、冲突异常和输入不变性，函数接口、测试质量和根因说明需要另查。未全过时退出码为 1，判分仍保留，后续改稿会标记为 `stale`。

## AutoResearch 限次评分

实验组需要用户审阅本组 `judge/score.py` 并批准该专项评测。授权后仅在实验项目安装时使用 `--allow-trials`，按 [DSH 手册](../skills/swarm-it/references/dsh.md) 登记预算并使用原生 `swarm_it`。以下数组分别展示建档和首轮探索。两步之间仍需完成确认、预检、派工及至少四名不同子代理的本人提交和独立复验。以本次实际的 run、KEY、原稿路径和评测编号为准。

```jsonl
{"args":["--run","sales","intake","--goal","按 TASK.md 预测门店销量","--limit","3","--final-reserve","1","--evaluator","judge/score.py"]}
{"args":["--run","sales","trial","P01-A-1","--file","predictions.csv","--tag","e1","--stage","explore","--execute","judge/score.py","--arg","{file}","--arg","{sha256}","--arg","{stage}"]}
```

第二份独立稿使用其 KEY 和新编号。用 `select` 选定胜者后，终评改用所选 KEY、新编号和 `--stage final`，仍传入三个占位符。未获授权或未通过预检时，先保留可验证的本地成果，注明缺失终评。

开题前在外部终端启动对应组裁判。并行跑两组需各开一个终端。等待输出 `ready`。

```powershell
python -B -X utf8 bench/bench.py serve --out $run --group A --seconds 1800
python -B -X utf8 bench/bench.py serve --out $run --group B --seconds 1800
```

每组绑定独立的本机环回端口。`judge/endpoint.json` 仅在服务运行时使用，请勿归档或分享。终评成功、按 Ctrl+C 或到期后自动清理。若进程被强制终止，确认旧进程已退出后只移除该组残留的 `judge/endpoint.json`，再用原命令启动。保留 `_judge` 的 SQLite 库，扣次与原稿可重放。

四人可独立开发两份模型、核查时序切分并复验格式。八人可增加独立方法、数据质量和误差分析。保持候选隔离，使用共享记录核对数据口径。主代理取得独立复验证据后才提交两次探索，按前七天的 RMSE 选原稿，只用该稿终评后七天。训练期回测免费。已接收的错误 CSV 扣次，完全重复的探索、超限或错误终评原稿均被拒绝。客户端摘要错误、调用失败等情况可能已被 SWARM_IT 记为尝试，保留双方回执并先核对再决定是否继续。题目里列有直接和受控调用方式。

## 汇总与复算

```powershell
python -B -X utf8 bench/bench.py report --out $run
python -B -X utf8 -m unittest discover -s tests -p 'test_dsh_bench*.py' -v
```

报告读取已有 Debug 判分，按提交原稿重算预测误差，列出输入变化、每次提交的 UTC、摘要和剩余次数。`null` 指尚未判分。保留原始结果，有输入变化、过期判分、预算不符或缺终评时单独标明。预测脚本能否复现同一 CSV、时序泄漏、方法独立性由审查人另核。

为核查多人协作，另取宿主事件与工作表中不同代理的会话标识、开始和结束时间、产物摘要、交接双方与签收、真实消息及纠偏后复验。区分可联系、已发送、已签收。按需沟通，允许零横向消息。计时从收到题目至交付，分别列明等待确认和执行时间。主子代理用量按宿主可见的缓存输入、未缓存输入和输出分列，缺失指标标为未核实。离线评分不提供这些宿主证据。

固定 `prepare --seed 731283` 可复算程序基线。Python 3.13 下原始对账通过 2/20，最近四次同星期销量均值的探索 RMSE 为 32.595858，终评 RMSE 为 39.299734，各 168 行。正式对照用新的随机种子和当次基线。
