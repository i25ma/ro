# shellcheck shell=bash
# ro/scripts/lib/plan_runner.sh —— 「怎么把某一端的 plan runner 跑起来」的**唯一实现**。
#
# ## 为什么要有这个库
#   `golden/plan/vectors.json` 是 `plan.bin` 的**唯一**字节契约，
#   每一端都要提供一个「plan runner」（契约见 `scripts/PLAN-RUNNER-CONTRACT.md`）。
#   现在有**两个**调用方：
#     ① `scripts/check-cocos-binding.sh` —— 跑本机**跑得了的所有端**，
#        再做**端际互比**（「两端一致地错」只有靠互比才抓得到）；
#     ② `scripts/check-plan-vectors.sh --only <端>` —— 在**该端自己的 CI 作业**里
#        跑那一端（Kotlin 端要 JDK 17，Swift 端要 Swift 工具链；
#        那两个作业里没有对方的工具链 → 只能各跑各的）。
#   → 「怎么跑某一端的 runner」只能有**一份**实现：
#     两处各写一份 → 迟早漂 → 而漂了以后**没人会发现**（两边都还在跑、都还绿）。
#
# ## 本文件**不含任何断言逻辑**
#   与 `lib/common.sh` 同一约定：这里只负责「把 runner 跑起来，产出一份报告」；
#   「跑出来对不对」一律由 `tools/check_cocos_binding.py` 的 vectors 轮判定
#   （比较逻辑只有一份，且独立于端上实现 —— 契约 §5）。
#
# ## 用法
#   . "$SCRIPT_DIR/lib/plan_runner.sh"
#   plan_runner_setup_java || ro_skip "…${PLAN_RUNNER_JAVA_SKIP_REASON}"
#   plan_runner_run_kotlin "$ROOT" "$VECTORS_ABS" "$OUT" "$TMP/stdout" "$TMP/stderr"
#
# ⚠️ **路径一律用原生路径**（Windows 形如 `D:\…`）：
#   Windows 版 Node / Python / JVM **不认** MSYS 形态的 `/d/workspace/…`。
#   → 传进来之前先用 `to_native_path` 转一道。

# ---------------------------------------------------------------------------
# 路径转换
# ---------------------------------------------------------------------------
#: 把绝对路径转成**原生路径**（有 `cygpath` 就用它；没有就原样返回）。
#:
#: ⚠️ **为什么每个脚本都自己定义一份**（`lib/common.sh` 里没有）：
#:   本仓的约定是「小工具留在各脚本里，便于单独审阅」；
#:   而 `lib/common.sh` 明确只放「仓库根解析 / Python 定位 / 输出助手」。
#:   → 重复的是**三行**纯转换代码，换来的是「每个脚本能单独读懂」。
to_native_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s' "$1"
  fi
}

# ---------------------------------------------------------------------------
# 工具链定位
# ---------------------------------------------------------------------------

#: Kotlin 端跳过的原因（`plan_runner_setup_java` 失败时写入）。
PLAN_RUNNER_JAVA_SKIP_REASON=""

#: Swift 端跳过的原因（`plan_runner_find_swift` 失败时写入）。
PLAN_RUNNER_SWIFT_SKIP_REASON=""

#: Swift 工具链的可执行文件路径（`plan_runner_find_swift` 成功后写入）。
PLAN_RUNNER_SWIFT=""

