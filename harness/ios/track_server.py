#!/usr/bin/env python3
"""T2.5 用的**宿主机侧**追踪请求计数服务端（零第三方依赖，只用标准库）。

它是什么
--------
一个只做两件事的小 HTTP 服务：

1. 收到请求 → **记一条**（时间 / 方法 / 路径）到日志文件；
2. 回应 `200` + 一个极小的 JSON 体。

**为什么它就是「抓包那一半」的证据**
--------------------------------------
T2.5 的判据是「未同意时追踪类 SDK 零请求」。桩适配器在初始化时把请求发到
`RO_TRACK_URL` —— 那个地址**就是**本服务。于是：

* **未同意** → 服务端一条请求都没收到 → 「零请求」有了**外部旁观者**的证据；
* **同意后** → 服务端**确实**收到请求 → 证明「没收到」不是因为**根本没接上**
  （否则「零请求」就是空转：抓包没工作也会得到同样的结论）。

⚠️ **为什么不用 mitmproxy / Charles**
--------------------------------------
台账里写的是「mitmproxy / Charles 抓包」，但那套要**装工具 + 配系统代理**，
而且代理会**改写流量**（HTTPS 解密证书、请求头）→ 看到的未必是端上真的发的东西。
本服务是**接收端自己**：它数的是「真的有一个请求打到这里」。
对「零请求」这个判据来说，**接收端的计数比旁路抓包更直接**。
（真机上换成 mitmproxy/Charles 抓真实 SDK 的流量，那一半仍要补。）

接口
----
- `GET  /track`（或任何路径）→ 记一条请求，回应 `200 {"ok": true}`
- `GET  /__count`              → 当前累计请求数（**不**计入自身）
- `POST /__reset`              → 计数清零（用于分阶段取证）
- `GET  /healthz`              → 存活探针（**不**计入计数）

用法
----
```bash
python3 harness/ios/track_server.py --port 8100 --log /tmp/track.jsonl
# 设备 / 模拟器上的宿主 App 指过来：
export RO_TRACK_URL="http://127.0.0.1:8100/track"
```
"""

import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 这些路径是**控制面**，不计入「追踪请求」的数量。
CONTROL_PATHS = {"/__count", "/__reset", "/healthz"}


class Counter:
    """线程安全的计数 + 日志。"""

    def __init__(self, log_path: str | None) -> None:
        self.lock = threading.Lock()
        self.count = 0
        self.log_path = log_path
        self.log_lock = threading.Lock()

    def record(self, method: str, path: str) -> None:
        with self.lock:
            self.count += 1
            index = self.count
        line = json.dumps(
            {
                "index": index,
                "t": round(time.time(), 3),
                "method": method,
                "path": path,
            },
            ensure_ascii=False,
        )
        sys.stderr.write(f"[track-server] #{index} {method} {path}\n")
        sys.stderr.flush()
        if self.log_path:
            with self.log_lock:
                try:
                    with open(self.log_path, "a", encoding="utf-8") as handle:
                        handle.write(line + "\n")
                except OSError as exc:  # pragma: no cover - 落盘失败不该让服务崩
                    sys.stderr.write(f"[track-server] 日志写不进去：{exc}\n")

    def reset(self) -> None:
        with self.lock:
            self.count = 0


class Handler(BaseHTTPRequestHandler):
    counter: Counter = None  # 由 main 注入

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self, method: str) -> None:
        path = self.path.split("?")[0]
        if path == "/__count":
            with self.counter.lock:
                current = self.counter.count
            self._send(200, {"count": current})
            return
        if path == "/__reset" and method == "POST":
            self.counter.reset()
            self._send(200, {"count": 0})
            return
        if path == "/healthz":
            self._send(200, {"ok": True})
            return
        # 其它一切路径都算「追踪请求」
        if path not in CONTROL_PATHS:
            self.counter.record(method, path)
        self._send(200, {"ok": True})

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 的约定
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self._handle("POST")

    def log_message(self, fmt: str, *args) -> None:
        # 默认实现会把每条请求打到 stderr —— 这里已经自己记了，不再重复。
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="T2.5 用的追踪请求计数服务端（宿主机侧）")
    parser.add_argument("--port", type=int, default=8100, help="监听端口（默认 8100）")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0，真机够得着）")
    parser.add_argument("--log", default=None, help="请求日志（JSONL，一行一个请求）")
    args = parser.parse_args()

    if args.log:
        directory = os.path.dirname(os.path.abspath(args.log))
        if directory:
            os.makedirs(directory, exist_ok=True)

    Handler.counter = Counter(args.log)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[track-server] 监听 http://{args.host}:{args.port}/track")
    print(f"[track-server] 计数查询：GET /__count · 清零：POST /__reset")
    if args.log:
        print(f"[track-server] 日志：{args.log}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[track-server] 已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
