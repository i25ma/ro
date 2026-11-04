/// `fault_domain` 的取值闭集（遥测规范 §3 字段字典）。
///
/// | 值 | 含义 | 谁来报 |
/// |---|---|---|
/// | `java` | JVM 异常（可捕获，进程存活） | **Health Guard 路径**（init 失败） |
/// | `objc` | Objective-C 异常（可捕获，进程存活） | **Health Guard 路径**（init 失败） |
/// | `native` | **native 崩溃（进程直接死）** | 信号处理器（宿主侧） |
///
/// ## ⚠️ **为什么它住在遥测层，而不是治理层**
///
/// `fault_domain` 是**遥测负载的取值域**（它在遥测字段字典里），
/// 而它要被**两个互为上下游的模块**同时引用：
///
/// - `RoCoreHost`（宿主执行层，init 失败 → 熔断打开 → 上报）
/// - `RoGovern`（崩溃熔断器，native 崩溃 → 熔断打开 → 上报）
///
/// 而 **`RoGovern` 依赖 `RoCoreHost`**（`Package.swift`）→ 把常量放在治理层，
/// 宿主层就得**反向依赖**治理层 → **依赖方向倒置 + 依赖环**。
/// 放在遥测层（两层都依赖它）才是**单一真源 + 方向正确**。
///
/// 治理层的 `RoFaultDomain` 保留原样对外（**既有调用方不用改**），
/// 但它的值**转发到这里** → 全仓只有**这一处**字面量。
public enum RoTelemetryFaultDomain {

    /// JVM 异常（可捕获，进程存活）。
    public static let java = "java"

    /// Objective-C 异常（可捕获，进程存活）。
    public static let objc = "objc"

    /// native 崩溃（进程直接死）。
    public static let native = "native"
}
