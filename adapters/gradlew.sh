#!/usr/bin/env sh
# ===========================================================================
#  RO 适配器层 gradle 转发脚本（POSIX）
#
#  本仓不提供 gradle wrapper（wrapper jar 无法在离线环境可靠生成）。
#
#  Gradle 查找顺序：
#    1. $RO_GRADLE_HOME
#    2. $GRADLE_HOME
#    3. /workspace/learn/ai/.toolchain/gradle-8.14.3 （本机默认位置）
#    4. PATH 上的 `gradle`          ← **CI 走这一条**
#       （GitHub runner 预装 gradle，或 setup-gradle 按版本文件装好的那个）
#
#  Gradle **版本**必须与 `adapters/gradle-version.txt` 一致。
#  那个文件是**唯一真源**（CI 从它读版本号再装 gradle）；
#  版本漂了 → Kotlin 插件能否解析、产物行为都可能悄悄变，
#  而「本机跑得过、CI 跑不过」是最难查的一种。
#
#  JDK 选择顺序（RO 适配器层要求 JDK 17+）：
#    1. $RO_JAVA_HOME
#    2. /workspace/learn/ai/.toolchain/jdk-17.0.20.1+1
#    3. $JAVA_HOME
#
#  用法：
#    ./gradlew.sh :adapters:ro-adapter-appsflyer-android:roTest
# ===========================================================================
set -e

RO_SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
RO_DEFAULT_GRADLE="/workspace/learn/ai/.toolchain/gradle-8.14.3"
RO_DEFAULT_JAVA="/workspace/learn/ai/.toolchain/jdk-17.0.20.1+1"
RO_VERSION_FILE="$RO_SCRIPT_DIR/gradle-version.txt"

# ---- JDK（必须 17+，否则编译产物无法加载）----
RO_JAVA_DIST="${RO_JAVA_HOME:-$RO_DEFAULT_JAVA}"
if [ ! -x "$RO_JAVA_DIST/bin/java" ] && [ -n "${JAVA_HOME:-}" ]; then
    RO_JAVA_DIST="$JAVA_HOME"
fi
if [ -x "$RO_JAVA_DIST/bin/java" ]; then
    JAVA_HOME="$RO_JAVA_DIST"
    export JAVA_HOME
else
    echo "[WARN] 找不到本地 JDK 17，将使用 PATH 上的 java。" >&2
    echo "       若构建报 class file version 错误，请设置 RO_JAVA_HOME。" >&2
fi

# ---- Gradle ----
RO_GRADLE_BIN=""
for RO_CANDIDATE in "${RO_GRADLE_HOME:-}" "${GRADLE_HOME:-}" "$RO_DEFAULT_GRADLE"; do
    # ⚠️ **Windows 的分发包里只有 `bin/gradle.bat`**（没有 `bin/gradle`）→
    #    只认 `bin/gradle` 的话，Windows 上的 `RO_GRADLE_HOME` 永远被判成"没装"。
    for RO_LAUNCHER in gradle gradle.bat; do
        if [ -n "$RO_CANDIDATE" ] && [ -f "$RO_CANDIDATE/bin/$RO_LAUNCHER" ]; then
            RO_GRADLE_BIN="$RO_CANDIDATE/bin/$RO_LAUNCHER"
            break
        fi
    done
    [ -n "$RO_GRADLE_BIN" ] && break
done
if [ -z "$RO_GRADLE_BIN" ]; then
    # PATH 回退 —— CI 上没有 RO_GRADLE_HOME / GRADLE_HOME，
    # 但 runner 上有 gradle（预装的，或 setup-gradle 按版本文件装好的）。
    if command -v gradle >/dev/null 2>&1; then
        RO_GRADLE_BIN="$(command -v gradle)"
    fi
fi
if [ -z "$RO_GRADLE_BIN" ]; then
    # ⚠️ 这行标记是 **ASCII**，且是**唯一**的「环境缺 Gradle」信号 ——
    #    门禁脚本靠它区分「本机没装 gradle」（跳过）与「构建真的坏了」（失败）。
    #    必须保持 ASCII：Windows 上这段输出走本地代码页，中文会变成乱码。
    echo "[RO-GRADLE-MISSING] no usable Gradle (RO_GRADLE_HOME / GRADLE_HOME / default path / PATH)" >&2
    echo "[ERROR] 找不到 Gradle。" >&2
    echo "" >&2
    echo "  请设置 RO_GRADLE_HOME 指向 Gradle 安装目录，例如：" >&2
    echo "    export RO_GRADLE_HOME=/workspace/learn/ai/.toolchain/gradle-8.14.3" >&2
    echo "  或把 gradle 装进 PATH。" >&2
    exit 1
fi

# ---- 版本必须与唯一真源一致 ----
if [ -f "$RO_VERSION_FILE" ]; then
    RO_WANT_VERSION="$(tr -d ' \t\r\n' < "$RO_VERSION_FILE")"
    RO_HAVE_VERSION="$("$RO_GRADLE_BIN" --version 2>/dev/null | sed -n 's/^Gradle \(.*\)$/\1/p' | head -1)"
    if [ -n "$RO_WANT_VERSION" ] && [ -n "$RO_HAVE_VERSION" ] && [ "$RO_WANT_VERSION" != "$RO_HAVE_VERSION" ]; then
        echo "[ERROR] Gradle 版本不符。" >&2
        echo "       期望 ${RO_WANT_VERSION}（唯一真源：adapters/gradle-version.txt）" >&2
        echo "       实际 ${RO_HAVE_VERSION}（${RO_GRADLE_BIN}）" >&2
        echo "  请把 RO_GRADLE_HOME 指向 ${RO_WANT_VERSION} 的安装目录。" >&2
        exit 1
    fi
fi

exec "$RO_GRADLE_BIN" "$@"
