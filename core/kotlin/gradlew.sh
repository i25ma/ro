#!/usr/bin/env sh
# ===========================================================================
#  RO 端上 Core（Kotlin）gradle 转发脚本（POSIX）
#
#  与同目录下的 ./gradlew 内容一致：两个名字都提供，是为了让
#    - CI（.github/workflows/ci.yml）里的 ./gradlew ...
#    - scripts/check-golden.sh 里的 ./gradlew ...
#    - 以及习惯上显式写 ./gradlew.sh 的用法
#  都能工作。本仓 **不提供 gradle wrapper**（wrapper jar 无法离线可靠生成）。
#
#  查找顺序：$RO_GRADLE_HOME → $GRADLE_HOME → 常见安装位置。
# ===========================================================================
set -e

RO_DEFAULT_CANDIDATES="/d/workspace/learn/ai/.toolchain/gradle-8.14.3
/workspace/learn/ai/.toolchain/gradle-8.14.3
/mnt/d/workspace/learn/ai/.toolchain/gradle-8.14.3"

RO_JAVA_CANDIDATES="/d/workspace/learn/ai/.toolchain/jdk-17.0.20.1+1
/workspace/learn/ai/.toolchain/jdk-17.0.20.1+1
/mnt/d/workspace/learn/ai/.toolchain/jdk-17.0.20.1+1"

RO_GRADLE_DIST="${RO_GRADLE_HOME:-${GRADLE_HOME:-}}"

if [ -z "$RO_GRADLE_DIST" ] || [ ! -x "$RO_GRADLE_DIST/bin/gradle" ]; then
    for candidate in $RO_DEFAULT_CANDIDATES; do
        if [ -x "$candidate/bin/gradle" ]; then
            RO_GRADLE_DIST="$candidate"
            break
        fi
    done
fi

if [ -z "$RO_GRADLE_DIST" ] || [ ! -x "$RO_GRADLE_DIST/bin/gradle" ]; then
    echo "[ERROR] 找不到本地 Gradle 8.14.3。" >&2
    echo "" >&2
    echo "  请设置 RO_GRADLE_HOME 指向 Gradle 安装目录，例如：" >&2
    echo "    export RO_GRADLE_HOME=/d/workspace/learn/ai/.toolchain/gradle-8.14.3" >&2
    echo "  期望的默认位置（任选其一）：" >&2
    echo "$RO_DEFAULT_CANDIDATES" | sed 's/^/    /' >&2
    exit 1
fi

if [ -z "${JAVA_HOME:-}" ]; then
    for candidate in $RO_JAVA_CANDIDATES; do
        if [ -x "$candidate/bin/java" ]; then
            JAVA_HOME="$candidate"
            export JAVA_HOME
            break
        fi
    done
fi

exec "$RO_GRADLE_DIST/bin/gradle" "$@"
