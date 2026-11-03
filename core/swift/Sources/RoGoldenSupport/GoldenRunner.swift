import Foundation
import RoCoreKit

/// golden runner 的 **输出格式**（`scripts/GOLDEN-RUNNER-CONTRACT.md` §4）。
///
/// ```
/// <vector_id>/<case_name>: <action>,<sdk_id>,<reason> | <action>,<sdk_id>,<reason> | ...
/// ```
///
/// 规则：
///
/// | 规则 | 实现 |
/// |---|---|
/// | 字段顺序 | 固定 `action,sdk_id,reason` |
/// | 字段值 | 一律 **数值** |
/// | 分隔符 | 多个动作用 `空格 + 竖线 + 空格`（` \| `）连接 |
/// | 无动作 | 冒号后为空，**行尾不留空格** |
/// | 行尾 | `LF`，文件末尾保留最后一个换行符 |
/// | 行顺序 | 与 `vectors.json` 的数组顺序完全一致 |
/// | 编码 | UTF-8，不带 BOM |
///
/// > ⚠️ 契约 §4 的示例把空动作行写成了 `...: `（带一个尾随空格），
/// > 与同一条规则里的「行尾不留空格」自相矛盾。
/// > 本实现按 **规则文字**（不留空格），Kotlin 端采用同一口径。
public enum GoldenFormatter {

    /// 把一条用例格式化成契约要求的一行。
    public static func line(vectorId: String, caseName: String, actions: [RoAction]) -> String {
        var line = vectorId + "/" + caseName + ":"
        if !actions.isEmpty {
            line += " "
            for (index, action) in actions.enumerated() {
                if index > 0 { line += " | " }
                line += "\(action.action),\(action.sdkId),\(action.reason)"
            }
        }
        return line
    }

    /// 把动作序列格式化成 `a,s,r | a,s,r`（用于 mismatch 详情）。
    public static func triples(_ actions: [RoAction]) -> String {
        var parts: [String] = []
        parts.reserveCapacity(actions.count)
        for action in actions {
            parts.append("\(action.action),\(action.sdkId),\(action.reason)")
        }
        return parts.joined(separator: " | ")
    }
}

/// golden runner 的一次执行结果。
public struct GoldenRunResult {

    /// 规范化输出（**每行一个 case**，行尾 `LF`，文件末尾保留最后一个换行符）。
    public let output: String

    /// 与 `expect` 不一致的用例数。
    public let mismatchCount: Int

    /// 第一处不一致的描述（`nil` = 全部一致）。
    public let firstMismatch: String?

    public init(output: String, mismatchCount: Int, firstMismatch: String?) {
        self.output = output
        self.mismatchCount = mismatchCount
        self.firstMismatch = firstMismatch
    }
}

/// golden runner 的核心逻辑（**可被单测直接调用**）。
public enum GoldenRunner {

    /// 事件编号 → Core 的事件枚举。
    ///
    /// > Core **不读** `event`（core-abi §5.1：trigger 是闩锁条件，只看 `state.triggered_mask`），
    /// > 所以未知事件映射到哪个已知事件都 **不影响输出**。
    /// > 冻结向量里的事件全在 0...4 之内。
    public static func event(_ raw: UInt32) -> RoEvent {
        switch raw {
        case 0: return .consentChanged
        case 1: return .firstFrame
        case 2: return .idle
        case 3: return .manual
        case 4: return .loginChanged
        default: return .manual
        }
    }

    /// 跑完全部向量。
    ///
    /// - Parameter latchEvent: `true` = 代劳宿主的闩锁动作
    ///   （契约 §3 步骤 2 的字面口径）。**默认 `false`**——
    ///   冻结向量已经把闩锁状态烘焙进 `case.state.triggered_mask`，
    ///   而有几条用例故意用 `triggered_mask = 0` 表达「这个 trigger 还没到」；
    ///   无条件 OR 上 `bit(event)` 会产出本不该产出的 INIT，与 `expect` 不符。
    ///
    ///   > 冲突的**条数**是算出来的（见 `golden/core/README.md` 的真源块），
    ///   > **不要写死** —— 写死的数字会随向量扩容而漂。
    public static func run(vectors: [GoldenVector], latchEvent: Bool = false) -> GoldenRunResult {
        var lines: [String] = []
        var mismatchCount = 0
        var firstMismatch: String?

        for vector in vectors {
            for goldenCase in vector.cases {
                var actions: [RoAction] = []

                var state = goldenCase.state
                if latchEvent {
                    // 位号取 **原始** 事件编号，与 Kotlin 端 `1 shl event` 一致。
                    state.triggeredMask |= RoCore.triggerBit(goldenCase.event)
                }

                // 非法输入（entry_count > 32 等）→ Core 返回 false + 空动作集，**不崩溃**。
                _ = RoCore.onEvent(
                    plan: vector.plan,
                    event: event(goldenCase.event),
                    nowMs: goldenCase.nowMs,
                    state: state,
                    into: &actions
                )

                lines.append(GoldenFormatter.line(vectorId: vector.id, caseName: goldenCase.name, actions: actions))

                if actions != goldenCase.expect {
                    mismatchCount += 1
                    if firstMismatch == nil {
                        firstMismatch = """
                        golden mismatch: \(vector.id)/\(goldenCase.name)
                          expected: \(GoldenFormatter.triples(goldenCase.expect))
                          actual  : \(GoldenFormatter.triples(actions))

                        """
                    }
                }
            }
        }

        // 行尾 LF，文件末尾保留最后一个换行符。
        let output = lines.isEmpty ? "" : lines.joined(separator: "\n") + "\n"
        return GoldenRunResult(output: output, mismatchCount: mismatchCount, firstMismatch: firstMismatch)
    }
}
