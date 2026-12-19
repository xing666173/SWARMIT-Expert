"""Windows Codex user-scope turn injection probe for Python 3.11+.

Uses temporary profiles, a real Codex app-server and a 127.0.0.1 fixed-answer
provider. No login, real model, UI, trust approval or hook execution is tested.
Only the JSON summary goes to stdout. No raw request or host message is saved.
"""

from argparse import ArgumentParser
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading


RELEASE = Path(__file__).resolve(strict=True).parents[1]
CODEX, GIT = shutil.which("codex"), shutil.which("git")
PROVIDER = "swarm_check"
MODEL = "gpt-5.1"
DONE = "FIXTURE_OK"


def shell(profile, codex_home):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "OS",
            "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS",
        }
    }
    paths = {
        "USERPROFILE": profile,
        "HOME": profile,
        "CODEX_HOME": codex_home,
        "APPDATA": profile / "AppData/Roaming",
        "LOCALAPPDATA": profile / "AppData/Local",
        "TEMP": profile / "Temp",
        "TMP": profile / "Temp",
        "XDG_CONFIG_HOME": profile / ".config",
        "XDG_CACHE_HOME": profile / ".cache",
    }
    for k, v in paths.items():
        v.mkdir(exist_ok=True, parents=True)
        env[k] = str(v)
    env.update(
        HOMEDRIVE=profile.drive,
        HOMEPATH=str(profile)[len(profile.drive) :],
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=str(profile / ".gitconfig"),
        NO_COLOR="1",
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
    )
    env["PATH"] = os.pathsep.join(
        map(
            str,
            [
                Path(CODEX).parent,
                Path(GIT).parent,
                Path(sys.executable).parent,
                Path(env["SYSTEMROOT"]) / "System32",
                Path(env["SYSTEMROOT"]),
            ],
        )
    )
    env["NO_PROXY"] = "127.0.0.1,localhost"
    return env


class Invalid(Exception):
    """Only fixed diagnostics may cross the output boundary."""


def require(ok, why):
    if not ok:
        raise Invalid(why)


def hook_counts(reply, home, cwd):
    """Match only the temporary installer definitions, never trust on our own."""
    (row,) = reply["data"]
    require(Path(row["cwd"]) == cwd and not row["errors"], "hooks/list failed")
    src = home / "hooks.json"
    definitions = json.loads(src.read_bytes())["hooks"]
    require(len(definitions) == 12, "wrong number of definitions")
    seen = [h for h in row["hooks"] if h.get("source") == "user" and Path(h.get("sourcePath") or "") == src]
    valid = 0
    for event, groups in definitions.items():
        (group,) = groups
        (cfg,) = group["hooks"]
        matches = [h for h in seen if h["eventName"] == event[0].lower() + event[1:]]
        if len(matches) != 1:
            continue
        h = matches[0]
        valid += int(
            h.get("handlerType") == "command"
            and h.get("async") is False
            and h.get("enabled") is True
            and h.get("isManaged") is False
            and h.get("command") == cfg.get("commandWindows", cfg["command"])
            and h.get("statusMessage") == cfg["statusMessage"]
            and h.get("timeoutSec") == cfg["timeout"]
            and h.get("matcher") == group.get("matcher")
            and h.get("additionalContextLimit") is None
            and re.fullmatch("sha256:[a-f0-9]{64}", h.get("currentHash") or "") is not None
        )
    return dict(
        registered=len(seen),
        matched=valid,
        untrusted=sum(x.get("trustStatus") == "untrusted" for x in seen),
    )


