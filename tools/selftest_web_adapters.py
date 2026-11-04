#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Web 端适配器门禁的**变异自检**（主计划 T7.5）。

为什么需要它
------------
守卫自己全绿 **不等于** 它真的会红。
一条从没被触发过的检查，和一条根本没有的检查，**在结果上长得一模一样**。

所以本文件对门禁的每一轮各造一个「假仓库树」，注入一个具体缺陷，
要求守卫 **当场报红** **并且点名正确的理由**；
同时用一批「必须保持绿」的对照钉住误报边界。

⚠️ **负向用例必须断言输出点名了正确的理由**
   —— 只断言「返回码非 0」的话，守卫**因为别的理由**红了也算过，
   那就证明不了「这一条断言真的会红」。

⚠️ **空集合必须判红**
   —— 「扫了 0 个文件」的守卫返回 0，看起来和「全部检查通过」完全一样。

⚠️ **对照用例同样重要**
   —— 「会误报的门禁比没有门禁更坏」：被人忽略的门禁，连真漂移也一起放过。
   下面那批对照专门钉住两条边界：
     · **注释里的违规字样不算违规**（剥注释是 `tools/tsscan.py` 的职责）
     · **`test/` 里的违规字样不算违规**（红线只管出货代码）

用法
----
    python tools/selftest_web_adapters.py

不需要 node —— 本自检只验**静态断言**（红线 / 对账 / 接线），
单测真跑那一环由 `scripts/check-web-adapters.sh` 自己负责。
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# ---------------------------------------------------------------------------
# 临时树要装哪些文件
# ---------------------------------------------------------------------------
#
# ⚠️ **临时树必须包含被测对象读到的每一个文件** ——
#    漏一个 → 基线在临时树里就红 → 整套变异验证失去意义
#    （而「基线红」会被误读成「变异没抓住」）。
#
# ⚠️ **共用模块也要进临时树** —— 检查器 import `tools/tsscan.py`，
#    漏了它 → 临时树里报「No module named tsscan」→ **基线红**。

FILES = [
    "tools/check_web_adapters.py",
    # ⚠️ 共用模块（检查器 import 它）。
    "tools/tsscan.py",
    "spec/sdk-enum.json",
    "spec/adapter-enum.json",
    ".github/workflows/ci.yml",
    "scripts/run-all.sh",
]

DIRS = [
    "adapters/adapter-api-ts/src",
    "adapters/adapters-web",
]

#: 两个适配器包在临时树里的相对位置（供变异函数定位）。
GA4 = "adapters/adapters-web/ro-adapter-ga4-web"
FB = "adapters/adapters-web/ro-adapter-facebook-pixel-web"


def build_tree(dest: str) -> None:
    """把最小可用的仓库树装到 `dest`。"""
    for rel in FILES:
        src = os.path.join(ROOT, rel)
        dst = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    for rel in DIRS:
        shutil.copytree(
            os.path.join(ROOT, rel), os.path.join(dest, rel), dirs_exist_ok=True
        )


# ---------------------------------------------------------------------------
# 跑一轮检查
# ---------------------------------------------------------------------------

def run_round(tree: str, round_name: str):
    cmd = [
        sys.executable,
        "-X",
        "utf8",
        os.path.join(tree, "tools", "check_web_adapters.py"),
        round_name,
        "--root",
        tree,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# ---------------------------------------------------------------------------
# 变异工具
# ---------------------------------------------------------------------------

def patch(tree: str, relative: str, old: str, new: str) -> None:
    path = os.path.join(tree, relative)
    with io.open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if old not in text:
        raise AssertionError("变异锚点没命中：%s 里的 %r" % (relative, old[:60]))
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace(old, new))


def append_to(tree: str, relative: str, text: str) -> None:
    path = os.path.join(tree, relative)
    with io.open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(text)


