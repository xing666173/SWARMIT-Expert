"""Independent review, candidate selection and integration regression logic."""

from __future__ import annotations

import os
import secrets
import shutil

from .common import artifact, clean, now, require, safe, slug
from .model import (
    LIVE,
    REVIEWABLE,
    add_row,
    current,
    event,
    lookup,
    task_for,
    uncertain_release,
    verify_corrections,
)


def files(directory, paths):
    require(
        paths and len(set(p.replace("\\", "/").casefold() for p in paths)) == len(paths),
        "请给出不同的相对文件路径",
    )
    return [artifact(directory, p) for p in paths]


def verify(directory, manifest):
    require(manifest, "缺少产物")
    for entry in manifest:
        require(artifact(directory, entry["path"]) == entry, "产物已变化 · " + entry["path"])


def verify_row(home, row):
    if row["status"] in {"passed", "selected", "rejected"}:
        verify_corrections(row, reviewed=True)
    verify(safe(home, row["directory"]), row["artifacts"])


def verify_dependencies(s, home, row):
    _check_inputs(s, home, row, set())


def verify_batch_dependencies(s, home, rows):
    """Share complete source checks only within this read of one batch."""
    verified = set()
    for row in rows:
        _check_inputs(s, home, row, verified)


def _check_inputs(s, home, row, verified):
    """Walk both the task DAG and merge lineage, including retained originals."""
    pending, seen = [row], set()
    while pending:
        node = pending.pop()
        require(node["inputs"] == {d: s["selected"].get(d) for d in node["depends"]}, "上游版本已失效")
        for keys, allowed in (
            (node["inputs"].values(), {"selected"}),
            (node["sources"], {"passed", "rejected", "selected"}),
        ):
            for key in keys:
                src = lookup(s, key, allowed)
                if key not in verified and key not in seen:
                    verify_row(home, src)
                    seen.add(key)
                    pending.append(src)
    # A failed ancestor must still block every other consumer. Only publish
    # the visited set after the whole walk succeeds, including all edge checks.
    verified.update(seen)


def blocked_inputs(s, home):
    """Keep a conflict in one output folder or input out of independent reservations."""
    blocked = {}
    verified = set()
    for row in current(s):
        if row["status"] != "pending" or any(d not in s["selected"] for d in row["depends"]):
            continue
        candidate = dict(row, inputs={d: s["selected"][d] for d in row["depends"]})
        if uncertain_release(row, home):
            retry_hint = "，恢复后按需 retry" if s["phase"] == "paused" else " 并 retry"
            blocked[row["key"]] = "已释放预留的目录出现产物或无法核实，确认停工后记录 stop" + retry_hint
            continue
        try:
            folder = safe(home, row["directory"])
            if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
                blocked[row["key"]] = "工作目录已有内容，请核对来源并保留现场"
                continue
        except (ValueError, OSError):
            blocked[row["key"]] = "工作目录不可用，请核对路径与权限"
            continue
        try:
            _check_inputs(s, home, candidate, verified)
        except (ValueError, OSError) as exc:
            blocked[row["key"]] = "依赖失效，核对上游或合并原稿 · " + str(exc)
    return blocked


def retry(s, key, reason):
    old = lookup(s, key, {"failed", "stopped"})
    require(
        s["phase"] == "active" and old["task"] not in s["selected"],
        "请先恢复，已采用的任务须通过 rework 返工",
    )
    reason = clean(reason)
    old["status"] = "superseded"
    event(s, "retry", "改派原因 · " + reason, old)
    new = add_row(
        s,
        task_for(s, old["task"]),
        dict(id=old["variant"], tool=old["tool"], checks=old["checks"], reason=old["reason"]),
        old["sources"],
    )
    new["replaces"] = key
    if old.get("previous_sources"):
        new["previous_sources"] = list(old["previous_sources"])
    event(s, "retry", "接替 " + key + " · " + reason, new)
    return new


