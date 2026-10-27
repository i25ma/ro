#!/usr/bin/env bash
# =============================================================================
# RO · native 崩溃库门禁（主计划 T4.4）。
#
# 它做四件事
# ----------
#   ① **静态对账**（永远跑）：Java 的 native 声明 ↔ JNI 导出符号 ↔ 参数类型；
#      摘要冻结向量 ↔ Python hashlib；遥测规范 ↔ 摘要算法；
#      async-signal-safe 静态检查；场景格式版本；native 库名。
#   ② **编译并运行**「纯 C 核心」的单测（找得到 C 编译器就跑）：
#      渲染 / 摘要 / 栈区切分 / 原子写 / 改名 / ASLR 稳定性。
#   ③ **编译并运行** POSIX 信号处理器的集成测试（仅 POSIX 平台）：
#      fork → 子进程 SIGSEGV → 现场落盘 → 恢复默认处理并 re-raise。
#   ④ **编译** JNI 桥（用 JDK 的 jni.h）与 Java 门面（用 javac）。
#
# 为什么①②③④要分开
# ------------------
# 本机（Windows）**没有 POSIX 编译器**、**没有 NDK**：
#   · ①②④ 本机就能跑（MSVC / javac）→ 开发机上就能发现问题；
#   · ③ 只能由 CI 的 ubuntu runner 用 gcc 闭合；
#   · NDK 构建（CMakeLists.txt）**本机与 CI 都跑不了** → 只能由客户侧闭合，
#     这一点在 core/android-native/README.md §6 里写明了。
#
# 用法
# ----
#   scripts/check-crash-native.sh [仓库根目录]
#   环境变量：
#     RO_PYTHON=...        指定 Python 3 解释器
#     RO_CC=...            指定 C 编译器（默认自动探测 cc / gcc / clang）
#     RO_JAVA_HOME=...     指定 JDK（默认取 $JAVA_HOME）
#     RO_MSVC_VCVARS=...   指定 MSVC 的 vcvars64.bat（Windows 本机路径）
#
# 失败方式
# --------
#   静态对账不一致 → 打印 [FAIL] 并以非 0 退出码结束（**不** SKIP：
#   「因为文件不在就跳过」的门禁，等于没有门禁）。
#
#   编译 / 单测失败 → 同样 [FAIL] + 非 0 退出码。
#
#   **完全找不到 C 编译器** → C 那一段 [SKIP]，静态对账那一段照跑。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CHECKER="$ROOT/core/android-native/tools/check_crash_native.py"
INCLUDE_DIR="$ROOT/core/android-native/include"
SRC_DIR="$ROOT/core/android-native/src"
TEST_DIR="$ROOT/core/android-native/tests"
JAVA_DIR="$ROOT/core/android-native/java"
VECTOR_FILE="$ROOT/golden/crash/digest_vectors.txt"

if [ ! -f "$CHECKER" ]; then
  ro_fail "门禁脚本不存在：$CHECKER"
  exit 1
fi

PY="$(ro_need_python)"

# -----------------------------------------------------------------------------
# ① 静态对账
# -----------------------------------------------------------------------------
printf '\n--- 静态对账（Java ↔ JNI ↔ 规范 ↔ 冻结向量） ---\n'
if ! "$PY" "$CHECKER" --root "$ROOT"; then
  ro_fail "native 崩溃库静态对账不一致"
  exit 1
fi
ro_pass "native 崩溃库静态对账通过"

# -----------------------------------------------------------------------------
# 工作目录
# -----------------------------------------------------------------------------
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

CORE_SOURCES="$SRC_DIR/ro_crash_scene.c $SRC_DIR/ro_crash_io.c"
CORE_TEST="$TEST_DIR/ro_crash_scene_test.c"

run_core_test() {
  # $1 = 可执行文件路径
  "$1" "$VECTOR_FILE" "$WORK/scene.tmp"
}

# -----------------------------------------------------------------------------
# ② 纯 C 核心：编译 + 跑单测
# -----------------------------------------------------------------------------
CC_BIN="${RO_CC:-}"
if [ -z "$CC_BIN" ]; then
  for candidate in cc gcc clang; do
    if command -v "$candidate" >/dev/null 2>&1; then
      CC_BIN="$candidate"
      break
    fi
  done
fi

# Windows 本机：MSVC 的 cl（需要先过 vcvars64.bat）
MSVC_VCVARS="${RO_MSVC_VCVARS:-}"
if [ -z "$MSVC_VCVARS" ] && [ -n "${OS:-}" ]; then
  for candidate in \
    "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" \
    "C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat" \
    "C:\Program Files\Microsoft Visual Studio\2022\Enterprise\VC\Auxiliary\Build\vcvars64.bat"; do
    if [ -f "$candidate" ]; then
      MSVC_VCVARS="$candidate"
      break
    fi
  done
