#!/usr/bin/env bash
# =============================================================================
# harness/ios/run-acceptance.sh —— iOS 验收**一条命令**
#
# 覆盖台账 §3 的 iOS 相关任务：
#   · T2.1  ATT 集成（授权前不初始化）
#   · T2.5  未同意时零请求（**应用侧**那一半；抓包那一半要 mitmproxy/Charles）
#   · T1.7  firstFrame 触发发生在首帧渲染之后（默认 100 次启动）
#   · T4.5  远程禁用 / kill-switch 生效
#   · T0.5  冷启动归因（30 次）+ `ro-cli perf-gate` 判定
#
# 为什么要有这个脚本：真机验收原先是**六步手工流程**（生成工程 → 编 plan.bin →
# build → 两段式跑 T0.5 → 导出样本 → 再跑一遍 → 喂 perf-gate），
# 每一步都可能因为「忘了某一步」而得到一个**看起来像结论、其实不是结论**的结果
# （最典型：忘了 `TEST_RUNNER_` 前缀 → 样本读不到 → 门禁「跳过」而不是「通过」）。
# 这里把整条链固化成**一个入口 + 一张结论表**。
#
# 用法
# ----
#   # 模拟器（冒烟口径 —— 数字不能当门禁结论，见 harness/ios/README.md §4）
#   bash harness/ios/run-acceptance.sh
#
#   # 真机（门禁口径）
#   bash harness/ios/run-acceptance.sh --device <UDID>
#
#   # 只跑某几项
#   bash harness/ios/run-acceptance.sh --only t4.5,t1.7
#
# ⚠️ **必须经 `bash` 调用** —— 仓里的 `.sh` 一律是 **100644**（没有可执行位），
#    直接执行在 macOS / Linux runner 上会报 `Permission denied`。
#
# 退出码：0 = 全部通过；1 = 有项未通过；2 = 前置不满足（没装 Xcode / 没插设备 …）
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
HOSTAPP_DIR="$REPO_ROOT/harness/ios/HostApp"
PROJECT="$HOSTAPP_DIR/HostApp.xcodeproj"
SCHEME="HostApp"
PLAN="$HOSTAPP_DIR/Resources/plan.bin"
PLAN_SRC="$HOSTAPP_DIR/orchestrator.yaml"
THRESHOLDS="$REPO_ROOT/harness/ios/thresholds.yaml"

# ---- 选项 -------------------------------------------------------------------
MODE="simulator"
DEVICE_UDID=""
SIM_NAME="iPhone 17 Pro"
T1_7_ITERATIONS=100
OUT_DIR="$REPO_ROOT/build/ios-acceptance"
POLICY_PORT=8099
ONLY=""
SKIP=""
START_POLICY=1

usage() {
    sed -n '2,40p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    cat <<'EOF'

选项：
  --device <UDID>        在真机上跑（门禁口径）。不接设备就退 2。
  --simulator [name]     在模拟器上跑（默认 iPhone 17 Pro）—— 冒烟口径。
  --iterations <n>       T1.7 的启动次数（默认 100）。
  --out <dir>            产物目录（默认 build/ios-acceptance）。
  --port <n>             策略服务端端口（默认 8099）。
  --only <t0.5,t1.7,…>   只跑这些项。
  --skip <t0.5,t1.7,…>   不跑这些项。
  --no-policy            不起策略服务端（T4.5 会被跳过）。
  -h, --help             本帮助。

环境变量：
  RO_CLI                 ro-cli 可执行文件路径（默认 target/debug/ro-cli，没有就用 cargo run）。
  DEVELOPER_DIR           选 Xcode（例如 /Applications/Xcode-26.3.0.app/Contents/Developer）。
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --device) DEVICE_UDID="${2:-}"; MODE="device"; shift 2;;
        --simulator) MODE="simulator"; SIM_NAME="${2:-$SIM_NAME}"; shift 2 || shift;;
        --iterations) T1_7_ITERATIONS="${2:-100}"; shift 2;;
        --out) OUT_DIR="${2:-$OUT_DIR}"; shift 2;;
        --port) POLICY_PORT="${2:-8099}"; shift 2;;
        --only) ONLY="${2:-}"; shift 2;;
        --skip) SKIP="${2:-}"; shift 2;;
        --no-policy) START_POLICY=0; shift;;
        -h|--help) usage; exit 0;;
        *) echo "[FAIL] 不认识的选项：$1" >&2; usage; exit 2;;
    esac
