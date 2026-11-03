import Foundation
import RoCoreKit
import RoGoldenSupport

// =============================================================================
// Golden runner —— 端上 Core 与 CI 之间的唯一接口
// （`scripts/GOLDEN-RUNNER-CONTRACT.md`）。
//
// ## 契约
//
// 1. 读入 `--vectors` 指定的 JSON；
// 2. 对每个 vector 的每个 case：按 `case.state` 构造 RoState → 调自己的 Core → 收集动作；
// 3. 按契约格式写入 `--out`；
// 4. 退出码 0（有 mismatch 则退出码 1，mismatch 详情写 stderr）。
//
// **stdout 不输出任何东西**——规范化结果写进 `--out` 文件；差异信息写 stderr。
//
// ## `triggered_mask` 的口径（与契约 §3 步骤 2 的一处已知偏差）
//
// 契约 §3 步骤 2 写的是「把 `bit(case.event)` 置入 `triggered_mask`（宿主职责，Core 不做）」。
// 但 **冻结向量已经把宿主的闩锁状态烘焙进 `case.state.triggered_mask`**，
// 而有几条用例故意用 `triggered_mask = 0` 表达「这个 trigger 还没到」——
// 若 runner 再无条件 OR 上 `bit(event)`，
// 就会把「trigger 还没到」误当成「trigger 已到」，从而 **产出本不该产出的 INIT**，
// 与 `expect` 不符。
//
// > ⚠️ **冲突面有多大是算出来的，不是写死的** ——
// > 具体条数见 `golden/core/README.md` 的**真源块**（「闩锁冲突」那一行），
// > 由 `tools/gen_core_vectors.py --check` 逐个核对；
// > 三端测试各自**独立实算**（同一条用例跑两次 Core、取差集），
// > 再与 runner 报告的条数对账。
// >
// > ⚠️ **别把「`triggered_mask = 0`」等同于「会冲突」**：
// > `v026_three_dimensions/nothing satisfied -> ...` 同样是
// > `triggered_mask = 0`，但它 **不冲突** —— 同意门闩在 trigger 判定**之前**生效，
// > 置不置 `bit(1)` 都产出同一条 `skip(reason=2)`。
// > （这一版注释**曾经**把它算成冲突用例 —— 写死的清单就是这么漂的。）
//
// 参考实现（`ro/tools/gen_core_vectors.py`，冻结向量的生成者）**不设置这个位**，
// 且它能复现全部冻结用例 —— 因此本 runner **默认按向量的 `triggered_mask` 原样使用**，
// 把「是否由 runner 代劳置位」交给一个显式开关 `--latch-event`（默认关闭）。
//
// > ⚠️ **跨端一致性提醒**：Kotlin 端必须采用同一口径，否则
// > `scripts/check-golden.sh` 的逐字节比对会在那几条用例上失败。
//
// ## 输出格式
//
// 格式规则与实现都在 `RoGoldenSupport/GoldenRunner.swift` 里，
// **单测直接跑同一份代码**（`Tests/RoCoreTests/GoldenRunnerFormatTests.swift`），
// 因此「契约格式」与「CI 实际产出的字节」不会漂移。
//
// ## 故意非法的向量
//
// `golden/core/vectors.json` 里带 `"deliberately_illegal": true` 的向量是
// 给 `scripts/check-spec-consistency.sh` 用的 **元数据**；
// runner **忽略它**、照常执行用例——正是这些用例在验证
// 「Core 遇到非法输入返回空动作集、绝不崩溃、绝不部分加载」。
// =============================================================================

func writeStderr(_ text: String) {
    if let data = text.data(using: .utf8) {
        FileHandle.standardError.write(data)
    }
}

func requireArg(_ arguments: [String], _ name: String) -> String? {
    guard let index = arguments.firstIndex(of: name), index + 1 < arguments.count else {
        return nil
    }
    return arguments[index + 1]
}

// ── 参数 ────────────────────────────────────────────────────────────────────
let arguments = CommandLine.arguments

guard let vectorsPath = requireArg(arguments, "--vectors"),
      let outPath = requireArg(arguments, "--out") else {
    writeStderr("用法: ro-golden-runner --vectors <vectors.json> --out <out.txt> [--latch-event]\n")
    exit(2)
}

// `--latch-event`：代劳宿主的闩锁动作（契约 §3 步骤 2 的字面口径）。默认 **关闭**。
let latchEvent = arguments.contains("--latch-event")

// ── 读入向量 ────────────────────────────────────────────────────────────────
let vectorsURL = URL(fileURLWithPath: vectorsPath)
guard FileManager.default.fileExists(atPath: vectorsURL.path) else {
    writeStderr("找不到向量文件: \(vectorsPath)\n")
    exit(2)
}

let vectors: [GoldenVector]
do {
    vectors = try GoldenVectors.load(contentsOf: vectorsURL)
} catch {
    writeStderr("向量文件解析失败: \(error)\n")
    exit(2)
}

// ── 跑自己的 Core ───────────────────────────────────────────────────────────
let result = GoldenRunner.run(vectors: vectors, latchEvent: latchEvent)

// ── 写输出（UTF-8 不带 BOM，行尾 LF，文件末尾保留最后一个换行符）──────────
let outURL = URL(fileURLWithPath: outPath)
let outDirectory = outURL.deletingLastPathComponent()
if !outDirectory.path.isEmpty {
    try? FileManager.default.createDirectory(at: outDirectory, withIntermediateDirectories: true)
}
if let data = result.output.data(using: .utf8) {
    try? data.write(to: outURL)
} else {
    writeStderr("输出编码失败\n")
    exit(2)
}

// ── 退出码 ──────────────────────────────────────────────────────────────────
if result.mismatchCount > 0 {
    writeStderr(result.firstMismatch ?? "golden mismatch")
    writeStderr("共有 \(result.mismatchCount) 个用例与 expect 不一致\n")
    exit(1)
}
exit(0)
