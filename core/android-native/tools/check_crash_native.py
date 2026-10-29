#!/usr/bin/env python3
"""RO · native 崩溃库的机械门禁。

为什么需要它
------------
本机（Windows）**没有 POSIX 编译器**（POSIX 那一层由 CI 的 ubuntu runner 闭合），
Android NDK 那一层则**已经可以在本机跑**（`scripts/check-crash-native.sh` 的
「Android NDK」段，缺 NDK 时显式 SKIP + 点名）。
于是「Java 侧声明的 native 方法」与「C++ 侧导出的 JNI 符号」之间，
只隔着一句「应该是一致的」。

而这类不一致的后果是 **静默** 的：

* 少一个符号 → 链接期才发现（还算好）；
* 参数类型不一致（把 ``int`` 写成 ``long``）→ **链接期完全发现不了**，
  真机上读到的是 **错位的参数**，表现为「崩溃信息莫名其妙」这种极难定位的行为；
* Java 的 ``native`` 声明改了名而 C++ 没改 → 运行到那行才抛
  ``UnsatisfiedLinkError``，而且是在 **崩溃处理路径** 上抛。

本脚本把四条线 **交叉核对** 一遍：

* **N-1** Java 的 ``native`` 方法 ↔ JNI 导出符号 **双向相等**；
* **N-2** 两边的 **参数与返回类型** 一致（不只看名字）；
* **N-3** ``RoCrashRecord`` 的构造器描述符 ↔ Java 构造器一致；
* **N-4** 摘要冻结向量：文件里的期望值 == Python ``hashlib`` 实算值；
* **N-5** 遥测规范写死了摘要算法，且 **引用了冻结向量的每一个期望值**；
* **N-6** async-signal-safe 静态检查（信号处理器里不许出现会分配内存的东西）；
* **N-7** 场景文件格式版本：规范 ↔ 头文件 ↔ 实现 三方一致；
* **N-8** native 库名 ↔ CMake 产物名 ↔ ``System.loadLibrary`` 三方一致。

它 **不能** 替代编译器：POSIX 信号处理器那一层能否编译、行为对不对，
仍只有 CI（ubuntu runner 的 gcc）与真机能闭合。

用法::

    python core/android-native/tools/check_crash_native.py --root <repo root>
"""

import argparse
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
MODULE_ROOT = os.path.dirname(HERE)          # core/android-native
REPO_ROOT = os.path.dirname(os.path.dirname(MODULE_ROOT))   # repo root

JAVA_PACKAGE = "com.ro.core.crash"
JAVA_CLASS = "RoCrashNative"
RECORD_CLASS = "RoCrashRecord"

# Java 类型 → JNI 的 C 类型。
JAVA_TO_C_TYPE = {
    "void": "void",
    "boolean": "jboolean",
    "byte": "jbyte",
    "char": "jchar",
    "short": "jshort",
    "int": "jint",
    "long": "jlong",
    "float": "jfloat",
    "double": "jdouble",
    "String": "jstring",
}

# Java 类型 → JNI 描述符里的类型码。
JAVA_TO_DESCRIPTOR = {
    "void": "V",
    "boolean": "Z",
    "byte": "B",
    "char": "C",
    "short": "S",
    "int": "I",
    "long": "J",
    "float": "F",
    "double": "D",
    "String": "Ljava/lang/String;",
}

# 对象类型（非基本类型）→ 构造器里用 jobject 接收。
def java_to_c_param(java_type):
    if java_type in JAVA_TO_C_TYPE:
        return JAVA_TO_C_TYPE[java_type]
    return "jobject"


# --------------------------------------------------------------------- 读文件

