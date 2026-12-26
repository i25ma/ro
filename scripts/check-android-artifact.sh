#!/usr/bin/env bash
# =============================================================================
# check-android-artifact.sh —— Android 端上 Core 发布件门禁
#
# ## 它闭合什么
# ------------
#   ① **产得出**：端上 Core + 适配器 SPI 能组装成 AAR 与 Maven 布局包；
#   ② **产得对**：把产物从磁盘上**读回来**逐项核对（结构 / 内容 / 坐标 / 版本 /
#      登记一致性 / 确定性）；
#   ③ **不会红**：变异自检 —— 亲手把产物弄坏，核对器必须**当场报红**，
#      且**只红一条**并点名正确的理由；
#   ④ **吃得下**：真的拿一个 **AGP 工程**去消费这个 AAR（真编译 + 真 dex）。
#      —— 「AAR 结构看起来对」**不等于**「AGP 能吃下它」。
#
# ## ④ 为什么要单列
# ------------------
# 真吃过亏的形态，每一个都**不能**被「检查 zip 里的条目」看出来：
#   · manifest 少了 `package` → AGP 报 `Namespace not specified`；
#   · `aar-metadata.properties` 写了 `minAgpVersion=8.0.0`
#     → Unity 2021（AGP 7.x）的客户**根本装不上**；
#   · classes.jar 里混进了 kotlin-stdlib → 客户自己用 Kotlin 时 AGP 报
#     `Duplicate class kotlin.jvm.internal.Intrinsics` → **客户构建直接失败**。
# 三个都只有在「**真的被 AGP 消费**」时才现形。
#
# ## 本门禁**不需要** Android SDK 也能跑前 ③ 步
# ---------------------------------------------
# ① ② ③ 只需要 JDK 17 + Gradle + Python；
# ④ 需要 Android SDK（platform + build-tools）→ **缺了就是 SKIP**，
#    而且必须**说清楚缺了什么** —— 「没跑」不许伪装成「跑过了」。
#
# 用法：scripts/check-android-artifact.sh [仓库根目录]
# 环境变量：
#   RO_ANDROID_OUT_DIR  产物输出目录（默认 <repo>/dist/android）
#   RO_REQUIRE_ANDROID_SDK=1  缺 Android SDK 时判红（CI 上用）
#
# 退出码：0 = 通过；1 = 失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
PY="$(ro_need_python)"

OUT_DIR="${RO_ANDROID_OUT_DIR:-$ROOT/dist/android}"
PROBE_REL="core/bindings/android-ci/AarConsumeProbe"
PROBE_DIR="$ROOT/$PROBE_REL"

# ---- 输入是否齐全（缺文件 = FAIL，不是 SKIP）--------------------------------
#
# ⚠️ **`.sh` 那个路径必须放在 `for` 的第一行**：
#    「Shell 可移植性」门禁判的是「**命令位置**上的命令词」——
#    续行里的 `"$ROOT/xxx.sh"` 会被当成一个**被直接执行**的脚本 →
#    报红（仓里的 .sh 是 100644，没有可执行位，直接执行在 macOS 上是 Permission denied）。
#    放在 `for` 那一行，首个词是 `for` → 不是命令 → 放行。
MISSING=""
for f in "$ROOT/scripts/build-android-artifacts.sh" \
         "$ROOT/tools/build_android_artifacts.py" \
         "$ROOT/tools/check_android_artifacts.py" \
         "$ROOT/tools/selftest_android_artifacts.py" \
         "$ROOT/release-targets.json"; do
  if [ ! -f "$f" ]; then
    MISSING="$MISSING $(ro_rel "$f")"
  fi
done
if [ -n "$MISSING" ]; then
  ro_fail "缺少被检查的文件：$MISSING"
  exit 1
fi

# ---- ① 产出 ----------------------------------------------------------------
ro_info "① 产出 Android 端上 Core 发布件 ..."
if ! RO_ANDROID_OUT_DIR="$OUT_DIR" bash "$ROOT/scripts/build-android-artifacts.sh" "$ROOT"; then
  ro_fail "Android 发布件产出失败"
  exit 1
fi
ro_pass "① 产出通过"

# ---- ② 回读核对 ------------------------------------------------------------
ro_info "② 回读产物并逐项核对 ..."
if ! "$PY" "$ROOT/tools/check_android_artifacts.py" --root "$ROOT" --out-dir "$OUT_DIR"; then
  ro_fail "Android 发布件核对不通过"
  exit 1
fi
ro_pass "② 核对通过"

# ---- ③ 变异自检 ------------------------------------------------------------
ro_info "③ 变异自检：把产物弄坏，核对器必须当场报红 ..."
if ! "$PY" "$ROOT/tools/selftest_android_artifacts.py" "$ROOT" "$OUT_DIR"; then
  ro_fail "变异自检未通过 —— 上面那组断言不可信（核对器本身可能坏了）"
  exit 1
fi
ro_pass "③ 变异自检通过（注入缺陷全部被抓到，且每条只红一条）"

# ---- ④ 真的被 AGP 消费 -----------------------------------------------------
#
# 探针工程在仓里（`core/bindings/android-ci/AarConsumeProbe`），
# 但**拷到临时目录**再跑 —— 免得把 AAR 拷进仓里弄脏工作区。
if [ ! -d "$PROBE_DIR" ]; then
  ro_fail "找不到消费探针工程：$PROBE_REL"
  exit 1