def merge(s, home, keys, variant, tool, reason):
    require(s["phase"] == "active" and len(set(keys)) == len(keys) >= 2, "合并至少需要两个不同的通过版本")
    rows = [lookup(s, k, {"passed"}) for k in keys]
    task = rows[0]["task"]
    require(task not in s["selected"] and all(r["task"] == task for r in rows), "须为同一未采用任务")
    require(all(r["status"] in REVIEWABLE for r in current(s, task)), "等所有候选完成复验再合并")
    slug(variant)
    require(
        not any(r["variant"].lower() == variant.lower() for r in current(s, task)), "合并稿须使用新编号"
    )
    prefix = (task + "-" + variant).lower()
    require(
        not any(
            (r["task"] + "-" + r["variant"]).lower() == prefix and r["task"] != task for r in s["rows"]
        ),
        "合并编号冲突",
    )
    for r in rows:
        verify_row(home, r)
        verify_dependencies(s, home, r)
    item = add_row(
        s,
        task_for(s, task),
        dict(id=variant, tool=clean(tool), reason=clean(reason), checks=["整合并复查来源"]),
        keys,
    )
    event(s, "merge", "、".join(keys) + " · " + reason, item)
    return item


def select(s, home, key, reason):
    reason = clean(reason, "按相同标准比较的结论")
    row = lookup(s, key, {"passed"})
    task = row["task"]
    require(s["phase"] == "active" and task not in s["selected"], "任务已选定或未处于执行阶段")
    pool = current(s, task)
    require(all(r["status"] in REVIEWABLE for r in pool), "候选尚未全部复验")
    for r in pool:
        if r["status"] == "passed":
            verify_row(home, r)
            verify_dependencies(s, home, r)
    for r in pool:
        if r["status"] == "passed" and r is not row:
            r.update(status="rejected", next="保留原稿")
            event(s, "reject", "改用 " + key, r)
        elif r["status"] == "failed":
            r["next"] = "已采用 " + key + "，保留本稿失败证据"
            event(s, "reject", r["next"], r)
    s["selected"][task] = key
    row.update(status="selected", next="下游仅使用该版本", selection_reason=reason)
    event(s, "select", reason, row)


def affected(s, task):
    task_for(s, task)
    result = {task}
    while True:
        extra = {t["id"] for t in s["plan"]["tasks"] if result.intersection(t["depends"])} - result
        if not extra:
            return result
        result.update(extra)


def rework(s, task, reason, home=None):
    require(s["phase"] in {"active", "integrating"} and task in s["selected"], "请指定已采用的任务")
    scope = affected(s, task)
    targets = [r for r in current(s) if r["task"] in scope]
    busy = [r["key"] for r in targets if r["status"] in LIVE or uncertain_release(r, home)]
    require(not busy, "先通知受影响的代理在检查点停止并记录 stop · " + ", ".join(busy))
    reason = clean(reason, "返工失败证据")
    event(s, "rework", task + " · " + reason + " · 失效范围 " + "、".join(sorted(scope)))
    for t in s["plan"]["tasks"]:
        tid = t["id"]
        if tid not in scope:
            continue
        chosen = s["selected"].pop(tid, None)
        rows = current(s, tid)
        for r in rows:
            r["status"] = "superseded"
            event(s, "invalidate", "需重新验证 · " + reason, r)
        # A second upstream failure may reach a route already being rechecked.
        # Keep that route, not every variant from the original plan. Unselected
        # merges need fresh source reviews before they can be proposed again.
        routes = [lookup(s, chosen)] if chosen else [r for r in rows if not r["sources"]]
        for old in routes:
            new = add_row(
                s, t, dict(id=old["variant"], tool=old["tool"], reason=old["reason"], checks=old["checks"])
            )
            new["replaces"] = old["key"]
            new["previous_sources"] = list(old["sources"] or old.get("previous_sources", []))
            origin = "原采用版 " if chosen else "接替 "
            event(s, "rework", origin + old["key"] + " · " + reason, new)
    if s["integration"]:
        event(s, "archive", "保留未通过的整合目录 " + s["integration"]["directory"])
    s.update(integration=None, acceptance={}, phase="active")


def verify_selected(s, home):
    require(len(s["selected"]) == len(s["plan"]["tasks"]), "仍有任务未采用")
    for t in s["plan"]["tasks"]:
        r = lookup(s, s["selected"][t["id"]], {"selected"})
        require(
            t["id"] == r["task"] and all(c["ack"] and c["retest"] for c in r["corrections"]),
            "未完成纠偏闭环",
        )
        verify_row(home, r)
        verify_dependencies(s, home, r)


