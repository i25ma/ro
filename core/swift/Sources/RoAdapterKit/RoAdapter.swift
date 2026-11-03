/// RO 适配器接口 v1 —— **Swift / iOS**（`spec/adapter-interface.md` §3.2）。
///
/// 与 Kotlin 端（`spec/adapter-interface.md` §3.1）**字段语义一致**：
/// 两端字段名相同、含义相同，只有「物理形态」不同（Kotlin 需要一个 `RoContext` 承载
/// Android Context；iOS 侧不需要，所以 Swift 的签名更短）。
///
/// 约束（来自 spec §3.2 / §5.1）：
///  - `initialize(timeoutMs:)` 必须 **可抛错**：宿主据此做异常隔离（T4.3）；
///  - 适配器 **不得自行决定**「要不要初始化」——那是 RO 的门闩职责；
///  - 适配器 **不得读取系统时钟** 做业务判断（RO 负责时间基准）；
///  - 适配器 **不得调用别的 SDK**；SDK 之间的顺序由 `dependsOn` 表达，
///    由 RO Core 决定。
public protocol RoAdapter: AnyObject {

    /// 适配器对应的 sdk_id（与 `spec/sdk-enum.json` 一致）。
    var sdkId: Int { get }

    /// 是否必须在主线程初始化。
    /// 为 true 时宿主保证在主线程调用；为 false 时宿主可放到工作线程。
    var requiresMainThread: Bool { get }

    /// 执行初始化。失败时抛出错误，由宿主捕获、隔离、上报。
    ///
    /// - Parameter timeoutMs: 本次调用的超时预算（**宿主据此中断**，适配器自己不要读时钟）。
    func initialize(timeoutMs: Int) throws
}

/// 同意状态回调契约（**可选扩展**，不是上面那个 `RoAdapter` 的一部分）。
///
/// 与 Kotlin 端（`adapters/adapter-api` 的 `RoConsentHook`）**逐条对应**。
///
/// ## 职责划分（重要，别搞反）
///
/// | 谁 | 做什么 |
/// |---|---|
/// | **RO Core / 宿主** | 决定「什么时候」把同意状态告诉适配器（门闩的唯一持有者） |
/// | **适配器** | 只 **响应** 这次显式调用；**绝不自行判断** 同意状态 |
///
/// ## 为什么需要它
///
/// 归因类 SDK（AppsFlyer）既需要「未获同意前不初始化」，
/// 又需要「同意之后把状态同步给 SDK」。
/// 后者只能由 **宿主显式驱动** —— 否则适配器里就会长出 **第二个门闩**，
/// 而第二个门闩没有统一的撤销 / 重试语义（`spec/adapter-interface.md` §5.1 第 1 条是硬红线）。
///
/// 撤回同意时（`spec/gate-semantics.md` §5.4 · 不变量 **G-8**），
/// 宿主会对**已初始化**的适配器调用 `onConsentDenied()`。
///
/// ## 实现方的义务
///
/// 1. 实现里 **不得出现任何条件分支** 去决定要不要初始化 / 要不要上报；
/// 2. 只允许「宿主说 granted → 转发 granted；宿主说 denied / revoked → 转发 denied」；
/// 3. 转发到哪个 SDK API，由各 SDK 自己决定（有的 SDK 根本没有对应 API，
///    此时实现退化为 no-op，同样合规）。
public protocol RoConsentHook: AnyObject {

    /// 宿主告知：用户已同意。适配器只做转发。
    func onConsentGranted()

    /// 宿主告知：用户已拒绝 / 已撤回同意。适配器只做转发。
    func onConsentDenied()
}

/// 适配器初始化失败时抛出。
///
/// 约定（与 Kotlin 的 `RoAdapterException` 对齐）：
///  - 适配器把第三方 SDK 抛出的错误 **包装** 成 `RoAdapterError`；
///  - 宿主只需要捕获 `RoAdapterError`（或更宽的 `Error`）即可完成隔离与上报；
///  - `timeoutMs` 超时 **不由适配器判断**：超时由宿主中断（spec §4.1）。
public struct RoAdapterError: Error, CustomStringConvertible {

    /// 简短说明（会进入遥测的 `result_detail`）。
    public let message: String

    /// 原始错误（保留在 cause 链上）。
    public let underlying: Error?

    public init(_ message: String, underlying: Error? = nil) {
        self.message = message
        self.underlying = underlying
    }

    public var description: String { message }
}

/// 适配器工厂（**构建期生成风格，运行时零反射**，spec §7）。
///
/// 为什么零反射（spec §7）：
///  - 反射会让「未使用的 SDK 是否真的不进包」变得 **不可验证**；
///  - 反射的类加载开销会直接吃掉 RO 的 8ms 冷启动预算。
///
/// 未注册的 `adapter_id` → 返回 `nil` → 宿主上报
/// `ro.sdk.init.end(result=exception, result_detail="adapter_not_found")`，**不崩溃**。
public protocol RoAdapterFactory: AnyObject {

    /// 按 `adapter_id` 创建适配器实例。
    ///
    /// - Returns: 未注册时返回 `nil`（不抛异常）。
    func create(adapterId: Int) -> RoAdapter?

    /// 按 `sdk_id` + `adapter_id` 创建适配器实例（spec §7 的签名）。
    ///
    /// 生成的注册表会 **额外校验** 二者是否自洽，不自洽时返回 `nil`
    /// （而不是创建一个 sdk_id 对不上的适配器）。
    func create(sdkId: Int, adapterId: Int) -> RoAdapter?
}

/// 适配器注册表（**零反射**）。
///
/// 形态与 `spec/adapter-interface.md` §7 的示例一致：一份显式的 `switch` 映射。
/// 真实项目里这段代码由 **构建期代码生成** 产出（只包含宿主真正依赖的那几个适配器）；
/// 本仓把它手写出来，让 conformance 能直接校验编号映射。
///
/// - 编号来自 `spec/adapter-enum.json`，**只增不改**；
/// - `create(sdkId:adapterId:)` 会校验二者自洽，不自洽返回 `nil`。
public final class RoAdapterRegistry: RoAdapterFactory {

    /// 本仓已实现的 adapter_id 全集（与 `spec/adapter-enum.json` 对齐）。
    public static let registeredAdapterIds: Set<Int> = [0, 1, 2, 3, 4, 5, 6, 7]

    /// adapter_id → 适配器工厂闭包。
    ///
    /// > 闭包是 **显式声明** 的，运行时没有任何动态查找：这是「零反射」的落点。
    private let factories: [Int: () -> RoAdapter]

    public init(factories: [Int: () -> RoAdapter]) {
        self.factories = factories
    }

    /// 空的注册表（没有任何已注册适配器）。
    public init() {
        self.factories = [:]
    }

    public func create(adapterId: Int) -> RoAdapter? {
        guard let factory = factories[adapterId] else { return nil }
        return factory()
    }

    public func create(sdkId: Int, adapterId: Int) -> RoAdapter? {
        guard let adapter = create(adapterId: adapterId) else { return nil }
        // 编号不自洽时返回 nil —— 宁可让宿主上报 adapter_not_found，
        // 也不要创建一个 sdk_id 对不上的适配器（那会让遥测里的 SDK 编号错位）。
        return adapter.sdkId == sdkId ? adapter : nil
    }
}