fi

ANDROID_SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
if [ -z "$ANDROID_SDK" ]; then
  # ⚠️ `LOCALAPPDATA` / `USERPROFILE` 是 **Windows 专有**环境变量：POSIX 上没设，而本脚本开着
  #    `set -u` → 直接引用会 `unbound variable` 崩掉（2026-12-26 本机 macOS 实测），本来该走到
  #    下面「没有 Android SDK → SKIP（exit 0）」那条路，结果变成 exit 1。
  #    → 用 `${VAR:+…}`：变量没设时整项展开成空串，被 `[ -n "$cand" ]` 过滤掉。
  for cand in "$HOME/Android/Sdk" "$HOME/Library/Android/sdk" \
              "${LOCALAPPDATA:+$LOCALAPPDATA/Android/Sdk}" \
              "${USERPROFILE:+$USERPROFILE/AppData/Local/Android/Sdk}"; do
    if [ -n "$cand" ] && [ -d "$cand" ]; then
      ANDROID_SDK="$cand"
      break
    fi
  done
fi

SDK_READY=0
if [ -n "$ANDROID_SDK" ] && [ -d "$ANDROID_SDK/platforms" ] && [ -d "$ANDROID_SDK/build-tools" ]; then
  SDK_READY=1
fi

if [ "$SDK_READY" -ne 1 ]; then
  if [ "${RO_REQUIRE_ANDROID_SDK:-0}" = "1" ]; then
    ro_fail "Android 消费探针：本机没有 Android SDK（RO_REQUIRE_ANDROID_SDK=1，不许跳过）"
    ro_fail "找过这些位置：${ANDROID_SDK:-（环境变量 ANDROID_HOME / ANDROID_SDK_ROOT 都没设）}"
    exit 1
  fi
  ro_skip "Android 消费探针跳过：本机没有 Android SDK（platform + build-tools）"
  ro_note "这一格由 CI 的 **android-artifact** 作业闭合（那里 SDK 一定有）；"
  ro_note "**没跑**不等于**跑过了** —— 这里没验的是「AGP 能不能吃下这个 AAR」。"
  exit 0
fi
ro_info "Android SDK：$ANDROID_SDK"

# Gradle 走仓里的转发脚本（它负责挑 JDK 17 与 Gradle、核对 Gradle 版本）。
#
# ⚠️ **POSIX 上必须经 `sh` 调用，不能直接执行** ——
#    仓里的 `.sh` 一律是 **100644**（**没有可执行位**），
#    直接执行在 ubuntu / macOS runner 上就是 `Permission denied`（退出码 126）
#    → 探针这一格必挂，而失败形态是「权限」，看着像「环境没配好」。
#    Windows 的 `.cmd` 不受执行位影响，照旧直接执行。
case "$(uname -s 2>/dev/null || echo unknown)" in
  MINGW* | MSYS* | CYGWIN* | Windows_NT)
    GRADLE_WRAPPER="$ROOT/adapters/gradlew.cmd"
    GRADLE_RUN=""
    ;;
  *)
    GRADLE_WRAPPER="$ROOT/adapters/gradlew.sh"
    GRADLE_RUN="sh"
    ;;
esac
if [ ! -f "$GRADLE_WRAPPER" ]; then
  ro_fail "找不到 gradle 转发脚本：$(ro_rel "$GRADLE_WRAPPER")"
  exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
PROBE_TMP="$WORK/probe"
mkdir -p "$PROBE_TMP"
cp -R "$PROBE_DIR/." "$PROBE_TMP/"
mkdir -p "$PROBE_TMP/app/libs"
cp "$OUT_DIR/ro-core-android.aar" "$PROBE_TMP/app/libs/ro-core-android.aar"
# Maven 布局包也一起给 —— 探针要从**它自己的 POM** 里读 kotlin-stdlib 的版本。
# （写死版本号 = Kotlin 一升级，探针测的就是「客户根本不会有的组合」，而门禁照样绿。）
cp "$OUT_DIR/ro-core-android-maven.zip" "$PROBE_TMP/app/libs/ro-core-android-maven.zip"

ro_info "④ 真编译 + 真 dex（探针工程：${PROBE_REL}）..."
set +e
PROBE_OUT="$WORK/probe.log"
ANDROID_HOME="$ANDROID_SDK" ANDROID_SDK_ROOT="$ANDROID_SDK" \
  $GRADLE_RUN "$GRADLE_WRAPPER" --project-dir "$PROBE_TMP" --no-daemon --console=plain \
  :app:assembleDebug >"$PROBE_OUT" 2>&1
PROBE_RC=$?
set -e

if [ "$PROBE_RC" -ne 0 ]; then
  ro_fail "Android 消费探针构建失败 —— 这个 AAR **AGP 吃不下**"
  tail -n 60 "$PROBE_OUT" >&2 || true
  exit 1
fi
ro_pass "④ 消费探针通过（AGP 8.7.3 真编译 + 真 dex 成功）"

ro_pass "Android 发布件门禁通过（产出 / 回读核对 / 变异自检 / AGP 消费）"
exit 0
