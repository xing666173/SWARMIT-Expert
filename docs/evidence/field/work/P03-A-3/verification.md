# V1 verification after integration rework · P03-A-3

The reviewer reread the two source files. Both `Get-FileHash` and Python's `hashlib` returned the same SHA-256 for each file. The hashes below refer to the English edition.

| Source relative to `work` | SHA-256 |
| --- | --- |
| `P01-C-1/summary.json` | `d8dbede9b9c2d6136993232022b7ae4b4e5b1bcf5f21e541008f991785c1706d` |
| `P02-A-1/reference.md` | `a362fd706070cf093b61c7ba167aa8b7cecb3ce6e1ff8a340a0824100f4f7659` |

The sample `[2, 8, 2, 4]` sorts to `[2, 2, 4, 8]`. The original JSON contains exactly four distinct numeric fields.

| Field | Observed value | Manual calculation | Result |
| --- | ---: | --- | --- |
| `count` | 4 | Two occurrences of 2 plus 8 and 4 give four items | Match |
| `sum` | 16 | 2 + 8 + 2 + 4 = 16 | Match |
| `mean` | 4 | 16 ÷ 4 = 4 | Match |
| `median` | 3.0 | The middle values are 2 and 4. (2 + 4) ÷ 2 = 3 | Match |

Both sources passed all checks. The integrated copies require a separate check.

## Check the integrated copies

Run these PowerShell commands from the new directory returned by `integrate` for this round. If a file is missing or a hash differs, stop acceptance, preserve the files and investigate the affected tasks.

```powershell
$ErrorActionPreference = 'Stop'
$expected = @{
    'P01/summary.json' = 'd8dbede9b9c2d6136993232022b7ae4b4e5b1bcf5f21e541008f991785c1706d'
    'P02/reference.md' = 'a362fd706070cf093b61c7ba167aa8b7cecb3ce6e1ff8a340a0824100f4f7659'
    'P03/verification.md' = (Get-FileHash -LiteralPath '../../work/P03-A-3/verification.md' -Algorithm SHA256).Hash
}
foreach ($file in $expected.Keys) {
    $actual = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if ($actual -ne $expected[$file]) { throw "Hash mismatch in integrated file $file" }
}
```
