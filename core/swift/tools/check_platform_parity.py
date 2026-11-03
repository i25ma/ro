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

# 适配器 SPI 的「同意钩子」两端位置（**逐条对应**的那一个接口）。
#
# ⚠️ Kotlin 端这个接口**一直都在**（`adapters/adapter-api`），而 Swift 端
#    **2026-11-03 才补上** —— 此前 Swift 的 SPI **连停用通道都没有**，
#    `spec/gate-semantics.md` §5.4 那条承诺在 iOS 上根本无处落地。
#    两端方法名一旦漂移，宿主那端只是 `as? RoConsentHook` 判一次 →
#    **静默 no-op** → 没有任何机制会发现 → 所以在这里钉死。
KOTLIN_HOOK_PATH = os.path.join(
    REPO_ROOT, "adapters", "adapter-api", "src", "main", "kotlin",
    "com", "ro", "adapter", "RoConsentHook.kt")
SWIFT_HOOK_PATH = os.path.join(PACKAGE_ROOT, "Sources", "RoAdapterKit", "RoAdapter.swift")

# 宿主层「同意等待计时器」两端位置（**逐条对应**的那一个组件）。
#
# ⚠️ `host` 包被排除在**类型级**对照之外（Swift 侧叫 `RoCoreHost`，切分方式不同），
#    但这个计时器**必须**两端逐条对应：它是 `spec/gate-semantics.md` §5.5
#    「同意超时」在端上的**唯一**实现。
#    两端一旦漂移（少一个方法 / 改一个名字），那一端的超时就**永远不会发生**，
#    而**没有任何机制会发现** —— 超时不改任何行为，只少一条 `ro.consent.state`
#    事件 → 事后翻数据才知道少了什么。
KOTLIN_WAIT_PATH = os.path.join(KOTLIN_ROOT, "host", "RoConsentWait.kt")
SWIFT_WAIT_PATH = os.path.join(PACKAGE_ROOT, "Sources", "RoCoreHost", "RoConsentWait.swift")


def _hook_methods(text, decl_pattern, method_pattern):
    """抽出某个接口/协议声明体里的方法名集合；找不到声明 → `None`。"""
    m = re.search(decl_pattern, text, re.S)
    if not m:
        return None
    return sorted(set(re.findall(method_pattern, m.group(1))))


def kotlin_hook_methods():
    """Kotlin `RoConsentHook` 的方法名（空集合 = 判红，见调用处）。"""
    if not os.path.isfile(KOTLIN_HOOK_PATH):
        return None
    with open(KOTLIN_HOOK_PATH, "r", encoding="utf-8", errors="replace") as fh:
        return _hook_methods(fh.read(),
                             r"interface\s+RoConsentHook\s*\{(.*?)\n\}",
                             r"\bfun\s+(\w+)\s*\(")


def swift_hook_methods():
    """Swift `RoConsentHook` 协议的方法名（空集合 = 判红，见调用处）。"""
    if not os.path.isfile(SWIFT_HOOK_PATH):
        return None
    with open(SWIFT_HOOK_PATH, "r", encoding="utf-8", errors="replace") as fh:
        return _hook_methods(fh.read(),
                             r"public\s+protocol\s+RoConsentHook[^{]*\{(.*?)\n\}",
                             r"\bfunc\s+(\w+)\s*\(")


def _read_text(path):
    """读一个源文件；文件不存在 → `None`。"""
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _public_api(text, method_re, prop_re):
    """抽出**类体一级**的公开方法名与属性名。

    · `private` 的成员不算；
    · **函数体内的局部变量不算** —— `poll()` 里的 `val since = waitingSinceMs`
      那种，**不是** API 的一部分（把它算进去 → 两端只要有一个写法不同就误报，
      而比对一旦误报，人就会开始忽略它）；
    · 所以按**花括号深度**分层：只取类体第一层（方法体在更深的一层）。
    · 类声明行上的构造参数属性（Kotlin 的 `class X(val y: Int)`）单独捞出来。
    """
    # 先剥掉注释与字符串字面量 —— 否则注释里的 `{` 会把深度数错。
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    text = re.sub(r'"(?:[^"\\]|\\.)*"', '""', text)
    methods, props = set(), set()
    depth = 0
    for line in text.splitlines():
        is_class_line = depth == 0 and re.match(
            r"\s*(?:public\s+|final\s+|open\s+|internal\s+)*class\s", line)
        if depth == 1 or is_class_line:
            if not re.search(r"\bprivate\b", line):
                methods.update(re.findall(method_re, line))
                props.update(re.findall(prop_re, line))
        depth += line.count("{") - line.count("}")
    return sorted(methods), sorted(props)