# 找 JDK 17+，并把 JAVA_HOME 导成**原生路径**。
#
# ⚠️ **为什么必须转成原生路径**：
#   Windows 的 JVM **不认** MSYS 形态的 `/d/workspace/...` →
#   `core/kotlin/gradlew` 在 JAVA_HOME 未设时会自己挑一个 MSYS 形态的 JDK 路径 →
#   Gradle 于是落到 PATH 上的旧 JDK（本机是 1.8）→
#   适配器层的「JDK 17 闸门」当场报错（报错点离原因很远，很难查）。
#   → 这里把 JAVA_HOME **显式**设成原生路径（Windows 形如 `D:\...`）。
#
# ⚠️ **为什么 JDK 版本不够时要 SKIP 而不是判红**：
#   plan runner 是**加进来**的那一格；本机 JDK 不是 17 时让整道门禁变红 = **误报**
#   （会误报的门禁比没有门禁更坏）。
#   → 显式 SKIP 并点名「需要 JDK 17+」，由该端的 CI 作业闭合。
plan_runner_setup_java() {
  PLAN_RUNNER_JAVA_SKIP_REASON=""
  local raw="" home="" probe="" version=""
  if [ -n "${JAVA_HOME:-}" ]; then
    raw="$JAVA_HOME"
  elif command -v java >/dev/null 2>&1; then
    raw="$(cd "$(dirname "$(command -v java)")/.." && pwd)"
  fi
  if [ -z "$raw" ]; then
    PLAN_RUNNER_JAVA_SKIP_REASON="本机没有可用的 JDK"
    return 1
  fi
  case "$raw" in
    [A-Za-z]:*)
      home="$raw"
      # MSYS 下带反斜杠（可能还带空格）的路径不好 stat →
      #   先把反斜杠换成正斜杠，再取一份 POSIX 形态来试。
      probe="$(cygpath -u "$(printf '%s' "$raw" | tr '\\' '/')" 2>/dev/null || true)"
      ;;
    *)
      home="$(to_native_path "$raw")"
      probe="$raw"
      ;;
  esac
  [ -z "$probe" ] && probe="$home"
  # 存在性检查：原生路径在 MSYS 下不好 stat → 两种形态都试。
  if [ ! -x "$probe/bin/java" ] && [ ! -x "$probe/bin/java.exe" ] &&
    [ ! -x "$home/bin/java" ] && [ ! -x "$home/bin/java.exe" ]; then
    PLAN_RUNNER_JAVA_SKIP_REASON="本机没有可用的 JDK"
    return 1
  fi
  # 版本闸门：Kotlin 2.2 与适配器层都要 **JDK 17+**。
  version="$("$probe/bin/java" -version 2>&1 | head -1 | sed -E 's/.*version "([0-9]+).*/\1/')"
  case "$version" in
    "" | *[!0-9]*) version=0 ;;
  esac
  if [ "$version" -lt 17 ]; then
    PLAN_RUNNER_JAVA_SKIP_REASON="本机的 JDK 是 ${version}，而 Kotlin 端需要 **JDK 17+**"
    return 1
  fi
  JAVA_HOME="$home"
  export JAVA_HOME
  return 0
}

# 找 Swift 工具链。
#
# ⚠️ **Windows 上它常常不在 PATH 里**（本机的 Swift 装在
#    `C:\Users\<user>\AppData\Local\Programs\Swift\Toolchains\<ver>\usr\bin`）→
#    → 除了 PATH，还要找几个常见安装位置。
plan_runner_find_swift() {
  PLAN_RUNNER_SWIFT=""
  PLAN_RUNNER_SWIFT_SKIP_REASON=""
  local candidate
  # ⚠️ **Linux 上不跑** ——
  #   GitHub 的 ubuntu runner **自带 Swift**（`command -v swift` 有值），
  #   但本包的 `Package.swift` 只声明了 `.iOS` / `.macOS`，
  #   而它的 CI 作业（swift core）跑在 **macos-latest** 上 ——
  #   → **Linux 从来没有在这个包上构建过** → 在那里构建 = 拿一个
  #   **未验证的平台**当门禁（它红了没人知道是平台问题还是代码问题）。
  #   → 显式 SKIP，并点名由 CI 的 **swift core** 作业（macos-latest）闭合。
  case "$(uname -s 2>/dev/null || echo unknown)" in
    Linux)
      PLAN_RUNNER_SWIFT_SKIP_REASON="本机是 Linux —— 本包只声明了 .iOS / .macOS 平台，从未在 Linux 上构建过"
      return 1
      ;;
  esac
  if [ -n "${RO_SWIFT:-}" ] && [ -x "$RO_SWIFT" ]; then
    PLAN_RUNNER_SWIFT="$RO_SWIFT"
    return 0
  fi
  if command -v swift >/dev/null 2>&1; then
    PLAN_RUNNER_SWIFT="$(command -v swift)"
    return 0
  fi
  for candidate in \
    "/c/Program Files/Swift/usr/bin/swift" \
    "/c/Users/Administrator/AppData/Local/Programs/Swift/Toolchains/6.4.1+Asserts/usr/bin/swift"
  do
    if [ -x "$candidate" ]; then
      PLAN_RUNNER_SWIFT="$candidate"
      return 0
    fi
  done
  PLAN_RUNNER_SWIFT_SKIP_REASON="本机没有可用的 Swift 工具链"
  return 1
}

# ---------------------------------------------------------------------------
# 跑某一端的 plan runner
# ---------------------------------------------------------------------------

