import Foundation
import RoTelemetryKit

/// **故障域**（`spec/telemetry-spec.md` §3 的 `fault_domain` 枚举）。
///
/// | 值 | 含义 | 谁来报 |
/// |---|---|---|
/// | `java` | JVM 异常（可捕获） | `HealthGuard` 路径 |
/// | `objc` | Objective-C 异常（可捕获） | `HealthGuard` 路径 |
/// | `native` | **native 崩溃（进程直接死）** | 信号处理器（宿主侧） |
///
/// ⚠️ **本枚举是「转发」，不是「定义」** ——
/// 取值的**唯一真源**是 `RoTelemetryFaultDomain`（遥测层）：
/// 宿主执行层（`RoCoreHost`）也要用它，
/// 而本枚举在治理层 → 宿主层若直接引本枚举就是**反向依赖**
/// （`RoGovern` 依赖 `RoCoreHost` → 那是**依赖环**）。
/// → 本枚举**保留原样对外**（既有调用方不用改），值**转发**给遥测层。
public enum RoFaultDomain {

    /// JVM 异常。
    public static let java = RoTelemetryFaultDomain.java

    /// Objective-C 异常。
    public static let objc = RoTelemetryFaultDomain.objc

    /// native 崩溃（进程被杀）。
    public static let native = RoTelemetryFaultDomain.native
}

/// **崩溃信号**（宿主注入）。
///
/// ## 为什么是接口
///
/// 真正的 native 崩溃只有 **信号处理器**（`SIGSEGV` / `SIGABRT` …）能捕获，
/// 而信号处理器代码 **无法在本仓库构建**（本机没有对应平台的原生工具链）。
/// 因此 RO 只声明契约，由宿主把信号喂进来：
///
/// ```swift
/// // 宿主（iOS 模块）里：
/// override func onNativeCrash(sdkId: Int, stack: String) {
///     breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: sdkId, rawStack: stack))
/// }
/// ```
///
/// ## ⚠️ 原始堆栈的边界
///
/// `rawStack` 只在 **本进程内** 存在：
///
/// - RO **只取它的摘要**（sha256 → 十六进制），摘要才是唯一外传的东西；
/// - 原始堆栈 **绝不写盘、绝不上报**（`spec/telemetry-spec.md` §7.2 明确禁止）。
public protocol CrashSignal {

    /// 崩溃的 SDK（`-1` = 未知 / 与具体 SDK 无关）。
    var sdkId: Int { get }

    /// 故障域（`RoFaultDomain.*`）。
    var faultDomain: String { get }

    /// 原始堆栈（可为空；RO 只取摘要）。
    var rawStack: String? { get }
}

/// 崩溃信号的工厂（省掉宿主写实现类的样板）。
public enum RoCrashSignals {

    /// native 崩溃（进程被杀）。
    public static func nativeCrash(sdkId: Int, rawStack: String? = nil) -> CrashSignal {
        SimpleCrashSignal(sdkId: sdkId, faultDomain: RoFaultDomain.native, rawStack: rawStack)
    }

    /// JVM 异常。
    public static func javaException(sdkId: Int, rawStack: String? = nil) -> CrashSignal {
        SimpleCrashSignal(sdkId: sdkId, faultDomain: RoFaultDomain.java, rawStack: rawStack)
    }

    /// Objective-C 异常。
    public static func objcException(sdkId: Int, rawStack: String? = nil) -> CrashSignal {
        SimpleCrashSignal(sdkId: sdkId, faultDomain: RoFaultDomain.objc, rawStack: rawStack)
    }
}

/// 简单的 `CrashSignal` 实现。
public struct SimpleCrashSignal: CrashSignal {

    public let sdkId: Int
    public let faultDomain: String
    public let rawStack: String?

    public init(sdkId: Int, faultDomain: String, rawStack: String? = nil) {
        self.sdkId = sdkId
        self.faultDomain = faultDomain
        self.rawStack = rawStack
    }
}
