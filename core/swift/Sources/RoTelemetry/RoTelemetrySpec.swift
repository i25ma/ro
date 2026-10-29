import Foundation

/// 遥测规范的版本号（`spec/telemetry-spec.md` 标题里的 `spec_version`）。
///
/// 每条上报的事件都带这个键（见规范 §6.5.4）。
///
/// ⚠️ **它必须与规范标题里的版本号一致**：
/// `scripts/check-telemetry-wire.sh` 的 `wireformat` 轮会断言这一点 ——
/// 规范改了版本号而端上没改 → 红；端上改了而规范没改 → 同样红。
public enum RoTelemetrySpec {

    /// 当前规范版本号。
    public static let version = "1.7"
}
