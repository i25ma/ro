import Foundation
import RoAdapterKit
import RoCoreHost
import RoCoreKit
import RoGovern
import RoTelemetryKit
import RoTrigger

/// 宿主 App 的 RO 接线（**全部走仓里真实存在的内部宿主 API**）。
///
/// ⚠️ 注意：`docs/onboarding/quickstart-5min.md` 里的 `ROOrchestrator.shared.install(plan:)`
/// 是 **v1 对外门面**，本仓当前版本（`0.1.1`）**没有那一层** —— 这里用的是
/// `RoCoreHost.RoOrchestrator.load(...)` + 事件回调（构造式 API）。
///
/// 接线顺序（与 `spec` 的宿主义务一致）：
///   1. 读包内 `plan.bin` → 装配编排器（加载失败**不抛错**，编排器以 `plan == nil` 建起来）；
///   2. 触发源（首帧 / 同意 / 空闲 / 手动）→ `OrchestratorTriggerSink`；
///   3. `beginSession()` / `endSession()`（遥测规范 §3.2 的会话生命周期入口）；
///   4. 远程策略轮询（仅当给了 `RO_POLICY_URL`）。
final class RoHost {

    static let shared = RoHost()

    private(set) var orchestrator: RoOrchestrator?
    private(set) var triggers: RoTriggers?
    /// 远程禁用 / kill-switch 的闸门（T4.5）。
    let gate = SdkDisableRegistry(sdkIds: [0, 1, 2, 3])
    private(set) var policyClient: RemotePolicyClient?
    private var telemetry: RoTelemetry?
    private var tickTimer: Timer?

    private init() {}

    // MARK: - 生命周期

    func start() {
        guard let planURL = Bundle.main.url(forResource: "plan", withExtension: "bin") else {
            TraceLog.record("plan_missing", "Bundle 里没有 plan.bin")
            return
        }

        let clock = SystemRoClock()
        let telemetry = makeTelemetry(clock: clock)
        self.telemetry = telemetry

        let registry = GatedAdapterFactory(
            inner: HostRegistry.make(trackURL: Self.trackURL()),
            gate: gate
        )
        let orchestrator = RoOrchestrator.load(
            planURL: planURL,
            registry: registry,
            scheduler: DispatchRoScheduler(),
            telemetry: telemetry,
            clock: clock
        )
        self.orchestrator = orchestrator
        if let error = orchestrator.loadError {
            TraceLog.record("plan_rejected", "\(error)")
        } else {
            TraceLog.record("plan_loaded", planURL.lastPathComponent)
        }

        let triggers = RoTriggers(sink: OrchestratorTriggerSink(orchestrator: orchestrator))
        triggers.attachFirstFrameHook(DisplayLinkHook())
        self.triggers = triggers

        _ = orchestrator.beginSession()
        TraceLog.record("session_begin")

        startPolicyPolling(planURL: planURL, telemetry: telemetry)

        // 定期推进「同意等待」计时。`tick()` 的文档：派发事件时会顺带检查，
        // 只有「等待期间不再派发任何事件」才需要宿主定期调它 —— 门禁场景正是这种情况。
        tickTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { _ in
            orchestrator.tick()
        }
    }

    func stop() {
        tickTimer?.invalidate()
        tickTimer = nil
        policyClient?.stop()
        triggers?.close()
        if let orchestrator {
            _ = orchestrator.endSession()
        }
        TraceLog.record("session_end")
    }

    // MARK: - 事件入口（UI / 测试驱动）

    func requestTrackingAuthorization() {
        ConsentBridge.request { [weak self] state in
            TraceLog.record("consent", "state=\(state.rawValue)")
            self?.triggers?.onConsentChanged(state)
        }
    }

    func setLoggedIn(_ loggedIn: Bool) {
        let state: RoLoginState = loggedIn ? .loggedIn : .loggedOut
        orchestrator?.onLoginChanged(state: state)
        TraceLog.record("login", "state=\(state.rawValue)")
    }

    func fireManual() {
        triggers?.onManual()
        TraceLog.record("trigger_manual")
    }

    func fireIdle() {
        triggers?.onIdle()
        TraceLog.record("trigger_idle")
    }

    // MARK: - 遥测