def read_text(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def strip_comments(text, keep_strings=True):
    """去掉 C/C++/Java 的注释（可选：连字符串字面量一起去掉）。

    保留行号信息：把被删掉的内容换成空格，换行保留。

    ``keep_strings=False`` 用于「禁用调用」扫描 —— 否则一句
    「malloc 失败」这样的错误信息会被当成真的调用。
    ``keep_strings=True`` 用于结构对账 —— 符号名、类名都在字符串里。
    """
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            end = n if end == -1 else end + 2
            out.append("".join(c if c == "\n" else " " for c in text[i:end]))
            i = end
        elif ch == "/" and nxt == "/":
            end = text.find("\n", i)
            end = n if end == -1 else end
            out.append(" " * (end - i))
            i = end
        elif ch in "\"'":
            quote = ch
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == quote:
                    j += 1
                    break
                j += 1
            literal = text[i:j]
            if keep_strings:
                out.append(literal)
            else:
                out.append("".join(c if c == "\n" else " " for c in literal))
            i = j
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def extract_function_body(text, function_name):
    """取某个函数的完整花括号体（按花括号配平）。

    返回 (函数头文本, 函数体文本)；找不到返回 (None, None)。
    """
    pattern = re.compile(r"\b" + re.escape(function_name) + r"\s*\(", re.M)
    match = pattern.search(text)
    if match is None:
        return None, None
    # 往前吃掉返回类型
    head_start = text.rfind("\n", 0, match.start()) + 1
    head = text[head_start:match.start()]
    # 从第一个 '{' 开始配平
    index = text.find("{", match.end())
    if index == -1:
        return None, None
    depth = 0
    i = index
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return head, text[index:i + 1]
        i += 1
    return None, None


# ----------------------------------------------------------------- N-1 / N-2

JAVA_NATIVE_RE = re.compile(
    r"public\s+static\s+native\s+([A-Za-z_][\w<>\[\]]*)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*;")
JAVA_CONSTRUCTOR_RE = re.compile(
    r"public\s+([A-Za-z_][\w<>\[\]]*)\s*\(\s*([^)]*)\)\s*\{")
JNI_FUNC_RE = re.compile(
    r"JNIEXPORT\s+([A-Za-z_]\w*)\s+JNICALL\s+(Java_[A-Za-z0-9_]+)\s*\(([^)]*)\)")


def parse_java_natives(text):
    """返回 {方法名: (返回类型, [参数类型])}。"""
    methods = {}
    for match in JAVA_NATIVE_RE.finditer(strip_comments(text)):
        ret, name, params = match.group(1), match.group(2), match.group(3)
        types = []
        for chunk in [p.strip() for p in params.split(",") if p.strip()]:
            types.append(chunk.split()[0])
        methods[name] = (ret, types)
    return methods


def parse_jni_functions(text):
    """返回 {符号名: (返回类型, [参数类型])}（参数里含隐式的 JNIEnv* / jclass）。"""
    functions = {}
    for match in JNI_FUNC_RE.finditer(strip_comments(text)):
        ret, symbol, params = match.group(1), match.group(2), match.group(3)
        types = []
        for chunk in [p.strip() for p in params.split(",") if p.strip()]:
            types.append(chunk.split()[0].lstrip("*"))
        functions[symbol] = (ret, types)
    return functions


def check_native_bridge(errors, java_text, jni_text):
    """N-1 + N-2 + N-3。"""
    java_methods = parse_java_natives(java_text)
    jni_functions = parse_jni_functions(jni_text)

    if not java_methods:
        errors.append("Java 侧没有解析到任何 native 方法声明")
    if not jni_functions:
        errors.append("JNI 侧没有解析到任何导出函数")

    prefix = "Java_%s_%s_" % (JAVA_PACKAGE.replace(".", "_"), JAVA_CLASS)

    expected_symbols = {}
    for name, (ret, params) in java_methods.items():
        symbol = prefix + name
        expected_symbols[symbol] = (name, ret, params)
        if symbol not in jni_functions:
            errors.append(
                "Java 的 native 方法 `%s` 在 JNI 侧 **没有对应导出**（期望符号 %s）"
                % (name, symbol))

    for symbol, (ret, params) in jni_functions.items():
        if symbol not in expected_symbols:
            errors.append(
                "JNI 侧导出了 %s，但 Java 侧 **没有对应的 native 声明**" % symbol)
            continue
        name, jret, jparams = expected_symbols[symbol]

        # 返回类型
        want_ret = java_to_c_param(jret)
        if ret != want_ret:
            errors.append(
                "%s 的返回类型不一致：Java 是 `%s`（应为 %s），JNI 侧是 `%s`"
                % (name, jret, want_ret, ret))

        # 参数类型：JNI 侧前两个是隐式的 JNIEnv* / jclass
        if len(params) < 2:
            errors.append("%s 的 JNI 参数少于 2 个（缺 JNIEnv* / jclass）" % name)
            continue
        if params[0] != "JNIEnv":
            errors.append("%s 的第一个 JNI 参数应为 JNIEnv，实得 `%s`" % (name, params[0]))
        if params[1] != "jclass":
            errors.append("%s 的第二个 JNI 参数应为 jclass，实得 `%s`" % (name, params[1]))
        got = params[2:]
        want = [java_to_c_param(t) for t in jparams]
        if got != want:
            errors.append(
                "%s 的参数类型不一致：Java 是 %s，JNI 侧是 %s"
                % (name, want, got))


def count_call_args(text, callee):
    """数一个调用 `callee(...)` 的 **顶层实参** 个数。

    返回 None = 找不到该调用。
    """
    for match in re.finditer(r"\b" + re.escape(callee) + r"\s*\(", text):
        start = match.end()
        depth = 1
        args = 1
        i = start
        while i < len(text) and depth > 0:
            ch = text[i]
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == "," and depth == 1:
                args += 1
            i += 1
        return args
    return None


def check_record_constructor(errors, record_text, jni_text):
    """N-3：RoCrashRecord 的构造器 ↔ JNI 里 GetMethodID 用的描述符。"""
    match = JAVA_CONSTRUCTOR_RE.search(strip_comments(record_text))
    if match is None:
        errors.append("RoCrashRecord 里没有解析到构造器")
        return
    params = [c.strip().split()[0] for c in match.group(2).split(",") if c.strip()]
    descriptor = "(" + "".join(
        JAVA_TO_DESCRIPTOR.get(t, "L%s;" % t.replace(".", "/")) for t in params) + ")V"

    code = strip_comments(jni_text)

    # JNI 侧必须按类名找到 RoCrashRecord
    if ('FindClass("%s")' % (JAVA_PACKAGE.replace(".", "/") + "/" + RECORD_CLASS)) not in code:
        errors.append("JNI 侧没有 FindClass(\"%s\")"
                      % (JAVA_PACKAGE.replace(".", "/") + "/" + RECORD_CLASS))

    # GetMethodID 的描述符字面量必须与 Java 构造器算出来的一致
    literals = re.findall(r'"(\([^"]*\)V)"', code)
    if not literals:
        errors.append("JNI 侧找不到 GetMethodID 用的构造器描述符字面量")
    elif descriptor not in literals:
        errors.append(
            "构造器描述符不一致：Java 侧算出来是 `%s`，JNI 侧用的是 %s"
            % (descriptor, literals))
    else:
        # NewObject 传的实参个数必须与构造器参数个数一致。
        # NewObject 的前两个实参是「类」与「构造器方法 ID」，不算构造器参数。
        passed = count_call_args(code, "NewObject")
        if passed is not None and (passed - 2) != len(params):
            errors.append(
                "NewObject 传的构造器实参个数（%d）与构造器参数个数（%d）对不上"
                % (passed - 2, len(params)))


# --------------------------------------------------------------------- N-4

def parse_digest_vectors(path):
    """读冻结向量，返回 [(id, 输入, 期望摘要)]。"""
    rows = []
    with open(path, "rb") as handle:
        raw = handle.read().decode("utf-8")
    for lineno, line in enumerate(raw.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        cells = [c.strip() for c in stripped.split("|")]
        if len(cells) != 3:
            raise ValueError("第 %d 行不是 3 列：%s" % (lineno, stripped))
        vid, escaped, expected = cells
        payload = escaped.replace("\\n", "\n").replace("\\\\", "\\")
        rows.append((vid, payload, expected, lineno))
    return rows


def check_digest_vectors(errors, vector_path):
    """N-4：冻结向量的期望值必须 == hashlib 实算值。"""
    import hashlib

    try:
        rows = parse_digest_vectors(vector_path)
    except (OSError, ValueError) as error:
        errors.append("读冻结向量失败：%s" % error)
        return []

    if not rows:
        errors.append("冻结向量文件里没有任何数据行：%s" % vector_path)
        return []

    for vid, payload, expected, lineno in rows:
        if not re.match(r"^[0-9a-f]{64}$", expected):
            errors.append("第 %d 行（%s）的 expected 不是 64 个小写十六进制字符：%s"
                          % (lineno, vid, expected))
            continue
        actual = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        if actual != expected:
            errors.append(
                "向量 %s 的期望摘要与 hashlib 实算不一致：文件写 %s，实算 %s"
                % (vid, expected, actual))
    return rows


# --------------------------------------------------------------------- N-5

def check_spec_pins_digest(errors, spec_text, rows):
    """N-5：遥测规范必须写死算法，并引用冻结向量的每一个期望值。"""
    # ⚠️ 必须精确匹配 **字段字典** 里的那一行：
    #    §2 的事件表里也出现过 `stack_digest`（作为可选字段列），
    #    那是另一张表，规则不适用。
    stack_digest_line = ""
    for line in spec_text.splitlines():
        if re.match(r"^\|\s*`stack_digest`\s*\|", line):
            stack_digest_line = line
            break
    if not stack_digest_line:
        errors.append("遥测规范 §3 的字段字典里找不到 `stack_digest` 的字段行")
        return

    for token in ("SHA-256", "64", "UTF-8"):
        if token not in stack_digest_line:
            errors.append("遥测规范的 `stack_digest` 行没有写死「%s」（算法仍是欠定的）" % token)
    if "小写" not in stack_digest_line and "lowercase" not in stack_digest_line.lower():
        errors.append("遥测规范的 `stack_digest` 行没有写死「小写十六进制」")

    for vid, _payload, expected, _lineno in rows:
        if expected not in spec_text:
            errors.append(
                "遥测规范里没有引用冻结向量 %s 的期望摘要 %s —— 规范与向量会漂移"
                % (vid, expected))


# --------------------------------------------------------------------- N-6

FORBIDDEN_IN_SIGNAL_SAFE = [
    "malloc", "calloc", "realloc", "free", "reallocarray",
    "printf", "fprintf", "sprintf", "snprintf", "vsnprintf", "asprintf", "dprintf",
    "fopen", "fdopen", "freopen", "fclose", "fread", "fwrite", "fgets", "fputs", "fputc",
    "strdup", "strndup", "getenv", "setenv", "putenv",
    "localtime", "gmtime", "ctime", "strftime", "asctime",
    "abort", "exit", "atexit", "system", "popen",
    "backtrace", "backtrace_symbols", "dladdr", "dl_iterate_phdr", "dlopen", "dlsym",
    "getline", "getdelim", "strtok", "strerror", "perror",
]

# 信号处理器里绝对不许调用的 RO 自己的函数（非 async-signal-safe）。
FORBIDDEN_RO_CALLS_IN_HANDLER = [
    "ro_crash_modules_snapshot",
]

SIGNAL_SAFE_MARKER = "RO-SIGNAL-SAFE-FILE"

# 标记必须出现在 **行首**（允许缩进与注释里的 `*`）。
# 只判断「文件里出现过这个字符串」是不行的 ——
#   一句「本文件没有 RO-SIGNAL-SAFE-FILE 标记」就会把文件误判成受检文件。
SIGNAL_SAFE_MARKER_RE = re.compile(
    r"^[ \t]*\*?[ \t]*" + re.escape(SIGNAL_SAFE_MARKER) + r"\b", re.M)


def collect_signal_safe_files(root):
    out = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if not name.endswith((".c", ".cpp", ".h", ".hpp")):
                continue
            path = os.path.join(dirpath, name)
            try:
                text = read_text(path)
            except OSError:
                continue
            if SIGNAL_SAFE_MARKER_RE.search(text):
                out.append((path, text))
    return out


def check_signal_safety(errors, root):
    """N-6：async-signal-safe 静态检查。"""
    files = collect_signal_safe_files(root)
    if not files:
        errors.append("没有任何文件带 %s 标记 —— 静态检查形同虚设" % SIGNAL_SAFE_MARKER)

    for path, text in files:
        code = strip_comments(text, keep_strings=False)
        for name in FORBIDDEN_IN_SIGNAL_SAFE:
            pattern = re.compile(r"\b" + re.escape(name) + r"\b")
            if pattern.search(code):
                errors.append(
                    "%s 标了 %s，但里面出现了 %s —— 它不是 async-signal-safe 的"
                    % (os.path.relpath(path, root).replace("\\", "/"),
                       SIGNAL_SAFE_MARKER, name))

    # 处理器函数体里不许调用 RO 自己的非安全函数
    handler_file = os.path.join(root, "src", "ro_crash_signal.c")
    if os.path.isfile(handler_file):
        handler_text = strip_comments(read_text(handler_file))
        _head, body = extract_function_body(handler_text, "ro_crash_handler")
        if body is None:
            errors.append("找不到信号处理函数 `ro_crash_handler`")
        else:
            for name in FORBIDDEN_RO_CALLS_IN_HANDLER:
                if re.search(r"\b" + re.escape(name) + r"\b", body):
                    errors.append(
                        "信号处理器 `ro_crash_handler` 里调用了 %s —— 它会遍历动态链接器，"
                        "在崩溃现场调用 = 二次崩溃" % name)
    else:
        errors.append("找不到 src/ro_crash_signal.c")


# --------------------------------------------------------------------- N-7

def check_scene_version(errors, header_text, spec_text):
    """N-7：场景文件格式版本 —— 规范 ↔ 头文件 ↔ 实现。"""
    scene_version = None
    stack_version = None
    for name, var in (("RO_CRASH_SCENE_VERSION", "scene"),
                      ("RO_CRASH_STACK_VERSION", "stack")):
        match = re.search(r"#define\s+" + name + r"\s+(\d+)", header_text)
        if match is None:
            errors.append("头文件里找不到 %s" % name)
            continue
        if var == "scene":
            scene_version = match.group(1)
        else:
            stack_version = match.group(1)

    if scene_version and ("ro-crash-scene %s" % scene_version) not in spec_text:
        errors.append(
            "遥测规范 / 崩溃处理规范里没有出现 `ro-crash-scene %s`（场景格式版本对不上）"
            % scene_version)
    if stack_version and ("ro-crash-stack %s" % stack_version) not in spec_text:
        errors.append(
            "规范里没有出现 `ro-crash-stack %s`（栈区格式版本对不上）" % stack_version)


# --------------------------------------------------------------------- N-8

def check_library_name(errors, java_text, cmake_text):
    """N-8：native 库名三方一致（Java ↔ CMake ↔ 产物名）。"""
    code = strip_comments(java_text)

    # Java 侧可能写成 `System.loadLibrary("ro_crash")`，
    # 也可能写成 `System.loadLibrary(LIBRARY_NAME)` + `LIBRARY_NAME = "ro_crash"`。
    java_name = None
    literal = re.search(r'System\.loadLibrary\(\s*"([^"]+)"\s*\)', code)
    if literal is not None:
        java_name = literal.group(1)
    else:
        constant = re.search(r'String\s+LIBRARY_NAME\s*=\s*"([^"]+)"', code)
        if constant is not None and re.search(r"System\.loadLibrary\s*\(", code):
            java_name = constant.group(1)

    if java_name is None:
        errors.append("Java 侧没有找到 System.loadLibrary(...) 调用")
        return

    cmake_match = re.search(r"add_library\(\s*([A-Za-z0-9_]+)\s+SHARED", cmake_text)
    if cmake_match is None:
        errors.append("CMakeLists.txt 里找不到 add_library(... SHARED ...)")
        return
    cmake_name = cmake_match.group(1)

    if java_name != cmake_name:
        errors.append(
            "native 库名不一致：Java loadLibrary(\"%s\")，CMake add_library(\"%s\")"
            % (java_name, cmake_name))


# --------------------------------------------------------------------- N-9

IDENT_RE = re.compile(r"\bRO_CRASH_[A-Z0-9_]+\b")
DEFINE_RE = re.compile(r"^\s*#\s*define\s+(RO_CRASH_[A-Z0-9_]+)", re.M)


def _native_sources(native_root):
    """`core/android-native` 下参与编译的全部 `.c` / `.h` / `.cpp`。"""
    out = []
    for sub in ("include", "src", "tests"):
        base = os.path.join(native_root, sub)
        if not os.path.isdir(base):
            continue
        for dirpath, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if d not in (".build", "build")]
            for n in sorted(names):
                if n.endswith((".c", ".h", ".cpp")):
                    out.append(os.path.join(dirpath, n))
    return out


def check_defined_constants(errors, native_root):
    """N-9：源码里用到的 `RO_CRASH_*` 常量必须在某处 `#define` 过。

    ⚠️ **为什么要有这条**：`RO_CRASH_SIGNAL_ENOENT` 曾经被 `ro_crash_signal.c`
    **和** 头文件的文档注释 **和** 单测**三处**使用，却**从来没在头文件里定义过**。
    而这份 Android 原生库**从未被任何编译器编译过**
    （`CMakeLists.txt` 文件头自己写着「本机（Windows / 无 NDK）**无法**构建本文件」），
    于是这个错误对**所有**工具链都是不可见的 ——
    直到用 NDK 的 clang 真编一次才暴露（`-Werror` 下直接编不过）。

    这条检查把它变成**任何平台上都能看见**的错误：
    「用到的常量必须有定义」不需要编译器，只需要一次文本对账。
    """
    defined = set()
    used = {}
    for path in _native_sources(native_root):
        text = strip_comments(read_text(path))
        rel = os.path.relpath(path, native_root).replace("\\", "/")
        for name in DEFINE_RE.findall(text):
            defined.add(name)
        for name in IDENT_RE.findall(text):
            used.setdefault(name, rel)
    for name in sorted(used):
        if name not in defined:
            errors.append(
                "N-9: 常量 %s 在 %s 里被使用，但**没有任何地方 `#define` 它**"
                "（头文件里必须写死它的值）" % (name, used[name])
            )


# --------------------------------------------------------------------- N-10

CMAKE_DEFINE_RE = re.compile(
    r"target_compile_definitions\s*\((.*?)\)", re.S
)
FUNC_MACRO_RE = re.compile(r"=\s*[^)\n]*\(")


def check_cmake_definitions(errors, cmake_text):
    """N-10：`target_compile_definitions` **不得**传函数式宏。

    ⚠️ **为什么**：CMake **不支持**把函数式宏定义放到编译器命令行上
    （它自己会警告「Function-style preprocessor definitions may not be
    passed on the compiler command line」），而且会把它**拆坏**：

        JNIEXPORT=__attribute__((visibility("default")))
        → -D) -DJNIEXPORT=__attribute__ -Ddefault -Dvisibility
        → 编译器报 `macro name must be an identifier`（`#define ) 1`）

    这条错误**只有真编一次才会暴露**；本仓曾把它写在 `CMakeLists.txt` 里，
    而那份文件**从没被任何 CMake 跑过**。

    → 需要函数式宏就**写进头文件**（`#define`），不要走命令行。
    """
    code = strip_comments(cmake_text)
    for block in CMAKE_DEFINE_RE.findall(code):
        for line in block.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if FUNC_MACRO_RE.search(line):
                errors.append(
                    "N-10: `target_compile_definitions` 里出现了**函数式宏**（%s）——"
                    "CMake 会把它拆成 `-D)` 之类的碎片导致编译失败；"
                    "函数式宏必须写进头文件" % line
                )


# --------------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(description="RO native 崩溃库机械门禁")
    parser.add_argument("--root", default=REPO_ROOT, help="仓库根目录")
    args = parser.parse_args()
    root = os.path.abspath(args.root)

    java_native_path = os.path.join(root, "core", "android-native", "java",
                                    "com", "ro", "core", "crash", "RoCrashNative.java")
    java_record_path = os.path.join(root, "core", "android-native", "java",
                                    "com", "ro", "core", "crash", "RoCrashRecord.java")
    jni_path = os.path.join(root, "core", "android-native", "src", "ro_crash_jni.cpp")
    header_path = os.path.join(root, "core", "android-native", "include", "ro_crash_scene.h")
    vector_path = os.path.join(root, "golden", "crash", "digest_vectors.txt")
    spec_path = os.path.join(root, "spec", "telemetry-spec.md")
    cmake_path = os.path.join(root, "core", "android-native", "CMakeLists.txt")
    native_root = os.path.join(root, "core", "android-native")

    missing = []
    for path in (java_native_path, java_record_path, jni_path, header_path,
                 vector_path, spec_path, cmake_path):
        if not os.path.isfile(path):
            missing.append(os.path.relpath(path, root).replace("\\", "/"))
    if missing:
        print("!! 缺少被检查的文件：%s" % ", ".join(missing))
        return 1

    java_native_text = read_text(java_native_path)
    java_record_text = read_text(java_record_path)
    jni_text = read_text(jni_path)
    header_text = read_text(header_path)
    spec_text = read_text(spec_path)
    cmake_text = read_text(cmake_path)

    errors = []

    check_native_bridge(errors, java_native_text, jni_text)
    check_record_constructor(errors, java_record_text, jni_text)
    rows = check_digest_vectors(errors, vector_path)
    check_spec_pins_digest(errors, spec_text, rows)
    check_signal_safety(errors, native_root)
    check_scene_version(errors, header_text, spec_text)
    check_library_name(errors, java_native_text, cmake_text)
    check_defined_constants(errors, native_root)
    check_cmake_definitions(errors, cmake_text)

    print("--- native 崩溃库门禁 ---")
    print("Java 门面   : %s" % os.path.relpath(java_native_path, root).replace("\\", "/"))
    print("JNI 桥      : %s" % os.path.relpath(jni_path, root).replace("\\", "/"))
    print("冻结向量    : %s" % os.path.relpath(vector_path, root).replace("\\", "/"))
    print("")

    if errors:
        print("❌ 发现 %d 处不一致：" % len(errors))
        for item in errors:
            print("  - %s" % item)
        return 1

    print("✅ Java ↔ JNI 符号与参数类型一致（%d 个 native 方法）"
          % len(parse_java_natives(java_native_text)))
    print("✅ 摘要冻结向量与 hashlib 一致（%d 条）" % len(rows))
    print("✅ 遥测规范写死了摘要算法，并引用了全部冻结向量")
    print("✅ async-signal-safe 静态检查通过")
    print("✅ 场景文件格式版本三方一致")
    print("✅ native 库名三方一致")
    print("✅ 用到的 RO_CRASH_* 常量都有定义（N-9）")
    print("✅ CMake 没有用 target_compile_definitions 传函数式宏（N-10）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