def kotlin_wait_api():
    """Kotlin `RoConsentWait` 的公开成员（方法名 + 属性名）。"""
    text = _read_text(KOTLIN_WAIT_PATH)
    if text is None:
        return None
    return _public_api(text, r"\bfun\s+(\w+)\s*\(", r"\bval\s+(\w+)\b")


def swift_wait_api():
    """Swift `RoConsentWait` 的公开成员（方法名 + 属性名）。"""
    text = _read_text(SWIFT_WAIT_PATH)
    if text is None:
        return None
    return _public_api(text, r"\bfunc\s+(\w+)\s*\(", r"\b(?:let|var)\s+(\w+)\b")

# 明确 **不在组件移植范围** 的 Kotlin 包（附原因）。
#
# 这两个包在 Swift 侧有对应物，但 **切分方式不同**，不属于「组件层」：
#   - host     → Swift 的 `RoCoreHost`（宿主执行层）；它同时被组件层依赖。
#   - telemetry→ Swift 的 `RoTelemetryKit`（遥测子系统）；类型切分与 Kotlin 不同名。
#
# 根包 `com.ro.core`（RoCore / RoState / RoPlan / …）是 **冻结的 Core ABI**，
# 由 `golden/core/vectors.json` 保证一致，**不在** 本脚本的对照范围内。
EXCLUDED_KOTLIN_PACKAGES = {
    "host": "宿主执行层（Swift 侧为 RoCoreHost）",
    "telemetry": "遥测子系统（Swift 侧为 RoTelemetryKit）",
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

    # ---- 适配器 SPI 的「同意钩子」：两端必须逐条对应 --------------------------
    #
    # 为什么单独对照（不并进上面的类型对照）：
    #   · 组件层的类型是「一一对应」的，但**适配器 SPI 两端本来就不同构**
    #     （Kotlin 有 `RoContext` / `RoAdapterDeclaration` / `RoIosPlatformGuard`，
    #     Swift 侧没有）→ 类型级对照在这里**不适用**；
    #   · 但**同意钩子必须逐条对应**：它是宿主与适配器之间**唯一**的停用通道
    #     （`spec/gate-semantics.md` §5.4 · 不变量 G-8）。
    #     两端方法名不一致 = 某一端的适配器**收不到**停用通知，
    #     而**没有任何机制会发现**（宿主那端只是 `as? RoConsentHook` 判一次
    #     → 不匹配就**静默 no-op**）。
    kotlin_hook = kotlin_hook_methods()
    swift_hook = swift_hook_methods()
    if kotlin_hook is None:
        missing.append("适配器 SPI：找不到 Kotlin 的 RoConsentHook（%s）"
                       % os.path.relpath(KOTLIN_HOOK_PATH, REPO_ROOT).replace("\\", "/"))
    elif not kotlin_hook:
        missing.append("适配器 SPI：Kotlin 的 RoConsentHook **一个方法都没有**（空集合必须判红）")
    if swift_hook is None:
        missing.append("适配器 SPI：找不到 Swift 的 RoConsentHook（%s）"
                       % os.path.relpath(SWIFT_HOOK_PATH, REPO_ROOT).replace("\\", "/"))
    elif not swift_hook:
        missing.append("适配器 SPI：Swift 的 RoConsentHook **一个方法都没有**（空集合必须判红）")
    if kotlin_hook and swift_hook:
        if kotlin_hook != swift_hook:
            missing.append("适配器 SPI：同意钩子的方法两端不一致 —— Kotlin %s vs Swift %s"
                           % (kotlin_hook, swift_hook))
        else:
            print("[一致] 适配器同意钩子（RoConsentHook）两端方法一一对应 → %s"
                  % ", ".join(kotlin_hook))
            # 负向对照：把 Swift 侧的一个钩子方法改名，再走**同一条**抽取路径。
            # 比对判不出差异 → 这个检查本身就是坏的 → 当场判红。
            hook_text = _read_text(SWIFT_HOOK_PATH) or ""
            victim = swift_hook[0] if swift_hook else ""
            mutated_hook = _hook_methods(
                hook_text.replace("func %s(" % victim, "func %sMutated(" % victim),
                r"public\s+protocol\s+RoConsentHook[^{]*\{(.*?)\n\}",
                r"\bfunc\s+(\w+)\s*\(") if victim else None
            if victim and mutated_hook == kotlin_hook:
                missing.append(
                    "适配器 SPI：**负向对照失败** —— 把 Swift 的 `%s` 改名后比对仍判为一致 → 检查本身坏了"
                    % victim)
            elif victim:
                print("[自检] 同意钩子的比对能分辨漂移（改名后的负向样本被判为不一致）")

    # ---- 宿主层「同意等待计时器」：两端必须逐条对应 --------------------------
    #
    # 为什么单独对照（`host` 包不在类型级对照范围内）：
    #   它是 `spec/gate-semantics.md` §5.5「同意超时」在端上的**唯一**实现 ——
    #   两端一旦漂移，那一端的超时**永远不会发生**，
    #   而**没有任何机制会发现**（超时不改任何行为，只少一条 `ro.consent.state`）。
    kotlin_wait = kotlin_wait_api()
    swift_wait = swift_wait_api()
    if kotlin_wait is None:
        missing.append("同意等待计时器：找不到 Kotlin 的 RoConsentWait（%s）"
                       % os.path.relpath(KOTLIN_WAIT_PATH, REPO_ROOT).replace("\\", "/"))
    elif not kotlin_wait[0] and not kotlin_wait[1]:
        missing.append("同意等待计时器：Kotlin 的 RoConsentWait **一个公开成员都没有**（空集合必须判红）")
    if swift_wait is None:
        missing.append("同意等待计时器：找不到 Swift 的 RoConsentWait（%s）"
                       % os.path.relpath(SWIFT_WAIT_PATH, REPO_ROOT).replace("\\", "/"))
    elif not swift_wait[0] and not swift_wait[1]:
        missing.append("同意等待计时器：Swift 的 RoConsentWait **一个公开成员都没有**（空集合必须判红）")
    if kotlin_wait and swift_wait:
        if kotlin_wait != swift_wait:
            missing.append("同意等待计时器：两端公开成员不一致 —— Kotlin %s vs Swift %s"
                           % (kotlin_wait, swift_wait))
        else:
            print("[一致] 同意等待计时器（RoConsentWait）两端公开成员一一对应 → 方法 %s / 属性 %s"
                  % (", ".join(kotlin_wait[0]), ", ".join(kotlin_wait[1])))
            # 负向对照：把 Swift 侧的一个方法改名，再走**同一条**抽取 + 比对路径。
            # 比对判不出差异 → 这个检查本身就是坏的 → 当场判红。
            wait_text = _read_text(SWIFT_WAIT_PATH) or ""
            victim = swift_wait[0][0] if swift_wait[0] else ""
            mutated = _public_api(
                wait_text.replace("func %s(" % victim, "func %sMutated(" % victim),
                r"\bfunc\s+(\w+)\s*\(", r"\b(?:let|var)\s+(\w+)\b") if victim else None
            if victim and mutated == kotlin_wait:
                missing.append(
                    "同意等待计时器：**负向对照失败** —— 把 Swift 的 `%s` 改名后比对仍判为一致 → 检查本身坏了"
                    % victim)
            elif victim:
                print("[自检] 同意等待计时器的比对能分辨漂移（改名后的负向样本被判为不一致）")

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
