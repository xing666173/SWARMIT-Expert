#!/usr/bin/env python3
"""Preview, install or remove the project-local SWARM_IT skill and hooks."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import sys

SOURCE = Path(__file__).resolve().parent / "skills" / "swarm-it"
if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(SOURCE / "scripts"))

from swarm_it import __version__, hooks
from swarm_it.common import atomic, digest, dumps, require, safe

PACKAGE = ".agents/skills/swarm-it"
CONFIG = ".codex/hooks.json"
CONTROL = ".swarm-it/install"
INSTALL_FORMAT = "swarm-it/2"
PARENTS = (".agents", ".agents/skills", ".codex")

# Keep this standalone. Neither the target project nor tools/package.py supplies executable manifest code.
SKILL_CONTENTS = {
    "": "SKILL.md",
    "agents": "openai.yaml",
    "assets": "plan.example.json plan.four.json plan.eight.json plan.single.json",
    "references": "hooks.md operations.md planning.md",
    "scripts": "swarm.py",
    "scripts/swarm_it": (
        "__init__.py batch.py board.py codex.py common.py controller.py diagram.py discovery.py hooks.py "
        "model.py quality.py records.py runtime.py store.py user_routes.py exchange.py participation.py coordination.py concise.py "
        "budget.py tool_guard.py pulse.py reading.py contacts.py monitor.py usage.py guidance.py"
    ),
    "scripts/swarm_it/web": "app.js index.html style.css tree.js tree.css",
}
SKILL_FILES = {
    (Path(folder) / name).as_posix() for folder, names in SKILL_CONTENTS.items() for name in names.split()
}
SKILL_DIRS = SKILL_CONTENTS.keys() - {""}


def project_root(value) -> Path:
    raw = Path(value).expanduser().absolute()
    require(not str(raw).startswith(("\\\\", "//")), "请选择本机项目目录")
    root = raw.resolve(strict=True)
    require(
        raw == root and root.is_dir() and root.parent != root,
        "请指定真实项目目录，不能使用链接或磁盘根目录",
    )
    home = Path.home().resolve()
    protected = {home / ".agents", home / ".codex", home / ".config" / "codex"}
    if os.environ.get("CODEX_HOME"):
        protected.add(Path(os.environ["CODEX_HOME"]).expanduser().resolve())
    if os.name == "nt":
        for name in ("SystemRoot", "ProgramData", "ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(name):
                protected.add(Path(os.environ[name]).resolve())
    else:
        protected |= {Path(p) for p in ("/etc", "/usr", "/bin", "/sbin", "/var/lib")}
    require(root != home and root not in home.parents, "禁止安装到用户主目录或其父目录")
    require(
        not any(p.casefold() in {".codex", ".agents", ".swarm-it"} for p in root.parts),
        "禁止在配置目录内嵌套安装",
    )
    for directory in protected:
        require(
            not root.is_relative_to(directory)
            and not any(directory.is_relative_to(root / p) for p in (".agents", ".codex", ".swarm-it")),
            "目标与全局配置或系统目录重叠",
        )
    require(not root.is_relative_to(SOURCE), "不能安装到发布包的源 Skill 内")
    return root


def read_file(path: Path) -> bytes | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        f"拒绝非普通文件或硬链接 {path.name}",
    )
    return path.read_bytes()


def package_files(directory: Path, *, source=False) -> dict[str, bytes | None]:
    """Use paths from direct traversal, never from a manifest supplied by a project."""
    entries = {}

    def scan(parent):
        for child in sorted(parent.iterdir()):
            rel = child.relative_to(directory).as_posix()
            safe(directory, rel)
            is_dir = child.is_dir()
            if source:
                if is_dir and child.name == "__pycache__":
                    continue
                require(
                    rel in (SKILL_CONTENTS if is_dir else SKILL_FILES), f"发布包含清单外文件或目录 {rel}"
                )
            if is_dir:
                entries[rel] = None
                scan(child)
            else:
                data = read_file(child)
                require(data is not None, "扫描时安装文件发生变化")
                entries[rel] = data

    require(
        directory.is_dir() and directory.resolve() == directory and not directory.is_symlink(),
        "找不到独立的 Skill 目录",
    )
    scan(directory)
    if source and (missing := SKILL_FILES - entries.keys()):
        raise ValueError(f"发布包缺少 {min(missing)}")
    return entries


def hashes(entries):
    return {name: digest(data) if data is not None else None for name, data in entries.items()}


def decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "JSON 存在重复键，禁止自动改写")
        return obj

    result = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(result, dict), "配置或安装记录必须是 JSON 对象")
    return result


def merged(root, before, *, source=None, factory=hooks.config):
    original = decode(before) if before is not None else {}
    generated = factory(root, source=source)
    data = hooks.merge(original, generated)
    for name in hooks.EVENTS:
        require(
            len(data["hooks"][name]) == len(original.get("hooks", {}).get(name, [])) + 1,
            "检测到不属于本次安装的同名 hook，已停止",
        )
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


@contextmanager
def lock(root):
    """Prevent concurrent installer jobs. No lock or cache writes for previews."""
    base = safe(root, ".swarm-it")
    base.mkdir(mode=0o700, exist_ok=True)
    path = safe(base, "install.lock")
    token = f"SWARM_IT installer {os.getpid()}\n".encode()
    try:
        handle = path.open("xb")
    except FileExistsError as exc:
        raise ValueError("存在安装锁，请检查并发进程或按安装说明排查残留锁") from exc
    opened = None
    ready = False
    try:
        with handle as f:
            opened = path.lstat()
            f.write(token)
        ready = True
        yield
    finally:
        # A short write or close failure must not leave our partial lock.
        current = read_file(path)
        if (
            opened is not None
            and current is not None
            and (current == token or (not ready and token.startswith(current)))
            and os.path.samestat(opened, path.lstat())
        ):
            path.unlink()


class Installer:
    """Share the same staging, inventory, backup and recovery checks across scopes."""

    package = PACKAGE
    config_name = CONFIG
    control = CONTROL
    parents = PARENTS
    record_format = INSTALL_FORMAT
    scope = "项目"
    root_of = staticmethod(project_root)
    hook_factory = staticmethod(hooks.config)

    def __init__(self, root):
        self.root = self.root_of(root)
        self.skill = safe(self.root, self.package)
        self.config = safe(self.root, self.config_name)
        self.meta = safe(self.root, self.control)
        self.manifest = safe(self.meta, "manifest.json")
        self.backup = safe(self.meta, "hooks.before.json")
        self.staged = safe(self.meta, "package")
        self.cleanup_base = not safe(self.root, ".swarm-it").exists()

    def merged(self, before, *, source=None):
        return merged(self.root, before, source=source, factory=self.hook_factory)

    def validate(self, record: dict):
        """Check the entire package and configuration before changing anything."""
        require(record.get("root") == digest(str(self.root)), "安装记录不属于当前目录")
        # Older installers also check the format, but not the exact inventory.
        # A new generation stops them from removing this release by mistake.
        require(
            record.get("format") == self.record_format and record.get("version") == __version__,
            "安装记录格式或发行版本不符，请核对安装包，用原版本预览卸载",
        )
        require(
            isinstance(record.get("created"), list)
            and set(record["created"]) <= set(self.parents) | {".swarm-it"},
            "安装目录记录无效",
        )
        phase = record.get("phase")
        require(phase in ("installing", "installed", "removing"), "安装阶段未知")
        require(
            {p.name for p in self.meta.iterdir()} <= {"manifest.json", "hooks.before.json", "package"},
            "安装记录目录存在未知文件",
        )
        # A historical inventory may include unrelated local drafts. Only
        # this release's known files and directories are eligible for removal.
        files = record.get("files")
        require(
            isinstance(files, dict)
            and files.keys() == SKILL_FILES | SKILL_DIRS
            and all(files[name] is None for name in SKILL_DIRS)
            and all(
                isinstance(files[name], str) and re.fullmatch("[0-9a-f]{64}", files[name])
                for name in SKILL_FILES
            ),
            "安装文件记录与发行清单不符，请先保存并核对本地文件，用原版本预览卸载",
        )
        current = read_file(self.config)
        prior = read_file(self.backup)
        before = record["before"]
        current_hash = digest(current) if current is not None else None
        require(
            current_hash == record["after"] or (phase != "installed" and current_hash == before),
            "hooks.json 有外部改动，请先人工核对，已停止",
        )
        if prior is None and phase != "installed" and current_hash == before:
            prior = current  # Interrupted before backup, or after restoration.
        require((digest(prior) if prior is not None else None) == before, "原 hooks 备份丢失或已变化")
        require(not (self.staged.exists() and self.skill.exists()), "存在冲突的暂存目录")
        location = self.staged if self.staged.exists() else self.skill
        entries = hashes(package_files(location)) if location.exists() else {}
        require(entries.items() <= record["files"].items(), "安装包存在改动、链接或新增文件，已停止")
        if phase == "installed" or current_hash == record["after"]:
            require(location == self.skill and entries == record["files"], "安装包不完整，已停止")
            require(self.merged(prior) == current, "当前解释器、命令或备份与安装时不一致")
        return prior

    def restore(self, record, *, expected):
        require(read_file(self.manifest) == expected, "安装记录发生变化，保留原件")
        before = self.validate(record)
        record = {**record, "phase": "removing"}
        removing = dumps(record).encode("utf-8")
        atomic(self.manifest, removing, expected=expected)
        current = read_file(safe(self.root, self.config_name))
        if current != before:
            require(current is not None and digest(current) == record["after"], "hooks.json 已变化")
            if before is None:
                self.config.unlink()
            else:
                atomic(self.config, before, expected=current)
        require(read_file(self.config) == before, "原 hooks 未正确恢复，保留备份")
        for directory in (safe(self.root, self.package), safe(self.root, self.control + "/package")):
            if directory.exists():
                entries = hashes(package_files(directory))
                require(entries.items() <= record["files"].items(), "清理前检测到外部改动")
                for rel in sorted(entries, key=lambda p: p.count("/"), reverse=True):
                    path = safe(directory, rel)
                    if entries[rel] is None:
                        path.rmdir()
                    else:
                        require(digest(read_file(path)) == entries[rel], "清理时检测到外部改动")
                        path.unlink()
                directory.rmdir()
        self.cleanup_base = ".swarm-it" in record["created"]
        for name in reversed(self.parents):
            directory = safe(self.root, name)
            if name in record["created"] and directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
        # Package cleanup can take time. Recheck before discarding recovery data.
        require(
            read_file(safe(self.root, self.config_name)) == before, "清理时 hooks.json 发生变化，保留备份"
        )
        if self.backup.exists():
            require(read_file(self.backup) == before, "清理时备份发生变化")
            self.backup.unlink()
        require(read_file(self.manifest) == removing, "安装记录发生变化")
        try:
            self.manifest.unlink()
            self.meta.rmdir()
        except BaseException:
            if self.meta.is_dir() and not self.manifest.exists():
                atomic(self.manifest, removing, expected=None)
            raise

    def install(self, files, before, after):
        record = {
            "format": self.record_format,
            "version": __version__,
            "phase": "installing",
            "root": digest(str(self.root)),
            "files": hashes(files),
            "before": digest(before) if before is not None else None,
            "after": digest(after),
            "created": [d for d in self.parents if not safe(self.root, d).exists()],
        }
        if self.cleanup_base:
            record["created"].append(".swarm-it")
        installing = dumps(record).encode("utf-8")
        self.meta.mkdir(mode=0o700)
        try:
            atomic(self.manifest, installing, expected=None)
            if before is not None:
                atomic(self.backup, before, expected=None)
                require(read_file(self.backup) == before, "原 hooks 备份校验失败")
            self.staged.mkdir()
            for name, data in files.items():
                path = safe(self.staged, name)
                if data is None:
                    path.mkdir()
                else:
                    atomic(path, data, expected=None)
            for name in self.parents:
                safe(self.root, name).mkdir(exist_ok=True)
            require(not safe(self.root, self.package).exists(), "目标 Skill 已存在")
            self.staged.rename(self.skill)
            require(hashes(package_files(self.skill)) == record["files"], "安装包校验失败")
            require(self.merged(before) == after, "安装来源发生变化")
            require(read_file(safe(self.root, self.config_name)) == before, "hooks 在安装期间发生变化")
            atomic(self.config, after, expected=before)
            self.validate(record)
            atomic(
                self.manifest,
                dumps({**record, "phase": "installed"}),
                expected=installing,
            )
        except BaseException as exc:
            if self.manifest.exists():
                # Leave an interrupted transaction available for --uninstall.
                if isinstance(exc, Exception):
                    self.restore(record, expected=installing)
            elif not any(self.meta.iterdir()):
                self.meta.rmdir()
            raise

    def run(self, *, apply, uninstall, merge_hooks):
        require(not (uninstall and merge_hooks), "卸载不接受 --merge-hooks")
        if self.meta.exists():
            raw = read_file(self.manifest)
            require(raw is not None, "安装目录已存在，未找到有效清单")
            record = decode(raw)
            prior = self.validate(record)
            if uninstall:
                if apply:
                    self.restore(record, expected=raw)
                    return f"已卸载本{self.scope} SWARM_IT 并恢复原 hooks。任务记录保留。"
                return "将移除本次安装并恢复原 hooks，保留所有任务记录。"
            require(record["phase"] == "installed", "上次操作中断，先用 --uninstall 预览恢复")
            require(
                hashes(package_files(SOURCE, source=True)) == record["files"]
                and digest(self.merged(prior, source=SOURCE / "scripts/swarm.py")) == record["after"],
                "发布包已变化。请先按原版本卸载，再重新安装",
            )
            return f"本{self.scope}已按当前版本安装，无需写入。仍需单独核实信任和运行回执。"
        require(not self.skill.exists(), "已有同名 Skill，拒绝接管或覆盖")
        if uninstall:
            return "没有本工具的安装记录，无需卸载。"
        before = read_file(self.config)
        require(before is None or merge_hooks, "已有 hooks.json，合并须显式指定 --merge-hooks")
        files = package_files(SOURCE, source=True)
        require(files.get("SKILL.md") and files.get("scripts/swarm.py"), "发布包缺少 SKILL.md 或 swarm.py")
        after = self.merged(before, source=SOURCE / "scripts/swarm.py")
        if apply:
            self.install(files, before, after)
            return f"{self.scope}安装完成。重启 Codex，在 Hooks 设置或 /hooks 逐项审阅，再验证实际触发。"
        action = "备份并追加" if before is not None else "创建"
        return (
            f"将复制 {self.package}，{action} {self.config_name} 中的 {len(hooks.EVENTS)} 项命令。未写入。"
        )


def transact(factory, root, *, apply, uninstall, merge_hooks):
    options = dict(apply=apply, uninstall=uninstall, merge_hooks=merge_hooks)
    job = factory(root)
    if not apply:
        return job.run(**options)
    # Reject obvious conflicts before creating even a temporary lock.
    preview = job.run(**{**options, "apply": False})
    if uninstall and not job.meta.exists():
        return preview
    try:
        with lock(job.root):
            # Re-check paths after acquiring the lock.
            checked = factory(job.root)
            checked.cleanup_base = job.cleanup_base
            try:
                return checked.run(**options)
            finally:
                job.cleanup_base = checked.cleanup_base
    finally:
        base = safe(job.root, ".swarm-it")
        if job.cleanup_base and base.is_dir() and not any(base.iterdir()):
            base.rmdir()


def run(root, *, apply=False, uninstall=False, merge_hooks=False):
    return transact(Installer, root, apply=apply, uninstall=uninstall, merge_hooks=merge_hooks)


def main():
    parser = argparse.ArgumentParser(description="SWARM_IT 项目级安装器。默认只预览，绝不授权 hooks。")
    parser.add_argument("--root", required=True, help="现有本机项目目录")
    parser.add_argument("--apply", action="store_true", help="执行已检查的变更")
    parser.add_argument("--merge-hooks", action="store_true", help="备份既有项目 hooks.json 后追加")
    parser.add_argument("--uninstall", action="store_true", help="校验安装清单后卸载或恢复中断操作")
    try:
        print(run(**vars(parser.parse_args())))
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        parser.exit(1, f"SWARM_IT 安装检查未通过。{exc}\n")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    main()
