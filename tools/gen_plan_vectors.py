#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`plan.bin` 字节布局的**参考实现** + 冻结向量的生成器。

这是 `spec/plan-layout.md` 的**可执行孪生体**：规范说「照着它写出编解码器」，
本文件就把「照着它写」这件事做掉 —— 用 Python 写出**编码器**，
把字节与**期望的逻辑计划**一起冻进 `golden/plan/vectors.json`。

端上的解码器（TypeScript / Kotlin / Swift 各自一份）必须**逐条复现**这份期望值。
于是形成一条链：

    规范（spec/plan-layout.md）
        ↓  本文件（Python 编码器，可执行）
    golden/plan/vectors.json（字节 + 期望的逻辑计划）
        ↓  各端解码器（独立实现）
    TS / Kotlin / Swift 的解码器必须复现

**为什么要有这一层**：三端各写各的解码器、各自测试全绿，
却可能**解出不同的计划** —— 而计划决定了「初始化谁、什么时候初始化」，
解错的后果是「一部分 SDK 被编排、另一部分被漏掉，而客户完全看不出发生了什么」
（这正是 `spec/plan-layout.md` §2.1「整份拒绝、绝不部分加载」要防的事）。

⚠️ **本文件是「编码器」，不是「解码器」** ——
   它**不**实现解码逻辑（那会变成自己验自己）。
   期望值是**喂给编码器的那个逻辑计划**本身，
   所以「解码器能不能还原它」才是真正的跨实现检查。

用法
----
    python tools/gen_plan_vectors.py [--check]

`--check` 重新生成并与仓里的文件**逐字段比对** —— 手改了向量文件就会报红。

约束：仅使用 Python 3 标准库。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VECTORS = os.path.join(ROOT, "golden", "plan", "vectors.json")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass


# ---------------------------------------------------------------------------
# 常量（与 spec/plan-layout.md 逐项对应）
# ---------------------------------------------------------------------------

MAGIC = b"ROPL"
FORMAT_VERSION = 1
CORE_ABI_VERSION = 3
HEADER_SIZE = 96
STATIC_HEADER_SIZE = 40
ENTRY_SIZE = 44
OVERRIDE_SIZE = 24
MAX_ENTRIES = 32
MAX_SDK_ID = 31
MAX_ADAPTER_ID = 31

# `priority` 的取值上限（真源：`spec/orchestrator.schema.json` 的 `priority.maximum`）。
#
# ⚠️ **这条一直写在 `spec/plan-layout.md` §3.2 里、构建端一直按它校验** ——
#    只是三端解码器都漏判了 → 端上会把一个「规范明说非法」的字节照常加载。
#    本轮补上 = **补既有规范**，不是改合同。
PRIORITY_MAX = 999

# 毫秒类字段的取值上限（真源：schema 里那四处 ms 字段的 `maximum`）。
#
# ⚠️ **为什么是 2^31-1 而不是「一个业务上界」**：
#    物理字段是 u32，而 Kotlin 端用**有符号 Int** 承载它（TS 是 number、Swift 是 UInt32）
#    → u32 ≥ 2^31 时 **Kotlin 读成负数、另两端读成正数** = **跨端数值差**。
#    2^31-1 恰好是「有符号 32 位能承载的最大值」→ 负数消失，且边界值本身仍合法。
#    「超时最多 5 分钟」是**业务选择**，写进线格式等于替客户做决定 —— 本模块不干这事。
MS_MAX = 2147483647

# `deps_mask` 的取值上限（真源：spec/plan-layout.md §3.3.6）。
#
# ⚠️ **它和毫秒字段是同一个病** —— Kotlin 的 `RoSdkEntry.depsMask` 是**有符号
#    `Int`** → bit31 置位时它读成负数、另两端读成正数；
#    而它落在 **Core 的依赖判定**上（`deps.toLong()` 会符号扩展
#    → 依赖永远不满足 → 那个 SDK 永远不初始化）。
# → 上界取 2^31-1（有符号 32 位能承载的最大值）→ **bit31 必须为 0**。
DEPS_MASK_MAX = 2147483647

# 动态段允许覆盖的字段位（bit0=trigger bit1=priority bit2=enabled bit3=condition_timeout_ms）
FIELD_MASK_ALLOWED = 0b1111

