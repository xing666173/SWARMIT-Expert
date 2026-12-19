"""Read-only local candidate search. Never import skills or run their commands."""

from __future__ import annotations

from itertools import islice
import json
import os
from pathlib import Path
import re
import shutil
import stat
from textwrap import dedent


# Terms broaden a query; any other name or description can still match directly.
_CONCEPTS = (
    "规划 分工 拆解 计划 planning brainstorming decomposition planning-with-files",
    "需求 边界 requirements",
    "澄清 访谈 grilling grill-me grillme clarification",
    "架构图 流程图 依赖图 图示 archify diagram mermaid mmdc graphviz dot",
    "视频 动画 剪辑 渲染 video animation remotion ffmpeg ffprobe",
    "三维 建模 3d blender cad gltf webgl",
    "海报 印刷 画布 poster posters canvas-design illustration inkscape",
    "网页 前端 网站 界面 frontend web website websites sites html css design-taste-frontend",
    "文档 报告 排版 document docx pandoc",
    "演示 幻灯片 ppt pptx presentations slides",
    "电子表格 表格 spreadsheet spreadsheets xlsx",
    "统计 均值 中位数 statistics statistical median",
    "可视化 图表 visualization matplotlib seaborn",
    "测试 验证 验收 test verification validation",
)
_PLAN = {
    "planning",
    "brainstorming",
    "requirements",
    "decomposition",
    "planning-with-files",
    "archify",
}
_COMMANDS = set(
    "python python3 git node npm ffmpeg ffprobe blender inkscape pdftotext "
    "dot mmdc pandoc libreoffice typst pwsh docker uv pytest playwright".split()
)
_EXTERNAL = "核对当前宿主启用状态、权限和输入输出，用最小样本验证后再选。"
_FALLBACK = "按相同验收标准复核下一候选。若改变格式、质量或安排，修订任务图并重新确认。"
_LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,80}")
_TOKEN = re.compile(r"[a-z0-9]+(?:[+._-][a-z0-9]+)*|[\u3400-\u9fff]+")


