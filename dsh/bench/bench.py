"""隔离基准。用 prepare 创建，grade 复核已审阅代码，serve 启动限次裁判，report 只读汇总。"""

import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from cases import cases, data, reference
from scoring import digest, evaluate, history, serve

SOURCE = Path(__file__).resolve().parent / "templates"
MODULES = ("records.py", "money.py", "buckets.py", "ledger.py")
GROUPS = ("A", "B")
RUNNER = """
import json, sys
from copy import deepcopy
sys.path.insert(0, ".")
from solution.ledger import summarize

def evaluate(batch):
    snapshot = deepcopy(batch)
    try:
        result = summarize(batch)
        if type(result) is not list:
            return None
        if not all(isinstance(r, dict) and all(type(r.get(k)) is int for k in ("count","cents")) for r in result):
            return None
    except ValueError:
        result = "ValueError"
    except Exception:
        result = None
    return result if batch == snapshot else None

print(json.dumps([evaluate(batch) for batch in json.load(sys.stdin)], allow_nan=False))
"""


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fixture(name):
    return {
        f.relative_to(SOURCE / name).as_posix(): f.read_bytes()
        for f in sorted((SOURCE / name).rglob("*"))
        if f.is_file() and f.suffix in (".py", ".md")
    }


def prepare(out, seed):
    # 输出目录须全新，不能覆盖既有分组、答案或计费历史。
    out.mkdir(parents=True, exist_ok=False)
    private = out / "_judge"
    private.mkdir()
    public, truth = data(seed)
    manifest = {"seed": seed, "schema": 1, "inputs": {}}
    for task in ("debug", "research"):
        inputs = fixture(task)
        if task == "research":
            inputs.update(public)
        manifest["inputs"][task] = {p: digest(blob) for p, blob in inputs.items()}
        for group in GROUPS:
            for name, content in inputs.items():
                p = out / task / group / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)
    (private / "manifest.json").write_text(encode(manifest), encoding="utf-8")
    smoke = run_debug(SOURCE / "debug", seed)
    with tempfile.TemporaryDirectory() as tmp:
        predicted = Path(tmp, "baseline.csv")
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                SOURCE / "research/baseline.py",
                "train.csv",
                "test.csv",
                predicted,
            ],
            cwd=out / "research/A",
            check=True,
            timeout=10,
        )
        baseline = {part: evaluate(predicted.read_bytes(), truth, part) for part in ("explore", "final")}
    scores = {"debug": smoke, "research": baseline}
    (private / "baseline.json").write_text(encode(scores), encoding="utf-8")
    return {"created": str(out), "seed": seed, "baseline": scores}


def inspect_inputs(work, inputs, task):
    changes = []
    for name, sha in inputs[task].items():
        if task == "debug" and name.startswith("solution/"):
            continue
        p = work / name
        if not p.is_file() or p.is_symlink() or sha != digest(p.read_bytes()):
            changes.append(name)
    return changes


def run_debug(work, seed):
    """仅运行已审阅的四个模块，在独立临时目录里执行。此处未实现操作系统沙箱。"""
    tests = cases(seed)
    files = {}
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp, "solution")
        target.mkdir()
        for module in MODULES:
            src = work / "solution" / module
            if not src.is_file() or src.resolve() != src or src.stat().st_size > 131072:
                raise ValueError(f"无效模块 {module}")
            buf = src.read_bytes()
            (target / module).write_bytes(buf)
            files[module] = digest(buf)
        try:
            check = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", RUNNER],
                cwd=tmp,
                env={k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ},
                input=json.dumps(list(tests.values())).encode(),
                capture_output=True,
                timeout=12,
            )
            actual = json.loads(check.stdout) if check.returncode == 0 else None
        except (ValueError, subprocess.TimeoutExpired):
            actual = None
    failed = list(tests)
    if isinstance(actual, list) and len(actual) == len(tests):
        failed = [
            key
            for (key, rows), result in zip(tests.items(), actual, strict=True)
            if result != reference(rows)
        ]
    return {"passed": len(tests) - len(failed), "total": len(tests), "failed": failed, "files": files}


def report(out, inputs, truth):
    private = out / "_judge"
    result = {"baseline": read_json(private / "baseline.json"), "groups": {}}
    for group in GROUPS:
        debug = out / "debug" / group
        scorefile = private / f"debug-{group}.json"
        judged = read_json(scorefile) if scorefile.exists() else None
        if judged:
            for module, expected in judged["files"].items():
                p = debug / "solution" / module
                if not p.is_file() or p.resolve() != p or digest(p.read_bytes()) != expected:
                    judged = {"stale": True}
                    break
        changes = {task: inspect_inputs(out / task / group, inputs, task) for task in inputs}
        trials = history(private / f"{group}.sqlite", truth)
        result["groups"][group] = {
            "input_changes": changes,
            "debug": judged,
            "research": {
                "trials": trials,
                "remaining": {
                    s: n - sum(t["stage"] == s for t in trials) for s, n in (("explore", 2), ("final", 1))
                },
            },
        }
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)
    for name in ("prepare", "serve", "grade", "report"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--out", type=Path, required=True)
        if name == "prepare":
            cmd.add_argument("--seed", type=int, default=secrets.randbits(48))
        if name in ("grade", "serve"):
            cmd.add_argument("--group", choices=GROUPS, required=True)
        if name == "grade":
            cmd.add_argument(
                "--reviewed",
                action="store_true",
                required=True,
                help="已人工或独立审阅四个待执行的调试模块",
            )
        if name == "serve":
            cmd.add_argument("--seconds", type=int, default=1800)
    args = cli.parse_args()
    out = args.out.resolve()
    if args.cmd == "prepare":
        print(encode(prepare(out, args.seed)))
        return
    private = out / "_judge"
    manifest = read_json(private / "manifest.json")
    inputs = manifest["inputs"]
    seed = manifest["seed"]
    _, truth = data(seed)
    if args.cmd == "report":
        print(encode(report(out, inputs, truth)))
        return
    task = "debug" if args.cmd == "grade" else "research"
    work = out / task / args.group
    changed = inspect_inputs(work, inputs, task)
    if changed:
        cli.error(f"题面或输入被改写 {changed}")
    if args.cmd == "serve":
        if not 0 < args.seconds <= 86400:
            cli.error("服务有效期为 1 至 86400 秒")
        serve(work / "judge/endpoint.json", private / f"{args.group}.sqlite", truth, args.seconds)
    else:
        result = run_debug(work, seed)
        (private / f"debug-{args.group}.json").write_text(encode(result), encoding="utf8")
        print(encode(result))
        if result["failed"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