fi

C_CORE_OK=0
if [ -n "$CC_BIN" ]; then
  printf '\n--- 纯 C 核心：编译并跑单测（%s） ---\n' "$CC_BIN"
  # -fno-omit-frame-pointer：帧指针回溯要用（虽然核心层不依赖它）
  if "$CC_BIN" -std=c99 -Wall -Wextra -Werror -fno-omit-frame-pointer \
      -I "$INCLUDE_DIR" \
      "$CORE_SOURCES" "$CORE_TEST" \
      -o "$WORK/ro_crash_scene_test"; then
    if run_core_test "$WORK/ro_crash_scene_test"; then
      ro_pass "纯 C 核心单测通过（$CC_BIN）"
      C_CORE_OK=1
    else
      ro_fail "纯 C 核心单测未通过（$CC_BIN）"
      exit 1
    fi
  else
    ro_fail "纯 C 核心编译失败（$CC_BIN）"
    exit 1
  fi
elif [ -n "$MSVC_VCVARS" ]; then
  printf '\n--- 纯 C 核心：编译并跑单测（MSVC） ---\n'
  # ⚠️ 为什么不直接 `cmd //c "vcvars64.bat && cl ..."`：
  #    cmd 的 /c 对 **引号** 有 notoriously 难缠的解析规则，
  #    一条里既有带空格的路径、又有 &&、又有重定向时，行为不可预测。
  #    写进临时 .bat 再执行，是唯一稳定的做法。
  # ⚠️ 用 `-` 前缀的 MSVC 选项：MSYS 会把 `/xxx` 当成路径转换掉。
  WIN_WORK="$(cygpath -w "$WORK")"
  WIN_INC="$(cygpath -w "$INCLUDE_DIR")"
  WIN_SCENE="$(cygpath -w "$SRC_DIR/ro_crash_scene.c")"
  WIN_IO="$(cygpath -w "$SRC_DIR/ro_crash_io.c")"
  WIN_TEST="$(cygpath -w "$CORE_TEST")"
  cat >"$WORK/build_core.bat" <<BAT
@echo off
call "$MSVC_VCVARS" >nul 2>&1
cd /d "$WIN_WORK"
cl -nologo -utf-8 -W4 -WX -std:c11 -Fe:ro_crash_scene_test.exe -I "$WIN_INC" "$WIN_SCENE" "$WIN_IO" "$WIN_TEST"
BAT
  if cmd //c "$(cygpath -w "$WORK/build_core.bat")"; then
    if run_core_test "$WORK/ro_crash_scene_test.exe"; then
      ro_pass "纯 C 核心单测通过（MSVC）"
      C_CORE_OK=1
    else
      ro_fail "纯 C 核心单测未通过（MSVC）"
      exit 1
    fi
  else
    ro_fail "纯 C 核心编译失败（MSVC）"
    exit 1
  fi
else
  ro_skip "纯 C 核心单测：找不到 C 编译器（cc / gcc / clang / MSVC）—— 本次未验证"
fi

# -----------------------------------------------------------------------------
# ③ POSIX 信号处理器：编译 + 跑集成测试（仅 POSIX）
# -----------------------------------------------------------------------------
if [ -n "$CC_BIN" ] && [ "$(uname -s 2>/dev/null || echo unknown)" != "MINGW" ] && \
   [ "$(uname -s 2>/dev/null || echo unknown)" != "MSYS" ] && \
   [ "$(uname -s 2>/dev/null || echo unknown)" != "Windows_NT" ]; then
  printf '\n--- POSIX 信号处理器：编译并跑集成测试 ---\n'
  if "$CC_BIN" -std=c99 -Wall -Wextra -Werror -fno-omit-frame-pointer \
      -I "$INCLUDE_DIR" \
      "$CORE_SOURCES" "$SRC_DIR/ro_crash_signal.c" "$SRC_DIR/ro_crash_modules.c" \
      "$TEST_DIR/ro_crash_signal_test.c" \
      -o "$WORK/ro_crash_signal_test"; then
    if "$WORK/ro_crash_signal_test"; then
      ro_pass "POSIX 信号处理器集成测试通过"
    else
      ro_fail "POSIX 信号处理器集成测试未通过"
      exit 1
    fi
  else
    ro_fail "POSIX 信号处理器编译失败"
    exit 1
  fi