# 拒绝分支的**全集**（下面这张表就是它自己；条数见 `golden/plan/README.md`
# 的**真源块** —— 本文件不复述那个数字，复述 = 多一份真源 = 迟早漂）。
#
# ⚠️ **每一条都必须至少被一条向量覆盖** ——
#    没被覆盖的分支 = **没人验证过它** = 里面可能藏着只有真跑才能发现的缺陷。
#    （这正是本仓反复踩的形状：某条分支从来没跑过。）
#
# 顺序与 Kotlin `PlanLoader.load` / TypeScript `plan.ts` 的**校验顺序**一致 ——
# 顺序很重要：同一条畸形输入可能命中**不同**的分支，
# 而「哪一条先命中」决定了端上给出的拒绝理由。
#
# ⚠️ **2026-11-05 新增 7 条**（取值域那一族）：
#    `consent_timeout_ms_range` / `init_budget_ms_range` / `priority_range` /
#    `timeout_ms_range` / `condition_timeout_ms_range` /
#    `override_priority_range` / `override_condition_timeout_ms_range`。
#    它们的插入位置**按布局的相对顺序**（静态段头 → entry → 动态段），
#    不是按「加进来的时间」—— 顺序是契约（见上）。
#
# ⚠️ **2026-11-05 再加 1 条**（`deps_mask_range`）：
#    它是**取值域那一族的最后一条 entry 级检查**，位置在 `on_condition_timeout`
#    之后（entry slot 9）—— 与 Kotlin / Swift / TypeScript 三端的**校验顺序**一致。
REJECTION_BRANCHES = [
    "too_short",                 # 字节数不足 96
    "magic",                     # magic 不是 "ROPL"
    "format_version",            # 物理格式版本不支持
    "core_abi_version",          # Core 逻辑契约版本不支持
    "static_offset",             # static_offset 不是 96
    "static_len_too_small",      # static_len < 40
    "static_segment_overflow",   # 静态段越界
    "dynamic_offset",            # dynamic_offset != 96 + static_len
    "dynamic_segment_overflow",  # 动态段越界
    "static_hash",               # 静态段 hash 对不上
    "entry_count",               # entry_count > 32
    "static_len_mismatch",       # static_len 与 entry_count 不自洽
    "consent_mode",              # consent_mode 不在枚举里
    "consent_timeout_ms_range",  # consent_timeout_ms 超过毫秒上界（2^31-1）
    "init_budget_ms_range",      # budget_init_ms 超过毫秒上界（2^31-1）
    "sdk_id",                    # sdk_id > 31
    "adapter_id",                # adapter_id > 31
    "priority_range",            # priority 不在 [0,999]
    "trigger",                   # trigger 不在枚举里
    "requires_mask",             # requires_mask 含未知位
    "timeout_ms_range",          # timeout_ms 超过毫秒上界（2^31-1）
    "condition_timeout_ms_range",  # condition_timeout_ms 超过毫秒上界（2^31-1）
    "on_condition_timeout",      # on_condition_timeout 不在枚举里
    "deps_mask_range",           # deps_mask 超过上界（2^31-1 ⇒ bit31 必须为 0）
    "dynamic_too_short",         # dynamic_len > 0 但 < 4
    "dynamic_len_mismatch",      # dynamic_len 与 override_count 不自洽
    "field_mask",                # 动态段试图覆盖静态字段
    "dynamic_unknown_sdk",       # 动态段覆盖了不存在的 sdk_id
    "override_priority_range",   # 动态段覆盖的 priority 不在 [0,999]
    "override_condition_timeout_ms_range",  # 动态段覆盖的 condition_timeout_ms 超过毫秒上界
]


# ---------------------------------------------------------------------------
# 编码器
# ---------------------------------------------------------------------------

def u32(value: int) -> bytes:
    """小端 u32。"""
    return (value & 0xFFFFFFFF).to_bytes(4, "little")


def u16(value: int) -> bytes:
    """小端 u16。"""
    return (value & 0xFFFF).to_bytes(2, "little")


def encode_entry(entry: dict) -> bytes:
    """一条 entry（11 个 u32 = 44 字节）。

    ⚠️ **逻辑 ≠ 物理**（spec/plan-layout.md §5）：
    `requires_consent` + `requires_login` 合并成一个 `requires_mask`；
    `enabled` 位化成 `flags` 的 bit0。

    ⚠️ **`requires_mask` 可以被**显式**给定** ——
    只有这样才造得出「含未知位」的畸形输入
    （按 `requires_consent` / `requires_login` 推导出来的掩码**永远**只有 bit0 / bit1）。
    ⚠️ **这一条是跨端对账抓出来的真缺陷**：
    最初的实现只支持推导 → 「`requires_mask` 含未知位」那条拒绝向量
    实际编码出来的掩码是**合法**的 → 解码器**照常加载** → 向量与实现对不上。
    """
    if "requires_mask" in entry:
        # 显式给定（造畸形输入用）—— 不做任何合法性裁剪。
        requires_mask = int(entry["requires_mask"]) & 0xFFFFFFFF
    else:
        requires_mask = (entry.get("requires_consent", 0) & 1) | \
                        ((entry.get("requires_login", 0) & 1) << 1)
    flags = entry.get("enabled", 1) & 1
    return b"".join([
        u32(entry["sdk_id"]),
        u32(entry.get("adapter_id", 0)),
        u32(entry.get("priority", 100)),
        u32(entry.get("trigger", 1)),
        u32(requires_mask),
        u32(entry.get("on_main_thread", 0)),
        u32(entry.get("timeout_ms", 200)),
        u32(entry.get("condition_timeout_ms", 0)),
        u32(entry.get("on_condition_timeout", 0)),
        u32(entry.get("deps_mask", 0)),
        u32(flags),
    ])


def encode_static(entries, consent_mode, consent_timeout_ms, on_timeout_deny,
                  budget_init_ms, entry_count=None) -> bytes:
    """静态段（10 个 u32 的段头 + entry 数组）。

    ⚠️ **`entry_count` 可以与 `len(entries)` 不同** ——
    只有这样才造得出「`static_len` 与 `entry_count` 不自洽」的畸形输入
    （解码器会拿 `entry_count` 算期望长度，再和 `static_len` 对账）。
    ⚠️ **这一条也是跨端对账抓出来的真缺陷**：
    最初的实现里 `entry_count` 参数**根本没用上**（写进去的永远是 `len(entries)`）
    → 「`entry_count = 33` 越界」那条向量实际编码的是 `entry_count = 1`
    → 解码器**照常加载** → 向量与实现对不上。
    """
    out = [
        u32(len(entries) if entry_count is None else entry_count),
        u32(consent_mode),
        u32(consent_timeout_ms),
        u32(on_timeout_deny),
        u32(0),   # on_deny（恒为 0 = skip）
        u32(0),   # on_revoke（恒为 0 = skip）
        u32(0),   # budget_cold_start_p95_ms
        u32(budget_init_ms),
        u32(0),   # budget_size_kb
        u32(0),   # budget_init_timeout_ms
    ]
    return b"".join(out) + b"".join(encode_entry(e) for e in entries)


def encode_dynamic(overrides, override_count=None) -> bytes:
    """动态段（1 个 u32 的段头 + override 数组）。

    ⚠️ **`override_count` 可以与 `len(overrides)` 不同** ——
    理由与 `encode_static` 的 `entry_count` 同构。
    """
    if not overrides:
        return b""
    out = [u32(len(overrides) if override_count is None else override_count)]
    for o in overrides:
        out.append(u32(o["sdk_id"]))
        out.append(u32(o["field_mask"]))
        out.append(u32(o.get("trigger", 0)))
        out.append(u32(o.get("priority", 0)))
        out.append(u32(o.get("enabled", 1)))
        out.append(u32(o.get("condition_timeout_ms", 0)))
    return b"".join(out)


