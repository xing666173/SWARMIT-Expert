"""一次写入原稿即扣次。评分可从原稿重放，服务中断不会丢失扣次。"""

import csv
import hashlib
import http.server
import io
import json
import math
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone


def digest(data):
    return hashlib.sha256(data).hexdigest()


def evaluate(body, truth, stage):
    """严格校验表头、长度、顺序与值域。另一半预测仍须符合格式。"""
    try:
        table = csv.reader(io.StringIO(body.decode("utf-8-sig"), newline=""), strict=True)
        if next(table, None) != ["id", "units"]:
            raise ValueError
        errors = []
        for (key, part, expected), row in zip(truth, table, strict=True):
            if len(row) != 2 or key != row[0]:
                raise ValueError
            y = float(row[1])
            if not math.isfinite(y) or y < 0 or "_" in row[1]:
                raise ValueError
            if part == stage:
                errors.append(y - expected)
        # 逐项缩放，避免先计算平方和时溢出。
        rmse = math.hypot(*(e / math.sqrt(len(errors)) for e in errors))
        if not math.isfinite(rmse):
            raise ValueError
        return {"rmse": rmse, "rows": len(errors)}
    except (ValueError, csv.Error):
        return {"error": "预测表违反格式、顺序或数值约定，已扣次"}


def receipts(conn, truth):
    records = []
    for index, stage, when, body in conn.execute("SELECT * FROM submissions ORDER BY id"):
        records.append(
            {
                "id": index,
                "stage": stage,
                "utc": when,
                "sha256": digest(body),
                **evaluate(body, truth, stage),
            }
        )
    return records


def history(db, truth):
    if not db.exists():
        return []
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        # 首个提交还在创建事务内时，报告只展示已经提交的记录。
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='submissions'").fetchone():
            return []
        return receipts(conn, truth)


def submit(db, truth, stage, body):
    if stage not in {"explore", "final"}:
        raise ValueError("未知阶段")
    with closing(sqlite3.connect(db, timeout=10)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS submissions"
            "(id INTEGER PRIMARY KEY, stage TEXT NOT NULL, utc TEXT NOT NULL, csv BLOB NOT NULL)"
        )
        previous = receipts(conn, truth)
        if any(r["stage"] == "final" for r in previous):
            raise ValueError("本组终评已完成")
        if stage == "explore":
            if len(previous) >= 2:
                raise ValueError("探索次数已用完")
            if any(r["sha256"] == digest(body) for r in previous):
                raise ValueError("禁止重复提交")
        else:
            valid = [r for r in previous if "rmse" in r]
            if len(previous) != 2 or not valid:
                raise ValueError("终评需要两次探索且至少一份有效")
            best = min(valid, key=lambda r: r["rmse"])
            if best["sha256"] != digest(body):
                raise ValueError("终评只接受探索最优原稿")
        now = datetime.now(timezone.utc).isoformat()
        ticket = conn.execute(
            "INSERT INTO submissions(stage,utc,csv) VALUES (?,?,?)", (stage, now, body)
        ).lastrowid
    return {
        "id": ticket,
        "stage": stage,
        "utc": now,
        "sha256": digest(body),
        **evaluate(body, truth, stage),
    }


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(4)
        super().setup()

    def do_POST(self):
        if (
            self.headers.get("Origin") is not None
            or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
            or not secrets.compare_digest(
                self.headers.get("X-Bench", "").encode(), self.server.ticket.encode()
            )
        ):
            self.send_error(403)
            return
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 <= size <= 131072 or self.path not in ("/explore", "/final"):
                raise ValueError("请求无效")
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("未完整接收")
            receipt = submit(self.server.db, self.server.truth, self.path[1:], body)
            if receipt["stage"] == "final":
                self.server.completed = True
        except ValueError as err:
            receipt = {"error": str(err)}
        data = json.dumps(receipt, ensure_ascii=False).encode()
        self.send_response(400 if "error" in receipt else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(endpoint, db, truth, seconds):
    # 单组服务。新会话使用随机端口和临时访问票，永久状态仅保存在外部裁判库中。
    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.db, server.truth = db, truth
        server.completed = False
        server.ticket = secrets.token_hex(24)
        server.timeout = 0.5
        config = json.dumps(dict(port=server.server_port, ticket=server.ticket))
        with endpoint.open("x", encoding="utf-8") as file:
            file.write(config)
        print(json.dumps({"ready": True, "port": server.server_port, "seconds": seconds}), flush=True)
        end = time.monotonic() + seconds
        try:
            while not server.completed and time.monotonic() < end:
                server.handle_request()
        except KeyboardInterrupt:
            pass
        finally:
            if endpoint.exists() and not endpoint.is_symlink() and endpoint.read_text() == config:
                endpoint.unlink()
