#!/usr/bin/env python3
"""RO **跨端组件对照** 检查（Kotlin ↔ Swift）。

为什么有这个文件
----------------
RO 的 **组件层**（触发源 / 登录态 / 熔断与远程策略 / 内容通道）在两端各有一份实现：

* Kotlin：`core/kotlin/src/main/kotlin/com/ro/core/{trigger,login,govern,content}/`
* Swift ：`core/swift/Sources/{RoTrigger,RoLogin,RoGovern,RoContent}/`

两端必须 **语义一致**（同样的状态机、同样的白名单、同样的兜底顺序），
否则 iOS 与 Android 的行为会漂移——而漂移是 **最难在真机上发现** 的那类缺陷。

本脚本能证明什么、不能证明什么
------------------------------
* ✅ 能证明：**组件的类型清单** 两端一一对应（按 **类型名** 对照）。
  少写一个类型 / 改个名字 / 漏掉一个包，脚本立刻失败。
* ❌ 不能证明：Swift 代码 **能编译**、行为与 Kotlin **逐行一致**。
  那一环只能由 CI（macOS runner 上的 `swift build` / `swift test`）闭合。

包清单怎么来的（**从文件系统推导**，不是写死的）
------------------------------------------------
1. 扫 `com/ro/core/` 下的 **子目录**，取含 `.kt` 文件的（= Kotlin 的 **子包**）；
2. 去掉 **明确不在组件范围** 的两个基础设施包（见 `EXCLUDED_KOTLIN_PACKAGES`）；
3. 剩下的每个包，都必须在 `core/swift/Sources/` 下有 **同名对应包**
   （`Ro` + 包名，例如 `trigger` → `RoTrigger`）。

因此 **新增一个 Kotlin 组件包却忘了移植**，脚本会立刻失败——
不需要改动本脚本。

用法::

    python core/swift/tools/check_platform_parity.py
    python core/swift/tools/check_platform_parity.py --verbose
"""

import argparse
import os
import re
import sys

# Windows 控制台默认是 GBK / CP936，直接 print 中文 + 符号会抛 UnicodeEncodeError。
# 这里把标准输出改成 UTF-8（并允许替换），保证脚本在任何机器上都能跑完。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_ROOT = os.path.dirname(HERE)          # core/swift
REPO_ROOT = os.path.dirname(os.path.dirname(PACKAGE_ROOT))   # repo root

