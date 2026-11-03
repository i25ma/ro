import Foundation
import XCTest
import RoCoreKit
import RoCoreHost
import RoCoreC
import RoDigest

/// C ABI 壳（`spec/c-abi.md`）的 **契约测试**。
///
/// > ⚠️ 这些测试 **不能** 替代 `swift build` —— 本机没有 Swift 工具链，
/// > 它们从未被编译过（见 `core/swift/README.md` §6）。
/// > 能跑的只有 macOS CI 上的 `swift test`。
///
/// 覆盖的是 **不需要有效 plan.bin** 就能判定的那部分契约：
/// 版本号、失败路径的返回值、错误槽的读写、幂等性。
final class RoCoreCTests: XCTestCase {

    /// 读一个错误槽（`session == 0` 读全局槽）。
    private func readError(session: Int64) -> String {
        var buffer = [UInt8](repeating: 0, count: 256)
        let written = buffer.withUnsafeMutableBufferPointer { pointer in
            roCoreLastError(session, pointer.baseAddress, Int32(pointer.count))
        }
        guard written >= 0 else { return "" }
        return String(decoding: Array(buffer[0..<Int(written)]), as: UTF8.self)
    }

    /// 用一段字节建会话，返回句柄。
    private func createSession(_ bytes: [UInt8]) -> Int64 {
        bytes.withUnsafeBufferPointer { pointer in
            roCoreSessionCreate(pointer.baseAddress, Int64(pointer.count))
        }
    }

    // MARK: - 构造 plan.bin 的辅助（最小可用版本）

    private func u32Bytes(_ value: UInt32) -> [UInt8] {
        [
            UInt8(value & 0xFF),
            UInt8((value >> 8) & 0xFF),
            UInt8((value >> 16) & 0xFF),
            UInt8((value >> 24) & 0xFF),
        ]
    }

    private func u16Bytes(_ value: UInt16) -> [UInt8] {
        [UInt8(value & 0xFF), UInt8((value >> 8) & 0xFF)]
    }

    /// 造一份 **最小可用** 的 plan.bin（1 个 entry、无动态覆盖）。
    ///
    /// ⚠️ `RoCoreHostTests` 里有一份几乎一样的构造器 ——
    /// SwiftPM 的 **两个 test target 之间不能共享代码**（除非把它提成库 target），
    /// 而把测试专用的构造器塞进生产库是更糟的选择。
    /// 所以这里只造 **够用** 的最小版本。
    ///
    /// - Parameter consentTimeoutMs: 静态段里的 `consent_timeout_ms`。
    private func makeMinimalPlanBin(consentTimeoutMs: UInt32) -> [UInt8] {
        // ── 静态段：10 个 u32 头 + 1 个 entry（11 个 u32）──────────────────
        var staticSegment: [UInt8] = []
        staticSegment += u32Bytes(1)                // entry_count
        staticSegment += u32Bytes(0)                // consent_mode（att）
        staticSegment += u32Bytes(consentTimeoutMs) // consent_timeout_ms
        staticSegment += u32Bytes(1)                // on_timeout_deny
        staticSegment += u32Bytes(0)                // on_deny
        staticSegment += u32Bytes(0)                // on_revoke
        staticSegment += u32Bytes(1200)             // budget_cold_start_p95_ms
        staticSegment += u32Bytes(350)              // budget_init_ms
        staticSegment += u32Bytes(120)              // budget_size_kb
        staticSegment += u32Bytes(300)              // budget_init_timeout_ms

        staticSegment += u32Bytes(0)                // sdk_id
        staticSegment += u32Bytes(0)                // adapter_id
        staticSegment += u32Bytes(100)              // priority
        staticSegment += u32Bytes(1)                // trigger（firstFrame）
        staticSegment += u32Bytes(0)                // requires_mask
        staticSegment += u32Bytes(0)                // on_main_thread
        staticSegment += u32Bytes(200)              // timeout_ms
        staticSegment += u32Bytes(0)                // condition_timeout_ms
        staticSegment += u32Bytes(0)                // on_condition_timeout
        staticSegment += u32Bytes(0)                // deps_mask
        staticSegment += u32Bytes(1)                // flags（enabled）

        // ── 动态段：0 条覆盖 ───────────────────────────────────────────────
        var dynamicSegment: [UInt8] = []
        dynamicSegment += u32Bytes(0)

        // ── header（96 字节）───────────────────────────────────────────────
        var header: [UInt8] = []
        header += [0x52, 0x4F, 0x50, 0x4C]           // magic "ROPL"
        header += u16Bytes(1)                        // format_version
        header += u16Bytes(3)                        // core_abi_version（plan 契约版本）
        header += u32Bytes(0)                        // flags
        header += u32Bytes(96)                       // static_offset
        header += u32Bytes(UInt32(staticSegment.count))
        header += u32Bytes(UInt32(96 + staticSegment.count))
        header += u32Bytes(UInt32(dynamicSegment.count))
        header += [UInt8](repeating: 0xAB, count: 16) // plan_id
        header += Sha256.hash(staticSegment)         // static_hash
        header += [UInt8](repeating: 0, count: 20)   // reserved

        XCTAssertEqual(header.count, 96, "header 必须是 96 字节")

        var bytes = header
        bytes += staticSegment
        bytes += dynamicSegment
        return bytes
    }

    // MARK: - 版本

    /// C ABI 版本号必须是 **4**。
    ///
    /// ⚠️ 它 **不再** 与 `spec/core-abi.md` 的 `core_abi_version`（= 3）同值 ——
    /// 两者是 **两个版本号**：那个管 plan.bin 的逻辑契约，这个管 C 函数签名。
    /// 2026-11-04 起 C ABI 加了 `ro_core_session_consent_timeout`（只读 getter），
    /// 只升 C ABI 版本，plan 契约与冻结向量 **不动**。
    func testAbiVersionIsFour() {
        XCTAssertEqual(roCoreAbiVersion(), 4)
    }