done

# ---- 小工具 -----------------------------------------------------------------
RESULTS=()
FAILED=0

say()  { printf '%s\n' "$*"; }
step() { printf '\n\033[1m===== %s =====\033[0m\n' "$*"; }
ok()   { printf '\033[32m[PASS]\033[0m %s\n' "$*"; }
bad()  { printf '\033[31m[FAIL]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[SKIP]\033[0m %s\n' "$*"; }

record() {
    # record <项目> <PASS|FAIL|SKIP> <证据>
    RESULTS+=("$1|$2|$3")
    if [ "$2" = "FAIL" ]; then FAILED=1; fi
}

die() {
    bad "$1"
    shift
    for line in "$@"; do printf '       %s\n' "$line"; done
    exit 2
}

contains() {
    # contains <逗号列表> <项>
    case ",$1," in *",$2,"*) return 0;; esac
    return 1
}

want() {
    # want <项> —— 该项要不要跑
    if [ -n "$ONLY" ] && ! contains "$ONLY" "$1"; then return 1; fi
    if [ -n "$SKIP" ] && contains "$SKIP" "$1"; then return 1; fi
    return 0
}

lan_ip() {
    for iface in en0 en1 en2; do
        address="$(ipconfig getifaddr "$iface" 2>/dev/null)"
        if [ -n "$address" ]; then printf '%s\n' "$address"; return 0; fi
    done
    printf '%s\n' "127.0.0.1"
}

RO_CLI_CMD=()
if [ -n "${RO_CLI:-}" ]; then
    RO_CLI_CMD=("$RO_CLI")
elif [ -x "$REPO_ROOT/target/debug/ro-cli" ]; then
    RO_CLI_CMD=("$REPO_ROOT/target/debug/ro-cli")
else
    RO_CLI_CMD=(cargo run -q -p ro-cli --)
fi

# ---- 前置 -------------------------------------------------------------------
step "前置检查"

command -v xcodebuild >/dev/null 2>&1 || die "找不到 xcodebuild" \
    "装 Xcode，或用 DEVELOPER_DIR 指向某个版本（例：/Applications/Xcode-26.3.0.app/Contents/Developer）"
# ⚠️ `xcode-select -p` 指向 **CommandLineTools** 时，`xcodebuild` 存在但跑不起来
#    （"requires Xcode, but active developer directory ... is a command line tools instance"）。
#    那不是「没装 Xcode」—— 不给提示的话，报错会让人以为要去装 Xcode。
if ! xcodebuild -version >/dev/null 2>&1; then
    die "xcodebuild 跑不起来" \
        "多半是 xcode-select 指向的是 CommandLineTools 而不是完整 Xcode" \
        "用 DEVELOPER_DIR 指向具体版本：" \
        "DEVELOPER_DIR=/Applications/Xcode-26.3.0.app/Contents/Developer"
fi
command -v python3 >/dev/null 2>&1 || die "找不到 python3" "宿主机侧的导出脚本与策略服务端都要它"
command -v xcodegen >/dev/null 2>&1 || die "找不到 xcodegen" \
    "HostApp.xcodeproj 是**生成物**（仓规不入库）→ brew install xcodegen"

say "xcodebuild : $(xcodebuild -version | head -1)"
say "DEVELOPER_DIR: ${DEVELOPER_DIR:-（用 xcode-select 选的那个）}"

DESTINATION=""
if [ "$MODE" = "device" ]; then
    [ -n "$DEVICE_UDID" ] || die "--device 需要给 UDID" "xcrun devicectl list devices 可以看到"
    command -v xcrun >/dev/null 2>&1 || die "找不到 xcrun"
    if ! xcrun devicectl list devices 2>/dev/null | grep -q "$DEVICE_UDID"; then
        die "设备 $DEVICE_UDID 不在线" \
            "插上设备、点「信任」、iOS 16+ 开开发者模式、Xcode 登录 Apple ID 做自动签名"
    fi
    DESTINATION="platform=iOS,id=$DEVICE_UDID"
    say "设备      : ${DEVICE_UDID}（门禁口径）"
