#!/usr/bin/env python3
# =============================================================================
# mock Release 服务器 —— 给在线安装器做**本机端到端验证**。
#
# ## 它是什么
# ------------
# 一个最小的 HTTP 服务器，把 GitHub Release 的**路径形状**原样模拟出来：
#
#   GET /<repo>/releases/latest                      → 302 到 /<repo>/releases/tag/<tag>
#   GET /<repo>/releases/latest/download/<asset>     → 返回资产文件
#   GET /<repo>/releases/tag/<tag>                   → 200
#
# 目录里的资产是**现造的假货**：一个 tar.gz，里面装着一个只会打印版本号的
# 假 ro-cli。假货清单（SHA256SUMS）由本脚本按**真实算法**算出来 ——
# 所以校验链是真的在跑，不是被 mock 掉了。
#
# ## 为什么需要它
# ----------------
# 在线安装是本项目**第一个真正依赖外部世界**的功能。此前所有交付都能在本机
# 闭合，而「能不能真的从网上装上」在远端与第一次 tag 之前**永远无法验证**。
#
# 这个 mock 把「外部世界」缩到本机：URL 拼接、版本解析、SHA-256 校验、
# 解压、原子安装、幂等 —— 这些**逻辑**都能被真实地跑一遍。
#
# 它**验证不了**的：真实的 TLS、真实的 GitHub 行为、真实产物的字节。
# 那些只能由 CI 与真实发布闭合。
#
# 用法：
#     python tools/mock_release_server.py --repo-root . --port 0 --port-file /tmp/port
#     # 就绪后端口写进 --port-file；进程常驻直到被终止。
# =============================================================================
from __future__ import annotations

import argparse
import hashlib
import http.server
import io
import json
import os
import shutil
import sys
import tarfile
import threading
import time

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass


# 假 ro-cli：一个只认 --version 的 shell 脚本。
FAKE_BINARY = """#!/bin/sh
# 这是 mock 出来的假 ro-cli —— 只为验证安装链路，不做任何真事。
case "$1" in
    --version) echo "ro-cli 0.1.0"; exit 0 ;;
    *) echo "fake ro-cli: $*"; exit 0 ;;
esac
"""

FAKE_VERSION = "0.1.0"


def build_fake_archive(target: str, member_name: str) -> bytes:
    """造一个 tar.gz，里面是假 ro-cli。

    `member_name` 就是归档内的文件名 —— 对 Windows 是 `ro-cli.exe`。
    """
    buf = io.BytesIO()
    # mtime 固定：同样的输入必须产出同样的字节，否则测试会不稳定。
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tar:
        info = tarfile.TarInfo(name=member_name)
        payload = FAKE_BINARY.encode("utf-8")
        info.size = len(payload)
        info.mode = 0o755
        info.mtime = 0
        tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prepare_assets(plan: dict, out_dir: str) -> dict[str, str]:
    """按 `release-targets.json` 造出全部 CLI 产物 + SHA256SUMS。

    返回 {资产名: 相对 out_dir 的路径}。
    """
    artifacts = plan.get("artifacts", [])
    cli = [a for a in artifacts if a.get("kind") == "cli"]

    os.makedirs(out_dir, exist_ok=True)
    mapping: dict[str, str] = {}
    sums: list[str] = []

    for art in cli:
        archive_name = art["archive"]
        member = art["binary"]
        data = build_fake_archive(art["target"], member)
        path = os.path.join(out_dir, archive_name)
        with open(path, "wb") as fh:
            fh.write(data)
        mapping[archive_name] = path
        sums.append(f"{sha256_hex(data)}  {archive_name}")

    shasums_name = plan.get("install", {}).get("shasums_file", "SHA256SUMS")
    sums_path = os.path.join(out_dir, shasums_name)
    with open(sums_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(sums) + "\n")
    mapping[shasums_name] = sums_path
    return mapping


def make_handler(repo: str, tag: str, assets: dict[str, str]):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # 静音：测试输出要干净
            pass

        def _send(self, code: int, body: bytes = b"", headers: dict | None = None):
            self.send_response(code)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            latest = f"/{repo}/releases/latest"
            tag_url = f"/{repo}/releases/tag/{tag}"

            if path == latest:
                self._send(302, b"", {"Location": tag_url})
                return
            if path == tag_url:
                self._send(200, f"release {tag}".encode("utf-8"))
                return
            if path.startswith(latest + "/download/"):
                name = path[len(latest + "/download/"):]
                target = assets.get(name)
                if target is None or not os.path.isfile(target):
                    self._send(404, b"not found")
                    return
                with open(target, "rb") as fh:
                    self._send(200, fh.read())
                return
            self._send(404, b"not found")

    return Handler


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="mock Release 服务器")
    ap.add_argument("--repo-root", required=True, help="仓库根（读 release-targets.json）")
    ap.add_argument("--port", type=int, default=0, help="监听端口（0 = 随机）")
    ap.add_argument("--port-file", help="就绪后把实际端口写进这个文件")
    ap.add_argument("--asset-dir", help="资产目录（默认在临时目录里现造）")
    ap.add_argument("--repo", help="仓库名（默认取 release-targets.json 的 install.repo）")
    ap.add_argument("--tag", default="v0.1.0", help="Release tag")
    args = ap.parse_args(argv)

    repo_root = os.path.abspath(args.repo_root)
    with open(os.path.join(repo_root, "release-targets.json"), "r", encoding="utf-8") as fh:
        plan = json.load(fh)

    repo = args.repo or plan.get("install", {}).get("repo", "ro-runtime/ro")

    if args.asset_dir:
        asset_dir = os.path.abspath(args.asset_dir)
        os.makedirs(asset_dir, exist_ok=True)
    else:
        asset_dir = os.path.join(
            os.environ.get("TEMP", "/tmp"), "ro-mock-release-assets"
        )
        shutil.rmtree(asset_dir, ignore_errors=True)
        os.makedirs(asset_dir, exist_ok=True)

    assets = prepare_assets(plan, asset_dir)
    print(f"[mock] 仓库 {repo}，tag {args.tag}，资产 {len(assets)} 个 → {asset_dir}")

    handler = make_handler(repo, args.tag, assets)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    actual_port = httpd.server_address[1]
    if args.port_file:
        tmp = args.port_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(str(actual_port))
        os.replace(tmp, args.port_file)
    print(f"[mock] 监听 http://127.0.0.1:{actual_port}", flush=True)

    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