    // MARK: - 建会话的失败路径

    /// 空指针 → 失败（0）。
    func testCreateSessionRejectsNullPointer() {
        XCTAssertEqual(roCoreSessionCreate(nil, 16), 0)
    }

    /// 长度非正 → 失败（0）。
    func testCreateSessionRejectsNonPositiveLength() {
        let bytes = [UInt8](repeating: 0, count: 16)
        let handle = bytes.withUnsafeBufferPointer { pointer in
            roCoreSessionCreate(pointer.baseAddress, 0)
        }
        XCTAssertEqual(handle, 0)
    }

    /// 比 header 还短 → 失败（0），原因写进全局错误槽。
    func testCreateSessionRejectsTooShortPlan() {
        let handle = createSession([0x52, 0x4F, 0x50, 0x4C])
        XCTAssertEqual(handle, 0)
        XCTAssertTrue(
            readError(session: 0).contains("plan too short"),
            "错误槽里应该有 plan too short，实际是：\(readError(session: 0))")
    }

    /// 长度够但内容非法 → 失败（0），原因写进全局错误槽。
    func testCreateSessionRejectsInvalidPlan() {
        let handle = createSession([UInt8](repeating: 0, count: PlanLoader.headerSize))
        XCTAssertEqual(handle, 0)
        XCTAssertTrue(
            readError(session: 0).contains("plan rejected"),
            "错误槽里应该有 plan rejected，实际是：\(readError(session: 0))")
    }

    // MARK: - 未知句柄

    /// 未知句柄 → 全部返回 `-1`（或约定的安全默认值）。
    func testUnknownSessionIsRejected() {
        let unknown: Int64 = 987654321
        XCTAssertEqual(roCoreSessionEntryCount(unknown), -1)
        XCTAssertEqual(roCoreSessionConsentMode(unknown), 2)
        XCTAssertEqual(roCoreSessionInitBudgetMs(unknown), 0)
        XCTAssertEqual(roCoreSessionConsentTimeout(unknown), 0)
        XCTAssertEqual(roCoreLastError(unknown, nil, 0), -1)
    }

    /// 未知句柄求值 → `-1`，且原因写进全局错误槽。
    func testEvaluateUnknownSessionReturnsMinusOne() {
        var buffer = [Int32](repeating: 0, count: 3)
        let written = buffer.withUnsafeMutableBufferPointer { pointer in
            roCoreSessionEvaluate(
                987654321, 1, 0, 1, 1, 0, 0, 0, pointer.baseAddress, Int32(pointer.count))
        }
        XCTAssertEqual(written, -1)
        XCTAssertTrue(
            readError(session: 0).contains("unknown session"),
            "错误槽里应该有 unknown session，实际是：\(readError(session: 0))")
    }

    /// 缓冲为空 / 容量非正 → `-1`。
    func testEvaluateRejectsInvalidBuffer() {
        XCTAssertEqual(roCoreSessionEvaluate(1, 1, 0, 1, 1, 0, 0, 0, nil, 3), -1)
    }

    // MARK: - 幂等

    /// 销毁是幂等的：`0` 与未知句柄都不该崩。
    func testDestroyIsIdempotent() {
        roCoreSessionDestroy(0)
        roCoreSessionDestroy(987654321)
        roCoreSessionDestroy(987654321)
    }

    // MARK: - 错误槽

    /// `session == 0` 读的是 **全局错误槽**。
    func testLastErrorReadsGlobalSlotForSessionZero() {
        _ = createSession([0x52, 0x4F, 0x50, 0x4C])
        XCTAssertFalse(readError(session: 0).isEmpty)
    }

    /// 缓冲为空 / 容量非正 → `-1`。
    func testLastErrorRejectsInvalidBuffer() {
        XCTAssertEqual(roCoreLastError(0, nil, 16), -1)
    }

    // MARK: - 同意等待超时（新增的只读 getter）

    /// 同意等待上限必须 **从 plan 里读出来**（不是写死的常量）。
    func testConsentTimeoutIsReadFromPlan() {
        let handle = createSession(makeMinimalPlanBin(consentTimeoutMs: 800))
        XCTAssertNotEqual(handle, 0, "最小 plan.bin 应该能建出会话")
        defer { roCoreSessionDestroy(handle) }
        XCTAssertEqual(roCoreSessionConsentTimeout(handle), 800)
    }

    /// `0` = **不计时**（与 `condition_timeout_ms` 同约定）。
    func testConsentTimeoutZeroMeansNoTimer() {
        let handle = createSession(makeMinimalPlanBin(consentTimeoutMs: 0))
        XCTAssertNotEqual(handle, 0, "最小 plan.bin 应该能建出会话")
        defer { roCoreSessionDestroy(handle) }
        XCTAssertEqual(roCoreSessionConsentTimeout(handle), 0)
    }

    /// 会话销毁后 → 未知句柄 → `0`（**不计时**，不是负数）。
    func testConsentTimeoutAfterDestroyIsZero() {
        let handle = createSession(makeMinimalPlanBin(consentTimeoutMs: 800))
        XCTAssertNotEqual(handle, 0, "最小 plan.bin 应该能建出会话")
        roCoreSessionDestroy(handle)
        XCTAssertEqual(roCoreSessionConsentTimeout(handle), 0)
    }

    // MARK: - 形状常量

    /// 壳层用到的形状常量必须与 Core 的约束一致。
    func testLimitsMatchCoreContract() {
        XCTAssertEqual(RoCore.maxEntries, 32)
        XCTAssertEqual(PlanLoader.maxEntries, 32)
    }
}
