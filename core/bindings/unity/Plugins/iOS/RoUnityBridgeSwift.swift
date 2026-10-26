// =============================================================================
// RO Unity 绑定 —— iOS 原生桥（Swift 薄壳）
//
// 放置位置：Assets/Plugins/iOS/RoUnityBridgeSwift.swift
//
// ## 为什么需要这一层
//
// Swift 的 `RoEvent` / `RoPlan` / `RoState` 是 **纯 Swift 类型**
// （`public enum` / `public struct`，没有 `@objc`），
// **不能** 从 Objective-C 直接调用。
//
// 本文件是 **唯一** 知道这些类型的地方：它把 Swift Core 的结果
// 翻译成裸 C 标量，交给 `RoUnityBridge.mm` 的 `extern "C"` 符号。
//
// ## 选择器契约
//
// 本文件的 `@objc(...)` 选择器与 `RoUnityBridge.mm` 的
// `@protocol RoUnityBridgeShim` **一一对应**。改一处必须改两处，
// 并更新 `tools/check_unity_conformance.py` 的期望。
//
// ## 依赖
//
// `import RoCore` / `import RoCoreHost` 来自 `ro-core-ios` XCFramework。
// 客户必须把该 XCFramework 加进 Xcode 工程，否则本文件编译不过。
//
// ## ⚠️ 编译前提
//
// Unity **不保证** 会编译 `Assets/Plugins/iOS/` 下的 `.swift` 源文件。
// 若你的 Unity 版本 / 工程配置不编译它，`RoUnityBridge.mm` 依然能编译，
// 但运行时会报告「原生 Core 不可用」——此时请改用
// **直接导出同名 `ro_unity_*` C ABI 的 `ro-unity` iOS XCFramework**，
// 详见 `Plugins/README.md`。
// =============================================================================

import Foundation
import RoCore
import RoCoreHost

/// RO Unity 桥的 Swift 实现。
///
/// ObjC 运行时名固定为 `RoUnityBridgeSwift`（`RoUnityBridge.mm` 按这个名字查找）。
@objc(RoUnityBridgeSwift)
public final class RoUnityBridgeSwift: NSObject {

    // MARK: - 常量

    /// entries 条数上限（`sdk_id` 位掩码宽度）。
    private static let maxEntries = 32

    /// 每条 entry 在桥接层占 6 个 int。
    private static let entryRecordInts = 6

    /// 每次求值最多产出的动作条数。
    private static let maxActions = 32

    // MARK: - 内部状态

    /// 一个已解码的计划。
    private struct Session {
        let plan: RoPlan
        let adapterIds: [UInt32]
        let planId: String
        let consentMode: UInt32
        let initBudgetMs: UInt32
    }

    private var sessions: [Int64: Session] = [:]
    private var nextHandle: Int64 = 1
    private var lastError: String = ""
    private let lock = NSLock()

    public override init() {
        super.init()
    }

    // MARK: - 桥接方法

    /// 解码 plan.bin 并建立会话；失败返回 0。
    @objc(roCreateSession:)
    public func roCreateSession(_ data: NSData) -> Int64 {
        lock.lock()
        defer { lock.unlock() }

        let bytes = [UInt8](data)
        guard bytes.count >= PlanLoader.headerSize else {
            lastError = "plan too short: \(bytes.count) < \(PlanLoader.headerSize)"
            return 0
        }

        do {
            let loaded = try PlanLoader.load(data: data)
            let handle = nextHandle
            nextHandle += 1
            sessions[handle] = Session(
                plan: loaded.plan,
                adapterIds: loaded.adapterIds,
                planId: RoUnityBridgeSwift.hexString(loaded.planId),
                consentMode: loaded.plan.consentMode,
                initBudgetMs: loaded.budgets.initMs)
            lastError = ""
            return handle
        } catch {
            lastError = "plan rejected: \(error)"
            return 0
        }
    }

    /// 销毁会话（幂等）。
    @objc(roDestroySession:)
    public func roDestroySession(_ handle: Int64) {
        lock.lock()
        defer { lock.unlock() }
        if handle == 0 {
            return
        }
        sessions.removeValue(forKey: handle)
    }

