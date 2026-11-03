#!/usr/bin/env python3
# =============================================================================
# swift_module_closure.py —— 从 `Package.swift` 推导某个 product 的**依赖闭包**
#
# ## 它为什么存在
# ----------------
# XCFramework 的静态库必须**自包含**：C ABI 的函数定义在 product 里，
# 但它调用依赖模块（RoCoreKit / RoCoreHost / …）的实现。
# 只把 product 自己的对象打进去 → 客户端**链接期缺符号**
# （本地怎么编都过，进了客户的工程才炸 —— 最难查的一类问题）。
#
# → 静态库要装哪些模块 = product 的**传递依赖闭包**。
#
# ## 为什么**推导**而不是写死一份清单
# -------------------------------------
# 写死的清单**必然漂移**：Package.swift 里加一个依赖，静态库却没跟着变 →
# 缺符号；而缺符号的现场在**客户端的链接器**里，不在本仓。
# → 清单是**算出来的**，不是抄出来的。
#
# ## 输出
# ----------------
# 标准输出：模块名，一行一个，升序。
# 诊断信息：标准错误。
# 退出码：0 = 推导成功；1 = 推导不出来（原因在标准错误里）。
#
# 用法：python3 tools/swift_module_closure.py <Package.swift> <product>
# =============================================================================
from __future__ import annotations

import re
import sys

# target 声明：`.target(name: "X"` / `.executableTarget(name: "X"` / `.testTarget(name: "X"`
# ⚠️ 用 `[Tt]arget` 而不是写死三种前缀 —— SwiftPM 以后加第四种前缀时，
#    这里的解析器不应该**静默**漏掉那个 target（漏掉 = 闭包少一个模块）。
TARGET_RE = re.compile(r"\b(?:executable|test)?[Tt]arget\s*\(\s*name:\s*\"([^\"]+)\"")

# 依赖数组：`dependencies: ["A", "B"]`
DEPS_RE = re.compile(r"dependencies\s*:\s*\[([^\]]*)\]")

# 依赖数组里的**条目**：只认字符串字面量。
# ⚠️ 出现别的写法（`.byName(name: "X")` 之类）就**报错**，
#    而不是安静地少算一个模块 —— 少算的现场在客户端的链接器里。
ENTRY_RE = re.compile(r"\"([^\"]+)\"")


def _window(text: str, start: int) -> str:
    """取某个 target 声明的「参数窗口」：到下一个 target 声明为止。"""
    rest = text[start:]
    nxt = TARGET_RE.search(rest)
    return rest[: nxt.start()] if nxt else rest


def parse_targets(text: str) -> dict[str, list[str]]:
    """返回 `{target 名: [依赖名]}`。"""
    deps: dict[str, list[str]] = {}
    for m in TARGET_RE.finditer(text):
        name = m.group(1)
        window = _window(text, m.end())
        dm = DEPS_RE.search(window)
        if not dm:
            deps[name] = []
            continue
        body = dm.group(1)
        entries = ENTRY_RE.findall(body)
        # ⚠️ 数组里除字符串字面量之外还有别的内容 → 解析器跟不上 → 报错。
        residue = ENTRY_RE.sub("", body).replace(",", "").strip()
        if residue:
            raise ValueError(
                "target %r 的依赖数组里有解析器看不懂的条目（%r）—— "
                "依赖写法变了，闭包会少算模块" % (name, residue)
            )
        deps[name] = entries
    return deps


def closure(deps: dict[str, list[str]], product: str) -> list[str]:
    """product 的传递依赖闭包（含 product 自己），升序。"""
    if product not in deps:
        raise ValueError("Package.swift 里没有 target %r" % product)
    seen: set[str] = set()
    stack = [product]
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        for dep in deps.get(name, []):
            if dep not in deps:
                raise ValueError(
                    "target %r 依赖 %r，而 Package.swift 里没有这个 target" % (name, dep)
                )
            stack.append(dep)
    return sorted(seen)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("用法：swift_module_closure.py <Package.swift> <product>", file=sys.stderr)
        return 1
    manifest, product = argv
    try:
        with open(manifest, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        print("[FAIL] 读不到 Package.swift：%s" % exc, file=sys.stderr)
        return 1
    try:
        deps = parse_targets(text)
        modules = closure(deps, product)
    except ValueError as exc:
        print("[FAIL] 推导依赖闭包失败：%s" % exc, file=sys.stderr)
        return 1
    if not modules:
        print("[FAIL] 依赖闭包是空的", file=sys.stderr)
        return 1
    print("\n".join(modules))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
