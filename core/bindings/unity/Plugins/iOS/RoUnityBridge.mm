// =============================================================================
// RO Unity 绑定 —— iOS 原生桥（C ABI）
//
// 放置位置：Assets/Plugins/iOS/RoUnityBridge.mm
//
// ## 职责
//
// 本文件只做三件事：
//   1. 导出 `extern "C"` 符号（C# 的 `[DllImport("__Internal")]` 绑定到这里）；
//   2. 声明 **Swift 薄壳** 的 ObjC 契约（`@protocol RoUnityBridgeShim`）；
//   3. 在运行时按类名找到薄壳（`NSClassFromString`）并转发。
//
// ## 为什么用 `NSClassFromString` 而不是直接 `[RoUnityBridgeSwift shared]`
//
// Swift 类与 ObjC 代码在 **同一个 Xcode target** 里时，ObjC 侧只能通过
// 编译器生成的 `<ProductName>-Swift.h` 头文件访问它——
// 而那个头文件名取决于 **游戏工程的名字**（Unity 生成的项目名不可预测）。
//
// 因此本文件 **不在编译期** 引用 Swift 类，而是：
//   * 用 `@protocol` 约定选择器；
//   * 运行时用 `NSClassFromString(@"RoUnityBridgeSwift")` 找到实现。
//
// 好处：**薄壳缺席时本文件照样能编译**，而且会返回「原生 Core 不可用」，
// 而不是让整个 iOS 构建挂掉。
//
// ## 与 C# 的契约
//
// C# 的方法名表在 `Runtime/Interop/RoNativeNames.iOS.cs`；
// `tools/check_unity_conformance.py` 会把两边 **逐个比对**——改名必须同时改两处。
//
// ## 编码约定
//
// 返回的字符串一律 **ASCII**（`plan_id` 是十六进制；错误信息用英文），
// 因为 C# 侧用 `Marshal.PtrToStringAnsi` 读取。
// =============================================================================

#import <Foundation/Foundation.h>

#include <pthread.h>
#include <stdint.h>
#include <string.h>

#pragma mark - Swift 薄壳的 ObjC 契约

/// RO Unity 桥的 ObjC 侧契约。
///
/// 选择器由 `RoUnityBridgeSwift.swift` 用显式 `@objc(...)` 实现，
/// 改名必须 **同时** 改两处（并更新 `tools/check_unity_conformance.py` 的期望）。
@protocol RoUnityBridgeShim <NSObject>

/// 解码 plan.bin 并建立会话；失败返回 0。
- (int64_t)roCreateSession:(NSData *)data;

/// 销毁会话（幂等）。
- (void)roDestroySession:(int64_t)handle;

/// 调用 Core 求值；返回动作条数，-1 表示失败。
- (int32_t)roEvaluate:(int64_t)handle
               eventId:(int32_t)eventId
                 nowMs:(int64_t)nowMs
          consentState:(int32_t)consentState
            loginState:(int32_t)loginState
          executedMask:(int64_t)executedMask
           skippedMask:(int64_t)skippedMask
          triggeredMask:(int32_t)triggeredMask
            outActions:(NSMutableData *)outActions
           outCapacity:(int32_t)outCapacity;

/// 取条目数；-1 表示失败。
- (int32_t)roEntryCount:(int64_t)handle;

/// 取条目表（每条 6 个 int）；返回条目数，-1 表示失败。
- (int32_t)roEntries:(int64_t)handle
           outEntries:(NSMutableData *)outEntries
          outCapacity:(int32_t)outCapacity;

/// 取 plan_id（十六进制文本）。
- (NSString *)roPlanId:(int64_t)handle;

/// 取同意模式（0=att 1=cmp 2=manual）。
- (int32_t)roConsentMode:(int64_t)handle;

/// 取 init 总预算（毫秒）。
- (int32_t)roInitBudgetMs:(int64_t)handle;

/// 取最近一次失败的原因（ASCII）。
- (NSString *)roLastError;

@end

#pragma mark - 内部工具

/// 字符串返回缓冲区大小。
#define RO_UNITY_STRING_BUFFER_SIZE 1024

/// 字符串返回缓冲区（受锁保护）。
static char g_stringBuffer[RO_UNITY_STRING_BUFFER_SIZE];
static pthread_mutex_t g_stringLock = PTHREAD_MUTEX_INITIALIZER;

/// 把一个 NSString 拷进静态缓冲区并返回其指针。
///
/// C# 侧用 `Marshal.PtrToStringAnsi` 立刻拷贝走，因此缓冲区可以复用。
static const char *RoUnityCopyString(NSString *value) {
    pthread_mutex_lock(&g_stringLock);
    if (value == nil) {
        g_stringBuffer[0] = '\0';
    } else {
        const char *utf8 = [value UTF8String];
        if (utf8 == nil) {
            g_stringBuffer[0] = '\0';
        } else {
            size_t length = strlen(utf8);
            if (length > RO_UNITY_STRING_BUFFER_SIZE - 1) {
                length = RO_UNITY_STRING_BUFFER_SIZE - 1;
            }
            memcpy(g_stringBuffer, utf8, length);
            g_stringBuffer[length] = '\0';
        }
    }
    pthread_mutex_unlock(&g_stringLock);
    return g_stringBuffer;
}

