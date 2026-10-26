import Foundation

/// 把测量样本写成 [`harness/PERF-REPORT-SCHEMA.md`](../PERF-REPORT-SCHEMA.md) 定义的 JSON。
///
/// 与 Android 侧 `PerfReportWriter.kt` **逐字等价**——同一份 schema、同一套统计口径。
/// 输出字节形态稳定：同一批样本 → 同一份 JSON。
struct PerfReportWriter {

    struct DeviceInfo {
        let model: String
        let osVersion: String
        let ramClass: String
    }

    struct BaselineInfo {
        let p50: Double
        let p95: Double
        /// 包体基线（KB）——`metric = package_size_kb` 时使用。
        let kb: Double?
        /// 内存基线（MB）——`metric = memory_peak_kb` 时使用。
        let mb: Double?

        init(p50: Double, p95: Double, kb: Double? = nil, mb: Double? = nil) {
            self.p50 = p50
            self.p95 = p95
            self.kb = kb
            self.mb = mb
        }
    }

    let platform: String
    let device: DeviceInfo
    let metric: String
    let samples: [Double]
    var baseline: BaselineInfo?

    func write() -> String {
        let stats = Stats.of(samples)
        var out = "{\n"
        out += "  \"schema_version\": 1,\n"
        out += "  \"platform\": \"\(escape(platform))\",\n"
        out += "  \"device\": {\n"
        out += "    \"model\": \"\(escape(device.model))\",\n"
        out += "    \"os_version\": \"\(escape(device.osVersion))\",\n"
        out += "    \"ram_class\": \"\(escape(device.ramClass))\"\n"
        out += "  },\n"
        out += "  \"metric\": \"\(escape(metric))\",\n"

        out += "  \"samples\": [\n"
        for (index, value) in samples.enumerated() {
            out += "    { \"iteration\": \(index + 1), \"value_ms\": \(format(value)) }"
            out += index == samples.count - 1 ? "\n" : ",\n"
        }
        out += "  ],\n"

        out += "  \"stats\": {\n"
        out += "    \"count\": \(stats.count),\n"
        out += "    \"p50\": \(format(stats.p50)),\n"
        out += "    \"p95\": \(format(stats.p95)),\n"
        out += "    \"mean\": \(format(stats.mean)),\n"
        out += "    \"variance_pct\": \(format(stats.variancePct))\n"
        out += "  }"

        // baseline 与 delta 同进同出：schema §2.6 规则 3
        // delta / baseline 的键名随 metric 变化：schema §2.6 的映射表
        if let base = baseline {
            out += ",\n"
            switch metric {
            case "package_size_kb":
                let kb = base.kb ?? base.p50
                out += "  \"baseline\": {\n"
                out += "    \"kb\": \(format(kb))\n"
                out += "  },\n"
                out += "  \"delta\": {\n"
                out += "    \"kb\": \(format(stats.p50 - kb))\n"
                out += "  }"
            case "memory_peak_kb":
                let mb = base.mb ?? base.p50
                out += "  \"baseline\": {\n"
                out += "    \"mb\": \(format(mb))\n"
                out += "  },\n"
                out += "  \"delta\": {\n"
                out += "    \"mb\": \(format(stats.p50 - mb))\n"
                out += "  }"
            default:
                out += "  \"baseline\": {\n"
                out += "    \"p50\": \(format(base.p50)),\n"
                out += "    \"p95\": \(format(base.p95))\n"
                out += "  },\n"
                out += "  \"delta\": {\n"
                out += "    \"p50_ms\": \(format(stats.p50 - base.p50)),\n"
                out += "    \"p95_ms\": \(format(stats.p95 - base.p95))\n"
                out += "  }"
            }
        }

        out += ",\n"
        out += "  \"generated_at\": \"\(timestamp())\"\n"
        out += "}\n"
        return out
    }

    private func format(_ value: Double) -> String {
        String(format: "%.1f", locale: Locale(identifier: "en_US_POSIX"), value)
    }

    private func escape(_ raw: String) -> String {
        var out = ""
        for ch in raw {
            switch ch {
            case "\"": out += "\\\""
            case "\\": out += "\\\\"
            case "\n": out += "\\n"
            case "\r": out += "\\r"
            case "\t": out += "\\t"
            default:
                if let ascii = ch.asciiValue, ascii < 0x20 {
                    out += String(format: "\\u%04x", Int(ascii))
                } else {
                    out.append(ch)
                }
            }
        }
        return out
    }

    /// ISO-8601 UTC，秒精度（schema §2.1）
    private func timestamp() -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyy-MM-dd'T'HH:mm:ss'Z'"
        return formatter.string(from: Date())
    }
}

/// 统计量计算。
///
/// 与 Android 侧 `Stats` **必须逐字一致**——schema §3 规定：p95 用 nearest-rank，不用线性插值。
enum Stats {

    struct Result {
        let count: Int
        let p50: Double
        let p95: Double
        let mean: Double
        let variancePct: Double
    }

    static func of(_ samples: [Double]) -> Result {
        precondition(!samples.isEmpty, "样本不能为空")
        let sorted = samples.sorted()
        let n = sorted.count
        let mean = sorted.reduce(0, +) / Double(n)

        // 样本标准差（n - 1）
        let sumSq = sorted.reduce(0.0) { $0 + ($1 - mean) * ($1 - mean) }
        let stdev = n > 1 ? (sumSq / Double(n - 1)).squareRoot() : 0.0

        // p50：偶数个样本取中间两个的平均
        let p50: Double = n % 2 == 0
            ? (sorted[n / 2 - 1] + sorted[n / 2]) / 2.0
            : sorted[n / 2]

        // p95：nearest-rank —— sorted[ceil(0.95 * n) - 1]
        let rank = min(max(Int(ceil(0.95 * Double(n))), 1), n)
        let p95 = sorted[rank - 1]

        return Result(
            count: n,
            p50: p50,
            p95: p95,
            mean: mean,
            variancePct: mean > 0 ? stdev / mean * 100.0 : 0.0
        )
    }
}