def reply():
    msg = dict(
        type="message",
        role="assistant",
        id="msg_test",
        content=[dict(type="output_text", text=DONE, annotations=[])],
        status="completed",
    )
    events = [
        {"type": "response.created", "response": {"id": "resp_probe", "status": "in_progress"}},
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": dict(msg, status="in_progress", content=[]),
        },
        {
            "type": "response.output_text.delta",
            "item_id": "msg_test",
            "output_index": 0,
            "content_index": 0,
            "delta": DONE,
        },
        {"type": "response.output_item.done", "output_index": 0, "item": msg},
        {
            "type": "response.completed",
            "response": {"id": "resp_probe", "status": "completed", "output": [msg]},
        },
    ]
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()


class Loopback(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # Never include request details or contents in probe output.
        pass


class Local(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if (
            self.path != self.server.endpoint + "/responses"
            or self.headers.get("Authorization")
            or self.headers.get("Content-Encoding")
        ):
            self.send_error(400)
            return
        n = int(self.headers.get("Content-Length", "0"))
        if not 0 < n <= 8 * 1024 * 1024:
            self.send_error(413)
            return
        obj = json.loads(self.rfile.read(n))
        inputs = [
            text.get("text", "").replace("\r\n", "\n")
            for part in obj["input"]
            if isinstance(part, dict) and part.get("type") == "message"
            for text in part.get("content", [])
            if isinstance(text, dict)
        ]
        body = self.server.body
        self.server.checks.append(
            dict(
                text_mention=any(
                    "$swarm-it" in s and "state that no action was taken" in s for s in inputs
                ),
                body_match=any(body in s for s in inputs),
                project_marker=any(self.server.marker in s for s in inputs),
                user_marker=any(body in s and self.server.marker not in s for s in inputs),
                wrapper=any("<skill>" in s and "swarm-it" in s for s in inputs),
                name_in_list=any("swarm-it" in s and "<skills_instructions>" in s for s in inputs),
            )
        )
        data = reply()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def run_turn(proc, cwd, skill_dir, mode, result):
    def send(msg):
        proc.stdin.write(json.dumps(msg).encode() + b"\n")
        proc.stdin.flush()

    def wait(ident=None):
        for _ in range(500):
            line = proc.stdout.readline(8 << 20)
            if not line.endswith(b"\n"):
                raise Invalid("EOF")
            msg = json.loads(line)
            if "id" in msg:
                if "method" in msg:
                    raise Invalid("Host request not permitted")
                if msg["id"] != ident or "result" not in msg:
                    raise Invalid(f"RPC {ident} rejected")
                return msg["result"]
            if msg.get("method") == "item/completed":
                item = msg["params"]["item"]
                if item.get("type") == "agentMessage" and item.get("text") == DONE:
                    result["assistant_ok"] = True
            if msg.get("method") == "turn/completed" and ident is None:
                return msg["params"]["turn"]["status"]
        raise Invalid("RPC message limit exceeded")

    def request(n, name, **kwargs):
        send(dict(id=n, method=name, params=kwargs))
        return wait(n)

    try:
        hello = request(
            1,
            "initialize",
            clientInfo=dict(name="swarm_isolated", version="0.1"),
            capabilities=dict(experimentalApi=False),
        )
        version = re.search(r"/([0-9]+\.[0-9]+\.[0-9]+(?:[-+][\w.-]+)?)", hello["userAgent"])
        result["version"] = version[1] if version else "unknown"
        send(dict(method="initialized", params={}))
        rows = request(2, "skills/list", cwds=[] if mode == "nocwd" else [str(cwd)], forceReload=True)[
            "data"
        ]
        (row,) = rows
        require(Path(row["cwd"]) == cwd and not row["errors"], "skills/list failed")
        users = [
            s for s in row["skills"] if s["name"] == "swarm-it" and s["scope"] == "user" and s["enabled"]
        ]
        require(len(users) == 1 and Path(users[0]["path"]) == skill_dir / "SKILL.md", "wrong user skill")
        hooks = request(3, "hooks/list", cwds=[] if mode == "nocwd" else [str(cwd)])
        result["hooks"] = hook_counts(hooks, skill_dir.parents[1], cwd)
        require(result["hooks"] == dict(registered=12, matched=12, untrusted=12), "unexpected hooks/list")
        result["scopes"] = [s["scope"] for s in row["skills"] if s["name"] == "swarm-it" and s["enabled"]]
        args = dict(model=MODEL, modelProvider=PROVIDER, sandbox="read-only", ephemeral=True)
        if mode != "nocwd":
            args["cwd"] = str(cwd)
        started = request(4, "thread/start", **args)
        if started.get("modelProvider") != PROVIDER or Path(started["cwd"]) != cwd:
            raise Invalid("Incorrect local provider or cwd")
        result["local_provider"] = True
        user = [
            {
                "type": "text",
                "text": "Hello" if mode == "none" else "$swarm-it state that no action was taken",
            }
        ]
        if mode in ("explicit", "repo"):
            path = (skill_dir if mode == "explicit" else cwd / ".agents/skills/swarm-it") / "SKILL.md"
            user.append(dict(type="skill", name="swarm-it", path=str(path)))
        if mode == "markdown":
            user[0]["text"] = (
                f"[$swarm-it]({(skill_dir / 'SKILL.md').as_posix()}) state that no action was taken"
            )
        request(5, "turn/start", threadId=started["thread"]["id"], input=user)
        result["turn_status"] = wait()
    except Exception as exc:
        result["error"] = str(exc) if isinstance(exc, Invalid) else type(exc).__name__


def scenario(base, source, kind, mode):
    profile = base / "user"
    home = base / "isolated-codex"
    env = shell(profile, home)
    plain = profile / "Documents/New chat café 01"
    plain.mkdir(parents=True)
    cwd = plain if kind == "plain" else base / "git project"
    if kind != "plain":
        cwd.mkdir()
        subprocess.run(
            [GIT, "init", "--quiet"], env=env, cwd=cwd, check=True, timeout=10, capture_output=True
        )
    user = home / "skills/swarm-it"
    # Only the explicitly created disposable home is passed to the installer.
    require(home.resolve(strict=True) == home and home.parent == base, "temporary home redirected")
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-X",
            "utf8",
            str(RELEASE / "install_user.py"),
            "--home",
            str(home),
            "--apply",
        ],
        env=env,
        cwd=base,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=25,
        check=True,
    )
    require(
        not (home / "config.toml").exists() and not (home / "auth.json").exists(), "unexpected home files"
    )
    require(
        (source / "SKILL.md").read_bytes() == (user / "SKILL.md").read_bytes(), "installed skill mismatch"
    )
    skill = user / "SKILL.md"
    raw = skill.read_text("utf8")
    body = raw.split("\n---\n", 1)[1].strip()
    marker = secrets.token_hex(10)
    if kind == "duplicate":
        repo = cwd / ".agents/skills/swarm-it"
        shutil.copytree(user, repo)
        (repo / "SKILL.md").write_text(raw + "\n\n" + marker + "\n", encoding="utf8")
    result = dict(cwd=kind, mode=mode, assistant_ok=False)
    with Loopback(("127.0.0.1", 0), Local) as server:
        server.endpoint = "/" + secrets.token_hex(16)
        server.body = body
        server.marker = marker
        server.checks = []
        cfg = f"""model_provider = "{PROVIDER}"
model = "{MODEL}"
[model_providers.{PROVIDER}]
name = "SWARM local-only discovery test"
base_url = "http://127.0.0.1:{server.server_port}{server.endpoint}"
wire_api = "responses"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
stream_idle_timeout_ms = 8000
"""
        if mode == "disabled_repo":
            cfg += (
                "\n[[skills.config]]\npath = " + json.dumps(str(repo / "SKILL.md")) + "\nenabled = false\n"
            )
        config = home / "config.toml"
        config.write_text(cfg, encoding="utf8")
        http = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        http.start()
        try:
            with subprocess.Popen(
                [CODEX, "app-server", "--stdio"],
                cwd=plain,
                env=env,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as proc:
                task = threading.Thread(target=run_turn, args=(proc, cwd, user, mode, result), daemon=True)
                task.start()
                task.join(30)
                if task.is_alive():
                    proc.kill()
                    result["timeout"] = True
                proc.stdin.close()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        finally:
            server.shutdown()
            http.join(2)
        result["checks"] = server.checks
        result["config_unchanged"] = config.read_text("utf8") == cfg
        result["no_auth"] = not (home / "auth.json").exists()
        result["workspace_clean"] = not any((cwd / d).exists() for d in (".swarm-it", ".swarm-it-user"))
    return result


def passed(record):
    mode = record["mode"]
    duplicate = record["cwd"] == "duplicate" and mode != "disabled_repo"
    if (
        not all(
            record.get(k)
            for k in ("assistant_ok", "local_provider", "config_unchanged", "no_auth", "workspace_clean")
        )
        or record.get("error")
        or record.get("timeout")
        or record.get("turn_status") != "completed"
        or len(record.get("checks", [])) != 1
        or record.get("hooks") != {"registered": 12, "matched": 12, "untrusted": 12}
        or sorted(record["scopes"]) != (["repo", "user"] if duplicate else ["user"])
    ):
        return False
    req = record["checks"][0]
    # A pass for ambiguous text is a negative control. Full user scope is
    # selected only when the path is explicit or the local copy is disabled.
    if mode == "none" or (duplicate and mode == "name"):
        expected = "none"
    else:
        expected = "repo" if mode == "repo" else "user"
    return (
        req["body_match"] == (expected != "none")
        and req["wrapper"] == (expected != "none")
        and req["name_in_list"]
        and req["project_marker"] == (expected == "repo")
        and req["user_marker"] == (expected == "user")
        and req["text_mention"] == (mode != "none")
    )


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print compact JSON (indented by default)")
    args = parser.parse_args()
    source = RELEASE / "skills/swarm-it"
    items = [
        ("plain", "name"),
        ("plain", "none"),
        ("plain", "nocwd"),
        ("plain", "explicit"),
        ("git", "name"),
        ("git", "explicit"),
        ("duplicate", "name"),
        ("duplicate", "explicit"),
        ("duplicate", "repo"),
        ("duplicate", "markdown"),
        ("duplicate", "disabled_repo"),
    ]
    report = dict(
        at=datetime.now(timezone.utc).isoformat(),
        transport="real-local-codex-app-server",
        provider="loopback-fixed-response",
        desktop_ui_tested=False,
        hook_execution_tested=False,
        skill_sha256=hashlib.sha256((source / "SKILL.md").read_bytes()).hexdigest(),
        trials=[],
    )
    if (
        os.name != "nt"
        or not CODEX
        or not GIT
        or any(
            Path(p).suffix.lower() != ".exe"
            or Path(p).resolve().is_relative_to(RELEASE)
            or Path(p).resolve().parent == Path.cwd().resolve()
            or not Path(p).is_absolute()
            for p in (CODEX, GIT)
        )
    ):
        report["error"] = "Windows codex.exe and git.exe required"
    else:
        for kind, mode in items:
            try:
                with tempfile.TemporaryDirectory(prefix="swarm-user-") as temp:
                    result = scenario(Path(temp).resolve(strict=True), source, kind, mode)
                result["as_expected"] = passed(result)
            except Exception as exc:
                result = dict(
                    cwd=kind,
                    mode=mode,
                    as_expected=False,
                    error=str(exc) if isinstance(exc, Invalid) else type(exc).__name__,
                )
            report["trials"].append(result)
            if not result["as_expected"] and (result.get("error") or result.get("timeout")):
                break
    report["ok"] = len(report["trials"]) == len(items) and all(r["as_expected"] for r in report["trials"])
    print(json.dumps(report, indent=None if args.json else 2))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