def encode_plan(entries, overrides=(), consent_mode=0, consent_timeout_ms=800,
                on_timeout_deny=1, budget_init_ms=350,
                format_version=FORMAT_VERSION, core_abi_version=CORE_ABI_VERSION,
                entry_count=None, override_count=None, corrupt_hash=False,
                magic=MAGIC, static_offset_override=None,
                dynamic_offset_override=None,
                static_len_override=None, dynamic_len_override=None,
                plan_id=None) -> bytes:
    """拼出一份 `plan.bin`。

    各个 `*_override` 参数只为**造畸形输入**服务（测试拒绝路径用）。
    """
    static = encode_static(entries, consent_mode, consent_timeout_ms,
                           on_timeout_deny, budget_init_ms,
                           entry_count=entry_count)
    dynamic = encode_dynamic(overrides, override_count=override_count)

    static_len = len(static) if static_len_override is None else static_len_override
    dynamic_len = len(dynamic) if dynamic_len_override is None else dynamic_len_override
    static_offset = (HEADER_SIZE if static_offset_override is None
                     else static_offset_override)
    dynamic_offset = (HEADER_SIZE + static_len if dynamic_offset_override is None
                      else dynamic_offset_override)

    digest = bytearray(hashlib.sha256(static).digest())
    if corrupt_hash:
        digest[0] = (digest[0] + 1) & 0xFF

    header = b"".join([
        magic,
        u16(format_version),
        u16(core_abi_version),
        u32(0),                 # flags
        u32(static_offset),
        u32(static_len),
        u32(dynamic_offset),
        u32(dynamic_len),
        plan_id if plan_id is not None else bytes(16),
        bytes(digest),
        bytes(20),              # reserved
    ])
    return header + static + dynamic


# ---------------------------------------------------------------------------
# 期望值的推导
# ---------------------------------------------------------------------------

def expected_plan(entries, consent_mode=0, consent_timeout_ms=800,
                  on_timeout_deny=1, budget_init_ms=350) -> dict:
    """喂给编码器的那个逻辑计划（**期望的解码结果**）。"""
    return {
        "entry_count": len(entries),
        "consent_mode": consent_mode,
        "consent_timeout_ms": consent_timeout_ms,
        "on_timeout_deny": on_timeout_deny,
        "init_budget_ms": budget_init_ms,
        "entries": [
            {
                "sdk_id": e["sdk_id"],
                "adapter_id": e.get("adapter_id", 0),
                "priority": e.get("priority", 100),
                "trigger": e.get("trigger", 1),
                "requires_consent": e.get("requires_consent", 0) & 1,
                "requires_login": e.get("requires_login", 0) & 1,
                "on_main_thread": e.get("on_main_thread", 0),
                "timeout_ms": e.get("timeout_ms", 200),
                "condition_timeout_ms": e.get("condition_timeout_ms", 0),
                "on_condition_timeout": e.get("on_condition_timeout", 0),
                "deps_mask": e.get("deps_mask", 0),
                "enabled": e.get("enabled", 1) & 1,
            }
            for e in entries
        ],
    }


def apply_overrides(entries, overrides):
    """把动态段覆盖**应用到**逻辑计划上（端上解码器的行为）。"""
    out = []
    for e in entries:
        cur = dict(e)
        for o in overrides:
            if o["sdk_id"] != e["sdk_id"]:
                continue
            mask = o["field_mask"]
            if mask & 0b0001:
                cur["trigger"] = o.get("trigger", cur.get("trigger", 1))
            if mask & 0b0010:
                cur["priority"] = o.get("priority", cur.get("priority", 100))
            if mask & 0b0100:
                cur["enabled"] = o.get("enabled", 1) & 1
            if mask & 0b1000:
                cur["condition_timeout_ms"] = o.get(
                    "condition_timeout_ms", cur.get("condition_timeout_ms", 0))
        out.append(cur)
    return out


def loaded_expectation(entries, overrides=(), **kwargs):
    """「加载成功」的期望值。"""
    final = apply_overrides(entries, overrides)
    static = encode_static(entries, kwargs.get("consent_mode", 0),
                            kwargs.get("consent_timeout_ms", 800),
                            kwargs.get("on_timeout_deny", 1),
                            kwargs.get("budget_init_ms", 350))
    return {
        "kind": "loaded",
        "plan": expected_plan(final, **kwargs),
        "adapter_ids": [e.get("adapter_id", 0) for e in final],
        "plan_id": "00" * 16,
        "static_hash": hashlib.sha256(static).hexdigest(),
    }


def rejected_expectation(keyword: str, branch: str) -> dict:
    """「整份拒绝」的期望值（**关键词**而不是全文 —— 理由文本不是契约）。

    `branch` 是**拒绝分支的 id**（见 `REJECTION_BRANCHES`）——
    有了它，「22 条拒绝分支是不是每一条都被覆盖过」就能被机械断言；
    而且将来 Kotlin / Swift 两端补上自己的解码器向量断言时，
    那是**唯一能把「端上的错误类型」映射回「分支」**的锚点
    （Kotlin 给的是中文理由文本，Swift 给的是 `PlanLoadError` 枚举 —— 文本不是契约）。
    """
    return {"kind": "rejected", "reason_contains": keyword, "branch": branch}


# ---------------------------------------------------------------------------
# 向量清单
# ---------------------------------------------------------------------------
#
# ⚠️ **id 必须按数组位置单调**（p001..pNNN）—— 与 `golden/core/vectors.json`
#    同一套规矩：编号撞了，跨端引用就变得有歧义。

