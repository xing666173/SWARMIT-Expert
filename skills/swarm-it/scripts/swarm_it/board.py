"""Read-only, per-run HTTP viewer. No directory serving or control API."""

from __future__ import annotations

import http.client
import os
import re
import secrets
import socket
import stat
import subprocess
import sys
import time
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .common import SwarmError, digest, dumps, require, safe

WEB = Path(__file__).resolve().parent / "web"
FILES = {
    "": ("index.html", "text/html"),
    "tree.css": ("tree.css", "text/css"),
    "tree.js": ("tree.js", "text/javascript"),
    "app.js": ("app.js", "text/javascript"),
    "style.css": ("style.css", "text/css"),
}
ADDRESS = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})(/[a-zA-Z0-9_-]{32}/)")
LOG_HEADER = b"SWARM_IT board log\n"


class _LoopbackServer(ThreadingHTTPServer):
    """One viewer per listening port, including on Windows."""

    allow_reuse_address = False
    allow_reuse_port = False

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _path(directory, name):
    """Never read through, append to or replace links, devices or directories."""
    parent = directory.lstat()
    require(
        stat.S_ISDIR(parent.st_mode)
        and not getattr(parent, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        "Invalid board directory",
    )
    path = safe(directory, name)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, f"Invalid board file {name}")
    return path


@contextmanager
def _append(directory, name):
    path = _path(directory, name)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "a+b") as f:
        info = os.fstat(f.fileno())
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and os.path.samestat(info, _path(directory, name).lstat()),
            "The board file was replaced",
        )
        yield f


@contextmanager
def _lock(directory, name, wait):
    """Keep the inode stable. Closing the fd releases the lock, even after a crash."""
    with _append(directory, name) as f:
        require(os.fstat(f.fileno()).st_size == 0, f"Check the existing file {name} first")
        deadline = time.monotonic() + wait
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise SwarmError("The board is already running or changing state") from exc
                time.sleep(0.05)
        yield


def _scope(directory, prefix):
    """Correlate this viewer launch with its local run directory, even after a project copy."""
    return digest(prefix + os.path.normcase(str(directory.resolve(strict=True))))


def make_server(snapshot, port=0, *, directory=None):
    token = secrets.token_urlsafe(24)
    prefix = "/" + token + "/"
    scope = _scope(directory, prefix) if directory is not None else None
    resources = {k: (_path(WEB, name).read_bytes(), kind) for k, (name, kind) in FILES.items()}

    class Requests(BaseHTTPRequestHandler):
        server_version = "SWARM_IT"
        sys_version = ""
        timeout = 4

        def log_message(self, *args):
            pass  # URL is a local viewing capability.

        def reply(self, code, data=b"", mime="text/plain", *, run=None):
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'self'; script-src 'self'; "
                "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            )
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Frame-Options", "DENY")
            if scope and isinstance(run, str):
                self.send_header("X-Swarm-Run", digest(dumps([scope, run])))
            self.end_headers()
            if self.command != "HEAD":
                try:
                    self.wfile.write(data)
                except (ConnectionError, TimeoutError):
                    pass

        def do_GET(self):
            host = f"127.0.0.1:{self.server.server_port}"
            origin = self.headers.get_all("Origin")
            site = self.headers.get("Sec-Fetch-Site")
            opening = self.path == prefix and self.headers.get("Sec-Fetch-Mode") == "navigate"
            if (
                self.headers.get_all("Host") != [host]
                or origin not in (None, ["http://" + host])
                or (site not in (None, "none", "same-origin") and not opening)
                or not self.path.startswith(prefix)
            ):
                return self.reply(404)
            route = self.path[len(prefix) :]
            if route in resources:
                return self.reply(200, *resources[route])
            if route == "state":
                try:
                    current = snapshot()
                    data = dumps(current).encode("utf-8")
                    run = current.get("id")
                except Exception:
                    return self.reply(503)
                return self.reply(200, data, "application/json", run=run)
            return self.reply(404)

        do_HEAD = do_GET

    require(type(port) is int and 0 <= port <= 65535, "Invalid port")
    httpd = _LoopbackServer(("127.0.0.1", port), Requests)
    httpd.url = f"http://127.0.0.1:{httpd.server_port}{prefix}"
    return httpd


def _marker(directory):
    path = _path(directory, "board.url")
    try:
        with path.open("rb") as f:
            value = f.read(100)
    except FileNotFoundError:
        return None
    url = value.rstrip(b"\r\n").decode("ascii", errors="replace")
    match = ADDRESS.fullmatch(url)
    require(
        len(value) < 100 and match and int(match[1]) <= 65535,
        "The contents of board.url are invalid. The original file is intact. Check it manually",
    )
    return url


