import RoCoreKit

/// **动态覆盖 → 计划** 的应用器（与 `plan.bin` 动态段语义一致）。
///
/// 只改 `trigger` / `priority` / `enabled` / `condition_timeout_ms`，
/// **绝不碰静态段**；返回 **新计划**，不修改入参。
public enum RemotePlanOverlay {

    /// 把覆盖表应用到计划上，返回新计划。
    public static func apply(_ plan: RoPlan, overrides: [RemoteOverride]) -> RoPlan {
        if overrides.isEmpty {
            return plan
        }

        var bySdk: [Int: RemoteOverride] = [:]
        for ov in overrides {
            bySdk[ov.sdkId] = ov
        }

        var entries: [RoSdkEntry] = []
        entries.reserveCapacity(plan.entries.count)
        for entry in plan.entries {
            // `sdk_id` 在两端的类型不同（计划里是 `UInt32`，覆盖表里是 `Int`），
            // 这里用 `Int` 做中间口径；`Int(UInt32)` 在 64 位平台上 **永不 trap**。
            guard let ov = bySdk[Int(entry.sdkId)] else {
                entries.append(entry)
                continue
            }
            var updated = entry
            if let trigger = ov.trigger {
                updated.trigger = trigger
            }
            if let priority = ov.priority {
                updated.priority = priority
            }
            if let enabled = ov.enabled {
                updated.enabled = enabled ? 1 : 0
            }
            if let conditionTimeoutMs = ov.conditionTimeoutMs {
                updated.conditionTimeoutMs = conditionTimeoutMs
            }
            entries.append(updated)
        }

        return RoPlan(
            entries: entries,
            entryCount: plan.entryCount,
            consentMode: plan.consentMode,
            consentTimeoutMs: plan.consentTimeoutMs,
            onTimeoutDeny: plan.onTimeoutDeny,
            initBudgetMs: plan.initBudgetMs
        )
    }
}