def write_file(tree: str, relative: str, text: str) -> None:
    path = os.path.join(tree, relative)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def edit_json(tree: str, relative: str, mutate) -> None:
    path = os.path.join(tree, relative)
    with io.open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    mutate(data)
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def _find_sdk(data, sdk_id):
    for sdk in data["sdks"]:
        if sdk.get("sdk_id") == sdk_id:
            return sdk
    raise AssertionError("枚举表里没有 sdk_id=%r" % sdk_id)


def _find_adapter(data, artifact):
    for adapter in data["adapters"]:
        if adapter.get("artifact") == artifact:
            return adapter
    raise AssertionError("枚举表里没有 artifact=%r" % artifact)


# ---------------------------------------------------------------------------
# 变异用例
# ---------------------------------------------------------------------------
#
# 每条 = (名称, 轮, 期望输出里出现的理由, 变异函数)
#
# ⚠️ **期望的理由必须具体** —— 只写 "FAIL" 的话，
#    守卫**因为别的理由**红了也算过。

# ---- 接线 -------------------------------------------------------------------

def m_ci_unwire(tree):
    """CI 接线被删了。"""
    patch(
        tree,
        ".github/workflows/ci.yml",
        "        run: bash scripts/check-web-adapters.sh\n",
        "",
    )


def m_run_all_unwire(tree):
    """本地全量门禁的接线被删了。"""
    patch(
        tree,
        "scripts/run-all.sh",
        'run_one "check-web-adapters.sh"',
        'run_one "check-web-adapters-disabled.sh"',
    )


def m_ci_double_wire(tree):
    """CI 接线接了两处。"""
    patch(
        tree,
        ".github/workflows/ci.yml",
        "        run: bash scripts/check-web-adapters.sh\n",
        "        run: bash scripts/check-web-adapters.sh\n"
        "        run: bash scripts/check-web-adapters.sh\n",
    )


# ---- 枚举表 -----------------------------------------------------------------

def m_sdk_id_duplicate(tree):
    """两个 SDK 用了同一个 `sdk_id` → 编号只增不复用这条破了。"""
    def mutate(data):
        _find_sdk(data, 10)["sdk_id"] = 9
    edit_json(tree, "spec/sdk-enum.json", mutate)


def m_adapter_unknown_sdk(tree):
    """适配器指向一个没登记的 `sdk_id`。"""
    def mutate(data):
        _find_adapter(data, "ro-adapter-ga4-web")["sdk_id"] = 77
    edit_json(tree, "spec/adapter-enum.json", mutate)


def m_two_web_adapters(tree):
    """同一个 SDK 有两个 web 适配器。"""
    def mutate(data):
        data["adapters"].append({
            "adapter_id": 20,
            "artifact": "ro-adapter-ga4-web-2",
            "sdk_id": 9,
            "platform": "web",
        })
    edit_json(tree, "spec/adapter-enum.json", mutate)


def m_drop_web_anchor(tree):
    """web SDK 没有了「怎么初始化」的结构化事实。"""
    def mutate(data):
        sdk = _find_sdk(data, 9)
        sdk["init_anchors"] = [
            a for a in sdk.get("init_anchors", [])
            if a.get("platform") != "web"
        ]
    edit_json(tree, "spec/sdk-enum.json", mutate)


def m_sdks_empty(tree):
    """SDK 表被清空 → 空集合必须判红。"""
    edit_json(tree, "spec/sdk-enum.json", lambda d: d.__setitem__("sdks", []))


# ---- 三方对账 ---------------------------------------------------------------

def m_src_sdk_id_drift(tree):
    """源码里声明的 `sdk_id` 与枚举表对不上。"""
    patch(tree, GA4 + "/src/index.ts", "const SDK_ID = 9;", "const SDK_ID = 11;")


def m_src_sdk_id_unreadable(tree):
    """源码里的 `sdk_id` 常量改名了 → 守卫**读不出来** = 这条断言从此永不红。"""
    patch(
        tree, GA4 + "/src/index.ts", "const SDK_ID = 9;", "const SDK_IDENT = 9;"
    )