E_BASE = {
    "sdk_id": 0, "adapter_id": 0, "priority": 100, "trigger": 1,
    "requires_consent": 0, "requires_login": 0, "on_main_thread": 0,
    "timeout_ms": 200, "condition_timeout_ms": 0, "on_condition_timeout": 0,
    "deps_mask": 0, "enabled": 1,
}


def entry(sdk_id, **kwargs):
    e = dict(E_BASE)
    e["sdk_id"] = sdk_id
    e.update(kwargs)
    return e


def build_vectors():
    """返回全部向量。"""
    out = []

    # ---- 加载成功 ---------------------------------------------------------
    one = [entry(0)]
    out.append({
        "id": "p001_single_entry",
        "description": "一条 entry、无动态段：最平凡的合法计划。",
        "plan_b64": base64.b64encode(encode_plan(one)).decode("ascii"),
        "expect": loaded_expectation(one),
    })

    three = [
        entry(0, adapter_id=1, priority=10, trigger=0, requires_consent=1),
        entry(1, adapter_id=2, priority=20, trigger=1, deps_mask=1 << 0),
        entry(2, adapter_id=3, priority=30, trigger=2, requires_login=1,
              on_condition_timeout=1, enabled=0),
    ]
    out.append({
        "id": "p002_multi_entry",
        "description": "三条 entry：门闩 / 顺序依赖 / 登录条件 / 禁用位全都用上。",
        "plan_b64": base64.b64encode(encode_plan(three)).decode("ascii"),
        "expect": loaded_expectation(three),
    })

    empty = []
    out.append({
        "id": "p003_empty_plan",
        "description": "entry_count = 0：合法，但计划里一个 SDK 都没有。",
        "plan_b64": base64.b64encode(encode_plan(empty)).decode("ascii"),
        "expect": loaded_expectation(empty),
    })

    overrides = [
        {"sdk_id": 1, "field_mask": 0b0001, "trigger": 3},
        {"sdk_id": 0, "field_mask": 0b0011, "priority": 42, "trigger": 2},
        {"sdk_id": 2, "field_mask": 0b1100, "enabled": 0, "condition_timeout_ms": 1500},
    ]
    out.append({
        "id": "p004_dynamic_override",
        "description": "动态段：只允许覆盖 trigger / priority / enabled / "
                       "condition_timeout_ms；四个位分别被用到。",
        "plan_b64": base64.b64encode(encode_plan(three, overrides)).decode("ascii"),
        "expect": loaded_expectation(three, overrides),
    })

    # ---- 整份拒绝（**22 条字节级分支，每一条都要有**）----------------------
    #
    # ⚠️ **分支与向量的对应关系是刻意一一对应的** ——
    #    「拒绝理由的关键词」分不清「`static_len` 太小」与「`static_len` 与
    #    `entry_count` 不匹配」（两个分支共用一个关键词）→
    #    所以额外记一个 `branch` id，机械断言**每条分支都被覆盖过**。
    rejects = [
        ("p005_reject_bad_magic", "magic 不是 \"ROPL\" → 整份拒绝。",
         encode_plan(one, magic=b"XXXX"), "magic", "magic"),
        ("p006_reject_format_version", "format_version 不支持 → 整份拒绝。",
         encode_plan(one, format_version=2), "format_version", "format_version"),
        ("p007_reject_core_abi_version", "core_abi_version 不支持 → 整份拒绝。",
         encode_plan(one, core_abi_version=2), "core_abi_version", "core_abi_version"),
        ("p008_reject_corrupt_hash", "静态段被改过（static_hash 对不上）→ 整份拒绝。",
         encode_plan(one, corrupt_hash=True), "static_hash", "static_hash"),
        ("p009_reject_entry_count_overflow", "entry_count = 33 越界 → 整份拒绝。",
         encode_plan(one, entry_count=33), "entry_count 越界", "entry_count"),
        ("p010_reject_unknown_sdk_id", "sdk_id = 32 越界（掩码宽度是 32）→ 整份拒绝。",
         encode_plan([entry(32)]), "sdk_id 越界", "sdk_id"),
        ("p011_reject_unknown_adapter_id", "adapter_id = 32 越界 → 整份拒绝。",
         encode_plan([entry(0, adapter_id=32)]), "adapter_id", "adapter_id"),
        ("p012_reject_bad_trigger", "trigger = 4 不在枚举里 → 整份拒绝。",
         encode_plan([entry(0, trigger=4)]), "trigger", "trigger"),
        ("p013_reject_unknown_requires_mask", "requires_mask 含未知位（bit3）→ 整份拒绝。",
         encode_plan([entry(0, requires_mask=0b1000)]), "requires_mask", "requires_mask"),
        ("p014_reject_bad_on_condition_timeout", "on_condition_timeout = 2 非法 → 整份拒绝。",
         encode_plan([entry(0, on_condition_timeout=2)]), "on_condition_timeout",
         "on_condition_timeout"),
        ("p015_reject_bad_consent_mode", "consent_mode = 3 不在枚举里 → 整份拒绝。",
         encode_plan(one, consent_mode=3), "consent_mode", "consent_mode"),
        ("p016_reject_dynamic_field_mask", "动态段试图覆盖静态字段（field_mask bit4）→ 整份拒绝。",
         encode_plan(three, [{"sdk_id": 0, "field_mask": 0b10000}]), "field_mask",
         "field_mask"),
        ("p017_reject_dynamic_unknown_sdk", "动态段覆盖了计划里不存在的 sdk_id → 整份拒绝。",
         encode_plan(three, [{"sdk_id": 9, "field_mask": 0b0001, "trigger": 1}]),
         "不存在的 sdk_id", "dynamic_unknown_sdk"),
        ("p018_reject_static_len_mismatch",
         "entry_count = 2 但静态段只有 1 条 entry 的长度 → static_len 与 entry_count 不自洽 → 整份拒绝。",
         encode_plan(one, entry_count=2), "static_len 与 entry_count 不匹配",
         "static_len_mismatch"),
        ("p019_reject_dynamic_len_mismatch",
         "override_count = 2 但动态段只有 1 条 override 的长度 → dynamic_len 与 override_count 不自洽 → 整份拒绝。",
         encode_plan(three, [{"sdk_id": 0, "field_mask": 0b0001, "trigger": 1}],
                     override_count=2), "dynamic_len 与 override_count 不匹配",
         "dynamic_len_mismatch"),
        ("p020_reject_truncated", "字节数不足 96 → 整份拒绝。",
         b"ROPL" + bytes(20), "plan 太短", "too_short"),
        ("p021_reject_bad_static_offset", "static_offset 不是 96 → 整份拒绝。",
         encode_plan(one, static_offset_override=HEADER_SIZE + 4), "static_offset",
         "static_offset"),
        ("p022_reject_static_len_too_small", "static_len < 40（装不下静态段头）→ 整份拒绝。",
         encode_plan(one, static_len_override=STATIC_HEADER_SIZE - 4), "static_len 太小",
         "static_len_too_small"),
        ("p023_reject_dynamic_too_short", "dynamic_len > 0 但 < 4（装不下 override_count）→ 整份拒绝。",
         encode_plan(three, [{"sdk_id": 0, "field_mask": 0b0001, "trigger": 1}],
                     dynamic_len_override=2), "动态段太短", "dynamic_too_short"),
        ("p024_reject_static_segment_overflow", "静态段越界（文件比头部声称的短）→ 整份拒绝。",
         encode_plan(one, static_len_override=STATIC_HEADER_SIZE + ENTRY_SIZE + 4),
         "静态段越界", "static_segment_overflow"),
        ("p025_reject_dynamic_segment_overflow", "动态段越界（文件比头部声称的短）→ 整份拒绝。",
         encode_plan(three, [{"sdk_id": 0, "field_mask": 0b0001, "trigger": 1}],
                     dynamic_len_override=OVERRIDE_SIZE + 8),
         "动态段越界", "dynamic_segment_overflow"),
        ("p026_reject_bad_dynamic_offset",
         "dynamic_offset != 96 + static_len（段与段之间没有对齐填充）→ 整份拒绝。",
         encode_plan(one, dynamic_offset_override=HEADER_SIZE + 4), "dynamic_offset",
         "dynamic_offset"),
        # ---- 取值域这一族（2026-11-05 新增）----------------------------------
        #
        # ⚠️ **关键词为什么带「字段路径」前缀**（`entry.priority` 而不是 `priority`）——
        #    `reason_contains` 是**子串**匹配 → 关键词若是裸字段名，
        #    「`timeout_ms`」会被「`condition_timeout_ms`」的拒绝理由**顺带满足**，
        #    「`priority`」会被「`override.priority`」**顺带满足**
        #    → 解码器**判错了字段**也会**显示通过**。
        #    带上前缀后，两条理由互不含对方的关键词 → 判错字段必然被抓住。
        ("p027_reject_priority_out_of_range",
         "entry 的 priority = 1000 超出 [0,999] → 整份拒绝。",
         encode_plan([entry(0, priority=PRIORITY_MAX + 1)]), "entry.priority",
         "priority_range"),
        ("p028_reject_consent_timeout_ms_out_of_range",
         "consent_timeout_ms = 2^31 超过毫秒上界（Kotlin 端会读成负数）→ 整份拒绝。",
         encode_plan(one, consent_timeout_ms=MS_MAX + 1), "consent.timeout_ms",
         "consent_timeout_ms_range"),
        ("p029_reject_init_budget_ms_out_of_range",
         "budget_init_ms = 2^31 超过毫秒上界 → 整份拒绝。",
         encode_plan(one, budget_init_ms=MS_MAX + 1), "budget.init_budget_ms",
         "init_budget_ms_range"),
        ("p030_reject_timeout_ms_out_of_range",
         "entry 的 timeout_ms = 2^31 超过毫秒上界 → 整份拒绝。",
         encode_plan([entry(0, timeout_ms=MS_MAX + 1)]), "entry.timeout_ms",
         "timeout_ms_range"),
        ("p031_reject_condition_timeout_ms_out_of_range",
         "entry 的 condition_timeout_ms = 2^31 超过毫秒上界 → 整份拒绝。",
         encode_plan([entry(0, condition_timeout_ms=MS_MAX + 1)]),
         "entry.condition_timeout_ms", "condition_timeout_ms_range"),
        ("p032_reject_override_priority_out_of_range",
         "动态段覆盖的 priority = 1000 超出 [0,999]（field_mask bit1 置位）→ 整份拒绝。",
         encode_plan(three, [{"sdk_id": 0, "field_mask": 0b0010,
                              "priority": PRIORITY_MAX + 1}]),
         "override.priority", "override_priority_range"),
        ("p033_reject_override_condition_timeout_ms_out_of_range",
         "动态段覆盖的 condition_timeout_ms = 2^31 超过毫秒上界（field_mask bit3 置位）→ 整份拒绝。",
         encode_plan(three, [{"sdk_id": 0, "field_mask": 0b1000,
                              "condition_timeout_ms": MS_MAX + 1}]),
         "override.condition_timeout_ms", "override_condition_timeout_ms_range"),
    ]
    for vid, desc, blob, keyword, branch in rejects:
        out.append({
            "id": vid,
            "description": desc,
            "plan_b64": base64.b64encode(blob).decode("ascii"),
            "expect": rejected_expectation(keyword, branch),
        })

    # ---- 边界放行（2026-11-05 新增）---------------------------------------
    #
    # ⚠️ **为什么每条上界都要配一条「刚好等于上界」的放行向量** ——
    #    只配「越界就拒绝」的话，解码器把上界写成 **999-1** 或 **2^31-2**
    #    也会**全绿**（越界向量照样被拒）→ **上界本身从没被验过**。
    #    「刚好等于上界 → 放行」才是把边界**钉死**的那一条。
    #
    # ⚠️ **追加在末尾，不重排既有 id** ——
    #    向量 id 是**位置单调**的（`p001..pNNN`）；重排会让所有既有 id 失效
    #    （别处可能引用它们）→ 只往后加。
    accepts = [
        ("p034_accept_priority_max",
         "priority 刚好等于上界 999 → 放行（上界是闭区间）。",
         encode_plan([entry(0, priority=PRIORITY_MAX)]),
         [entry(0, priority=PRIORITY_MAX)]),
        ("p035_accept_consent_timeout_ms_max",
         "consent_timeout_ms 刚好等于毫秒上界 2^31-1 → 放行。",
         encode_plan(one, consent_timeout_ms=MS_MAX),
         one),
        ("p036_accept_init_budget_ms_max",
         "budget_init_ms 刚好等于毫秒上界 2^31-1 → 放行。",
         encode_plan(one, budget_init_ms=MS_MAX),
         one),
        ("p037_accept_timeout_ms_max",
         "entry 的 timeout_ms 刚好等于毫秒上界 2^31-1 → 放行。",
         encode_plan([entry(0, timeout_ms=MS_MAX)]),
         [entry(0, timeout_ms=MS_MAX)]),
        ("p038_accept_condition_timeout_ms_max",
         "entry 的 condition_timeout_ms 刚好等于毫秒上界 2^31-1 → 放行。",
         encode_plan([entry(0, condition_timeout_ms=MS_MAX)]),
         [entry(0, condition_timeout_ms=MS_MAX)]),
        ("p039_accept_override_priority_max",
         "动态段覆盖的 priority 刚好等于上界 999 → 放行。",
         encode_plan(three, [{"sdk_id": 0, "field_mask": 0b0010,
                              "priority": PRIORITY_MAX}]),
         three),
        ("p040_accept_override_condition_timeout_ms_max",
         "动态段覆盖的 condition_timeout_ms 刚好等于毫秒上界 2^31-1 → 放行。",
         encode_plan(three, [{"sdk_id": 0, "field_mask": 0b1000,
                              "condition_timeout_ms": MS_MAX}]),
         three),
        # ---- 2026-11-05：`deps_mask` 的「不校验」被钉住（A3）------------------
        #
        # ⚠️ **为什么需要这一条** ——
        #    `deps_mask` 的 32 位**全部**对应某个 `sdk_id`（`sdk_id ∈ [0,31]`）
        #    → **没有保留位** → 「未知位」在 u32 里**不可表达**
        #    → 「端上要不要校验它」这个问题，答案是「没有可校验的位」。
        #    而「依赖指向一个**不在计划里**的 sdk_id」是 Core 层的**既定行为**
        #    （「被依赖方不在计划里 → 一直 pending」，core-abi.md §5.1）
        #    —— **不是**非法输入 → 解码器**不校验存在性**。
        #
        #    这一条把「不校验」**钉死**：将来任何一端自作主张加上
        #    「deps_mask 必须指向计划内的 sdk」→ 这条向量当场变红。
        #
        # ⚠️ **用 bit20 而不是 bit31** ——
        #    bit31 对应 `sdk_id 31`，而 `deps_mask` 的**上界**是 2^31-1
        #    （bit31 必须为 0，见下面 p042 / p043）→ **bit31 越界**，
        #    它归 p042 那条管；本条只钉「合法位不校验存在性」，刻意避开那条边界。
        ("p041_accept_deps_mask_pointing_to_a_missing_sdk",
         "deps_mask 指向一个**不在计划里**的 sdk_id（bit20）→ 仍然放行："
         "deps_mask 的每一位都对应某个合法 sdk_id，没有保留位，端上不校验它。",
         encode_plan([entry(0, deps_mask=1 << 20)]),
         [entry(0, deps_mask=1 << 20)]),
    ]
    accept_overrides = {
        "p039_accept_override_priority_max": [
            {"sdk_id": 0, "field_mask": 0b0010, "priority": PRIORITY_MAX}],
        "p040_accept_override_condition_timeout_ms_max": [
            {"sdk_id": 0, "field_mask": 0b1000, "condition_timeout_ms": MS_MAX}],
    }
    for vid, desc, blob, entries in accepts:
        kwargs = {}
        if vid == "p035_accept_consent_timeout_ms_max":
            kwargs["consent_timeout_ms"] = MS_MAX
        elif vid == "p036_accept_init_budget_ms_max":
            kwargs["budget_init_ms"] = MS_MAX
        out.append({
            "id": vid,
            "description": desc,
            "plan_b64": base64.b64encode(blob).decode("ascii"),
            "expect": loaded_expectation(
                entries, accept_overrides.get(vid, ()), **kwargs),
        })

    # ---- 追加在末尾：`deps_mask` 的上界（2026-11-05）------------------------
    #
    # ⚠️ **为什么这两条排在 accepts 之后** ——
    #    向量 id 必须**按位置单调**（`check_document` 会逐个断言），
    #    而既有 id 已经用到了 p041 → 新向量**只能追加在末尾**。
    #    所以这里「拒绝类」的那一条排在「放行类」的后面 —— 顺序是 id 的顺序，
    #    不是「先拒绝后放行」的分组顺序。
    #
    # ⚠️ **为什么上界是 2^31-1**（真源：spec/plan-layout.md §3.3.6）——
    #    Kotlin 的 `RoSdkEntry.depsMask` 是**有符号 Int** → bit31 置位时它读成负数，
    #    另两端读成正数 = **一份计划两个数**；而它落在 **Core 的依赖判定**上
    #    （`deps.toLong()` 符号扩展 → 依赖永远不满足 → **那个 SDK 永远不初始化**）。
    #    → 上界取 2^31-1 ⇒ **bit31 必须为 0**（代价：`sdk_id 31` 不能被依赖；
    #    今天零影响 —— 枚举只注册了 0-10）。
    out.append({
        "id": "p042_reject_deps_mask_out_of_range",
        "description": "entry 的 deps_mask = 2^31 超过上界（bit31 必须为 0；"
                       "Kotlin 端会读成负数 → 依赖永远不满足）→ 整份拒绝。",
        "plan_b64": base64.b64encode(
            encode_plan([entry(0, deps_mask=DEPS_MASK_MAX + 1)])).decode("ascii"),
        "expect": rejected_expectation("entry.deps_mask", "deps_mask_range"),
    })
    out.append({
        "id": "p043_accept_deps_mask_max",
        "description": "entry 的 deps_mask 刚好等于上界 2^31-1 → 放行（上界是闭区间）。",
        "plan_b64": base64.b64encode(
            encode_plan([entry(0, deps_mask=DEPS_MASK_MAX)])).decode("ascii"),
        "expect": loaded_expectation([entry(0, deps_mask=DEPS_MASK_MAX)]),
    })

    return out


