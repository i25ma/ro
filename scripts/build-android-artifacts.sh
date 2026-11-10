#!/usr/bin/env bash
# =============================================================================
# build-android-artifacts.sh —— 产出 Android 端上 Core 的发布件
#
# ## 它做什么
# ------------
#   1. 用 Gradle 构建端上 Core（`core/kotlin`）与适配器 SPI（`adapters/adapter-api`）；
#   2. 让 Gradle 吐出**发布件元数据**（端上版本号 + **解析出来的** kotlin-stdlib 版本）；
#   3. 调 `tools/build_android_artifacts.py` 把两者组装成
#      `ro-core-android.aar` 与 `ro-core-android-maven.zip`。
#
# ## 为什么 AAR 是「自组装」而不是 AGP 出的
# --------------------------------------
# `core/kotlin` 是**纯 JVM** 工程 —— 「Core 层零平台依赖、没有 Android SDK 也能编译」
# 是既定设计（见 `core/kotlin/build.gradle.kts` 的注释）。
# 为了出一个 AAR 就把 Android SDK 变成端上 Core 的构建前提，等于**用一个构建前提
# 换一个产物格式** —— 不划算。
# → 走纯 Python 的确定性 zip 拼装（与 `scripts/assemble-static-lib.sh` 同一套路）。
#
# ## 版本为什么要绕一圈从 Cargo.toml 推导
# --------------------------------------
# 发布版本的**唯一真源**是 `Cargo.toml` 的 `[workspace.package] version`
# （见 `tools/check_release_plan.py` 的断言 15、`scripts/check-sbom.sh`）。
# 而端上 Core 的版本写在 `core/kotlin/build.gradle.kts` 里 —— 那是**第二处声明**。
#
# 两处漂了的失败形态是**静默**的：产物照发，只是版本号是旧的，
# 而客户按 tag 拉到的 AAR 里写着另一个版本 —— **没有任何一道门禁会红**。
# → 所以这里把 Cargo.toml 的版本传给组装器，由它**当场核对** Kotlin 那一侧，
#   对不上就**构建失败**（而不是发出去再说）。
#
# ## 输出
# ----
#   ${RO_ANDROID_OUT_DIR}（默认 `<repo>/dist/android`）：
#     ro-core-android.aar        端上 Core 的 AAR（Core + 适配器 SPI）
#     ro-core-android-maven.zip  Maven 布局的本地仓库（匿名可拉、不需要任何凭据）
#
# 退出码：0 = 成功；1 = 失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
PY="$(ro_need_python)"

CORE_DIR="$ROOT/core/kotlin"
ADAPTERS_DIR="$ROOT/adapters"
OUT_DIR="${RO_ANDROID_OUT_DIR:-$ROOT/dist/android}"

# ---- 输入是否齐全（缺文件 = FAIL，不是 SKIP）--------------------------------
for f in "$CORE_DIR/build.gradle.kts" \
         "$ADAPTERS_DIR/adapter-api/build.gradle.kts" \
         "$ROOT/tools/build_android_artifacts.py" \
         "$ROOT/Cargo.toml"; do
  if [ ! -f "$f" ]; then
    ro_fail "缺少被构建的文件：$(ro_rel "$f")"
    exit 1
  fi
done

# ---- 发布版本的唯一真源 ------------------------------------------------------
CARGO="$ROOT/Cargo.toml"
RO_VERSION="$(sed -n '/^\[workspace\.package\]/,/^\[/p' "$CARGO" \
  | grep -m1 '^version' | cut -d'"' -f2 || true)"
if [ -z "$RO_VERSION" ]; then
  ro_fail "读不到 Cargo.toml 的 [workspace.package] version —— 发布版本的唯一真源坏了"
  exit 1
fi
ro_info "发布版本（真源：Cargo.toml）：${RO_VERSION}"

# ---- 挑 Gradle 转发脚本 ------------------------------------------------------
#
# 走仓库自带的转发脚本（它负责挑 JDK 17 与 Gradle、核对 Gradle 版本）——
# **不要**在这里自己拼 gradle 命令行：那份「挑工具链」的逻辑只该有一处。
#
# ⚠️ **POSIX 上必须经 `sh` 调用，不能直接执行** ——
#    仓里的 `.sh` 一律是 **100644**（**没有可执行位**：`git add` 不会补 +x），
#    直接执行在 ubuntu / macOS runner 上就是一句 `Permission denied`（退出码 126）
#    → **Android 发布件根本产不出来**，而失败形态是「权限」，
#    看着像「环境没配好」，真因是执行位。
#    Windows 的 `.cmd` 不受执行位影响，照旧直接执行。
case "$(uname -s 2>/dev/null || echo unknown)" in
  MINGW* | MSYS* | CYGWIN* | Windows_NT)
    CORE_GRADLE="$CORE_DIR/gradlew.bat"
    ADAPTERS_GRADLE="$ADAPTERS_DIR/gradlew.cmd"
    GRADLE_RUN=""
    ;;
  *)
    CORE_GRADLE="$CORE_DIR/gradlew"
    ADAPTERS_GRADLE="$ADAPTERS_DIR/gradlew.sh"
    GRADLE_RUN="sh"
    ;;