def m_anchor_method_mismatch(tree):
    """枚举表登记的方法名与源码里实际调的对不上。

    ⚠️ 这个变异**刻意**留一个无关的 `"config"` 字面量 ——
       松散判定（「这个字面量在源码里出现过」）会因此**通过**，
       而收紧后的判定（「它是不是调用 `gtag` 时的实参」）必须**报红**。
       → 它守的就是「这一条断言不是空转」这件事。
    """
    patch(tree, GA4 + "/src/index.ts", '"config"', '"configure"')
    append_to(tree, GA4 + "/src/index.ts", '\nconst label = "config";\n')


def m_anchor_symbol_mismatch(tree):
    """枚举表登记的入口符号与源码里实际调的对不上。"""
    def mutate(data):
        for anchor in _find_sdk(data, 9).get("init_anchors", []):
            if anchor.get("platform") == "web":
                anchor["symbol"] = "gtagX"
                return
        raise AssertionError("ga4 没有 web 锚点")
    edit_json(tree, "spec/sdk-enum.json", mutate)


def m_own_spi_definition(tree):
    """适配器自己定义了一份 `RoAdapter`。"""
    append_to(
        tree,
        GA4 + "/src/index.ts",
        "\nexport interface RoAdapter {\n  readonly sdkId: number;\n}\n",
    )


def m_no_spi_import(tree):
    """适配器不从 SPI 引入接口。"""
    patch(
        tree,
        GA4 + "/src/index.ts",
        '"../../../adapter-api-ts/src/index.ts"',
        '"../../../adapter-api-ts/src/other.ts"',
    )


def m_second_spi(tree):
    """SPI 出现了第二份定义。"""
    write_file(
        tree,
        GA4 + "/src/second-spi.ts",
        "export interface RoAdapter {\n  readonly sdkId: number;\n}\n",
    )


def m_adapter_no_test(tree):
    """适配器一个测试都没有。"""
    shutil.rmtree(os.path.join(tree, GA4, "test"))


def m_no_orchestration_test(tree):
    """「初始化时机可编排」的端到端用例被删了 → 验收标准之二静默落空。"""
    os.remove(
        os.path.join(tree, "adapters", "adapters-web", "test", "orchestration.test.ts")
    )


def m_pkg_no_test_script(tree):
    """package.json 里没有 `test` 脚本 → 「怎么跑它的测试」没落在仓里。"""
    def mutate(data):
        data["scripts"] = {}
    edit_json(tree, GA4 + "/package.json", mutate)


# ---- 红线 -------------------------------------------------------------------

def m_redline_consent(tree):
    """R1：适配器自行判断同意状态（第二个门闩）。"""
    append_to(tree, GA4 + "/src/index.ts", "\nconst consent = true;\n")


def m_redline_clock(tree):
    """R2：适配器读取系统时钟。"""
    append_to(tree, GA4 + "/src/index.ts", "\nconst startedAt = Date.now();\n")


def m_redline_network(tree):
    """R3：适配器自己发网络请求。"""
    append_to(
        tree,
        GA4 + "/src/index.ts",
        '\nconst response = fetch("https://example.com/collect");\n',
    )


def m_redline_sdk_branch(tree):
    """R4：适配器按 `sdk_id` 分支。"""
    append_to(tree, GA4 + "/src/index.ts", "\nif (sdkId === 9) { /* 分支 */ }\n")


def m_redline_other_sdk(tree):
    """R5：适配器调用了别的 SDK 的初始化入口。"""
    append_to(tree, GA4 + "/src/index.ts", '\nfbq("init", "1234567890");\n')


