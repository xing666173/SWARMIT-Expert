"""Run the real DSH headless CLI with deterministic, local-only model replies.

The adapter implements only the Messages SSE subset used by these probes. DSH
does all delegation, name resolution, inbox delivery, and task-board operations.
No hosted model, credential store or user profile is used.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def encode(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def sse(model, reply):
    """Reply with either a text string or a list of (tool_name, parameters)."""

    def event(kind, **fields):
        body = encode({"type": kind, **fields})
        return f"event: {kind}\ndata: {body}\n\n"

    uid = uuid.uuid4().hex
    # Placeholder usage is required for the wire protocol. Exclude from reports.
    chunks = [
        event(
            "message_start",
            message={
                "type": "message",
                "role": "assistant",
                "id": f"msg_{uid}",
                "model": model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 2, "output_tokens": 0},
            },
        )
    ]
    if isinstance(reply, str):
        blocks = [({"type": "text", "text": ""}, {"type": "text_delta", "text": reply})]
        stop = "end_turn"
    else:
        if not reply:
            raise ValueError("empty tool batch")
        blocks = [
            (
                {"type": "tool_use", "id": f"toolu_{uid}_{i}", "name": name, "input": {}},
                {"type": "input_json_delta", "partial_json": encode(params)},
            )
            for i, (name, params) in enumerate(reply)
        ]
        stop = "tool_use"
    for i, (block, delta) in enumerate(blocks):
        chunks.extend(
            [
                event("content_block_start", index=i, content_block=block),
                event("content_block_delta", index=i, delta=delta),
                event("content_block_stop", index=i),
            ]
        )
    chunks.append(
        event(
            "message_delta", delta={"stop_reason": stop, "stop_sequence": None}, usage={"output_tokens": 2}
        )
    )
    chunks.append(event("message_stop"))
    return "".join(chunks).encode("utf-8")


@contextmanager
def model_server(callback):
    """Yield the loopback endpoint. Suppress the optional session title request."""

    class LocalMessages(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path.split("?")[0] != "/v1/messages":
                self.send_error(404)
                return
            obj = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reply = callback(obj) if obj.get("tools") else "Local probe"
            data = sse(obj["model"], reply)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # Expected when interrupt_agent cancels a local inference.
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), LocalMessages) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join(timeout=2)


def isolated_env(base: Path, url: str):
    if not url.startswith("http://127.0.0.1:") or not url.split(":")[-1].isdecimal():
        raise ValueError("the scripted test accepts only a loopback model endpoint")
    home = base.resolve() / "home"
    temp = base.resolve() / "temp"
    for directory in (home, temp):
        directory.mkdir(exist_ok=True, parents=True)
    keep = {
        "COMSPEC",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PATH",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(
        USERPROFILE=str(home),
        HOME=str(home),
        APPDATA=str(home / "roaming"),
        LOCALAPPDATA=str(home / "local"),
        TEMP=str(temp),
        TMP=str(temp),
        DSH_HOME=str(home / ".dsh"),
        DEEPSEEK_BASE_URL=url,
        DEEPSEEK_API_KEY="sk-" + "0" * 32,
    )
    return env


def launch(base: Path, launcher: Path, callback, prompt: str, *, patches=(), timeout=90, resume=None):
    """Use a trusted CLI, a private work directory and only trusted local patches."""
    work = base.resolve() / "work"
    work.mkdir(exist_ok=True, parents=True)
    argv = [str(launcher.resolve()), "--profile", "headless"]
    for patch in patches:
        argv.extend(["--patch", str(Path(patch).resolve())])
    if resume:
        argv.extend(["--session-id", resume])
    argv.extend(["--json", "-"])
    with model_server(callback) as url:
        return subprocess.run(
            argv,
            cwd=work,
            env=isolated_env(base, url),
            timeout=timeout,
            input=prompt,
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