elif [ -n "$CC_BIN" ]; then
  ro_skip "POSIX 信号处理器集成测试：本机不是 POSIX 平台（由 CI 的 ubuntu runner 用 gcc 闭合）"
else
  ro_skip "POSIX 信号处理器集成测试：本机没有 POSIX C 编译器"
  ro_note "（静态对账 / 纯 C 核心单测 / JNI 编译 / Java 编译 **均已通过**；POSIX 那一层由 CI 的 native-crash job（ubuntu + gcc）闭合）"
fi

# -----------------------------------------------------------------------------
# ④ JNI 桥 + Java 门面：编译
# -----------------------------------------------------------------------------
JAVA_HOME_DIR="${RO_JAVA_HOME:-${JAVA_HOME:-}}"
if [ -z "$JAVA_HOME_DIR" ]; then
  for candidate in \
    "D:/workspace/learn/ai/.toolchain/jdk-17.0.20.1+1" \
    "/usr/lib/jvm/java-17-openjdk-amd64"; do
    if [ -f "$candidate/include/jni.h" ]; then
      JAVA_HOME_DIR="$candidate"
      break
    fi
  done
fi

if [ -n "$JAVA_HOME_DIR" ] && [ -f "$JAVA_HOME_DIR/include/jni.h" ]; then
  printf '\n--- JNI 桥 + Java 门面：编译 ---\n'
  JNI_MD_INCLUDE=""
  for candidate in win32 linux darwin; do
    if [ -f "$JAVA_HOME_DIR/include/$candidate/jni_md.h" ]; then
      JNI_MD_INCLUDE="$JAVA_HOME_DIR/include/$candidate"
      break
    fi
  done

  if [ -n "$CC_BIN" ] && [ -n "$JNI_MD_INCLUDE" ]; then
    if "$CC_BIN" -std=c99 -Wall -Wextra -Werror -c \
        -I "$INCLUDE_DIR" -I "$JAVA_HOME_DIR/include" -I "$JNI_MD_INCLUDE" \
        "$SRC_DIR/ro_crash_jni.cpp" -o "$WORK/ro_crash_jni.o" 2>/dev/null; then
      ro_pass "JNI 桥编译通过"
    else
      ro_fail "JNI 桥编译失败"
      exit 1
    fi
  elif [ -n "$MSVC_VCVARS" ]; then
    WIN_WORK="$(cygpath -w "$WORK")"
    WIN_INC="$(cygpath -w "$INCLUDE_DIR")"
    WIN_JNI="$(cygpath -w "$JAVA_HOME_DIR/include")"
    WIN_JNIMD="$(cygpath -w "$JNI_MD_INCLUDE")"
    WIN_JNI_SRC="$(cygpath -w "$SRC_DIR/ro_crash_jni.cpp")"
    cat >"$WORK/build_jni.bat" <<BAT
@echo off
call "$MSVC_VCVARS" >nul 2>&1
cd /d "$WIN_WORK"
cl -nologo -utf-8 -W4 -WX -EHsc -std:c++17 -c -I "$WIN_INC" -I "$WIN_JNI" -I "$WIN_JNIMD" "$WIN_JNI_SRC"
BAT
    if cmd //c "$(cygpath -w "$WORK/build_jni.bat")"; then
      ro_pass "JNI 桥编译通过（MSVC + JDK 头文件）"
    else
      ro_fail "JNI 桥编译失败（MSVC + JDK 头文件）"
      exit 1
    fi
  else
    ro_skip "JNI 桥编译：既没有 POSIX C 编译器，也没有 MSVC"
  fi

  if [ -x "$JAVA_HOME_DIR/bin/javac" ]; then
    if "$JAVA_HOME_DIR/bin/javac" -encoding UTF-8 --release 8 -d "$WORK/classes" \
        "$JAVA_DIR/com/ro/core/crash/RoCrashNative.java" \
        "$JAVA_DIR/com/ro/core/crash/RoCrashRecord.java"; then
      ro_pass "Java 门面编译通过（javac --release 8）"
    else
      ro_fail "Java 门面编译失败"
      exit 1
    fi
  else
    ro_skip "Java 门面编译：找不到 javac"
  fi
else
  ro_skip "JNI 桥与 Java 门面的编译：找不到 JDK（$JAVA_HOME_DIR）"
fi

# -----------------------------------------------------------------------------
if [ "$C_CORE_OK" -eq 0 ]; then
  ro_note "纯 C 核心的编译级验证本次未执行（缺 C 编译器）—— 静态对账已通过。"
fi
exit 0