    private func makeTelemetry(clock: RoClock) -> RoTelemetry? {
        guard let dir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first,
              let store = try? FileRoTelemetryStore(url: dir.appendingPathComponent("ro-telemetry.json")) else {
            TraceLog.record("telemetry_off", "建不了 outbox（拿不到 Documents 目录）")
            return nil
        }
        // 传输层用回调：只把「发出去多少条」记进轨迹，不真的打网络
        //（真机验收里网络只应出现适配器那一条追踪请求，别把遥测混进去）。
        let transport = CallbackTelemetryTransport(mode: .http) { envelopes in
            TraceLog.record("telemetry_flush", "count=\(envelopes.count)")
            return true
        }
        return RoTelemetry(clock: clock, store: store, transport: transport)
    }

    /// 桩适配器初始化时要发的「追踪请求」（T2.5 用它观察未同意时是否零请求）。
    private static func trackURL() -> URL? {
        if let raw = ProcessInfo.processInfo.environment["RO_TRACK_URL"],
           let url = URL(string: raw) {
            return url
        }
        return URL(string: "https://example.com/ro-track")
    }

    // MARK: - 远程策略（T4.5）

    private func startPolicyPolling(planURL: URL, telemetry: RoTelemetry?) {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["RO_POLICY_URL"], let url = URL(string: raw) else {
            TraceLog.record("policy_off", "没有 RO_POLICY_URL → 不轮询")
            return
        }
        // 本地 plan_id / static_hash 取自 plan.bin 头部（`PlanLoader` 的偏移：
        // plan_id = 28..<44，static_hash = 44..<76），十六进制小写。
        guard let data = try? Data(contentsOf: planURL), data.count >= 76 else {
            TraceLog.record("policy_off", "读不到 plan.bin 头部")
            return
        }
        let planId = data.subdata(in: 28..<44).map { String(format: "%02x", $0) }.joined()
        let staticHash = data.subdata(in: 44..<76).map { String(format: "%02x", $0) }.joined()
        let token = env["RO_POLICY_TOKEN"]

        // fetcher 契约是**同步**的（`() throws -> String?`）；抛错一律按「离线」处理。
        let fetcher: RemotePolicyFetcher = {
            var request = URLRequest(url: url)
            request.timeoutInterval = 5
            if let token, !token.isEmpty {
                request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            }
            let sem = DispatchSemaphore(value: 0)
            var body: String?
            var failure: Error?
            URLSession.shared.dataTask(with: request) { data, _, error in
                body = data.flatMap { String(data: $0, encoding: .utf8) }
                failure = error
                sem.signal()
            }.resume()
            sem.wait()
            if let failure { throw failure }
            return body
        }

        let cacheURL = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)
            .first?.appendingPathComponent("ro-policy-cache.json")
        let cache: RemotePolicyCache = cacheURL.map { FileRemotePolicyCache(url: $0) }
            ?? InMemoryRemotePolicyCache()
        let applier = RemotePolicyApplier(gate: gate) { policy in
            // 闸门状态也一并记进轨迹 —— 只记「策略下发了」是不够的：
            // 要证明它**落到了禁用登记表上**（`RemotePolicyApplier` 先 `setKillSwitch`
            // 再回调 `onApplied`，所以这里读到的已经是生效后的状态）。
            //
            // `disabled=N/M` 里的 N 是「`isDisabled` 判定为禁用的 SDK 个数」——
            // 急停打开时它等于 M（全部），因为 `isDisabled` 在 kill-switch 打开时
            // 对**任何** sdkId 都返回 true。
            let planSdkIds = self.gate.planSdkIds()
            let disabled = planSdkIds.filter { self.gate.isDisabled(sdkId: $0) }.count
            TraceLog.record(
                "policy_applied",
                "killSwitch=\(policy.killSwitch) overrides=\(policy.overrides.count) "
                    + "gateKillSwitch=\(self.gate.killSwitch) disabled=\(disabled)/\(planSdkIds.count)"
            )
        }
        let client = RemotePolicyClient(
            fetcher: fetcher,
            cache: cache,
            applier: applier,
            localPlanId: planId,
            localStaticHash: staticHash,
            telemetry: telemetry,
            intervalMs: 5_000
        )
        self.policyClient = client
        client.start()
        TraceLog.record("policy_polling", "url=\(url.absoluteString) intervalMs=5000 planId=\(planId)")
    }
}
