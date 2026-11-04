import Foundation
import RoCoreKit
import RoCoreHost
import RoGoldenSupport

/// plan runner 的 **错误** —— 只表示「**输入本身坏了**」
/// （`scripts/PLAN-RUNNER-CONTRACT.md` §3.1）。
///
/// ⚠️ **「解码器判这份字节非法」不是错误** —— 那是 runner 的 **正常输出**
/// （一条 `rejected` 结果）。两者必须分得开：
/// 把坏输入变成「一条拒绝」时，期望值若 **恰好** 也是「拒绝」，
/// 缺陷会被 **静默放过**。
public struct PlanRunnerError: Error, CustomStringConvertible {

    /// 人可读的原因（写 stderr）。
    public let message: String

    public init(_ message: String) {
        self.message = message
    }

    public var description: String { message }
}

/// 冻结向量文件里的一条 plan 向量（`golden/plan/vectors.json` 里的一条）。
public struct PlanVector {

    /// 向量 id（== 向量文件里的 `id`）。
    public let id: String

    /// `plan_b64` 解出来的 **字节**。
    public let planBytes: [UInt8]

    public init(id: String, planBytes: [UInt8]) {
        self.id = id
        self.planBytes = planBytes
    }
}

/// plan runner 的 **核心逻辑**（可被单测直接调用）。
///
/// ## 它做什么
///
/// 读入冻结向量 → 用 **自己的** 解码器（`RoCoreHost.PlanLoader`）解每一条 →
/// 产出 **规范化** 的 JSON Lines 报告（每条向量一行）。
///
/// ## 为什么规范化只在 **一处**
///
/// 规范化逻辑如果散落在测试、runner、门禁三处 → 三处迟早漂。
/// → 全部走本文件的 `line(for:)`，改一处就够。
///
/// ## 为什么 **不** 在这里做比较
///
/// 比较逻辑在 **独立于端** 的一侧（`tools/check_cocos_binding.py`）：
/// 放在 runner 里，「比较逻辑」与「解码逻辑」住在同一处 → 一处写错 = 一起绿。
public enum PlanRunner {

    // MARK: - 输入

    /// 读入向量文件（**顶层对象** → 取 `vectors` 数组）。
    ///
    /// - Throws: 输入坏了 → `PlanRunnerError`（**不是**「一条拒绝」）。
    public static func loadVectors(text: String) throws -> [PlanVector] {
        let root: RoJSONValue
        do {
            root = try RoJSONParser.parse(text)
        } catch {
            throw PlanRunnerError("向量文件不是合法 JSON：\(error)")
        }
        guard let items = root["vectors"]?.arrayValue else {
            throw PlanRunnerError("向量文件里没有 vectors 数组")
        }
        // ⚠️ **空集合必须判红** —— 「扫了 0 条」和「全部通过」在结果上长得一模一样。
        guard !items.isEmpty else {
            throw PlanRunnerError(
                "向量文件里一条向量都没有（空集合必须判红 —— 「扫了 0 条」和「全部通过」在结果上长得一模一样）"
            )
        }

        var vectors: [PlanVector] = []
        vectors.reserveCapacity(items.count)
        for element in items {
            guard let id = element["id"]?.stringValue else {
                throw PlanRunnerError("向量缺 id")
            }
            guard let base64 = element["plan_b64"]?.stringValue else {
                throw PlanRunnerError("向量 \(id) 缺 plan_b64")
            }
            guard let data = decodeBase64(base64) else {
                throw PlanRunnerError("向量 \(id) 的 plan_b64 不是合法 base64")
            }
            vectors.append(PlanVector(id: id, planBytes: [UInt8](data)))
        }
        return vectors
    }

    /// 解 base64。
    ///
    /// > ⚠️ **先去掉 ASCII 空白**再解 —— 与 TypeScript 端的 `atob` **同口径**
    /// > （`atob` 忽略空白；Foundation 的 `Data(base64Encoded:)` 不忽略）。
    /// > 两端对「什么算非法 base64」的判断必须一致，否则同一份向量文件
    /// > 会在一端炸、另一端不炸。
    private static func decodeBase64(_ text: String) -> Data? {
        let stripped = String(text.unicodeScalars.filter { scalar -> Bool in
            switch scalar.value {
            case 0x20, 0x09, 0x0A, 0x0D: return false
            default: return true
            }
        })
        return Data(base64Encoded: stripped)
    }

    // MARK: - 输出