esac
for g in "$CORE_GRADLE" "$ADAPTERS_GRADLE"; do
  if [ ! -f "$g" ]; then
    ro_fail "找不到 gradle 转发脚本：$(ro_rel "$g")"
    exit 1
  fi
done

# ---- ① 构建端上 Core + 发布件元数据 ------------------------------------------
#
# `:ro-core:build` 出 jar；`roPublishMetadata` 出**版本 + 解析出的 stdlib 版本**。
#
# ⚠️ **两个任务必须一起跑**：元数据里的 kotlin-stdlib 版本来自
#    **解析后**的 runtimeClasspath —— 写死它 = 迟早漂移，
#    而漂移之后的失败形态是客户那边运行时 `NoSuchMethodError`。
ro_info "构建端上 Core（core/kotlin）..."
if ! $GRADLE_RUN "$CORE_GRADLE" --project-dir "$CORE_DIR" --no-daemon --console=plain \
      :ro-core:build roPublishMetadata; then
  ro_fail "端上 Core 构建失败"
  exit 1
fi

# ---- ② 构建适配器 SPI --------------------------------------------------------
#
# SPI（`com.ro.adapter`）要**并进** AAR —— Core 的公开 API 直接暴露 SPI 类型
# （`HostExecutor` 的构造参数就是 `RoAdapterFactory`），
# 而主渠道（Unity 丢进 `Assets/Plugins/Android/`）**没有任何依赖解析**。
ro_info "构建适配器 SPI（adapters/adapter-api）..."
if ! $GRADLE_RUN "$ADAPTERS_GRADLE" --project-dir "$ADAPTERS_DIR" --no-daemon --console=plain \
      :adapter-api:jar; then
  ro_fail "适配器 SPI 构建失败"
  exit 1
fi

# ---- ③ 定位产物 --------------------------------------------------------------
#
# 文件名里的版本必须与 Cargo.toml 一致 —— 找的是**带那个版本号**的那个 jar，
# 而不是「随便哪个 jar」。版本对不上时给出的错误要说清楚是哪两个版本。
CORE_JAR="$(find "$CORE_DIR/build/libs" -maxdepth 1 -name "ro-core-${RO_VERSION}.jar" -print -quit 2>/dev/null || true)"
SPI_JAR="$(find "$ADAPTERS_DIR/adapter-api/build/libs" -maxdepth 1 -name "adapter-api-${RO_VERSION}.jar" -print -quit 2>/dev/null || true)"

if [ -z "$CORE_JAR" ] || [ ! -f "$CORE_JAR" ]; then
  ro_fail "找不到端上 Core 的 jar：core/kotlin/build/libs/ro-core-${RO_VERSION}.jar"
  ro_fail "（发布版本真源是 ${RO_VERSION}；若端上 Core 的版本声明与之不同，构建就该失败 —— 那正是要防的漂移）"
  ls -1 "$CORE_DIR/build/libs" 2>/dev/null | sed 's/^/       实际有: /' >&2 || true
  exit 1
fi
if [ -z "$SPI_JAR" ] || [ ! -f "$SPI_JAR" ]; then
  ro_fail "找不到适配器 SPI 的 jar：adapters/adapter-api/build/libs/adapter-api-${RO_VERSION}.jar"
  exit 1
fi
ro_info "端上 Core：$(ro_rel "$CORE_JAR")"
ro_info "适配器 SPI：$(ro_rel "$SPI_JAR")"

# ---- ④ 组装 ------------------------------------------------------------------
METADATA="$CORE_DIR/build/ro-publish-metadata.properties"
if [ ! -f "$METADATA" ]; then
  ro_fail "找不到发布件元数据：$(ro_rel "$METADATA")（Gradle 的 roPublishMetadata 任务没跑？）"
  exit 1
fi

mkdir -p "$OUT_DIR"
if ! "$PY" "$ROOT/tools/build_android_artifacts.py" \
      --core-jar "$CORE_JAR" \
      --spi-jar "$SPI_JAR" \
      --metadata "$METADATA" \
      --plan "$ROOT/release-targets.json" \
      --out-dir "$OUT_DIR" \
      --expect-version "$RO_VERSION"; then
  ro_fail "Android 发布件组装失败"
  exit 1
fi

ro_pass "Android 发布件产出完成：$(ro_rel "$OUT_DIR")"
exit 0