def _plain(path, *, directory=False):
    """Return None on a filesystem error, distinct from absent or unsupported."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return None
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    if directory:
        return stat.S_ISDIR(info.st_mode)
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _safe_root(root):
    path = Path(root)
    if str(root).startswith(("//", "\\\\")) or ".." in path.parts:
        return False
    path = path.absolute()
    return (
        path.parent != path
        and path != Path.home()
        and all(_plain(p, directory=True) for p in (*reversed(path.parents), path))
    )


def _folders(path):
    """Bound directory entries even under an unusually large cache."""
    try:
        with os.scandir(path) as entries:
            names = sorted(
                e.name for e in islice(entries, 1024) if not e.name.startswith(".") or e.name == ".system"
            )
    except OSError:
        return
    for name in names:
        if name not in {"node_modules", "__pycache__"} and _plain(path / name, directory=True):
            yield path / name


def _metadata(path):
    return _plain(path.parent, directory=True) and _plain(path)


def _read(path, size=16384):
    present = _metadata(path)
    if not present:
        return None if present is None else ""
    try:
        with path.open("rb") as stream:
            return stream.read(size).decode("utf-8-sig", errors="replace")
    except OSError:
        return None


def _section(text, key):
    """Return one simple mapping or sequence at the current indentation level."""
    lines = iter(text.splitlines())
    if not any(re.fullmatch(key + r":[ \t]*(?:#.*)?", line) for line in lines):
        return ""
    parts = []
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        # YAML also allows list markers aligned with the containing key.
        if line != "-" and not line.startswith((" ", "\t", "- ")):
            break
        parts.append(line)
    return dedent("\n".join(parts))


def _field(text, key):
    """Read a simple scalar or indented block. No YAML tags or includes."""
    lines = iter(text.splitlines())
    for line in lines:
        if not line.startswith(key + ":"):
            continue
        value = re.split(r"[ \t]#", line[len(key) + 1 :], maxsplit=1)[0].strip(" \t'\"")
        if value not in {">", ">-", ">+", "|", "|-", "|+"}:
            return value
        parts = []
        for child in lines:
            if child.strip() and not child[0].isspace():
                break
            parts.append(child.strip())
        return " ".join(parts).strip()
    return ""


def _mcp_names(policy):
    """Only emit names of MCP entries in the supported dependency list."""
    tools = _section(_section(policy, "dependencies"), "tools")
    for entry in re.split(r"(?m)^-(?= |$)", tools)[1:]:
        item = dedent(" " + entry)
        if _field(item, "type") == "mcp" and (value := _label(_field(item, "value"))):
            yield value


def _label(value):
    # Never print raw descriptions, paths, hook commands, environment fields or URLs.
    if not isinstance(value, str) or not _LABEL.fullmatch(value):
        return ""
    return "" if re.match(r"(?i)(sk-|gh[pousr]_|github_pat_|xox[baprs]-)", value) else value


def _tokens(text):
    words = set(_TOKEN.findall(text.casefold()))
    return words | {part for w in words for part in re.split(r"[-_.]", w) if len(part) > 2}


def _terms(query):
    # Keep a requested package identifier intact. A missing "canvas-design"
    # should not match every package containing the generic token "design".
    terms = set(_TOKEN.findall(query))
    for group in _CONCEPTS:
        words = set(group.split())
        if words & terms or any(w in query for w in words if not w.isascii()):
            terms.update(words)
    return terms


def _present(command):
    # Test file presence only. Never execute a discovered program, even with --version.
    # Python 3.11 does not apply PATHEXT when which() receives a full path.
    # Passing a bare name would implicitly search the current directory on Windows.
    suffixes = []
    if os.name == "nt":
        raw = os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD"
        suffixes = [ext for ext in raw.split(";") if re.fullmatch(r"\.[a-zA-Z0-9]{1,16}", ext)]
    cwd = Path.cwd()
    for folder in os.get_exec_path():
        if not Path(folder).is_absolute() or folder.startswith(("//", "\\\\")) or Path(folder) == cwd:
            continue
        path = os.path.join(folder, command)
        if os.name == "nt":
            if any(os.path.isfile(path + ext) for ext in suffixes):
                return True
        elif shutil.which(path):
            return True
    return False


def _skill(folder, plugin, version, inherited=()):
    text = _read(folder / "SKILL.md") or ""
    header = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", text, re.S)
    if not header:
        return
    head = dedent(header[1])
    name = _label(_field(head, "name"))
    description = _field(head, "description")
    if not name or not description:
        return
    policy = _read(folder / "agents/openai.yaml")
    restriction = "调用策略读取失败，需人工核实" if policy is None else ""
    policy = dedent(policy or "")
    if (
        _field(head, "disable-model-invocation").lower() == "true"
        or _field(_section(policy, "policy"), "allow_implicit_invocation").lower() == "false"
    ):
        restriction = "仅限显式调用"
    deps = list(inherited)
    deps.extend(("host", value) for value in _mcp_names(policy))
    compatibility = _field(head, "compatibility")
    deps.extend(("command", cmd) for cmd in sorted(_tokens(compatibility) & _COMMANDS))
    if compatibility:
        deps.append(("host", "compatibility"))
    yield (
        f"{plugin}:{name}" if plugin else name,
        "skill",
        folder,
        _label(_field(head, "version") or _field(_section(head, "metadata"), "version")) or version,
        version,
        description,
        restriction,
        list(dict.fromkeys(deps)),
    )


def _scan(root, depth, budget, plugin_dirs):
    if not budget[0]:
        return
    budget[0] -= 1
    manifest = root / ".codex-plugin/plugin.json"
    if _metadata(manifest) is not False:
        # Empty or unreadable manifests must not turn plugin skills into bare skills.
        plugin_dirs.add(root / "skills")
        raw = _read(manifest, 65536)
        if not raw:
            return
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(data, dict) or not (name := _label(data.get("name"))):
            return
        version = _label(data.get("version"))
        deps = [("host", k) for k in ("mcpServers", "apps", "hooks") if data.get(k)]
        description = data.get("description", "")
        yield name, "plugin", root, version, "", str(description), "", deps
        # Do not follow arbitrary relative/absolute paths supplied in a manifest.
        sub = data.get("skills", "./skills/")
        if not isinstance(sub, str):
            return
        sub = sub.replace("\\", "/")
        if re.fullmatch(r"(?:\./)?[a-zA-Z0-9_-]+/?", sub):
            skills = root / sub
            plugin_dirs.discard(root / "skills")
            plugin_dirs.add(skills)
            if _plain(skills, directory=True):
                for child in _folders(skills):
                    if not budget[0]:
                        break
                    budget[0] -= 1
                    yield from _skill(child, name, version, deps)
        return
    if _plain(root / "SKILL.md"):
        yield from _skill(root, "", "")
        return
    if depth:
        for child in _folders(root):
            if not budget[0]:
                break
            yield from _scan(child, depth - 1, budget, plugin_dirs)


def _roots(project, roots):
    if roots is not None:
        if isinstance(roots, (str, Path)):
            roots = [roots]
        for i, root in enumerate(islice(roots, 24)):
            yield Path(root), f"custom-{i + 1}", 3
        return
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    for name in (".agents/skills", ".codex/skills", "skills", ".codex/plugins", "plugins"):
        yield project / name, "project/" + name, 2
    if _safe_root(project) and _metadata(project / ".codex-plugin/plugin.json") is not False:
        yield project, "project", 0
    yield Path.home() / ".agents/skills", "user/.agents/skills", 2
    yield codex / "skills", "user/codex/skills", 2
    yield codex / "plugins/cache", "plugin-cache", 3


def discover(project: Path, query: str, *, phase: str = "task", roots=None, limit: int = 12) -> list[dict]:
    """Rank local metadata, not invocation permissions. Explicit roots replace defaults."""
    if phase not in {"plan", "task"} or not 1 <= limit <= 100:
        raise ValueError("phase 应为 plan 或 task，limit 应为 1–100")
    if not query.strip() or len(query) > 1024:
        raise ValueError("查询应为 1–1024 个字符")
    query = query.strip().casefold()
    direct, terms = set(_TOKEN.findall(query)), _terms(query)
    chinese = [w for w in terms if len(w) >= 2 and not w.isascii()]
    ranked, binaries = [], {}

    def command_status(name):
        if name not in binaries:
            binaries[name] = "available" if _present(name) else "missing"
        return binaries[name]

    def exact_name(name):
        return query in {name.casefold(), name.split(":")[-1].casefold()}

    def add(score, name, kind, source, version, status, reason, verify, deps=(), plugin_version=""):
        ranked.append(
            (
                score,
                dict(
                    name=name,
                    kind=kind,
                    source=source,
                    version=version,
                    exact_name=score > 0 and exact_name(name),
                    status=status,
                    available=status == "available",
                    reason=reason,
                    dependencies=list(deps),
                    verify=verify,
                    fallback=_FALLBACK,
                    **({"plugin_version": plugin_version} if plugin_version else {}),
                ),
            )
        )

    if phase == "plan":
        add(
            22,
            "swarm-plan",
            "builtin",
            "swarm-it",
            "",
            "available",
            "按需求拆分并生成候选任务图，必要时澄清",
            "核对依赖、验收和方案差异，向用户展示并等待明确确认。",
        )
    if terms & {"archify", "diagram", "mermaid", "swarm-diagram"}:
        add(
            24,
            "swarm-diagram",
            "builtin",
            "swarm-it",
            "",
            "available",
            "从计划生成离线架构图",
            "在浏览器中核对任务图的版本、依赖及验收要求。",
        )
    for command in sorted(terms & _COMMANDS):
        status = command_status(command)
        add(
            30 if command in direct else 17 if status == "available" else 7,
            command,
            "command",
            "PATH",
            "",
            status,
            "直接匹配命令" if command in direct else "与交付物相关的命令",
            "核对来源、版本、权限和样本输出。PATH 仅检查可执行文件是否存在。",
        )

    # Check containing plugins before overlapping loose skill roots, preserving
    # namespaces and inherited dependencies without collapsing distinct copies.
    seen, plugin_dirs = set(), set()
    search = [(r.absolute(), s, d) for r, s, d in _roots(Path(project), roots) if _safe_root(r)]
    for root, source, depth in sorted(search, key=lambda entry: len(entry[0].parts)):
        if root in plugin_dirs or any(p in plugin_dirs for p in root.parents):
            continue
        for entry in _scan(root, depth, [2048], plugin_dirs):
            name, kind, folder, version, plugin_version, description, manual, deps = entry
            if folder in seen:
                continue
            seen.add(folder)
            short = name.split(":")[-1].casefold()
            names = _tokens(short)
            planning = phase == "plan" and bool(names & _PLAN)
            matches = _tokens(description) & terms
            matches.update(w for w in chinese if w in description)
            score = (
                100
                if exact_name(name)
                else (
                    16 * bool(names & direct)
                    + 10 * bool(names & terms)
                    + 5 * (short in terms)
                    + min(6, len(matches))
                    + 17 * planning
                )
            )
            if not score:
                continue
            checks = [
                {"name": dep, "status": command_status(dep) if t == "command" else "unknown"}
                for t, dep in deps
            ]
            missing = any(c["status"] == "missing" for c in checks)
            status = "missing" if missing else "manual" if manual else "discovered"
            reason = "规划候选" if planning else "名称匹配" if names & terms else "描述匹配"
            if short in {"grill-me", "grillme", "grilling"}:
                reason += "，可选访谈工具"
            if manual:
                reason += "，" + manual
            add(score, name, kind, source, version, status, reason, _EXTERNAL, checks, plugin_version)
    if not ranked:
        add(
            0,
            "manual-review",
            "builtin",
            "swarm-it",
            "",
            "manual",
            "本次本地检索未命中",
            "换用目标格式、工具名称或同义词检索，核对宿主清单。仍无合适工具时说明缺口与替代成本。",
        )
    ranked.sort(key=lambda item: (-item[0], item[1]["name"], item[1]["source"], item[1]["version"]))
    return [row for _, row in ranked[:limit]]