    /// 一条向量 → **一行** JSON：`{"id": ..., "result": {...}}`。
    ///
    /// - Throws: 只在 **解码器抛了非 `PlanLoadError` 的错误** 时抛
    ///   （那是实现坏了，不能当成「一条拒绝」）。
    public static func line(for vector: PlanVector) throws -> String {
        let result: String
        do {
            let loaded = try PlanLoader.load(data: Data(vector.planBytes))
            result = canonicalLoaded(loaded, planBytes: vector.planBytes)
        } catch let error as PlanLoadError {
            // ⚠️ **拒绝理由用 `PlanLoadError.reason`** ——
            // 它形如 `<branchId>: <中文理由>`，后半段含向量 `expect.reason_contains`
            // 要求的关键词（`PlanLoader` 那边就是这么构造的）→ runner **不再需要**
            // 额外的「分支 → 措辞」映射层。
            result = RoMiniJsonWriter.object([
                "\"kind\":\"rejected\"",
                "\"reason\":\(RoMiniJsonWriter.string(error.reason))",
            ])
        } catch {
            throw PlanRunnerError("向量 \(vector.id) 解码时抛出了非 PlanLoadError 的错误：\(error)")
        }
        return RoMiniJsonWriter.object([
            "\"id\":\(RoMiniJsonWriter.string(vector.id))",
            "\"result\":\(result)",
        ])
    }

    /// 跑完全部向量 → **JSON Lines** 报告。
    ///
    /// 格式：每条向量一行，行尾 `LF`，文件末尾保留最后一个换行符。
    public static func report(vectors: [PlanVector]) throws -> String {
        var lines: [String] = []
        lines.reserveCapacity(vectors.count)
        for vector in vectors {
            lines.append(try line(for: vector))
        }
        return lines.isEmpty ? "" : lines.joined(separator: "\n") + "\n"
    }

    /// 从文件读向量并跑一遍。
    public static func report(contentsOf url: URL) throws -> String {
        let text: String
        do {
            text = try String(contentsOf: url, encoding: .utf8)
        } catch {
            throw PlanRunnerError("读不到向量文件 \(url.path)：\(error)")
        }
        return try report(vectors: try loadVectors(text: text))
    }

    // MARK: - 规范化（与 TypeScript 端 `plan-vectors.ts` **逐字段一致**）

    /// 「加载成功」的规范化结果。
    ///
    /// 字段名与顺序 **照** `core/bindings/cocos/src/plan-vectors.ts` 的
    /// `CanonicalLoaded` / `CanonicalPlan` / `CanonicalEntry`：
    ///
    /// | 规范化字段 | 端上来源（Swift 端是 camelCase） |
    /// |---|---|
    /// | `plan.entry_count` | `plan.entryCount` |
    /// | `plan.consent_mode` | `plan.consentMode` |
    /// | `plan.consent_timeout_ms` | `plan.consentTimeoutMs` |
    /// | `plan.on_timeout_deny` | `plan.onTimeoutDeny` |
    /// | `plan.init_budget_ms` | `plan.initBudgetMs` |
    /// | `plan.entries[].sdk_id` | `entry.sdkId` |
    /// | `plan.entries[].adapter_id` | `adapterIds[i]`（与 `entries` **同序**） |
    /// | `plan.entries[].priority` | `entry.priority` |
    /// | `plan.entries[].trigger` | `entry.trigger` |
    /// | `plan.entries[].requires_consent` | `entry.requiresConsent` |
    /// | `plan.entries[].requires_login` | `entry.requiresLogin` |
    /// | `plan.entries[].on_main_thread` | `entry.onMainThread` |
    /// | `plan.entries[].timeout_ms` | `entry.timeoutMs` |
    /// | `plan.entries[].condition_timeout_ms` | `entry.conditionTimeoutMs` |
    /// | `plan.entries[].on_condition_timeout` | `entry.onConditionTimeout` |
    /// | `plan.entries[].deps_mask` | `entry.depsMask` |
    /// | `plan.entries[].enabled` | `entry.enabled` |
    /// | `adapter_ids` | `adapterIds` |
    /// | `plan_id` | `planId`（16 字节 → 32 个小写十六进制字符） |
    /// | `static_hash` | 头部 44...76 字节（32 字节 → 64 个小写十六进制字符） |
    private static func canonicalLoaded(_ loaded: LoadedPlan, planBytes: [UInt8]) -> String {
        var entries: [String] = []
        entries.reserveCapacity(loaded.plan.entries.count)
        for (index, entry) in loaded.plan.entries.enumerated() {
            // ⚠️ `adapter_id` 与 `adapter_ids` **同源**（下标一一对应）——
            // TypeScript 端写的是 `loaded.adapterIds[index] ?? 0`，这里同口径。
            let adapterId = index < loaded.adapterIds.count ? loaded.adapterIds[index] : 0
            entries.append(RoMiniJsonWriter.object([
                "\"sdk_id\":\(entry.sdkId)",
                "\"adapter_id\":\(adapterId)",
                "\"priority\":\(entry.priority)",
                "\"trigger\":\(entry.trigger)",
                "\"requires_consent\":\(entry.requiresConsent)",
                "\"requires_login\":\(entry.requiresLogin)",
                "\"on_main_thread\":\(entry.onMainThread)",
                "\"timeout_ms\":\(entry.timeoutMs)",
                "\"condition_timeout_ms\":\(entry.conditionTimeoutMs)",
                "\"on_condition_timeout\":\(entry.onConditionTimeout)",
                "\"deps_mask\":\(entry.depsMask)",
                "\"enabled\":\(entry.enabled)",
            ]))
        }

        let plan = RoMiniJsonWriter.object([
            "\"entry_count\":\(loaded.plan.entryCount)",
            "\"consent_mode\":\(loaded.plan.consentMode)",
            "\"consent_timeout_ms\":\(loaded.plan.consentTimeoutMs)",
            "\"on_timeout_deny\":\(loaded.plan.onTimeoutDeny)",
            "\"init_budget_ms\":\(loaded.plan.initBudgetMs)",
            "\"entries\":\(RoMiniJsonWriter.array(entries))",
        ])

        return RoMiniJsonWriter.object([
            "\"kind\":\"loaded\"",
            "\"plan\":\(plan)",
            "\"adapter_ids\":\(RoMiniJsonWriter.array(loaded.adapterIds.map { "\($0)" }))",
            "\"plan_id\":\(RoMiniJsonWriter.string(hex(loaded.planId)))",
            "\"static_hash\":\(RoMiniJsonWriter.string(hex(staticHashBytes(of: planBytes))))",
        ])
    }