else
    DESTINATION="platform=iOS Simulator,name=$SIM_NAME"
    say "模拟器    : ${SIM_NAME}（冒烟口径 —— 数字不能当门禁结论，见 harness/ios/README.md §4）"
fi

mkdir -p "$OUT_DIR" || die "建不了产物目录：$OUT_DIR"
say "产物目录  : $OUT_DIR"

# ---- plan.bin（宿主要读它，策略服务端也要读它 —— 必须同一份）----------------
step "准备 plan.bin"
if [ -f "$PLAN" ] && [ "$PLAN" -nt "$PLAN_SRC" ]; then
    say "已存在且比 orchestrator.yaml 新：$PLAN"
else
    say "编译 $PLAN_SRC → $PLAN"
    if ! (cd "$REPO_ROOT" && "${RO_CLI_CMD[@]}" build harness/ios/HostApp/orchestrator.yaml --out "$PLAN"); then
        die "编不出 plan.bin" "宿主 App 与策略服务端都读它 —— 没有它整套验收都跑不起来"
    fi
fi

# ---- 生成 Xcode 工程（生成物，不入库）--------------------------------------
step "生成 Xcode 工程"
(cd "$HOSTAPP_DIR" && xcodegen generate) || die "xcodegen 失败"

# ---- 策略服务端（T4.5）-----------------------------------------------------
POLICY_PID=""
POLICY_URL=""
if [ "$START_POLICY" = "1" ]; then
    step "起策略服务端（T4.5）"
    if [ "$MODE" = "device" ]; then
        POLICY_HOST="$(lan_ip)"
    else
        POLICY_HOST="127.0.0.1"
    fi
    POLICY_URL="http://$POLICY_HOST:$POLICY_PORT/policy"
    python3 "$SCRIPT_DIR/policy_server.py" --plan "$PLAN" --port "$POLICY_PORT" \
        >"$OUT_DIR/policy-server.log" 2>&1 &
    POLICY_PID=$!
    # 等它真的能应答（不然设备第一次轮询会拿到「连不上」→ 策略永远不生效）
    #
    # ⚠️ **必须绕开本机代理**：开着 http_proxy 的机器上，curl 会把
    #    `127.0.0.1:8099` 也交给代理 → 健康检查要么超时要么失败，
    #    看起来像「服务端没起来」（2026-12-27 本机实测踩到）。
    READY=0
    for _ in $(seq 1 40); do
        if curl -sf --noproxy '*' "http://127.0.0.1:$POLICY_PORT/healthz" >/dev/null 2>&1; then READY=1; break; fi
        sleep 0.25
    done
    if [ "$READY" != "1" ]; then
        warn "策略服务端没起来（T4.5 将被跳过）—— 日志：$OUT_DIR/policy-server.log"
        POLICY_URL=""
        [ -n "$POLICY_PID" ] && kill "$POLICY_PID" 2>/dev/null
        POLICY_PID=""
    else
        say "策略服务端 : ${POLICY_URL}（设备端用 ${POLICY_HOST}）"
    fi
fi

cleanup() {
    if [ -n "$POLICY_PID" ]; then
        kill "$POLICY_PID" 2>/dev/null
        wait "$POLICY_PID" 2>/dev/null
    fi
}
trap cleanup EXIT

# ---- 编译（一次）-----------------------------------------------------------
step "编译测试产物"
DERIVED="$OUT_DIR/DerivedData"
BUILD_LOG="$OUT_DIR/build.log"
if ! xcodebuild build-for-testing \
        -project "$PROJECT" -scheme "$SCHEME" -destination "$DESTINATION" \
        -derivedDataPath "$DERIVED" >"$BUILD_LOG" 2>&1; then
    bad "编译失败 —— 日志：$BUILD_LOG"
    grep -E "error:|error " "$BUILD_LOG" | head -20
    exit 1
fi
say "编译成功（${BUILD_LOG}）"