def same_viewer(directory, url):
    """Recheck a completed probe without taking a lock or making another request."""
    try:
        return bool(url) and _marker(directory) == url
    except (OSError, ValueError):
        return False


def live_url(directory, name):
    try:
        url = _marker(directory)
        if not url:
            return None
        match = ADDRESS.fullmatch(url)
        client = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=2)
        try:
            # HEAD runs the same snapshot and serialization path without
            # copying or truncating a potentially large history on the wire.
            client.request("HEAD", match[2] + "state")
            resp = client.getresponse()
            if (
                resp.status == 200
                and resp.getheader("Server", "").strip() == "SWARM_IT"
                and resp.headers.get_content_type() == "application/json"
                and resp.getheader("X-Swarm-Run") == digest(dumps([_scope(directory, match[2]), name]))
                and same_viewer(directory, url)
            ):
                return url
        finally:
            client.close()
    except (OSError, ValueError, http.client.HTTPException, AttributeError):
        return None
    return None


def _remove_marker(directory, expected, *, archive=False):
    """A concurrent Windows reader may briefly deny delete sharing on board.url."""
    backup = _path(directory, "board.stale-" + secrets.token_hex(12))
    require(not backup.exists(), "A board backup already exists")
    for delay in (0.01, 0.02, 0.05, 0.1, 0.2, None):
        try:
            value = _marker(directory)
            if value is None:
                return
            require(value == expected, "The board URL changed. The new URL is intact")
            path = _path(directory, "board.url")
            if archive:
                path.rename(backup)
            else:
                path.unlink(missing_ok=True)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def serve(directory, name, snapshot, port=0, *, guard=nullcontext):
    # The lifetime lock also protects a healthy server during transient snapshot failures.
    with _lock(directory, "board.lock", 0):
        path = _path(directory, "board.url")
        require(not live_url(directory, name), "The board is already running")
        with make_server(snapshot, port, directory=directory) as httpd:
            with guard():
                if existing := _marker(directory):
                    _remove_marker(directory, existing, archive=True)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(httpd.url.encode("ascii"))
            try:
                print(httpd.url, flush=True)
                httpd.timeout = 0.4
                while _marker(directory) == httpd.url:
                    httpd.handle_request()
            except KeyboardInterrupt:
                pass
            finally:
                if _marker(directory) == httpd.url:
                    _remove_marker(directory, httpd.url)


def command(store, name, action, port, snapshot, *, guard=nullcontext, expect=None):
    store.read(name)
    directory = store.directory(name)
    if action == "serve":
        return serve(directory, name, snapshot, port, guard=guard)
    if action not in ("start", "stop"):
        url = live_url(directory, name)
        require(url, "The board is not running")
        return {"url": url}
    # Serialize launch/stop commands separately from the child server's lifetime lock.
    with _lock(directory, "board.command.lock", 8):
        if action == "stop":
            # A HEAD reads the ledger. Do it before the controller's write guard.
            existing = _marker(directory)
            live = existing and live_url(directory, name) == existing
            with guard():
                if existing:
                    _remove_marker(directory, existing, archive=not live)
                else:
                    require(not _marker(directory), "The board URL changed. The new URL is intact")
            with _lock(directory, "board.lock", 5):
                return {"stopped": True}
        url = live_url(directory, name)
        if url:
            with guard():
                require(same_viewer(directory, url), "The board URL changed. Check it again")
                return {"url": url}
        _marker(directory)  # fail closed on an unrelated file before spawning
        return _start(store, directory, name, port, expect)


def _start(store, directory, name, port, expect=None):
    args = [
        sys.executable,
        "-I",
        "-B",
        "-S",
        "-X",
        "utf8",
        str(Path(__file__).resolve().parents[1] / "swarm.py"),
        "--root",
        str(store.root),
        "--run",
        name,
        *(["--expect", str(expect)] if expect is not None else []),
        "board",
        "serve",
        "--port",
        str(port),
    ]
    opts = {}
    if os.name == "nt":
        opts["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        opts["start_new_session"] = True
    with _append(directory, "board.log") as log:
        log.seek(0)
        first = log.read(len(LOG_HEADER))
        require(
            not first or first == LOG_HEADER,
            "The existing board.log lacks the board log header. Check the file before proceeding",
        )
        if not first:
            log.write(LOG_HEADER)
            log.flush()
        proc = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log, **opts
        )
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        time.sleep(0.05)
        url = live_url(directory, name)
        if url:
            return {"url": url}
        if proc.poll() is not None:
            break
    raise SwarmError(
        "The background board is not ready. Check board.log in the run directory or use board serve"
    )
