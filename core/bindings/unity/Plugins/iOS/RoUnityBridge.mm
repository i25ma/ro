// =============================================================================
// RO Unity 绑定 —— iOS 原生桥（**纯转发层**）
//
// 放置位置：Assets/Plugins/iOS/RoUnityBridge.mm
//
// ## 职责
//
// 本文件只做一件事：把 C# 的 `[DllImport("__Internal")]` 符号
// （`ro_unity_*`）**转发**给 Swift Core 导出的 C ABI（`ro_core_*`）。
//
// 它 **不再** 认识任何 Swift 类型，也 **不再** 需要任何 `.swift` 源文件。
//
// ## 为什么不再有 Swift 薄壳
//
// 旧版这里靠 `NSClassFromString(@"RoUnityBridgeSwift")` 找一层 Swift 薄壳，
// 而 **Unity 不保证** 编译 `Assets/Plugins/iOS/` 下的 `.swift` 源文件：
// 薄壳缺席时本文件 **照样能编译**，但运行时会报「原生 Core 不可用」，
// 而且客户 **很难自查**。
//
// 现在 `ro_core_*` 由 `core/swift` 的 `RoCoreC` target 用 `@_cdecl` 导出
// （见 `spec/c-abi.md`），客户只要把 **预编译的 XCFramework** 加进 Xcode 工程。
//
// ## 失败模式的变化（这是本次改造的 **主要收益**）
//
//   旧版：薄壳缺席 → **运行时** 才发现（游戏跑起来才报「原生 Core 不可用」）。
//   现在：XCFramework 没链接 → **链接期** 就失败（符号找不到）。
//
// 后者好得多：它不会「编译通过、运行时报原生 Core 不可用」。
//
// ## 与 C# 的契约
//
// C# 的方法名表在 `Runtime/Interop/RoNativeNames.iOS.cs`；
// `tools/check_unity_conformance.py` 会把两边 **逐个比对**——改名必须同时改两处。
//
// ## 编码约定
//
// 返回的字符串一律 **ASCII**（`plan_id` 是小写十六进制；错误信息用英文），
// 因为 C# 侧用 `Marshal.PtrToStringAnsi` 读取。
// =============================================================================

#import <Foundation/Foundation.h>

#include <pthread.h>
#include <stdint.h>
#include <string.h>

// C ABI 的 **唯一声明真源**（本文件的逐字节副本由
// `core/swift/tools/check_c_abi.py` 断言与 `core/swift/include/ro_core.h` 相同）。
#include "ro_core.h"

#pragma mark - 内部工具

/// 字符串返回缓冲区大小。
#define RO_UNITY_STRING_BUFFER_SIZE 1024

/// `plan_id` 的原始字节数（`spec/c-abi.md`）。
#define RO_UNITY_PLAN_ID_BYTES 16

/// 字符串返回缓冲区（受锁保护）。
static char g_stringBuffer[RO_UNITY_STRING_BUFFER_SIZE];
static pthread_mutex_t g_stringLock = PTHREAD_MUTEX_INITIALIZER;

/// 把一段字节以 **小写十六进制** 写进静态缓冲区并返回其指针。
///
/// ⚠️ **返回的是内部静态缓冲区**：下一次调用会被覆盖。
/// 调用方必须 **立刻** 拷贝走（C# 侧用 `Marshal.PtrToStringAnsi`，正是立刻拷的）。
static const char *RoUnityCopyHex(const uint8_t *bytes, size_t count) {
    if (bytes == NULL) {
        count = 0;
    }
    if (count > RO_UNITY_PLAN_ID_BYTES) {
        count = RO_UNITY_PLAN_ID_BYTES;
    }

    pthread_mutex_lock(&g_stringLock);
    for (size_t index = 0; index < count; index++) {
        uint8_t value = bytes[index];
        g_stringBuffer[index * 2 + 0] = "0123456789abcdef"[value >> 4];
        g_stringBuffer[index * 2 + 1] = "0123456789abcdef"[value & 0x0F];
    }
    g_stringBuffer[count * 2] = '\0';
    pthread_mutex_unlock(&g_stringLock);
    return g_stringBuffer;
}

/// 把一段 **ASCII** 文本写进静态缓冲区并返回其指针。
///
/// ⚠️ **返回的是内部静态缓冲区**：下一次调用会被覆盖。
static const char *RoUnityCopyAscii(const char *text, size_t count) {
    pthread_mutex_lock(&g_stringLock);
    if (text == NULL) {
        count = 0;
    }
    if (count > RO_UNITY_STRING_BUFFER_SIZE - 1) {
        count = RO_UNITY_STRING_BUFFER_SIZE - 1;
    }
    if (count > 0) {
        memcpy(g_stringBuffer, text, count);
    }
    g_stringBuffer[count] = '\0';
    pthread_mutex_unlock(&g_stringLock);
    return g_stringBuffer;
}

