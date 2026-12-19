# V1 sample statistics by hand

The original sample is `[2, 8, 2, 4]`. Sorting in ascending order gives `[2, 2, 4, 8]`, keeping both occurrences of 2.

| Field | Calculation | Result |
| --- | --- | ---: |
| `count` | 2 occurs twice, 4 and 8 once each. 2 + 1 + 1 = 4 | 4 |
| `sum` | 2 + 8 + 2 + 4 = 16 | 16 |
| `mean` | Divide the sum by the count. 16 ÷ 4 = 4 | 4 |
| `median` | Average the second and third items in the sorted list of four. (2 + 4) ÷ 2 = 3 | 3 |

Pairing the outer and inner values gives (2 + 8) + (2 + 4) = 16. This agrees with the mean times the count, 4 × 4. Two values fall on each side of the median of 3.