def build_document():
    """完整向量文档。"""
    return {
        "version": 1,
        "note": "plan.bin 字节布局的冻结向量。由 tools/gen_plan_vectors.py 生成；"
                "各端解码器必须逐条复现 expect。",
        "vectors": build_vectors(),
    }


# ---------------------------------------------------------------------------
# 文档里的计数漂移探测
# ---------------------------------------------------------------------------
#
# ⚠️ **只扫一个文件**（`golden/plan/README.md` 的真源块）——
#    别的文档一律**引用**它，不复述数字（复述 = 多一份真源 = 迟早漂）。
#
# ⚠️ **只认「带标签」的写法** ——
#    光看「N 个向量」分不清说的是「向量总数」还是「加载成功的条数」。
#    而且**不要**把探测器扩到全仓：一旦泛化（「N 条用例」），
#    它就会把**别的向量集**的计数（字节卫生 12 条 / event_id 17 条 / Core 101 条）
#    判成漂移 —— 而**会误报的门禁比没有门禁更坏**：
#    被人忽略的门禁，连真漂移也一起放过。

README = os.path.join(ROOT, "golden", "plan", "README.md")

# (正则, ((捕获组下标, 事实种类), ...))
#
# ⚠️ **匹配前必须做 markdown 归一化** ——
#    真源块写在 `> **当前规模**：…` 里 → `规模` 与 `：` 之间隔着 `**`，
#    不剥掉就**永远匹配不上** → 那条断言从此**永远不会红**（死模式）。
#    （`gen_core_vectors.py` 用的是同一套归一化。）
LABELLED_CLAIMS = (
    (re.compile(r"当前规模[：:]\s*(\d+)\s*个向量[（(]\s*(\d+)\s*个加载成功\s*/\s*(\d+)\s*个整份拒绝[）)]"),
     ((1, "vectors"), (2, "loaded"), (3, "rejected"))),
    (re.compile(r"拒绝分支[：:]\s*(\d+)\s*条"), ((1, "branches"),)),
)

