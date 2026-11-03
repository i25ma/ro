import Foundation
import RoCoreKit

/// 一个 golden 向量（`golden/core/vectors.json` 的一个元素）。
public struct GoldenVector {
    public let id: String
    public let description: String
    public let plan: RoPlan
    public let cases: [GoldenCase]

    public init(id: String, description: String, plan: RoPlan, cases: [GoldenCase]) {
        self.id = id
        self.description = description
        self.plan = plan
        self.cases = cases
    }
}

/// 一个 golden 用例。
public struct GoldenCase {
    public let name: String
    public let state: RoState
    /// 事件的 **原始数值**（保留原值，`--latch-event` 要按原始值置位）。
    public let event: UInt32
    public let nowMs: UInt64
    public let expect: [RoAction]

    public init(name: String, state: RoState, event: UInt32, nowMs: UInt64, expect: [RoAction]) {
        self.name = name
        self.state = state
        self.event = event
        self.nowMs = nowMs
        self.expect = expect
    }
}

/// `golden/core/vectors.json` 的读取器。
///
/// 字段名与 `spec/core-abi.md` 的 C 结构体 **同名（snake_case）**，
/// 缺省值与参考实现（`ro/tools/gen_core_vectors.py`）以及 Kotlin 端
/// （`core/kotlin/.../golden/GoldenVectors.kt`）**逐项一致**。
public enum GoldenVectors {

    /// 从文件读取向量。
    public static func load(contentsOf url: URL) throws -> [GoldenVector] {
        let text = try String(contentsOf: url, encoding: .utf8)
        return try load(text: text)
    }

    /// 从文本读取向量。
    public static func load(text: String) throws -> [GoldenVector] {
        let root = try RoJSONParser.parseArray(text)
        var vectors: [GoldenVector] = []
        vectors.reserveCapacity(root.count)

        for element in root {
            let vector = element["id"]?.stringValue ?? ""
            let description = element["description"]?.stringValue ?? ""
            let plan = parsePlan(element["plan"])
            var cases: [GoldenCase] = []
            if let items = element["cases"]?.arrayValue {
                cases.reserveCapacity(items.count)
                for caseElement in items {
                    cases.append(parseCase(caseElement))
                }
            }
            // ⚠️ `deliberately_illegal` 是给 `scripts/check-spec-consistency.sh` 用的
            // **元数据**，runner **必须忽略它**、照常执行用例——
            // 正是这些用例在验证「Core 遇到非法输入返回空动作集、绝不崩溃」。
            vectors.append(
                GoldenVector(id: vector, description: description, plan: plan, cases: cases)
            )
        }
        return vectors
    }

    private static func parsePlan(_ element: RoJSONValue?) -> RoPlan {
        let p = element ?? .object([:])
        var entries: [RoSdkEntry] = []
        if let items = p["entries"]?.arrayValue {
            entries.reserveCapacity(items.count)
            for item in items {
                entries.append(parseEntry(item))
            }
        }

        // ⚠️⚠️ **`entry_count` 必须取自 JSON 的 `plan.entry_count`**，
        // **不能用 `entries.count` 代替**（`golden/core/README.md`「故意非法的向量」）：
        // `v017_illegal_entry_count` 的 `entry_count = 99` 而 `entries` 只有 1 条，
        // Core 正是靠 `entry_count > 32` 判定非法输入。
        // 这里 **原样透传**，既不重算、也不截断、也不在 runner 侧校验。
        let entryCount = UInt32(truncatingIfNeeded: p["entry_count"]?.uintValue ?? 0)

        return RoPlan(
            entries: entries,
            entryCount: entryCount,
            consentMode: UInt32(truncatingIfNeeded: p["consent_mode"]?.uintValue ?? 0),
            consentTimeoutMs: UInt32(truncatingIfNeeded: p["consent_timeout_ms"]?.uintValue ?? 0),
            onTimeoutDeny: UInt32(truncatingIfNeeded: p["on_timeout_deny"]?.uintValue ?? 1),
            initBudgetMs: UInt32(truncatingIfNeeded: p["init_budget_ms"]?.uintValue ?? 0)
        )
    }

    private static func parseEntry(_ element: RoJSONValue) -> RoSdkEntry {
        RoSdkEntry(
            sdkId: UInt32(truncatingIfNeeded: element["sdk_id"]?.uintValue ?? 0),
            priority: UInt32(truncatingIfNeeded: element["priority"]?.uintValue ?? 0),
            // ⚠️ 两边类型必须一致：`uintValue` 是 UInt64，而 `RoTrigger.*.rawValue` 是 UInt32 ——
            // `??` 的两个分支类型不一致会直接编译失败（`conflicting arguments to generic parameter 'T'`）。
            trigger: UInt32(truncatingIfNeeded: element["trigger"]?.uintValue ?? UInt64(RoTrigger.firstFrame.rawValue)),
            requiresConsent: UInt32(truncatingIfNeeded: element["requires_consent"]?.uintValue ?? 0),
            requiresLogin: UInt32(truncatingIfNeeded: element["requires_login"]?.uintValue ?? 0),
            onMainThread: UInt32(truncatingIfNeeded: element["on_main_thread"]?.uintValue ?? 0),
            timeoutMs: UInt32(truncatingIfNeeded: element["timeout_ms"]?.uintValue ?? 0),
            conditionTimeoutMs: UInt32(truncatingIfNeeded: element["condition_timeout_ms"]?.uintValue ?? 0),
            onConditionTimeout: UInt32(truncatingIfNeeded: element["on_condition_timeout"]?.uintValue ?? 0),
            depsMask: UInt32(truncatingIfNeeded: element["deps_mask"]?.uintValue ?? 0),
            enabled: UInt32(truncatingIfNeeded: element["enabled"]?.uintValue ?? 1)
        )
    }

    private static func parseCase(_ element: RoJSONValue) -> GoldenCase {
        let stateElement = element["state"]
        let state = RoState(
            consentState: UInt32(truncatingIfNeeded: stateElement?["consent_state"]?.uintValue ?? 0),
            loginState: UInt32(truncatingIfNeeded: stateElement?["login_state"]?.uintValue ?? 0),
            executedMask: stateElement?["executed_mask"]?.uintValue ?? 0,
            skippedMask: stateElement?["skipped_mask"]?.uintValue ?? 0,
            triggeredMask: UInt32(truncatingIfNeeded: stateElement?["triggered_mask"]?.uintValue ?? 0)
        )

        var expect: [RoAction] = []
        if let items = element["expect"]?.arrayValue {
            expect.reserveCapacity(items.count)
            for item in items {
                expect.append(
                    RoAction(
                        action: UInt32(truncatingIfNeeded: item["action"]?.uintValue ?? 0),
                        sdkId: UInt32(truncatingIfNeeded: item["sdk_id"]?.uintValue ?? 0),
                        reason: UInt32(truncatingIfNeeded: item["reason"]?.uintValue ?? 0)
                    )
                )
            }
        }

        return GoldenCase(
            name: element["name"]?.stringValue ?? "",
            state: state,
            event: UInt32(truncatingIfNeeded: element["event"]?.uintValue ?? 0),
            nowMs: element["now_ms"]?.uintValue ?? 0,
            expect: expect
        )
    }
}