MUST_FAIL = [
    ("W1 CI 接线被删了", "wiring", "没接进流水线", m_ci_unwire),
    ("W2 本地全量门禁的接线被删了", "wiring", "本地全量门禁跑不到它", m_run_all_unwire),
    ("W3 CI 接线接了两处", "wiring", "2 处", m_ci_double_wire),
    ("T1 两个 SDK 用了同一个 sdk_id", "tables", "重复", m_sdk_id_duplicate),
    ("T2 适配器指向未登记的 sdk_id", "tables", "指向未登记的 sdk_id", m_adapter_unknown_sdk),
    ("T3 同一个 SDK 有两个 web 适配器", "tables", "个 web 适配器", m_two_web_adapters),
    ("T4 web SDK 没有了 init_anchors", "tables", "init_anchors", m_drop_web_anchor),
    ("T5 SDK 表被清空（空集合必须判红）", "tables", "一个 SDK 都没有", m_sdks_empty),
    ("I1 源码里的 sdk_id 与枚举表对不上", "impl", "源码声明的 sdk_id 是", m_src_sdk_id_drift),
    ("I2 源码里的 sdk_id 常量读不出来（死模式）", "impl",
     "读不出适配器声明的 sdk_id", m_src_sdk_id_unreadable),
    ("I3 初始化锚点的方法名对不上", "impl", "找不到对应的调用", m_anchor_method_mismatch),
    ("I4 初始化锚点的符号对不上", "impl", "这个入口", m_anchor_symbol_mismatch),
    ("I5 适配器自己定义了一份 RoAdapter", "impl", "自己定义", m_own_spi_definition),
    ("I6 适配器不从 SPI 引入接口", "impl", "引入 SPI", m_no_spi_import),
    ("I7 SPI 出现了第二份定义", "impl", "第二处", m_second_spi),
    ("I8 适配器一个测试都没有", "impl", "一个测试都没有", m_adapter_no_test),
    ("I9 package.json 里没有 test 脚本", "impl", "没有 test", m_pkg_no_test_script),
    ("I10 「初始化时机可编排」的端到端用例被删了", "impl",
     "初始化时机可编排", m_no_orchestration_test),
    ("R1 红线：自行判断同意状态", "redlines", "违反红线 R1", m_redline_consent),
    ("R2 红线：读取系统时钟", "redlines", "违反红线 R2", m_redline_clock),
    ("R3 红线：自己发网络请求", "redlines", "违反红线 R3", m_redline_network),
    ("R4 红线：按 sdk_id 分支", "redlines", "违反红线 R4", m_redline_sdk_branch),
    ("R5 红线：调用别的 SDK 的入口", "redlines", "调用了**别的** SDK 的初始化入口", m_redline_other_sdk),
]

#: **必须保持绿**的对照（无害的改动不得被误报）。
MUST_PASS = [
    ("N1 注释里出现 consent（剥注释必须生效）", "redlines",
     lambda tree: append_to(
         tree, GA4 + "/src/index.ts",
         "\n// 这里**不**判断 consent 状态 —— 那是 RO Core 的职责。\n")),
    ("N2 注释里出现 Date.now（剥注释必须生效）", "redlines",
     lambda tree: append_to(
         tree, FB + "/src/index.ts",
         "\n// 适配器不读 Date.now() —— 超时预算由宿主算好后传进来。\n")),
    ("N3 注释里出现 fetch（剥注释必须生效）", "redlines",
     lambda tree: append_to(
         tree, GA4 + "/src/index.ts",
         "\n// 不自己 fetch() 发请求 —— 第三方脚本片段由页面加载。\n")),
    ("N4 注释里出现 sdkId === 10（剥注释必须生效）", "redlines",
     lambda tree: append_to(
         tree, FB + "/src/index.ts",
         "\n// 不写 sdkId === 10 这种分支（排期决策不在公开仓）。\n")),
    ("N5 测试文件里出现 consent（红线只管出货代码）", "redlines",
     lambda tree: append_to(
         tree, "adapters/adapters-web/test/orchestration.test.ts",
         "\n// 这个用例关心「同意（consent）之后才初始化」—— 测试代码可以自由谈论这些。\n")),
    ("N6 SPI 文件加一段无害注释（唯一真源仍只有一处）", "impl",
     lambda tree: append_to(
         tree, "adapters/adapter-api-ts/src/index.ts",
         "\n// 这是一段无害的注释。\n")),
    ("N7 新增一个与 web 无关的 SDK（表不该因此变红）", "tables",
     lambda tree: edit_json(
         tree, "spec/sdk-enum.json",
         lambda d: d["sdks"].append({
             "sdk_id": 11,
             "id": "kochava",
             "display_name": "Kochava",
             "category": "attribution",
             "managed": False,
             "requires_consent_by_default": True,
             "coordinates": {"maven": "com.kochava.tracker:tracker-android"},
             "init_anchors": [{
                 "platform": "android",
                 "symbol": "com.kochava.tracker.Kochava",
                 "method": "initWithUniversalLink",
                 "signature": "initWithUniversalLink(String, TrackerCallback)",
             }],
         }))),
]