FACT_KINDS = ("vectors", "loaded", "rejected", "branches")


def compute_facts(doc) -> dict:
    """从向量文件**算出来**的事实（不是谁手写的数字）。"""
    vectors = doc.get("vectors") or []
    loaded = sum(1 for v in vectors if (v.get("expect") or {}).get("kind") == "loaded")
    rejected = sum(1 for v in vectors if (v.get("expect") or {}).get("kind") == "rejected")
    return {
        "vectors": len(vectors),
        "loaded": loaded,
        "rejected": rejected,
        "branches": len(REJECTION_BRANCHES),
    }


def canonical_block(facts) -> list:
    """真源块的那两行（供打印 / 对账用）。"""
    return [
        "> **当前规模**：%d 个向量（%d 个加载成功 / %d 个整份拒绝）"
        % (facts["vectors"], facts["loaded"], facts["rejected"]),
        "> **拒绝分支**：%d 条字节级分支（每一条都被至少一个向量覆盖）"
        % facts["branches"],
    ]


def check_readme_counts(facts) -> list:
    """真源块与事实对账（返回问题清单）。"""
    problems: list[str] = []
    if not os.path.isfile(README):
        return ["找不到真源块文件：golden/plan/README.md"]
    with io.open(README, "r", encoding="utf-8") as fh:
        text = fh.read()
    # markdown 归一化：剥掉 `*`（粗体）与反引号（行内代码）。
    norm = text.replace("*", "").replace("`", "")

    checked = set()
    for pattern, groups in LABELLED_CLAIMS:
        for m in pattern.finditer(norm):
            for gi, kind in groups:
                got = int(m.group(gi))
                want = facts[kind]
                checked.add(kind)
                if got != want:
                    problems.append(
                        "golden/plan/README.md：%s 写的是 %d，真源是 %d"
                        % (kind, got, want)
                    )
    for kind in FACT_KINDS:
        if kind not in checked:
            problems.append(
                "golden/plan/README.md：真源块里没有「%s」这一项 —— "
                "探测器扫不到它 = **死模式**（那条断言从此永远不会红）" % kind
            )
    return problems


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------