    /// 头部里的 `static_hash`（44...76 字节，32 字节）。
    ///
    /// > ⚠️ **取的是头部那 32 字节**（与 TypeScript 端 `readHex(bytes, 44, 32)` 同源）。
    /// > 解码器已经校验过「头部这 32 字节 == 静态段的 sha256」，对不上就会整份拒绝
    /// > → 能走到这里，两者 **必然相等**。
    private static func staticHashBytes(of bytes: [UInt8]) -> [UInt8] {
        guard bytes.count >= 76 else { return [] }
        return Array(bytes[44..<76])
    }

    /// 小写十六进制文本（**逐字节**，与 TypeScript 端 `readHex` 同口径）。
    private static func hex(_ bytes: [UInt8]) -> String {
        let digits = Array("0123456789abcdef")
        var out = ""
        out.reserveCapacity(bytes.count * 2)
        for byte in bytes {
            out.append(digits[Int(byte >> 4)])
            out.append(digits[Int(byte & 0x0f)])
        }
        return out
    }
}

/// plan runner 的 **命令行**（`scripts/PLAN-RUNNER-CONTRACT.md` §2）。
///
/// | 参数 | 含义 |
/// |---|---|
/// | `--vectors <path>` | `golden/plan/vectors.json` 的 **绝对路径** |
/// | `--out <path>` | 规范化输出的写入路径（文件不存在则创建，覆盖则覆写） |
///
/// 退出码：
///
/// | 情形 | 退出码 |
/// |---|---|
/// | 正常跑完 | `0` |
/// | **用法错**（缺参数 / 缺值） | `2` |
/// | **输入坏了**（读不到 / 不是 JSON / 空集合 / 缺 `id` / 坏 base64） | `1`（契约 §3.1） |
///
/// > ⚠️ **用法错与输入坏了必须分得开**：
/// > 「参数没给全」是 **调用方** 的问题，「向量文件坏了」是 **输入** 的问题 ——
/// > 两者的现场完全不同，合并成一个退出码就没法定位了。
public enum PlanRunnerCLI {

    /// 用法错 → 退出码 `2`。
    public static let usageExitCode: Int32 = 2

    /// 输入坏了 → 退出码 `1`（契约 §3.1）。
    public static let badInputExitCode: Int32 = 1

    /// 一次调用的结果。
    public enum Invocation {
        /// 正常调用。
        case run(vectorsPath: String, outPath: String)
        /// 用法错（stderr 上写什么由调用方决定）。
        case usageError(String)
    }

    /// 解析命令行参数（**不含**程序名）。
    public static func parse(arguments: [String]) -> Invocation {
        guard let vectorsPath = value(of: "--vectors", in: arguments),
              let outPath = value(of: "--out", in: arguments) else {
            return .usageError("用法: ro-plan-runner --vectors <vectors.json> --out <out.jsonl>\n")
        }
        return .run(vectorsPath: vectorsPath, outPath: outPath)
    }

    /// 取 `--name` 的值（**没有值** → `nil`）。
    private static func value(of name: String, in arguments: [String]) -> String? {
        guard let index = arguments.firstIndex(of: name), index + 1 < arguments.count else {
            return nil
        }
        return arguments[index + 1]
    }
}