#pragma mark - C ABI

extern "C" {

/// 解码 plan.bin 并建立会话；失败返回 0。
int64_t ro_unity_create_session(const void *bytes, int32_t length) {
    @autoreleasepool {
        if (bytes == NULL || length <= 0) {
            return 0;
        }

        // 版本协商：C ABI 的版本必须与本桥编译时一致。
        // 不一致就 **拒绝建会话**——带着不匹配的签名去调会静默地读到错位的参数。
        if (ro_core_abi_version() != RO_CORE_ABI_VERSION) {
            NSLog(@"[RO] ro_core ABI 版本不匹配：native=%d，bridge=%d",
                  (int)ro_core_abi_version(), (int)RO_CORE_ABI_VERSION);
            return 0;
        }

        return ro_core_session_create((const uint8_t *)bytes, (int64_t)length);
    }
}

/// 销毁会话（幂等）。
void ro_unity_destroy_session(int64_t handle) {
    @autoreleasepool {
        ro_core_session_destroy(handle);
    }
}

/// 调用 Core 求值；返回动作条数，-1 表示失败。
int32_t ro_unity_evaluate(int64_t handle,
                           int32_t eventId,
                           int64_t nowMs,
                           int32_t consentState,
                           int32_t loginState,
                           int64_t executedMask,
                           int64_t skippedMask,
                           int32_t triggeredMask,
                           int32_t *outActions,
                           int32_t outCapacity) {
    @autoreleasepool {
        if (outActions == NULL || outCapacity <= 0) {
            return -1;
        }

        // C ABI 直接写进调用方的缓冲（每条动作 3 个 int：action / sdk_id / reason）。
        return ro_core_session_evaluate(handle,
                                        eventId,
                                        nowMs,
                                        consentState,
                                        loginState,
                                        executedMask,
                                        skippedMask,
                                        triggeredMask,
                                        outActions,
                                        outCapacity);
    }
}

/// 取条目数；-1 表示失败。
int32_t ro_unity_entry_count(int64_t handle) {
    @autoreleasepool {
        return ro_core_session_entry_count(handle);
    }
}

/// 取条目表（每条 6 个 int）；返回条目数，-1 表示失败。
int32_t ro_unity_entries(int64_t handle,
                          int32_t *outEntries,
                          int32_t outCapacity) {
    @autoreleasepool {
        if (outEntries == NULL || outCapacity <= 0) {
            return -1;
        }

        return ro_core_session_entries(handle, outEntries, outCapacity);
    }
}

/// 取 plan_id（十六进制文本）。
///
/// ⚠️ **返回的是内部静态缓冲区**：下一次调用会被覆盖。
const char *ro_unity_plan_id(int64_t handle) {
    @autoreleasepool {
        uint8_t raw[RO_UNITY_PLAN_ID_BYTES];
        int32_t written = ro_core_session_plan_id(handle, raw, (int32_t)sizeof(raw));
        if (written <= 0) {
            return RoUnityCopyAscii(NULL, 0);
        }
        return RoUnityCopyHex(raw, (size_t)written);
    }
}

/// 取同意模式（0=att 1=cmp 2=manual）。
int32_t ro_unity_consent_mode(int64_t handle) {
    @autoreleasepool {
        return ro_core_session_consent_mode(handle);
    }
}

/// 取 init 总预算（毫秒）。
int32_t ro_unity_init_budget_ms(int64_t handle) {
    @autoreleasepool {
        return ro_core_session_init_budget_ms(handle);
    }
}

/// 取最近一次失败的原因（ASCII）。
///
/// ⚠️ **返回的是内部静态缓冲区**：下一次调用会被覆盖。
const char *ro_unity_last_error(void) {
    @autoreleasepool {
        char buffer[RO_UNITY_STRING_BUFFER_SIZE];
        int32_t written = ro_core_last_error(0, (uint8_t *)buffer, (int32_t)sizeof(buffer));
        if (written < 0) {
            return RoUnityCopyAscii("native core unavailable",
                                    sizeof("native core unavailable") - 1);
        }
        return RoUnityCopyAscii(buffer, (size_t)written);
    }
}

/// 取同意等待超时（毫秒）。
///
/// 供 C# 宿主实现「同意等待计时器」用（`spec/gate-semantics.md` §5.5）：
/// C# 侧的 plan 数据 **全部来自原生桥**（它不自己解析 plan.bin），
/// 所以「同意还没到，等到什么时候为止」这个上限 **只能**从这里取。
///
/// 未知句柄 → `0`（**不计时**，与 `condition_timeout_ms` 的 `0` 同约定）。
int32_t ro_unity_consent_timeout(int64_t handle) {
    @autoreleasepool {
        return ro_core_session_consent_timeout(handle);
    }
}


#pragma mark - 遥测（转发到 C ABI 的遥测符号）
//
// 这组符号把 C# 的 `ro_unity_telemetry_*` **原样转发**给 C ABI；
// 真正的实现在 Swift 侧的 `RoUnityTelemetry` 门面里（`spec/c-abi.md` §3.12 起）。
//
// ⚠️ **转发层不做任何判断**：连「遥测装上了没有」都不查 ——
//    那是 Swift 侧的事（C ABI 自己会返回 0 / 1）。
//
// 文本一律 **显式长度**、**不要求 NUL 结尾**（与 `ro_core.h` 同一口径）。

/// 遥测是否已装上。
int32_t ro_unity_telemetry_is_installed(void) {
    @autoreleasepool {
        return ro_core_telemetry_is_installed();
    }
}

/// 装上遥测（宿主显式开启）。
int32_t ro_unity_telemetry_install(const uint8_t *endpoint, int32_t endpointLen,
                                   const uint8_t *platform, int32_t platformLen,
                                   const uint8_t *appVersion, int32_t appVersionLen,
                                   int32_t coldStart,
                                   const uint8_t *deviceClass, int32_t deviceClassLen,
                                   const uint8_t *sdkVersions, int32_t sdkVersionsLen) {
    @autoreleasepool {
        return ro_core_telemetry_install(endpoint, endpointLen,
                                         platform, platformLen,
                                         appVersion, appVersionLen,
                                         coldStart,
                                         deviceClass, deviceClassLen,
                                         sdkVersions, sdkVersionsLen);
    }
}

/// 卸下遥测（幂等）。
void ro_unity_telemetry_uninstall(void) {
    @autoreleasepool {
        ro_core_telemetry_uninstall();
    }
}

/// `ro.session.start`。
int32_t ro_unity_telemetry_session_start(void) {
    @autoreleasepool {
        return ro_core_telemetry_session_start();
    }
}

/// `ro.sdk.init.begin`。
int32_t ro_unity_telemetry_sdk_init_begin(int32_t sdkId, int32_t trigger,
                                           int32_t priority, int32_t requiresConsent) {
    @autoreleasepool {
        return ro_core_telemetry_sdk_init_begin(sdkId, trigger, priority, requiresConsent);
    }
}

/// `ro.sdk.init.end`。
int32_t ro_unity_telemetry_sdk_init_end(int32_t sdkId, int32_t durationMs,
                                         const uint8_t *result, int32_t resultLen,
                                         const uint8_t *resultDetail, int32_t resultDetailLen) {
    @autoreleasepool {
        return ro_core_telemetry_sdk_init_end(sdkId, durationMs,
                                               result, resultLen,
                                               resultDetail, resultDetailLen);
    }
}

/// `ro.sdk.init.skipped`。
int32_t ro_unity_telemetry_sdk_init_skipped(int32_t sdkId, int32_t reason,
                                             int32_t consentState,
                                             const uint8_t *businessState, int32_t businessStateLen) {
    @autoreleasepool {
        return ro_core_telemetry_sdk_init_skipped(sdkId, reason, consentState,
                                                   businessState, businessStateLen);
    }
}

/// `ro.consent.state`。
int32_t ro_unity_telemetry_consent_state(int32_t consentState, int32_t consentSource,
                                          const uint8_t *reason, int32_t reasonLen,
                                          const uint8_t *businessState, int32_t businessStateLen) {
    @autoreleasepool {
        return ro_core_telemetry_consent_state(consentState, consentSource,
                                                reason, reasonLen,
                                                businessState, businessStateLen);
    }
}

/// `ro.budget.exceeded`。
int32_t ro_unity_telemetry_budget_exceeded(const uint8_t *budgetKind, int32_t budgetKindLen,
                                            int32_t actual, int32_t limit, int32_t sdkId) {
    @autoreleasepool {
        return ro_core_telemetry_budget_exceeded(budgetKind, budgetKindLen,
                                                  actual, limit, sdkId);
    }
}

/// `ro.session.end`。
int32_t ro_unity_telemetry_session_end(int32_t totalInitMs, int32_t sdkCount,
                                       int32_t deferredCount) {
    @autoreleasepool {
        return ro_core_telemetry_session_end(totalInitMs, sdkCount, deferredCount);
    }
}

/// 冲一次队列（不强制）。
void ro_unity_telemetry_flush(void) {
    @autoreleasepool {
        ro_core_telemetry_flush();
    }
}

}  // extern "C"