def check_document(doc) -> list:
    """文档自身的自检（返回问题清单）。"""
    problems = []
    vectors = doc.get("vectors") or []
    if not vectors:
        problems.append("一条向量都没有（空集合必须判红）")
        return problems

    for index, v in enumerate(vectors):
        vid = v.get("id") or ""
        want = "p%03d" % (index + 1)
        got = vid.split("_", 1)[0]
        if got != want:
            problems.append("向量 id 不是按位置单调的：#%d 是 %s，但必须是 %s_..."
                            % (index + 1, vid, want))
        blob = base64.b64decode(v.get("plan_b64") or "")
        expect = v.get("expect") or {}
        kind = expect.get("kind")
        if kind == "loaded":
            plan = expect.get("plan") or {}
            if len(blob) < HEADER_SIZE:
                problems.append("%s：字节数不足 96" % vid)
            else:
                # ⚠️ **static_hash 必须按「字节里的静态段」算** ——
                #    不能按「期望的 entries」重算：动态段覆盖会改掉逻辑计划
                #    （trigger / priority / enabled / condition_timeout_ms），
                #    而静态段是**覆盖之前**的那份字节。
                #    （这一条是自检抓出来的真缺陷 —— 第一次写成了按 entries 重算。）
                static_offset = int.from_bytes(blob[12:16], "little")
                static_len = int.from_bytes(blob[16:20], "little")
                if static_offset + static_len > len(blob):
                    problems.append("%s：静态段越界" % vid)
                else:
                    actual = hashlib.sha256(
                        blob[static_offset:static_offset + static_len]).hexdigest()
                    if actual != blob[44:76].hex():
                        problems.append("%s：字节里的 static_hash 与静态段算出来的不一致" % vid)
                    if actual != expect.get("static_hash"):
                        problems.append("%s：字节里的 static_hash 与期望值不一致" % vid)
            if plan.get("entry_count") != len(plan.get("entries") or []):
                problems.append("%s：期望的 entry_count 与 entries 的条数不一致" % vid)
            if (plan.get("entry_count") or 0) > MAX_ENTRIES:
                problems.append("%s：期望的 entry_count 越界" % vid)
            if expect.get("adapter_ids") is None:
                problems.append("%s：加载成功的向量必须给出 adapter_ids" % vid)
            elif len(expect["adapter_ids"]) != len(plan.get("entries") or []):
                problems.append("%s：adapter_ids 与 entries 的条数不一致" % vid)
        elif kind == "rejected":
            if not expect.get("reason_contains"):
                problems.append("%s：拒绝类向量必须给出 reason_contains" % vid)
            branch = expect.get("branch")
            if not branch:
                problems.append("%s：拒绝类向量必须给出 branch（拒绝分支的 id）" % vid)
            elif branch not in REJECTION_BRANCHES:
                problems.append("%s：未知的拒绝分支 %r" % (vid, branch))
        else:
            problems.append("%s：未知的 expect.kind：%r" % (vid, kind))

    # 两种 kind 都必须至少有一条 —— 否则「拒绝路径」这一族根本没被覆盖。
    kinds = set((v.get("expect") or {}).get("kind") for v in vectors)
    for kind in ("loaded", "rejected"):
        if kind not in kinds:
            problems.append("kind「%s」一条向量都没有（这一族根本没被覆盖）" % kind)

    # ---- 22 条拒绝分支**每一条**都必须被覆盖过 ------------------------------
    #
    # ⚠️ **这是「没被跑过的代码路径 = 盲区」的机械化版本** ——
    #    少一条分支 → 那一族的畸形输入**没人验证过** → 里面可能藏着缺陷，
    #    而「向量全绿」看起来跟「分支全覆盖」一模一样。
    covered = set()
    for v in vectors:
        expect = v.get("expect") or {}
        if expect.get("kind") == "rejected" and expect.get("branch"):
            covered.add(expect["branch"])
    for branch in REJECTION_BRANCHES:
        if branch not in covered:
            problems.append("拒绝分支「%s」一条向量都没有（这一族根本没被覆盖）" % branch)

    # 同一分支被多条向量覆盖是允许的（同一个分支的不同畸形形态），
    # 但**必须至少有一条**（上面已经断言过了）。

    return problems


