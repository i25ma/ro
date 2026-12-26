#!/usr/bin/env python3
"""T4.5 用的**宿主机侧**策略服务端（零第三方依赖，只用标准库）。

它做什么
--------
按 `RoGovern.RemotePolicyCodec` 的**线格式**吐一份策略给设备端轮询：

```json
{
  "protocol_version": 1,
  "plan_id": "<本地 plan.bin 的 plan_id>",
  "static_hash": "<本地 plan.bin 的静态段 sha256>",
  "kill_switch": false,
  "overrides": []
}
```

**为什么需要它**：`RemotePolicyClient` 的 fetcher 拿到的必须**就是**这份 JSON ——
`plan_id` 与 `static_hash` 要和设备本地那份 plan.bin 完全一致，否则客户端**整份拒绝**
（`RemotePolicyClient.swift`：plan_id 不匹配 / static_hash 不匹配 → 拒绝）。
所以这个服务端**必须**读同一份 plan.bin 来算这两个值，不能手写。

**它不是什么**：不是 dispatch（`rocloud-dispatch` 吐的是**控制面**的 plan 文档，
与设备侧的策略协议不是一回事）；这里是给真机验收用的最小实现。

用法
----
```bash
# 起服务（默认 8099 端口，绑 0.0.0.0，手机能访问）
python3 harness/ios/policy_server.py --plan harness/ios/HostApp/Resources/plan.bin

# 手机上的宿主 App 指过来（用 Mac 的局域网 IP）
export RO_POLICY_URL="http://<mac-ip>:8099/policy"

# 验收时翻转 kill-switch（设备端 ≤60s 内应当看到「不再初始化任何 SDK」）
curl -X POST http://127.0.0.1:8099/admin/kill-switch -d '{"on": true}'
```

接口
----
- `GET  /policy`            → 当前策略（设备端轮询这个）
- `GET  /admin/state`       → 当前状态（便于脚本轮询）
- `POST /admin/kill-switch` → 体 `{"on": true|false}`，翻转急停
"""

import argparse
import json
import os
import socket
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# plan.bin 头部的字段偏移（与 `PlanLoader.swift` / `PlanLoader.kt` 一致：
# plan_id = 28..<44，static_hash = 44..<76）。
PLAN_ID_OFFSET = 28
PLAN_ID_LENGTH = 16
STATIC_HASH_OFFSET = 44
STATIC_HASH_LENGTH = 32

# `RemotePolicyCodec` 认的协议版本（认不出来就整份拒绝）。
PROTOCOL_VERSION = 1


def read_plan_identity(plan_path: str) -> tuple:
    """从 plan.bin 读出 plan_id 与 static_hash（**小写十六进制、无破折号**）。

    形态与 Kotlin 侧 `PlanLoader.readHex(bytes, 28, 16)` 一致 —— 两端必须同形，
    否则 `RemotePolicyClient` 的字符串比较会失败。
    """
    with open(plan_path, "rb") as handle:
        data = handle.read()
    needed = STATIC_HASH_OFFSET + STATIC_HASH_LENGTH
    if len(data) < needed:
        raise SystemExit(f"plan.bin 太小（{len(data)} < {needed} 字节）：{plan_path}")
    plan_id = data[PLAN_ID_OFFSET:PLAN_ID_OFFSET + PLAN_ID_LENGTH].hex()
    static_hash = data[STATIC_HASH_OFFSET:STATIC_HASH_OFFSET + STATIC_HASH_LENGTH].hex()
    return plan_id, static_hash


def lan_ip() -> str:
    """本机在局域网里的 IP（手机要能访问得到）。

    ⚠️ **不能用「连一下 10.255.255.255 再看本地地址」那招**：开了代理 / TUN 的机器上，
    那个连接会走代理，拿到的是**代理的虚拟地址**（本机实测拿到 `198.18.0.1`），
    手机按它去连会连不上。这里用 macOS 的 `ipconfig getifaddr` 取**真实网卡地址**。
    """
    for interface in ("en0", "en1", "en2"):
        try:
            proc = subprocess.run(["ipconfig", "getifaddr", interface],
                                  capture_output=True, text=True)
            address = proc.stdout.strip()
            if proc.returncode == 0 and address:
                return address
        except OSError:
            break
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


class PolicyState:
    """服务端状态（急停开关）。"""

    def __init__(self, plan_id: str, static_hash: str, kill_switch: bool) -> None:
        self.plan_id = plan_id
        self.static_hash = static_hash
        self.kill_switch = kill_switch

    def policy(self) -> dict:
        # ⚠️ **顶层键只能有这五个** —— `RemotePolicyCodec.allowedTopKeys` 是白名单，
        # 多一个键就**整份拒绝**（半份策略比没有策略更危险）。
        return {
            "protocol_version": PROTOCOL_VERSION,
            "plan_id": self.plan_id,
            "static_hash": self.static_hash,
            "kill_switch": self.kill_switch,
            "overrides": [],
        }


class Handler(BaseHTTPRequestHandler):
    state: PolicyState = None  # 由 main 注入

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 的约定
        path = self.path.split("?")[0]
        if path == "/policy":
            self._send(200, self.state.policy())
        elif path == "/admin/state":
            self._send(200, {"kill_switch": self.state.kill_switch,
                             "plan_id": self.state.plan_id,
                             "static_hash": self.state.static_hash})
        elif path == "/healthz":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": f"未知路径 {path}"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._send(400, {"error": "体不是合法 JSON"})
            return
        if path == "/admin/kill-switch":
            self.state.kill_switch = bool(body.get("on", False))
            self._send(200, {"kill_switch": self.state.kill_switch})
        else:
            self._send(404, {"error": f"未知路径 {path}"})

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("[policy-server] " + (fmt % args) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="T4.5 用的策略服务端（宿主机侧）")
    parser.add_argument("--plan", required=True, help="plan.bin 路径（要和设备端同一份）")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0，手机能访问）")
    parser.add_argument("--port", type=int, default=8099, help="监听端口（默认 8099）")
    parser.add_argument("--kill-switch", action="store_true",
                        help="启动时就把急停打开（验收「下发即生效」时用）")
    args = parser.parse_args()

    plan_id, static_hash = read_plan_identity(args.plan)
    Handler.state = PolicyState(plan_id, static_hash, args.kill_switch)

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[policy-server] plan_id={plan_id}")
    print(f"[policy-server] static_hash={static_hash}")
    print(f"[policy-server] 监听 http://{args.host}:{args.port}/policy")
    print(f"[policy-server] 手机上用：export RO_POLICY_URL=\"http://{lan_ip()}:{args.port}/policy\"")
    print(f"[policy-server] 翻转急停：curl -X POST http://127.0.0.1:{args.port}/admin/kill-switch -d '{{\"on\": true}}'")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[policy-server] 已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
