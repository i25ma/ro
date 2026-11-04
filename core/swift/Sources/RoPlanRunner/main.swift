import Foundation
import RoGoldenSupport
import RoPlanSupport

// =============================================================================
// Plan runner —— `plan.bin` 解码器与 CI 之间的唯一接口
// （`scripts/PLAN-RUNNER-CONTRACT.md`）。
//
// ## 契约
//
// 1. 读入 `--vectors` 指定的 JSON；
// 2. 对每条向量：用 **自己的** 解码器（`RoCoreHost.PlanLoader`）解一遍；
// 3. 按契约格式写入 `--out`（**每条向量一行 JSON**）；
// 4. 退出码 0。
//
// **stdout 不输出任何东西** —— 规范化结果写进 `--out`；错误信息写 stderr。
//
// ## 退出码
//
// | 情形 | 退出码 |
// |---|---|
// | 正常跑完 | 0 |
// | 用法错（缺 `--vectors` / `--out`） | 2 |
// | 输入坏了（读不到 / 不是 JSON / 空集合 / 缺 `id` / 坏 base64） | 1 |
//
// ## ⚠️ 这里 **不做** 比较
//
// runner 只负责「**我解出来是什么**」——
// 比较由 `tools/check_cocos_binding.py` 拿 `--out` 与向量文件里的 `expect` 对账。
// 为什么不让 runner 自己比：那样「比较逻辑」与「解码逻辑」住在同一处 → 一处写错 = 一起绿；
// 而且 `expect` 是 snake_case、端上是 camelCase —— 放在 **独立于端** 的一侧做，
// 比较逻辑只有 **一份**，且那份是 **独立于端上实现** 的。
//
// ## ⚠️ 输入坏了必须 **当场炸**
//
// 向量文件读不到 / 不是 JSON / `vectors` 数组为空 / 某条向量缺 `id` 或 `plan_b64` /
// `plan_b64` 不是合法 base64 → **退出码 1**。
// 不能把坏输入变成「一条拒绝」—— 期望值可能 **恰好** 也是「拒绝」→ 缺陷被静默放过。
// → 「**输入本身坏了**」与「**解码器判它非法**」必须 **分得开**。
//
// ## 为什么逻辑在 `RoPlanSupport` 里
//
// executable target **不能** 被 test target 依赖 → 逻辑放库 target，
// runner 与单测 **跑同一份代码**（与 `RoGoldenRunner` / `RoGoldenSupport` 同构）。
// =============================================================================

func writeStderr(_ text: String) {
    if let data = text.data(using: .utf8) {
        FileHandle.standardError.write(data)
    }
}

// ── 参数 ────────────────────────────────────────────────────────────────────
let arguments = Array(CommandLine.arguments.dropFirst())

switch PlanRunnerCLI.parse(arguments: arguments) {

case .usageError(let message):
    writeStderr("PLAN-RUNNER: \(message)")
    exit(PlanRunnerCLI.usageExitCode)

case .run(let vectorsPath, let outPath):
    // ── 读向量 + 解码 ────────────────────────────────────────────────────────
    let report: String
    do {
        report = try PlanRunner.report(contentsOf: URL(fileURLWithPath: vectorsPath))
    } catch let error as PlanRunnerError {
        writeStderr("PLAN-RUNNER: \(error.message)\n")
        exit(PlanRunnerCLI.badInputExitCode)
    } catch {
        writeStderr("PLAN-RUNNER: \(error)\n")
        exit(PlanRunnerCLI.badInputExitCode)
    }

    // ── 写输出（UTF-8 不带 BOM，行尾 LF，文件末尾保留最后一个换行符）────────
    let outURL = URL(fileURLWithPath: outPath)
    let outDirectory = outURL.deletingLastPathComponent()
    if !outDirectory.path.isEmpty {
        try? FileManager.default.createDirectory(at: outDirectory, withIntermediateDirectories: true)
    }
    guard let data = report.data(using: .utf8) else {
        writeStderr("PLAN-RUNNER: 输出编码失败\n")
        exit(PlanRunnerCLI.badInputExitCode)
    }
    do {
        try data.write(to: outURL)
    } catch {
        writeStderr("PLAN-RUNNER: 写不出输出文件 \(outPath)：\(error)\n")
        exit(PlanRunnerCLI.badInputExitCode)
    }

    exit(0)
}