# 公共断言：stdout 必须为空 + 退出码 0 必须真的产出文件。
#
# ⚠️ **「stdout 有内容」通常是「入口没触发」的信号**，
#    而「入口没触发」的退出码是 **0** —— 只看退出码会被骗过去（契约 §3.2）。
# ⚠️ **「退出码 0 但没有产出文件」是本门禁最危险的一种失败**：
#    它看起来像成功，实际什么都没跑。
plan_runner_assert_clean_run() {
  local out="$1" stdout_file="$2" label="$3"
  if [ -s "$stdout_file" ]; then
    ro_fail "${label} 往 stdout 写了内容（契约要求 stdout 什么都不输出）"
    sed -n '1,5p' "$stdout_file"
    return 1
  fi
  if [ ! -f "$out" ]; then
    ro_fail "${label} 退出码 0 但**没有产出输出文件** —— 入口没触发（这正是最危险的一种失败）"
    return 1
  fi
  return 0
}

# 跑 TypeScript 端的 plan runner。
#
# 参数：<仓库根> <向量文件原生路径> <输出原生路径> <stdout 落点> <stderr 落点> <node 可执行文件>
# 返回：runner 的退出码（调用方自己判；stdout / stderr 已重定向到落点）
plan_runner_run_ts() {
  local root="$1" vectors="$2" out="$3" so="$4" se="$5" node="$6"
  local pkg="$root/core/bindings/cocos"
  (
    cd "$pkg"
    "$node" "$pkg/tools/plan-runner.ts" \
      --vectors "$vectors" \
      --out "$out"
  ) >"$so" 2>"$se"
}

# 跑 Kotlin 端的 plan runner（Gradle 的 `planRun` 任务）。
#
# ⚠️ **Gradle 调用不加 `--offline`** —— 与 `check-golden.sh` / `check-event-id.sh`
#    的既有形状一致（首次跑需要预热依赖缓存）。
plan_runner_run_kotlin() {
  local root="$1" vectors="$2" out="$3" so="$4" se="$5"
  local kt="$root/core/kotlin"
  (
    cd "$kt"
    ./gradlew --quiet --console=plain planRun \
      --args="--vectors $vectors --out $out"
  ) >"$so" 2>"$se"
}

# 跑 Swift 端的 plan runner（`ro-plan-runner` 可执行文件）。
#
# ⚠️ **产物名由 product 决定**（`ro-plan-runner`）→ 二进制在 `.build/debug/` 下；
#    Windows 上多一个 `.exe`。
# ⚠️ **每次都构建（增量）** ——
#    早先这里是「**没构建过才**现场构建」→ 改了三端源码之后，门禁**跑的是上次的旧二进制**
#    → 门禁验的不是当前源码。
#    （实测：给 Swift 解码器加了一条检查之后，这道门禁仍用旧产物，
#       报出一条「Swift 把越界向量当 loaded」的**假红**——
#       方向是安全的（红而不是绿），但它证明的是「门禁可能在验一份不存在的代码」。）
#    → 现在**每次跑之前都构建一次**：SwiftPM 自己判断要不要重编，
#    没改动时几乎不花时间，但**产物一定与当前源码一致**。
plan_runner_run_swift() {
  local root="$1" vectors="$2" out="$3" so="$4" se="$5"
  local pkg="$root/core/swift"
  local bin="$pkg/.build/debug/ro-plan-runner"

  ro_info "构建 Swift plan runner（swift build --product ro-plan-runner） ..."
  local build_log="$so.build"
  set +e
  # ⚠️ **`--package-path` 要用原生路径** ——
  #   Windows 版 SwiftPM 不认 MSYS 形态的 `/d/workspace/...`。
  "$PLAN_RUNNER_SWIFT" build --package-path "$(to_native_path "$pkg")" \
    --product ro-plan-runner >"$build_log" 2>&1
  local build_rc=$?
  set -e
  if [ "$build_rc" -ne 0 ]; then
    ro_fail "构建 Swift plan runner 失败（退出码 ${build_rc}）"
    sed -n '1,20p' "$build_log"
    return "$build_rc"
  fi
  if [ ! -x "$bin" ] && [ -x "$bin.exe" ]; then
    bin="$bin.exe"
  fi
  if [ ! -x "$bin" ]; then
    ro_fail "构建成功但找不到产物 $bin —— 产物名与 Package.swift 里的 product 名不一致"
    return 1
  fi
  "$bin" \
    --vectors "$vectors" \
    --out "$out" >"$so" 2>"$se"
}
