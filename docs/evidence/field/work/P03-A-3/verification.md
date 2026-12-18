# V1 集成返工复验 · P03-A-3

本轮重新读取两个来源文件，使用 Get-FileHash 和 Python hashlib 分别对原始字节计算 SHA-256，得到相同结果。

| 来源（相对 work 目录） | SHA-256 |
| --- | --- |
| `P01-C-1/summary.json` | `d8dbede9b9c2d6136993232022b7ae4b4e5b1bcf5f21e541008f991785c1706d` |
| `P02-A-1/reference.md` | `7f9fd6b5af51dae35bac8fddc389f9ca463854bc629ce816f329766aea53d87d` |

样本为 `[2, 8, 2, 4]`，排序为 `[2, 2, 4, 8]`。原始 JSON 恰含四个互异数值字段。

| 字段 | 实测值 | 手算基准 | 结论 |
| --- | ---: | --- | --- |
| `count` | 4 | 两个 2 各占一项，另有 8 与 4，共 4 项 | 一致 |
| `sum` | 16 | 2 + 8 + 2 + 4 = 16 | 一致 |
| `mean` | 4 | 16 ÷ 4 = 4 | 一致 |
| `median` | 3.0 | 中间两项为 2、4，(2 + 4) ÷ 2 = 3 | 一致 |

两个源文件逐项比对通过。集成完成后的副本须另行核验。

## 核验集成副本

在本轮 integrate 返回的新集成目录内运行以下 PowerShell 指令。任一文件缺失或摘要不符均停止验收，保留现场，再核查受影响的任务。

```powershell
$ErrorActionPreference = 'Stop'
$expected = @{
    'P01/summary.json' = 'd8dbede9b9c2d6136993232022b7ae4b4e5b1bcf5f21e541008f991785c1706d'
    'P02/reference.md' = '7f9fd6b5af51dae35bac8fddc389f9ca463854bc629ce816f329766aea53d87d'
    'P03/verification.md' = (Get-FileHash -LiteralPath '../../work/P03-A-3/verification.md' -Algorithm SHA256).Hash
}
foreach ($file in $expected.Keys) {
    $actual = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if ($actual -ne $expected[$file]) { throw "集成文件摘要不一致 $file" }
}
```
