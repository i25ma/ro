import Foundation
import XCTest
import RoCore
import RoCoreHost
import RoCoreC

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

    // MARK: - 版本

    /// ABI 版本号必须是 3（与 `spec/core-abi.md` 的 `core_abi_version` 一致）。
    func testAbiVersionIsThree() {
        XCTAssertEqual(roCoreAbiVersion(), 3)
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

    // MARK: - 形状常量

    /// 壳层用到的形状常量必须与 Core 的约束一致。
    func testLimitsMatchCoreContract() {
        XCTAssertEqual(RoCore.maxEntries, 32)
        XCTAssertEqual(PlanLoader.maxEntries, 32)
    }
}