def main() -> int:
    check_only = "--check" in sys.argv
    doc = build_document()

    problems = check_document(doc)
    if problems:
        print("FIXTURE SELF-CHECK FAILED:")
        for p in problems:
            print("  - %s" % p)
        return 1
    loaded = sum(1 for v in doc["vectors"] if v["expect"]["kind"] == "loaded")
    print("fixture self-check passed: %d vectors (%d loaded / %d rejected)"
          % (len(doc["vectors"]), loaded, len(doc["vectors"]) - loaded))

    # ---- 文档计数漂移探测 -------------------------------------------------
    facts = compute_facts(doc)
    doc_problems = check_readme_counts(facts)
    if doc_problems:
        print("DOC COUNT DRIFT:")
        for p in doc_problems:
            print("  - %s" % p)
        print("")
        print("真源块应该写成（`golden/plan/README.md`）：")
        for line in canonical_block(facts):
            print("  %s" % line)
        return 1
    print("doc counts agree with the source of truth (%s)"
          % ", ".join("%s=%d" % (k, facts[k]) for k in FACT_KINDS))

    if check_only:
        if not os.path.isfile(VECTORS):
            print("VECTORS FILE MISSING: %s" % VECTORS)
            return 1
        with io.open(VECTORS, "r", encoding="utf-8") as fh:
            shipped = json.load(fh)
        if shipped == doc:
            print("shipped vectors match the reference generator")
            return 0
        print("VECTORS DRIFT: 仓里的文件与生成器算出来的不一致")
        _diff(shipped, doc)
        return 1

    os.makedirs(os.path.dirname(VECTORS), exist_ok=True)
    with io.open(VECTORS, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print("wrote %s: %d vectors" % (VECTORS, len(doc["vectors"])))
    return 0


def _diff(shipped, generated):
    """指出两边的差异（**点名**是哪个向量、哪个字段）。"""
    a = {v.get("id"): v for v in (shipped.get("vectors") or [])}
    b = {v.get("id"): v for v in (generated.get("vectors") or [])}
    for vid in sorted(set(a) | set(b)):
        if vid not in a:
            print("  - %s：生成器有、仓里没有" % vid)
        elif vid not in b:
            print("  - %s：仓里有、生成器没有" % vid)
        elif a[vid] != b[vid]:
            for key in sorted(set(a[vid]) | set(b[vid])):
                if a[vid].get(key) != b[vid].get(key):
                    print("  - %s：字段 %r 不一致" % (vid, key))


if __name__ == "__main__":
    sys.exit(main())
