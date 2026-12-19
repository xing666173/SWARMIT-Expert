"""计费入口。仅将当前候选送往同组本机裁判，不发送路径。"""

import hashlib
import json
import sys
from http.client import HTTPConnection
from pathlib import Path


def submit(candidate, *args):
    digest, stage = (None, *args) if len(args) == 1 else args
    if stage not in {"explore", "final"}:
        raise ValueError("阶段应为 explore 或 final")
    config = json.loads(Path(__file__).with_name("endpoint.json").read_text(encoding="utf8"))
    path = Path(candidate)
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 131072:
        raise ValueError("仅接受 128 KiB 以内的常规 CSV")
    data = path.read_bytes()
    if digest is not None and hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("文件摘要不一致")
    conn = HTTPConnection("127.0.0.1", int(config["port"]), timeout=10)
    try:
        conn.request("POST", "/" + stage, data, {"X-Bench": config["ticket"]})
        response = conn.getresponse()
        result = json.loads(response.read(4096))
        print(json.dumps(result, ensure_ascii=False))
        return int(response.status != 200)
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        status = submit(*sys.argv[1:])
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        status = 1
    sys.exit(status)