    /// 调用 Core 求值；返回动作条数，-1 表示失败。
    @objc(roEvaluate:eventId:nowMs:consentState:loginState:executedMask:skippedMask:triggeredMask:outActions:outCapacity:)
    public func roEvaluate(_ handle: Int64,
                           eventId: Int32,
                           nowMs: Int64,
                           consentState: Int32,
                           loginState: Int32,
                           executedMask: Int64,
                           skippedMask: Int64,
                           triggeredMask: Int32,
                           outActions: NSMutableData,
                           outCapacity: Int32) -> Int32 {
        lock.lock()
        let session = sessions[handle]
        lock.unlock()

        guard let session = session else {
            lock.lock()
            lastError = "evaluate: unknown session \(handle)"
            lock.unlock()
            return -1
        }

        // 掩码只保留低 32 位（core-abi.md §5.5：高位必须为 0）。
        let state = RoState(
            consentState: UInt32(truncatingIfNeeded: consentState),
            loginState: UInt32(truncatingIfNeeded: loginState),
            executedMask: UInt64(bitPattern: executedMask) & 0xFFFF_FFFF,
            skippedMask: UInt64(bitPattern: skippedMask) & 0xFFFF_FFFF,
            triggeredMask: UInt32(truncatingIfNeeded: triggeredMask),
            reserved: 0)

        // 事件只用于诊断，不参与判定（core-abi.md §5.1）。
        // 非法值退化为 firstFrame —— Core 不看它。
        let event = RoEvent(rawValue: UInt32(truncatingIfNeeded: eventId)) ?? .firstFrame

        var actions: [RoAction] = []
        let ok = RoCore.onEvent(
            plan: session.plan,
            event: event,
            nowMs: UInt64(max(0, nowMs)),
            state: state,
            into: &actions)

        guard ok else {
            // 非法输入 → 空动作集（core-abi.md §3：绝不崩溃）。
            return 0
        }

        let capacityInts = Int(outCapacity)
        let count = min(actions.count, min(RoUnityBridgeSwift.maxActions, capacityInts / 3))
        guard count > 0 else {
            return 0
        }

        outActions.length = NSUInteger(count * 3 * MemoryLayout<Int32>.size)
        let buffer = outActions.mutableBytes!.assumingMemoryBound(to: Int32.self)
        for index in 0..<count {
            buffer[index * 3 + 0] = Int32(truncatingIfNeeded: actions[index].action)
            buffer[index * 3 + 1] = Int32(truncatingIfNeeded: actions[index].sdkId)
            buffer[index * 3 + 2] = Int32(truncatingIfNeeded: actions[index].reason)
        }
        return Int32(count)
    }

    /// 取条目数；-1 表示失败。
    @objc(roEntryCount:)
    public func roEntryCount(_ handle: Int64) -> Int32 {
        lock.lock()
        defer { lock.unlock() }

        guard let session = sessions[handle] else {
            return -1
        }
        return Int32(session.plan.entries.count)
    }

    /// 取条目表（每条 6 个 int）；返回条目数，-1 表示失败。
    @objc(roEntries:outEntries:outCapacity:)
    public func roEntries(_ handle: Int64,
                          outEntries: NSMutableData,
                          outCapacity: Int32) -> Int32 {
        lock.lock()
        let session = sessions[handle]
        lock.unlock()

        guard let session = session else {
            return -1
        }

        let entries = session.plan.entries
        let capacityInts = Int(outCapacity)
        let count = min(entries.count, min(RoUnityBridgeSwift.maxEntries, capacityInts / 6))
        guard count > 0 else {
            return 0
        }

        outEntries.length = NSUInteger(count * 6 * MemoryLayout<Int32>.size)
        let buffer = outEntries.mutableBytes!.assumingMemoryBound(to: Int32.self)
        for index in 0..<count {
            let entry = entries[index]
            let adapterId: UInt32 = index < session.adapterIds.count ? session.adapterIds[index] : 0
            buffer[index * 6 + 0] = Int32(truncatingIfNeeded: entry.sdkId)
            buffer[index * 6 + 1] = Int32(truncatingIfNeeded: adapterId)
            buffer[index * 6 + 2] = Int32(truncatingIfNeeded: entry.trigger)
            buffer[index * 6 + 3] = Int32(truncatingIfNeeded: entry.requiresConsent | (entry.requiresLogin << 1))
            buffer[index * 6 + 4] = Int32(truncatingIfNeeded: entry.onMainThread)
            buffer[index * 6 + 5] = Int32(truncatingIfNeeded: entry.timeoutMs)
        }
        return Int32(count)
    }

    /// 取 plan_id（十六进制文本）。
    @objc(roPlanId:)
    public func roPlanId(_ handle: Int64) -> NSString {
        lock.lock()
        defer { lock.unlock() }

        guard let session = sessions[handle] else {
            return ""
        }
        return session.planId as NSString
    }

    /// 取同意模式（0=att 1=cmp 2=manual）。
    @objc(roConsentMode:)
    public func roConsentMode(_ handle: Int64) -> Int32 {
        lock.lock()
        defer { lock.unlock() }

        guard let session = sessions[handle] else {
            return 2
        }
        return Int32(truncatingIfNeeded: session.consentMode)
    }

    /// 取 init 总预算（毫秒）。
    @objc(roInitBudgetMs:)
    public func roInitBudgetMs(_ handle: Int64) -> Int32 {
        lock.lock()
        defer { lock.unlock() }

        guard let session = sessions[handle] else {
            return 0
        }
        return Int32(truncatingIfNeeded: session.initBudgetMs)
    }

    /// 取最近一次失败的原因（ASCII）。
    @objc(roLastError)
    public func roLastError() -> NSString {
        lock.lock()
        defer { lock.unlock() }
        return lastError as NSString
    }

    // MARK: - 内部工具

    /// 字节数组 → 小写十六进制文本。
    private static func hexString(_ bytes: [UInt8]) -> String {
        var text = ""
        text.reserveCapacity(bytes.count * 2)
        for byte in bytes {
            text.append(String(format: "%02x", byte))
        }
        return text
    }
}