def main() -> int:
    hits = 0
    # ⚠️ **基线也算一条** —— 「未变异的树全绿」是其余用例**有意义**的前提。
    #    基线红 → 整套变异验证失去意义（而「基线红」会被误读成「变异没抓住」）。
    total = len(MUST_FAIL) + len(MUST_PASS) + 1
    passed = 0

    with tempfile.TemporaryDirectory(prefix="ro-web-selftest-") as tmp:
        pristine = os.path.join(tmp, "pristine")
        build_tree(pristine)

        # ---- 基线：原始树必须**全绿** ------------------------------------
        for round_name in ("wiring", "tables", "impl", "redlines"):
            rc, out = run_round(pristine, round_name)
            if rc != 0:
                print("[FAIL] 基线：%s 轮在**未变异**的树上就红了 —— 临时树不完整"
                      % round_name)
                print(out)
                return 1
        passed += 1
        print("[PASS] 基线：四轮在未变异的树上全绿")

        # ---- 必须报红的用例 ----------------------------------------------
        for name, round_name, marker, mutate in MUST_FAIL:
            tree = os.path.join(tmp, "case-%02d" % (hits + 1))
            shutil.copytree(pristine, tree, dirs_exist_ok=True)
            try:
                mutate(tree)
            except AssertionError as exc:
                print("[FAIL] %s：变异没能施加（%s）" % (name, exc))
                hits += 1
                continue

            rc, out = run_round(tree, round_name)
            if rc == 0:
                print("[FAIL] %s：守卫**没有报红** —— 这一条断言是空转的" % name)
                hits += 1
                continue
            if marker not in out:
                print("[FAIL] %s：守卫报红了，但**没点名正确的理由**"
                      "（期望输出里出现 %r）" % (name, marker))
                print(out[:800])
                hits += 1
                continue
            passed += 1
            print("[PASS] %s：报红且点名了「%s」" % (name, marker))

        # ---- 必须保持绿的对照 --------------------------------------------
        for name, round_name, mutate in MUST_PASS:
            tree = os.path.join(tmp, "neg-%02d" % (passed + 1))
            shutil.copytree(pristine, tree, dirs_exist_ok=True)
            try:
                mutate(tree)
            except AssertionError as exc:
                print("[FAIL] %s：对照没能施加（%s）" % (name, exc))
                hits += 1
                continue

            rc, out = run_round(tree, round_name)
            if rc != 0:
                print("[FAIL] %s：守卫**误报**了 —— 会误报的门禁比没有门禁更坏" % name)
                print(out[:800])
                hits += 1
                continue
            passed += 1
            print("[PASS] %s：保持绿（未误报）" % name)

    print("\nSCAN\tpassed=%d\thits=%d\ttotal=%d" % (passed, hits, total))
    if hits:
        print("[FAIL] Web 适配器门禁自检未通过 —— %d/%d 条用例没达到预期"
              % (hits, total))
        return 1
    print("[PASS] Web 适配器门禁自检通过（%d/%d 条用例全部达到预期）" % (passed, total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