/// 找到 Swift 薄壳；找不到返回 nil（此时本桥报告「原生 Core 不可用」）。
static id<RoUnityBridgeShim> RoUnityGetShim(void) {
    static id<RoUnityBridgeShim> shim = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        Class shimClass = NSClassFromString(@"RoUnityBridgeSwift");
        if (shimClass != Nil) {
            shim = (id<RoUnityBridgeShim>)[[shimClass alloc] init];
        }
    });
    return shim;
}

#pragma mark - C ABI

extern "C" {

/// 解码 plan.bin 并建立会话；失败返回 0。
int64_t ro_unity_create_session(const void *bytes, int32_t length) {
    @autoreleasepool {
        id<RoUnityBridgeShim> shim = RoUnityGetShim();
        if (shim == nil) {
            return 0;
        }
        if (bytes == NULL || length <= 0) {
            return 0;
        }
        NSData *data = [NSData dataWithBytes:bytes length:(NSUInteger)length];
        return [shim roCreateSession:data];
    }
}

/// 销毁会话（幂等）。
void ro_unity_destroy_session(int64_t handle) {
    @autoreleasepool {
        id<RoUnityBridgeShim> shim = RoUnityGetShim();
        if (shim == nil) {
            return;
        }
        [shim roDestroySession:handle];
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
        id<RoUnityBridgeShim> shim = RoUnityGetShim();
        if (shim == nil || outActions == NULL || outCapacity <= 0) {
            return -1;
        }

        NSMutableData *buffer =
            [NSMutableData dataWithLength:(NSUInteger)outCapacity * sizeof(int32_t)];

        int32_t count = [shim roEvaluate:handle
                                 eventId:eventId
                                   nowMs:nowMs
                            consentState:consentState
                              loginState:loginState
                            executedMask:executedMask
                             skippedMask:skippedMask
                            triggeredMask:triggeredMask
                              outActions:buffer
                             outCapacity:outCapacity];

        if (count > 0) {
            // 每条动作 3 个 int（action / sdk_id / reason）。
            int64_t ints = (int64_t)count * 3;
            if (ints > (int64_t)outCapacity) {
                ints = (int64_t)outCapacity;
            }
            memcpy(outActions, buffer.bytes, (size_t)ints * sizeof(int32_t));
        }
        return count;
    }
}

/// 取条目数；-1 表示失败。
int32_t ro_unity_entry_count(int64_t handle) {
    @autoreleasepool {
        id<RoUnityBridgeShim> shim = RoUnityGetShim();
        if (shim == nil) {
            return -1;
        }
        return [shim roEntryCount:handle];
    }
}

/// 取条目表（每条 6 个 int）；返回条目数，-1 表示失败。
int32_t ro_unity_entries(int64_t handle,
                          int32_t *outEntries,
                          int32_t outCapacity) {
    @autoreleasepool {
        id<RoUnityBridgeShim> shim = RoUnityGetShim();
        if (shim == nil || outEntries == NULL || outCapacity <= 0) {
            return -1;
        }

        NSMutableData *buffer =
            [NSMutableData dataWithLength:(NSUInteger)outCapacity * sizeof(int32_t)];

        int32_t count = [shim roEntries:handle
                            outEntries:buffer
                           outCapacity:outCapacity];

        if (count > 0) {
            // 每条 entry 6 个 int。
            int64_t ints = (int64_t)count * 6;
            if (ints > (int64_t)outCapacity) {
                ints = (int64_t)outCapacity;
            }
            memcpy(outEntries, buffer.bytes, (size_t)ints * sizeof(int32_t));
        }
        return count;
    }
}

/// 取 plan_id（十六进制文本）。
const char *ro_unity_plan_id(int64_t handle) {
    @autoreleasepool {
        id<RoUnityBridgeShim> shim = RoUnityGetShim();
        if (shim == nil) {
            return RoUnityCopyString(nil);
        }
        return RoUnityCopyString([shim roPlanId:handle]);
    }
}

/// 取同意模式（0=att 1=cmp 2=manual）。
int32_t ro_unity_consent_mode(int64_t handle) {
    @autoreleasepool {
        id<RoUnityBridgeShim> shim = RoUnityGetShim();
        if (shim == nil) {
            return 2;
        }
        return [shim roConsentMode:handle];
    }
}

/// 取 init 总预算（毫秒）。
int32_t ro_unity_init_budget_ms(int64_t handle) {
    @autoreleasepool {
        id<RoUnityBridgeShim> shim = RoUnityGetShim();
        if (shim == nil) {
            return 0;
        }
        return [shim roInitBudgetMs:handle];
    }
}

/// 取最近一次失败的原因（ASCII）。
const char *ro_unity_last_error(void) {
    @autoreleasepool {
        id<RoUnityBridgeShim> shim = RoUnityGetShim();
        if (shim == nil) {
            return RoUnityCopyString(@"native core unavailable");
        }
        return RoUnityCopyString([shim roLastError]);
    }
}

}  // extern "C"
