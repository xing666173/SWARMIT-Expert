# 两层工具检索实测

2026-12-17，Windows、PowerShell 7、Python 3.13.11。在开发仓库用 [discover](../../skills/swarm-it/scripts/swarm_it/discovery.py) 默认范围检索项目及用户技能、插件元数据和 PATH 中的候选命令。下列两条规划查询和十四条任务查询各取前 12 条，仅记录与 [设计稿 01](../../SWARM_IT.md) 有关的结果。没有调用模型、联网、安装依赖、执行检索发现的脚本或更改技能配置。

```powershell
$cli = "skills/swarm-it/scripts/swarm.py"
$plan = "统计报告 需求澄清","产品三维建模 宣传动画 静态海报 展示网页"
$task = "统计","统计 JSON Python","三维建模","编程动画","静态海报","网页视觉","archify","canvas-design","design-taste-frontend","brainstorming","grill-me","remotion","Node npm","中文文本校对"
foreach ($q in $plan) { python -I -B -S -X utf8 $cli --root . discover $q --phase plan --limit 12 }
foreach ($q in $task) { python -I -B -S -X utf8 $cli --root . discover $q --phase task --limit 12 }
```

## 第一层 · 任务与方案

统计报告命中 `grill-me`（仅显式调用）、`grilling`、需求分析技能和内置 `swarm-plan`。先明确样本、口径、舍入与输出字段，再让两种算法按同一输入交叉复算。产品任务首项为 `swarm-plan`，也找到 `brainstorming`。先确认尺寸、材质和品牌素材，模型导出后验收下游兼容性，海报版式、网页布局与动画分镜可提前并行。

再次按名检索时，`brainstorming` 与 `superpowers:brainstorming` 都匹配短名。`grill-me` 的显式调用限制仍在。未命中同名 `archify`，可用内置 `swarm-diagram` 展示依赖和验收条件。这些是选型建议，本次未派工。

## 第二层 · 工具与验收

| 产物 | 实测命中或缺口 | 选择与待验证项 |
| --- | --- | --- |
| 统计 JSON | `统计` 命中 `nature-statistics` 和 `statistical-analysis`。加 `JSON Python` 后首项为 `python` | 选已知来源的 Python 标准库。四个字段无需额外包，复算见下文 |
| 三维模型 | `blender` 在 PATH 未命中。发现 `lab-hardware-cad` 1.2，兼容性未知 | 可评估几何建模。先核对尺寸、材质及导出格式，不能据此认定可替代成品渲染 |
| 编程动画 | 发现 `remotion` 4.0.544。PATH 命中 `node`、`npm`、`ffmpeg`、`ffprobe` | 版本兼容、依赖安装及渲染权限未核。需样片检查比例、时长与关键帧 |
| 静态海报 | 未命中同名 `canvas-design`。发现 `latex-posters`、`pptx-posters`，PATH 未命中 `inkscape` | 先核字体、导出依赖和尺寸，再用样张检查文字、构图和清晰度 |
| 网页视觉 | 未命中同名 `design-taste-frontend`。插件 `sites` 和技能 `sites:sites` 均显示 `apps=unknown` | 先核应用权限。可评估本地 HTML/CSS，需在浏览器验证响应式布局和信息层级 |
| 无命中对照 | `中文文本校对` 返回 `manual-review` | 改查同义词与宿主清单，或按同一标准人工复核 |

## 最小能力验证

用本次已知来源的解释器在内存中独立复算，并与[已归档的统计产物](../evidence/field/releases/42-36c3a9d324/P01/summary.json)比对。实际得到数量 4、总和 16、均值 4、中位数 3.0，JSON 的 SHA-256 一致。

```powershell
@'
from statistics import mean, median
from hashlib import sha256
from pathlib import Path
import json
x = json.loads('[2,8,2,4]')
a = dict(count=len(x), sum=sum(x), mean=mean(x), median=median(x))
y = sorted(x)
b = dict(count=4, sum=2+8+2+4, mean=(2+8+2+4)/4, median=(y[1]+y[2])/2)
actual = (json.dumps(a, indent=2)+'\n').encode()
expected = Path('docs/evidence/field/releases/42-36c3a9d324/P01/summary.json').read_bytes()
assert a == b and actual == expected
print(a, sha256(actual).hexdigest())
'@ | python -I -B -S -X utf8
```

其余工具只核查元数据或命令存在性。检索结果受本机目录、索引上限和声明格式影响，未命中不能证明未安装，命中不能证明已获授权。替代改变格式、质量或安排时按[规划手册](../../skills/swarm-it/references/planning.md)重新确认。[回归测试](../../tests/test_discovery.py)用临时目录覆盖重名、策略、依赖、链接与敏感字段过滤。