KOTLIN_ROOT = os.path.join(REPO_ROOT, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core")
SWIFT_ROOT = os.path.join(PACKAGE_ROOT, "Sources")

# 明确 **不在组件移植范围** 的 Kotlin 包（附原因）。
#
# 这两个包在 Swift 侧有对应物，但 **切分方式不同**，不属于「组件层」：
#   - host     → Swift 的 `RoCoreHost`（宿主执行层）；它同时被组件层依赖。
#   - telemetry→ Swift 的 `RoTelemetry`（遥测子系统）；类型切分与 Kotlin 不同名。
#
# 根包 `com.ro.core`（RoCore / RoState / RoPlan / …）是 **冻结的 Core ABI**，
# 由 `golden/core/vectors.json` 保证一致，**不在** 本脚本的对照范围内。
EXCLUDED_KOTLIN_PACKAGES = {
    "host": "宿主执行层（Swift 侧为 RoCoreHost）",
    "telemetry": "遥测子系统（Swift 侧为 RoTelemetry）",
}

# ⚠️ **Swift 侧独有、且 **不需要** Kotlin 对应物** 的 target（留痕，避免被当成「悄悄跳过」）：
#
#   - `RoCoreC` —— **C ABI 壳**（`spec/c-abi.md`）：它把 Swift Core 用 `@_cdecl`
#     导出成 `ro_core_*` C 符号，**只** 服务于 C / ObjC / Rust 之类的调用方。
#     Kotlin 端本来就有 JVM ABI，**不需要** 这层壳。
#
# 本脚本是 **从 Kotlin 包清单出发** 去找 Swift 对应物的
# （`kotlin_packages()` 是入口，`scope` 由它决定），
# 因此 Swift 侧的 `RoCoreC` **根本不会被访问** —— **不需要** 豁免逻辑。
# 若将来本脚本改成「从 Swift 清单出发」，就必须在这里显式豁免 `RoCoreC`
# 并写明理由（**不许**悄悄跳过）。

# Kotlin 顶层类型声明（只认 **列 0** 的声明——嵌套类型不算）。
KOTLIN_TYPE_RE = re.compile(
    r"^(?:(?:@\w+(?:\([^)]*\))?\s+)*"
    r"(?:(?:public|internal|private|protected|abstract|final|open|sealed|data|value|"
    r"inline|enum|annotation|fun|expect|actual|external|companion)\s+)*"
    r"(?:class|interface|object)\s+"
    r"([A-Za-z_][A-Za-z0-9_]*)"
    r")"
)

# Swift 顶层类型声明（同样只认 **列 0**）。
SWIFT_TYPE_RE = re.compile(
    r"^(?:(?:@\w+(?:\([^)]*\))?\s+)*"
    r"(?:(?:public|internal|private|fileprivate|open|final|indirect|static|convenience|"
    r"required|lazy|weak|unowned|mutating|nonmutating|override|class)\s+)*"
    r"(?:class|struct|enum|protocol|actor|typealias)\s+"
    r"([A-Za-z_][A-Za-z0-9_]*)"
    r")"
)


def list_dir(path):
    """列目录（不存在时返回空列表）。"""
    if not os.path.isdir(path):
        return []
    return sorted(os.listdir(path))


def kotlin_packages():
    """从文件系统推导 Kotlin 的组件包清单。"""
    packages = []
    for name in list_dir(KOTLIN_ROOT):
        package_dir = os.path.join(KOTLIN_ROOT, name)
        if not os.path.isdir(package_dir):
            continue
        if not any(f.endswith(".kt") for f in list_dir(package_dir)):
            continue
        packages.append(name)
    return packages


def swift_packages():
    """从文件系统推导 Swift 的包清单。"""
    packages = []
    for name in list_dir(SWIFT_ROOT):
        package_dir = os.path.join(SWIFT_ROOT, name)
        if not os.path.isdir(package_dir):
            continue
        if not any(f.endswith(".swift") for f in list_dir(package_dir)):
            continue
        packages.append(name)
    return packages


def normalize_swift_name(name):
    """`RoTrigger` → `trigger`（大小写不敏感、去掉 `Ro` 前缀）。"""
    lowered = name.lower()
    if lowered.startswith("ro") and len(lowered) > 2:
        return lowered[2:]
    return lowered


def find_swift_counterpart(kotlin_package, swift_names):
    """找 Kotlin 包对应的 Swift 包（`Ro` + 包名）。"""
    for name in swift_names:
        if normalize_swift_name(name) == kotlin_package.lower():
            return name
    return None


def scan_types(package_dir, extension, pattern):
    """扫一个包里的顶层类型：{类型名: 相对文件名}。"""
    found = {}
    for filename in list_dir(package_dir):
        if not filename.endswith(extension):
            continue
        path = os.path.join(package_dir, filename)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    match = pattern.match(line)
                    if match:
                        found.setdefault(match.group(1), filename)
        except OSError as error:
            print("!! 读不了 %s：%s" % (path, error), file=sys.stderr)
    return found


def main():
    parser = argparse.ArgumentParser(description="RO Kotlin ↔ Swift 组件类型对照检查")
    parser.add_argument("--verbose", action="store_true", help="把 Swift 侧多出来的类型也列出来")
    args = parser.parse_args()

    if not os.path.isdir(KOTLIN_ROOT):
        print("!! 找不到 Kotlin 组件根目录：%s" % KOTLIN_ROOT, file=sys.stderr)
        return 2
    if not os.path.isdir(SWIFT_ROOT):
        print("!! 找不到 Swift 源码根目录：%s" % SWIFT_ROOT, file=sys.stderr)
        return 2

    all_kotlin_packages = kotlin_packages()
    all_swift_packages = swift_packages()

    scope = [p for p in all_kotlin_packages if p not in EXCLUDED_KOTLIN_PACKAGES]
    out_of_scope = [p for p in all_kotlin_packages if p in EXCLUDED_KOTLIN_PACKAGES]

    print("Kotlin 组件根目录：%s" % os.path.relpath(KOTLIN_ROOT, REPO_ROOT).replace("\\", "/"))
    print("Swift  源码根目录：%s" % os.path.relpath(SWIFT_ROOT, REPO_ROOT).replace("\\", "/"))
    print("Kotlin 包（扫到的）：%s" % ", ".join(all_kotlin_packages))
    if out_of_scope:
        print("不在组件范围    ：%s" % ", ".join(
            "%s（%s）" % (p, EXCLUDED_KOTLIN_PACKAGES[p]) for p in out_of_scope))
    print("")

    missing = []
    extra = []
    rows = []
    matched_packages = 0

    for package in scope:
        kotlin_dir = os.path.join(KOTLIN_ROOT, package)
        swift_package = find_swift_counterpart(package, all_swift_packages)

        if swift_package is None:
            missing.append("%s/<整个包>：Kotlin 组件包 '%s' 没有 Swift 对应包（期望 Ro%s）"
                           % (package, package, package[:1].upper() + package[1:]))
            print("[%s] Kotlin 包没有 Swift 对应包 → 整包缺失" % package)
            for type_name, filename in sorted(scan_types(kotlin_dir, ".kt", KOTLIN_TYPE_RE).items()):
                missing.append("%s/%s（Kotlin %s）：缺少 Swift 对应类型" % (package, type_name, filename))
                rows.append((package, type_name, filename, "—", "缺失"))
            continue

        matched_packages += 1
        swift_dir = os.path.join(SWIFT_ROOT, swift_package)
        kotlin_types = scan_types(kotlin_dir, ".kt", KOTLIN_TYPE_RE)
        swift_types = scan_types(swift_dir, ".swift", SWIFT_TYPE_RE)

        print("[%s] ↔ [%s]" % (package, swift_package))
        for type_name, kotlin_file in sorted(kotlin_types.items()):
            swift_file = swift_types.get(type_name)
            if swift_file is None:
                missing.append("%s/%s（Kotlin %s）：缺少 Swift 对应类型"
                               % (package, type_name, kotlin_file))
                rows.append((package, type_name, kotlin_file, "—", "缺失"))
            else:
                rows.append((package, type_name, kotlin_file, swift_file, "OK"))
        for type_name, swift_file in sorted(swift_types.items()):
            if type_name not in kotlin_types:
                extra.append("%s/%s（Swift %s）" % (package, type_name, swift_file))
        print("")

    # ------------------------------------------------------------------ 表格
    header = ("组件包", "Kotlin 类型", "Kotlin 文件", "Swift 文件", "结论")
    widths = [
        max([len(header[0])] + [len(r[0]) for r in rows]),
        max([len(header[1])] + [len(r[1]) for r in rows]),
        max([len(header[2])] + [len(r[2]) for r in rows]),
        max([len(header[3])] + [len(r[3]) for r in rows]),
        max([len(header[4])] + [len(r[4]) for r in rows]),
    ]
    separator = "+".join("-" * (w + 2) for w in widths)
    print(separator)
    print("| " + " | ".join(header[i].ljust(widths[i]) for i in range(len(header))) + " |")
    print(separator)
    for row in rows:
        print("| " + " | ".join(row[i].ljust(widths[i]) for i in range(len(row))) + " |")
    print(separator)
    print("")

    if extra and args.verbose:
        print("Swift 侧多出来的类型（Kotlin 组件包里没有同名类型）：")
        for item in extra:
            print("  + %s" % item)
        print("")

    ok_count = sum(1 for r in rows if r[4] == "OK")
    print("对照结果：%d 个组件包、%d 个类型，其中 %d 个已对应、%d 个缺失。"
          % (matched_packages, len(rows), ok_count, len(rows) - ok_count))

    if missing:
        print("")
        print("❌ 缺少 Swift 对应类型：")
        for item in missing:
            print("  - %s" % item)
        return 1

    print("✅ Kotlin 组件层的每个类型都有 Swift 对应物。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
