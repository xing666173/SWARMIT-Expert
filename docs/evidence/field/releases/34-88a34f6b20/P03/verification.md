# V1 independent review · P03-A-2

After reading the P03-A-1 checkpoint, the reviewer hashed both source files with `Get-FileHash` and Python's `hashlib`. Both methods matched the checkpoint. The hashes below refer to the English edition.

- SHA-256 of `P01-C-1/summary.json` is `d8dbede9b9c2d6136993232022b7ae4b4e5b1bcf5f21e541008f991785c1706d`.
- SHA-256 of `P02-A-1/reference.md` is `a362fd706070cf093b61c7ba167aa8b7cecb3ce6e1ff8a340a0824100f4f7659`.

The sample `[2, 8, 2, 4]` sorts to `[2, 2, 4, 8]`. The JSON contains exactly four distinct numeric fields.

| Field | Observed JSON value | Manual calculation | Result |
| --- | ---: | --- | --- |
| `count` | 4 | Four integers including both occurrences of 2 | Match |
| `sum` | 16 | 2 + 8 + 2 + 4 = 16 | Match |
| `mean` | 4 | 16 ÷ 4 = 4 | Match |
| `median` | 3.0 | (2 + 4) ÷ 2 = 3 | Match |

The review passed. All four fields match the manual calculation. The median values 3.0 and 3 are numerically equal.
Fault injection in the integrated copy only, simulating a change after copying.