# 跑一条 UI 测试的公共部分
run_test() {
    # run_test <名字> <结果文件> <额外环境变量…> -- <only-testing…>
    local name="$1"; shift
    local result="$1"; shift
    local envs=()
    while [ $# -gt 0 ] && [ "$1" != "--" ]; do envs+=("$1"); shift; done
    shift || true
    local log="$OUT_DIR/$name.log"
    say "→ $name"
    # ⚠️ bash 3.2（macOS 自带）在 `set -u` 下会把**空数组**的 `"${arr[@]}"`
    #    当成「未绑定变量」而报错 → 这里显式分两支，不用 `${arr[@]+...}` 的绕法。
    if [ "${#envs[@]}" -gt 0 ]; then
        env "${envs[@]}" xcodebuild test-without-building \
            -project "$PROJECT" -scheme "$SCHEME" -destination "$DESTINATION" \
            -derivedDataPath "$DERIVED" -resultBundlePath "$result" "$@" >"$log" 2>&1
    else
        xcodebuild test-without-building \
            -project "$PROJECT" -scheme "$SCHEME" -destination "$DESTINATION" \
            -derivedDataPath "$DERIVED" -resultBundlePath "$result" "$@" >"$log" 2>&1
    fi
    return $?
}

# ---- T2.1 / T2.5（应用侧）--------------------------------------------------
if want t2.1 || want t2.5; then
    step "T2.1 / T2.5 —— 授权前不初始化、未同意时零请求"
    # ⚠️ xcresult 是**目录**（bundle），`rm -f` 删不掉 → 必须带 `-r`。
    rm -rf "$OUT_DIR/consent.xcresult"
    if run_test "t2.1-t2.5" "$OUT_DIR/consent.xcresult" -- \
        -only-testing:HostAppUITests/RoAcceptanceTests/testConsentGatedSdksAreNotInitializedBeforeAuthorization \
        -only-testing:HostAppUITests/RoAcceptanceTests/testConsentGrantUnblocksConsentGatedSdk; then
        ok "T2.1 / T2.5 通过（应用侧）"
        record "T2.1 / T2.5（应用侧）" "PASS" "$OUT_DIR/t2.1-t2.5.log"
    else
        bad "T2.1 / T2.5 未通过 —— 日志：$OUT_DIR/t2.1-t2.5.log"
        record "T2.1 / T2.5（应用侧）" "FAIL" "$OUT_DIR/t2.1-t2.5.log"
    fi
fi

# ---- T1.7 -------------------------------------------------------------------
if want t1.7; then
    step "T1.7 —— firstFrame 触发在首帧渲染之后（$T1_7_ITERATIONS 次启动）"
    rm -rf "$OUT_DIR/t1.7.xcresult"
    if run_test "t1.7" "$OUT_DIR/t1.7.xcresult" "TEST_RUNNER_RO_T1_7_ITERATIONS=$T1_7_ITERATIONS" -- \
        -only-testing:HostAppUITests/RoAcceptanceTests/testFirstFrameTriggeredInitHappensAfterFirstFrameRendered; then
        ok "T1.7 通过（$T1_7_ITERATIONS 次启动）"
        record "T1.7（$T1_7_ITERATIONS 次启动）" "PASS" "$OUT_DIR/t1.7.log"
    else
        bad "T1.7 未通过 —— 日志：$OUT_DIR/t1.7.log"
        record "T1.7（$T1_7_ITERATIONS 次启动）" "FAIL" "$OUT_DIR/t1.7.log"
    fi
fi

# ---- T4.5 -------------------------------------------------------------------
if want t4.5; then
    step "T4.5 —— 远程禁用 / kill-switch 生效"
    if [ -z "$POLICY_URL" ]; then
        warn "没有策略服务端 → T4.5 跳过（不是「通过」）"
        record "T4.5（kill-switch）" "SKIP" "策略服务端没起来"
    else
        rm -rf "$OUT_DIR/t4.5.xcresult"
        if run_test "t4.5" "$OUT_DIR/t4.5.xcresult" "TEST_RUNNER_RO_POLICY_URL=$POLICY_URL" -- \
            -only-testing:HostAppUITests/RoAcceptanceTests/testKillSwitchStopsSdkInitialization; then
            ok "T4.5 通过（策略 ${POLICY_URL}）"
            record "T4.5（kill-switch）" "PASS" "$OUT_DIR/t4.5.log"
        else
            bad "T4.5 未通过 —— 日志：$OUT_DIR/t4.5.log"
            record "T4.5（kill-switch）" "FAIL" "$OUT_DIR/t4.5.log"
        fi
    fi
fi

# ---- T0.5（两段式）---------------------------------------------------------
if want t0.5; then
    step "T0.5 —— 冷启动归因（两段式：先跑 → 导出样本 → 再跑 → 写报告）"
    PERF_DIR="$OUT_DIR/perf"
    mkdir -p "$PERF_DIR"
    SAMPLES="$OUT_DIR/launch-samples.json"
    RESULT="$OUT_DIR/perf.xcresult"

    # ① 先跑一趟：逐次样本只在 result bundle 里，测试进程内读不到 → 这一趟**预期红**
    rm -rf "$RESULT"
    say "→ 第 1 趟（只为产出 result bundle，这一趟样本数不足是预期的）"
    run_test "t0.5-stage1" "$RESULT" -- \
        -only-testing:HostAppUITests/ColdStartLaunchTests/testColdStartLaunchPerformance >/dev/null 2>&1
    STAGE1_RC=$?
    say "   第 1 趟退出码 $STAGE1_RC"

    # ② 宿主机侧导出逐次样本
    rm -f "$SAMPLES"
    if ! python3 "$SCRIPT_DIR/extract_launch_samples.py" --result "$RESULT" --out "$SAMPLES"; then
        bad "导不出逐次样本 —— 样本只有 .xcresult 里有"
        record "T0.5（冷启动归因）" "FAIL" "$OUT_DIR/t0.5-stage1.log"
    elif [ ! -s "$SAMPLES" ]; then
        bad "导出的样本是空的：$SAMPLES"
        record "T0.5（冷启动归因）" "FAIL" "$SAMPLES"
    else
        say "   样本已导出：$SAMPLES"
        # ③ 把样本喂回去 → 这一趟写出 perf-ios.json
        rm -rf "$RESULT"
        if run_test "t0.5-stage2" "$RESULT" \
            "TEST_RUNNER_RO_XCRESULT_PATH=$SAMPLES" "TEST_RUNNER_RO_PERF_OUT=$PERF_DIR" -- \
            -only-testing:HostAppUITests/ColdStartLaunchTests/testColdStartLaunchPerformance; then
            ok "T0.5 第二趟通过"
            REPORT="$PERF_DIR/perf-ios.json"
            if [ ! -f "$REPORT" ]; then
                bad "没有产出 $REPORT"
                record "T0.5（冷启动归因）" "FAIL" "$OUT_DIR/t0.5-stage2.log"
            else
                # ④ 交给 CLI 判定（与 CI 门禁同一份代码）
                if (cd "$REPO_ROOT" && "${RO_CLI_CMD[@]}" perf-gate --report "$REPORT" --thresholds "$THRESHOLDS"); then
                    ok "perf-gate 判定通过（${REPORT}）"
                    record "T0.5（冷启动归因）" "PASS" "$REPORT"
                else
                    bad "perf-gate 判定未通过 —— 报告：$REPORT"
                    record "T0.5（冷启动归因）" "FAIL" "$REPORT"
                fi
            fi
        else
            bad "T0.5 第二趟未通过 —— 日志：$OUT_DIR/t0.5-stage2.log"
            record "T0.5（冷启动归因）" "FAIL" "$OUT_DIR/t0.5-stage2.log"
        fi
    fi
fi

# ---- 汇总 -------------------------------------------------------------------
step "汇总"
printf '%-28s %-6s %s\n' "项目" "结论" "证据"
for row in "${RESULTS[@]}"; do
    IFS='|' read -r name status evidence <<<"$row"
    printf '%-28s %-6s %s\n' "$name" "$status" "$evidence"
done
say ""
if [ "$MODE" = "simulator" ]; then
    warn "本次跑在**模拟器**上 —— 数字只能算冒烟，不能当门禁结论（harness/ios/README.md §4）"
fi
if [ "$FAILED" != "0" ]; then
    bad "有项未通过"
    exit 1
fi
ok "全部通过"
exit 0
