# Testing tool discovery in two stages

On 2026-12-17 we ran [discover](../../skills/swarm-it/scripts/swarm_it/discovery.py) in the development repository on Windows with PowerShell 7 and Python 3.13.11. Its default search covered project and user skills, plugin metadata and candidate commands on PATH. We examined the first 12 results for each of two planning queries and fourteen task queries, recording only the results relevant to [design section 01](../../SWARM_IT.md). The search made no model calls or network requests, installed no dependencies, ran no scripts it discovered and left skill settings unchanged.

The commands below use English translations of the original queries. Changing the search language may change the rankings.

```powershell
$cli = "skills/swarm-it/scripts/swarm.py"
$plan = "statistical report requirements clarification","product 3D modeling promotional animation static poster showcase website"
$task = "statistics","statistics JSON Python","3D modeling","programmatic animation","static poster","web design","archify","canvas-design","design-taste-frontend","brainstorming","grill-me","remotion","Node npm","Chinese text proofreading"
foreach ($q in $plan) { python -I -B -S -X utf8 $cli --root . discover $q --phase plan --limit 12 }
foreach ($q in $task) { python -I -B -S -X utf8 $cli --root . discover $q --phase task --limit 12 }
```

## Stage 1 · Tasks and approaches

The statistical report query found `grill-me` (explicit invocation only), `grilling`, requirements analysis skills and the built-in `swarm-plan`. Define the sample, metrics, rounding rules and output fields first. Then cross-check two algorithms using the same inputs. For the product task, `swarm-plan` ranked first and `brainstorming` also appeared. Confirm dimensions, materials and brand assets before starting. Check downstream compatibility after exporting the model. Poster layout, web layout and animation storyboarding can proceed in parallel before export.

A second search by name matched both `brainstorming` and `superpowers:brainstorming` by short name. The explicit invocation restriction on `grill-me` still applied. There was no exact match for `archify`. The built-in `swarm-diagram` can show dependencies and acceptance criteria. These are recommendations. No work was dispatched in this test.

## Stage 2 · Tools and acceptance checks

| Deliverable | Matches and gaps observed | Selection and remaining checks |
| --- | --- | --- |
| Statistics in JSON | `statistics` found `nature-statistics` and `statistical-analysis`. Adding `JSON Python` put `python` first. | Use the Python standard library from a known source. The four fields need no additional packages. See the recalculation below. |
| 3D model | No `blender` on PATH. Found `lab-hardware-cad` 1.2. Compatibility unknown. | Assess it for geometric modeling. Verify dimensions, materials and export formats before considering it for final rendering. |
| Programmatic animation | Found `remotion` 4.0.544 and `node`, `npm`, `ffmpeg` and `ffprobe` on PATH. | Version compatibility, dependency installation and rendering permissions remain unchecked. Inspect aspect ratio, duration and keyframes in a sample render. |
| Static poster | No exact `canvas-design` match. Found `latex-posters` and `pptx-posters`. No `inkscape` on PATH. | Check fonts, export dependencies and dimensions, then inspect the text, composition and clarity of a proof. |
| Web design | No exact `design-taste-frontend` match. Both the `sites` plugin and `sites:sites` skill reported `apps=unknown`. | Check app permissions first. Local HTML/CSS is an option. Verify responsive layout and visual hierarchy in a browser. |
| Negative control | The query for Chinese text proofreading returned `manual-review`. | Try synonyms, check the host catalog or review manually against the same criteria. |

## Minimal capability check

We used the interpreter from a known source to recalculate the statistics independently in memory and compare them with the [archived result](../evidence/field/releases/42-36c3a9d324/P01/summary.json). The count was 4, the sum 16, the mean 4 and the median 3.0. The JSON SHA-256 digests matched.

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

For the other tools we checked only metadata or the presence of commands. Local directories, index limits and declaration formats affect the results. An installed tool can be missed, and a match does not grant permission to use it. If a substitution changes the format, quality or schedule, seek fresh confirmation as described in the [planning guide](../../skills/swarm-it/references/planning.md). The [regression tests](../../tests/test_discovery.py) use temporary directories to cover duplicate names, policy, dependencies, links and filtering of sensitive fields.
