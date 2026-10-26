#!/usr/bin/env sh
# ===========================================================================
#  RO 适配器层 gradle 转发脚本（POSIX）
#
#  本仓不提供 gradle wrapper（wrapper jar 无法在离线环境可靠生成）。
#
#  Gradle 查找顺序：
#    1. $RO_GRADLE_HOME
#    2. $GRADLE_HOME
#    3. /workspace/learn/ai/.toolchain/gradle-8.14.3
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

RO_DEFAULT_GRADLE="/workspace/learn/ai/.toolchain/gradle-8.14.3"
RO_DEFAULT_JAVA="/workspace/learn/ai/.toolchain/jdk-17.0.20.1+1"

RO_GRADLE_DIST="${RO_GRADLE_HOME:-${GRADLE_HOME:-$RO_DEFAULT_GRADLE}}"

if [ ! -x "$RO_GRADLE_DIST/bin/gradle" ]; then
    echo "[ERROR] 找不到本地 Gradle： $RO_GRADLE_DIST" >&2
    echo "" >&2
    echo "  请设置 RO_GRADLE_HOME 指向 Gradle 8.14.3 安装目录，例如：" >&2
    echo "    export RO_GRADLE_HOME=/workspace/learn/ai/.toolchain/gradle-8.14.3" >&2
    exit 1
fi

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

exec "$RO_GRADLE_DIST/bin/gradle" "$@"