def integrate(s, home):
    require(s["phase"] == "active", "只可从执行阶段进入集成")
    verify_selected(s, home)
    suffix = secrets.token_hex(5)
    folder = "releases/" + str(s["seq"] + 1) + "-" + suffix
    dest = safe(home, folder)
    dest.mkdir(parents=True, exist_ok=False)
    manifest = []
    for task, key in sorted(s["selected"].items()):
        row = lookup(s, key)
        for item in row["artifacts"]:
            src = safe(safe(home, row["directory"]), item["path"])
            relative = task + "/" + item["path"]
            out = safe(dest, relative)
            out.parent.mkdir(parents=True, exist_ok=True)
            with src.open("rb") as fin, out.open("xb") as fout:
                shutil.copyfileobj(fin, fout)
                fout.flush()
                os.fsync(fout.fileno())
            new = artifact(dest, relative)
            require(new["sha256"] == item["sha256"], "复制期间产物发生变化")
            manifest.append(new)
    s.update(
        integration={
            "directory": folder,
            "artifacts": manifest,
            "sources": dict(s["selected"]),
            "at": now(),
        },
        phase="integrating",
        acceptance={},
    )
    event(s, "integration", "已整合采用稿 · " + folder + " · " + str(len(manifest)) + " 份文件")
    return s["integration"]


def _check_custom_inventory(directory, manifest):
    """Only the reserved custom delivery folder is closed to undeclared files."""
    root = safe(directory, "_final")
    if not root.exists() and not manifest:
        return
    require(root.is_dir(), "定制交付目录异常")
    expected = {os.path.normcase(item["path"]) for item in manifest}
    pending = [root]
    while pending:
        for member in pending.pop().iterdir():
            relative = member.relative_to(directory).as_posix()
            path = safe(directory, relative)
            if path.is_dir():
                pending.append(path)
            else:
                key = os.path.normcase(relative)
                require(key in expected, "定制目录含未登记文件，请核对后完整登记或移出 · " + relative)
                expected.remove(key)
    require(not expected, "定制交付目录缺少已登记文件")


def assembled(s, home, paths, note):
    """Seal a custom assembled deliverable while retaining all original inputs."""
    require(s["phase"] == "integrating" and s["integration"], "须先集成")
    verify_selected(s, home)
    integ = s["integration"]
    directory = safe(home, integ["directory"])
    verify(directory, integ["artifacts"])
    manifest = files(directory, paths)
    require(
        all(f["path"].startswith("_final/") for f in manifest),
        "最终定制产物应放在本次整合目录的 _final/ 下",
    )
    note = clean(note)
    _check_custom_inventory(directory, manifest)
    integ["assembled"] = manifest
    s["acceptance"] = {}
    event(s, "integration", "已登记定制交付并重置整体复验 · " + note)
    for item in manifest:
        path = integ["directory"] + "/" + item["path"]
        event(s, "integration", f"定制产物 · {path} · {item['size']} B · SHA-256 {item['sha256']}")


def verify_release_files(s, home):
    """Read-only integrity check, also usable after the task has closed."""
    data = s["integration"]
    require(data["sources"] == s["selected"], "整合采用稿已失效")
    directory = safe(home, data["directory"])
    for k in ["artifacts", "assembled"]:
        if data.get(k):
            verify(directory, data[k])
    _check_custom_inventory(directory, data.get("assembled", []))


def verify_integration(s, home):
    require(s["phase"] == "integrating" and s["integration"], "未进入集成阶段")
    verify_selected(s, home)
    verify_release_files(s, home)


def accept(s, home, req, note):
    verify_integration(s, home)
    require(req in {x["id"] for x in s["plan"]["requirements"]}, "需求不存在")
    s["acceptance"][req] = clean(note, "逐项核验证据")
    event(s, "accept", req + " · " + note)


def deliver(s, home, note):
    verify_integration(s, home)
    require(set(s["acceptance"]) == {x["id"] for x in s["plan"]["requirements"]}, "仍有需求未复验")
    require(all(x.get("restored") for x in s["temporary"].values()), "还有临时配置未恢复")
    require(all(r["status"] in REVIEWABLE for r in current(s)), "仍有未决任务")
    note = clean(note)
    s["phase"] = "delivered"
    event(s, "deliver", "整体复验通过 · " + note)
    return s["integration"]
