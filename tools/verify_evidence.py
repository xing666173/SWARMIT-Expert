#!/usr/bin/env python3
"""Verify the bundled SWARM_IT experiment offline. Never execute archived code.

Checks internal consistency and changes relative to the reviewed record. Neither
the recorded events nor this verifier certify host trust or user authorization.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re
import stat
import sys

DEFAULT = Path(__file__).resolve().parents[1] / "docs" / "evidence"
LOGS = (
    "field",
    "field-browser",
    "field-failure",
    "trace-compare",
    "trace-steer",
    "trace-resume",
    "native-interrupt",
    "native-restart",
)
# SHA-256 of the canonical JSON object keyed by the eight log stems. Update only
# after independently reviewing a new run. Raw files retain their own byte hashes.
LOG_DIGEST = "ba94dc21670a4d3fc6f7bf8348f3134d81c22867c51e6027adf07d35c78a92bc"
WORK = {
    "P01-A-1": ("compute.py", "summary.json"),
    "P01-B-1": ("compute.py", "summary.json", "input.json", "parse_failure.txt", "rejected-input.txt"),
    "P01-C-1": ("compute.py", "summary.json"),
    "P02-A-1": ("reference.md",),
    "P03-A-1": ("checkpoint.txt",),
    "P03-A-2": ("verification.md",),
    "P03-A-3": ("verification.md",),
}
CHOSEN = {"P01": "P01-C-1", "P02": "P02-A-1", "P03": "P03-A-3"}


class EvidenceError(ValueError):
    """A required observation is absent, inconsistent, or changed."""


def require(ok, message):
    if not ok:
        raise EvidenceError(message)


def digest(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode("utf-8")).hexdigest()


def unique(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj), "JSON 中存在重复键")
    return obj


def plain(path, *, directory=False):
    info = path.lstat()
    require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT, "拒绝重解析点")
    if directory:
        require(stat.S_ISDIR(info.st_mode), "归档目录异常")
    else:
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 1_000_000,
            "归档文件异常或超出大小限制",
        )
        return path.read_bytes()


def archive(folder, wanted):
    """Enumerate only the approved tree. No paths from unchecked JSON are opened."""
    directories = {str(p) for name in wanted for p in Path(name).parents}
    result = {}

    def scan(parent):
        plain(parent, directory=True)
        for entry in parent.iterdir():
            rel = entry.relative_to(folder)
            if str(rel) in directories:
                scan(entry)
            else:
                name = rel.as_posix()
                require(name in wanted, "归档出现清单外的条目")
                result[name] = plain(entry)

    scan(folder)
    require(set(result) == wanted, "归档缺少文件 " + ", ".join(sorted(wanted - result.keys())))
    return result


def moment(timestamp):
    value = datetime.fromisoformat(timestamp)
    require(value.utcoffset() is not None, "缺少事件时区")
    return value


def timeline(events, field="at"):
    stamps = [moment(event[field]) for event in events]
    require(stamps and stamps == sorted(stamps), "事件缺失或时间倒退")


def check_field(root, field, failure):
    require(
        field["phase"] == "delivered"
        and set(field["acceptance"]) == {"R1", "R2"}
        and digest(field["plan"]) == field["fingerprint"],
        "联测终点或计划指纹异常",
    )
    gates = field["gates"]
    require(
        gates["hooks"] == gates["persistent"] == "unknown" and gates["issues"], "隔离联测未验证真实宿主门禁"
    )
    rows = {r["key"]: r for r in field["rows"]}
    require(set(rows) == set(WORK) and len(rows) == len(field["rows"]), "工作轮次清单异常")
    final = field["integration"]
    require(
        field["selected"] == CHOSEN == final["sources"]
        and {k for k, r in rows.items() if r["status"] == "selected"} == set(CHOSEN.values()),
        "采用稿与集成来源不一致",
    )
    require(
        rows["P01-C-1"]["sources"] == ["P01-A-1", "P01-B-1"]
        and all(rows[k]["status"] == "rejected" for k in rows["P01-C-1"]["sources"]),
        "合并来源异常",
    )
    require(
        rows["P03-A-2"]["replaces"] == "P03-A-1"
        and rows["P03-A-3"]["replaces"] == "P03-A-2"
        and rows["P03-A-1"]["agent"] != rows["P03-A-2"]["agent"],
        "中断改派或返工记录异常",
    )
    events = field["events"]
    timeline(events)
    first, last = [e for e in events if e["kind"] == "integration"]
    rework = next(e for e in events if e["kind"] == "rework")
    require(
        moment(first["at"]) < moment(failure["at"]) <= moment(rework["at"]) < moment(last["at"])
        and events[-1]["kind"] == "deliver",
        "漂移与返工顺序异常",
    )
    old = re.search(r"releases/[0-9]+-[0-9a-f]{10}", first["message"])
    release = final["directory"]
    require(
        old
        and re.fullmatch(r"releases/[0-9]+-[0-9a-f]{10}", release)
        and release != old[0]
        and release in last["message"],
        "集成目录异常",
    )
    failed = old[0] + "/P03/verification.md"

    manifest = {}

    def register(group, directory, names):
        require(group["directory"] == directory, "工作目录异常")
        items = group["artifacts"]
        require({i["path"] for i in items} == set(names) and len(items) == len(names), "文件清单异常")
        for item in items:
            manifest[directory + "/" + item["path"]] = item

    for key, names in WORK.items():
        register(rows[key], "work/" + key, names)
    work_count = len(manifest)
    sources = {
        task + "/" + name: "work/" + key + "/" + name for task, key in CHOSEN.items() for name in WORK[key]
    }
    register(final, release, sources)
    files = archive(root / "field", set(manifest) | {failed})
    for path, item in manifest.items():
        data = files[path]
        require(
            sha256(data).hexdigest() == item["sha256"] and len(data) == item["size"],
            "SHA-256 或大小不符 " + path,
        )
    for target, source in sources.items():
        require(files[release + "/" + target] == files[source], "集成副本与采用稿不一致 " + target)
    before = files["work/P03-A-2/verification.md"]
    require(
        failure["path"] == "P03/verification.md"
        and failure["code"] == 1
        and "产物已变化" in failure["error"]
        and before != files[failed]
        and sha256(before).hexdigest() == failure["before"].lower()
        and sha256(files[failed]).hexdigest() == failure["after"].lower(),
        "漂移负例 SHA-256 不符",
    )
    sample = json.loads(files["work/P01-B-1/input.json"])
    require(sample == [2, 8, 2, 4], "联测样本异常")
    for key in ("P01-A-1", "P01-B-1", "P01-C-1"):
        summary = json.loads(files["work/" + key + "/summary.json"], object_pairs_hook=unique)
        require(summary == dict(count=4, sum=16, mean=4, median=3), "统计结果与手算不符")
    return {"work_files": work_count, "release_files": len(sources), "drift_detected": True}


def check_browser(log, field):
    samples = log["samples"]
    timeline(samples, "utc")
    require(
        log["navigations"] == 1
        and not log["errors"]
        and log["responses"] == [200]
        and log["polls"] >= len(samples)
        and all(s["detail_open"] is True for s in samples),
        "看板导航、轮询或详情展开异常",
    )
    snapshots = [int(re.search(r"#([0-9]+)", s["label"])[1]) for s in samples]
    require(
        snapshots == sorted(set(snapshots)) and snapshots[-1] == field["seq"], "看板序号倒退或终点不匹配"
    )
    labels = {
        "reserved": "待启动",
        "running": "执行中",
        "blocked": "受阻",
        "correcting": "修正中",
        "submitted": "待复验",
        "passed": "已通过",
        "rejected": "未采用",
    }
    row = next(r for r in field["rows"] if r["key"] == "P01-B-1")
    timeline(row["history"])
    for s in samples:
        observed = [h for h in row["history"] if moment(h["at"]) <= moment(s["utc"])]
        require(observed and labels[observed[-1]["status"]] == s["status"], "看板与代理历史不符")
    sequence = [k for k, _ in groupby(s["status"] for s in samples)]
    phases = [k for k, _ in groupby(s["phase"] for s in samples)]
    require(
        sequence == list(labels.values()) and phases == ["协作中", "集成中", "协作中", "集成中", "已交付"],
        "看板四态或集成返工顺序不完整",
    )
    return {"browser_polls": log["polls"], "browser_samples": len(samples)}


def ordered(log, label, *steps):
    """Match a subsequence in recorded order, including simultaneous timestamps."""
    records = iter(log)
    for event, qualifiers in steps:
        require(
            any(
                item["name"] == event and all(item.get(k) == v for k, v in qualifiers.items())
                for item in records
            ),
            label + "缺少预期事件或次序有误 " + event,
        )


def collaboration(log, mode):
    root = log[0]["thread"]
    require(log[0]["name"] == "session", "原生会话缺失")
    activity = [e for e in log if e["name"] == "item/completed" and e.get("item") == "subAgentActivity"]
    require(all(e["thread"] == root and e["child"] != root for e in activity), "原生交互归属异常")
    children = [e["child"] for e in activity if e["activity"] == "started"]
    count = 2 if mode == "compare" else 1
    require(len(set(children)) == len(children) == count, "子线程数异常")
    intervals = []
    for child in children:
        actions = [e for e in activity if e["child"] == child]
        rounds = [e for e in log if e.get("thread") == child and e["name"].startswith("turn/")]
        expected = 2 if mode == "resume" else 1
        require(
            [(e["name"], e["status"]) for e in rounds]
            == [("turn/started", "inProgress"), ("turn/completed", "completed")] * expected,
            "子代理轮次或状态异常",
        )
        times = [moment(e["at"]) for e in rounds]
        intervals.append(times[:2])
        kinds = {
            "compare": ["started", "completed"],
            "steer": ["started", "interacted", "completed"],
            "resume": ["started", "completed", "interacted", "completed"],
        }
        require([a["activity"] for a in actions] == kinds[mode], "子代理交互顺序或目标异常")
        if mode == "steer":
            require(times[0] < moment(actions[1]["at"]) < times[1], "交互未在执行中发生")
        if mode == "resume":
            require(times[1] < moment(actions[2]["at"]) < times[2], "续派未在同一线程两轮之间发生")
    ordered(
        log,
        "原生主线程",
        ("thread/started", {"thread": root}),
        ("turn/started", {"thread": root}),
        ("turn/completed", {"thread": root, "status": "completed"}),
        ("answer", {"has_marker": True}),
    )
    if mode == "resume":
        ordered(
            log,
            "压缩",
            ("answer", {"has_marker": True}),
            ("turn/started", {"thread": root}),
            ("item/started", {"thread": root, "item": "contextCompaction"}),
            ("item/completed", {"thread": root, "item": "contextCompaction"}),
            ("turn/completed", {"thread": root, "status": "completed"}),
            ("turn/started", {"thread": root}),
            ("turn/completed", {"thread": root, "status": "completed"}),
            ("recall", {"has_marker": True}),
        )
    return intervals


def check_native(logs):
    for name in LOGS[3:]:
        timeline(logs[name])
    require(len({logs[k][0]["thread"] for k in LOGS[3:]}) == 5, "原生主线程不独立")
    intervals = collaboration(logs["trace-compare"], "compare")
    start = max(a for a, b in intervals)
    end = min(b for a, b in intervals)
    require(end > start, "两个子回合没有重叠")
    collaboration(logs["trace-steer"], "steer")
    collaboration(logs["trace-resume"], "resume")
    log = logs["native-interrupt"]
    root = log[0]["thread"]
    ordered(
        log,
        "中断",
        ("checkpoint", {"exact": True}),
        ("turn/started", {"thread": root}),
        ("partial-answer-observed", {}),
        ("turn/completed", {"thread": root, "status": "interrupted"}),
        ("rpc-error", {"method": "thread/resume", "code": -32600}),
        ("resume-unavailable", {}),
        ("turn/started", {"thread": root}),
        ("turn/completed", {"thread": root, "status": "completed"}),
        ("recall", {"same_thread": root, "exact": True}),
    )
    log = logs["native-restart"]
    root = log[0]["thread"]
    ordered(
        log,
        "冷恢复",
        ("created-new-test-thread", {"thread": root}),
        ("turn/completed", {"thread": root, "status": "completed"}),
        ("checkpoint", {"exact": True}),
        ("second-app-server-started", {}),
        ("resumed", {"thread": root}),
        ("turn/started", {"thread": root}),
        ("turn/completed", {"thread": root, "status": "completed"}),
        ("recall", {"exact": True}),
        ("test-thread-archived", {"thread": root}),
    )
    return {
        "overlap_ms": round((end - start).total_seconds() * 1000),
        "interaction_in_turn": True,
        "followup_and_compaction": True,
        "interrupt_recall": True,
        "interrupt_resume_rpc": -32600,
        "cold_resume_recall": True,
    }


def _verified_archive(root):
    """Keep the exact checked object for viewing, with no second disk read."""
    root = Path(root).absolute()
    try:
        plain(root, directory=True)
        logs = {name: json.loads(plain(root / (name + ".json")), object_pairs_hook=unique) for name in LOGS}
        files = check_field(root, logs["field"], logs["field-failure"])
        browser = check_browser(logs["field-browser"], logs["field"])
        native = check_native(logs)
        require(digest(logs) == LOG_DIGEST, "日志摘要与已核查版本不一致")
        summary = {
            "ok": True,
            **files,
            **browser,
            **native,
            "scope": "离线复核。无法由归档证明用户授权、事件真实性或新 hooks 已触发。",
        }
        return summary, logs["field"]
    except EvidenceError:
        raise
    except (
        OSError,
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        AttributeError,
        StopIteration,
        OverflowError,
        RecursionError,
    ) as exc:
        raise EvidenceError("证据缺失、不可读或结构错误 " + type(exc).__name__) from exc


def verify(root=DEFAULT):
    return _verified_archive(root)[0]


def _view(field):
    # Import only the bundled application, never anything in the evidence folder.
    scripts = Path(__file__).resolve().parents[1] / "skills" / "swarm-it" / "scripts"
    sys.path.insert(0, str(scripts))
    try:
        from swarm_it import board, runtime
    finally:
        sys.path.pop(0)

    snapshot = runtime.public_state(field)
    date = moment(snapshot["updated_at"]).date().isoformat()
    notice = f"归档快照 · {date} · 历史联测，非当前派工"
    snapshot["gates"]["issues"].insert(0, notice)
    with board.make_server(lambda: snapshot) as server:
        print(notice + "。仅限本机只读查看，按 Ctrl+C 停止。")
        print(server.url, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线核对已归档的 SWARM_IT 联测、看板和 Codex 观察记录")
    parser.add_argument("--root", type=Path, help="证据所在目录，默认 docs/evidence")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="以 JSON 输出核查结果")
    mode.add_argument("--view", action="store_true", help="校验默认归档后在本机只读查看历史快照")
    args = parser.parse_args(argv)
    if args.view and args.root is not None:
        parser.error("--view 仅可查看默认归档，不能与 --root 同用")
    try:
        result, field = _verified_archive(args.root or DEFAULT)
    except EvidenceError as exc:
        result = {"ok": False, "error": str(exc)}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["ok"]:
        print(
            "校验通过。{work_files} 份工作文件、{release_files} 份集成文件及故障副本符合清单。"
            "看板轮询 {browser_polls} 次。原生子回合重叠 {overlap_ms} 毫秒。".format(**result)
        )
        print("已核对运行中交互、续派、压缩、中断后同线程继续及冷恢复。中断后的显式恢复请求返回 -32600。")
        print(result["scope"])
        if args.view:
            try:
                _view(field)
            except (ImportError, OSError, ValueError) as exc:
                print("无法启动归档看板。" + type(exc).__name__, file=sys.stderr)
                return 1
    else:
        print("校验失败。" + result["error"], file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
