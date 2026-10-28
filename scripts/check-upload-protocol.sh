#!/usr/bin/env bash
# =============================================================================
# check-upload-protocol.sh —— 上传协议一致性门禁（公开规范 ↔ 客户端 payload）
#
# ## 它管什么
# ------------
# `ro-cli upload` 发给云端 dispatch 的 `plan.sdks[]`，每个字段的 **JSON 类型**
# 必须与公开协议 `spec/upload-protocol.md` 声明的类型**逐字段一致**。
#
# 翻译成人话：**协议说了要整数，客户端就得发整数。**
#
# ## 为什么需要它
# --------------
# 历史上客户端把计划二进制里的 `bool`（静态段里它是一个 bit）**直接透传**成
# JSON 布尔 `true`，而服务端按 `i32` 反序列化 ——
#
#     invalid type: boolean `true`, expected i32
#
# 后果是**整条 upload 链路完全不可用**：每一次发布计划都被 400 拒掉。
#
# 而客户端与服务端**各自的单测都是绿的** ——
# 各自自洽不等于彼此一致，只有锚在**同一份公开规范**上的机械核对才抓得住。
#
# ## 它与闭源仓那道门禁的关系
# --------------------------
#   · 本门禁（公开仓）：**规范 ≡ 客户端 payload**
#   · 闭源仓的 `upload_protocol_test.rs`：**规范 ≡ 服务端反序列化**
#
# 两道都锚在同一份公开规范上，合起来给出「客户端 ≡ 服务端」。
# 闭源仓只**只读**引用公开仓的规范文件（ADR-010 第 ⑧ 条允许的形态）。
#
# ⚠️ 注意：本文件**不得**出现私有仓的字面名 —— 断言 ③ 会把 `.sh` 里的
# 命中当成**硬失败**，而注释也算命中（这是踩过的坑）。所以这里只说「闭源仓」。
#
# ## 它**验不了**什么
# ------------------
# 真正的 HTTP 往返（TLS、鉴权、幂等、服务端落库）要由端到端测试与真实环境闭合。
# 本门禁只保证**线上格式**这一层 —— 也就是最容易悄悄错掉、
# 而且错了就整条链路不可用的那一层。
#
# 退出码：0 = 通过；1 = 失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
PY="$(ro_need_python)"

SPEC="$ROOT/spec/upload-protocol.md"
if [ ! -f "$SPEC" ]; then
    ro_fail "找不到上传协议规范：spec/upload-protocol.md"
    exit 1
fi

if ! "$PY" "$ROOT/tools/check_upload_protocol.py" --root "$ROOT"; then
    ro_fail "上传协议与客户端实际发出的 payload 不一致"
    exit 1
fi

ro_pass "上传协议门禁通过"

exit 0
