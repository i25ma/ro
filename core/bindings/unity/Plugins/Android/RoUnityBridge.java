// =============================================================================
// RO Unity 绑定 —— Android 原生桥（JNI 侧）
//
// 放置位置：Assets/Plugins/Android/RoUnityBridge.java
//
// ## 调用链
//
//   C# AndroidJavaClass.CallStatic → 本类 → com.ro.core.RoCore / PlanLoader（Kotlin AAR）
//
// ## 契约（与 C# 侧一一对应）
//
// C# 的方法名表在 `Runtime/Interop/RoNativeNames.Android.cs`；
// `tools/check_unity_conformance.py` 会把两边 **逐个比对**——改名必须同时改两处。
//
// ## 依赖
//
// 本类引用 `com.ro.core.*`（`ro-core` AAR）。客户必须把该 AAR 放进工程
// （Assets/Plugins/Android/ 或通过 Gradle 模板引入），否则 Android 构建会失败。
//
// ## 三条铁律
//
// 1. **绝不向外抛异常**：JNI 调用的 Java 方法若抛出未捕获异常，Android 会直接
//    杀掉进程。因此每个 public 方法都 `catch (Throwable)`，失败用返回值表达。
// 2. **会话用 `long`**：0 = 未建立 / 已销毁。
// 3. **掩码按位模式传递**：C# 的 `ulong` 在 JNI 里没有对应类型，统一转 `long`
//    传 **位模式**，再用 `& 0xFFFFFFFFL` 还原成 32 位掩码
//    （`core-abi.md` §5.5：高位必须为 0）。
// =============================================================================

package com.ro.unity;

import com.ro.core.RoActionBuffer;
import com.ro.core.RoCore;
import com.ro.core.RoPlan;
import com.ro.core.RoSdkEntry;
import com.ro.core.RoState;
import com.ro.core.host.PlanLoader;
import com.ro.core.host.RoUnityTelemetry;

import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;

/**
 * RO Unity 桥 —— Android 侧。
 *
 * <p>把 Kotlin 的 {@code PlanLoader} + {@code RoCore} 暴露成 C# 能调的静态方法。
 * 调度算法 **不在这里**：本类只做「解码计划 + 调用纯函数 Core」。
 */
public final class RoUnityBridge {

    /** 魔数与头部长度见 {@code spec/plan-layout.md} §2。 */
    private static final int MAX_ENTRIES = 32;

    /** 每条 entry 在桥接层占 6 个 int：sdk_id / adapter_id / trigger / requires_mask / on_main_thread / timeout_ms。 */
    private static final int ENTRY_RECORD_INTS = 6;

    /** 每次求值最多产出的动作条数。 */
    private static final int MAX_ACTIONS = 32;

    /** 会话表：句柄 → 会话。 */
    private static final Map<Long, Session> SESSIONS = new ConcurrentHashMap<Long, Session>();

    /** 句柄分配器（0 保留为「无效句柄」）。 */
    private static final AtomicLong NEXT_HANDLE = new AtomicLong(1L);

    /** 最近一次失败的原因（供 C# 读取）。 */
    private static volatile String lastError = "";

    /** 私有构造：纯静态门面。 */
    private RoUnityBridge() {
    }

    /**
     * 一个已解码的计划。
     */
    private static final class Session {
        /** 逻辑计划。 */
        final RoPlan plan;
        /** 每个 entry 对应的 adapter_id（下标与 plan.entries 一一对应）。 */
        final int[] adapterIds;
        /** plan_id（十六进制文本）。 */
        final String planId;
        /** 同意模式。 */
        final int consentMode;
        /** 同意等待超时（毫秒）；0 = 不计时。 */
        final int consentTimeoutMs;
        /** init 总预算（毫秒）。 */
        final int initBudgetMs;
        /** 可复用的动作输出缓冲。 */
        final RoActionBuffer buffer = new RoActionBuffer(MAX_ACTIONS);

        Session(RoPlan plan, int[] adapterIds, String planId, int consentMode,
                int consentTimeoutMs, int initBudgetMs) {
            this.plan = plan;
            this.adapterIds = adapterIds;
            this.planId = planId;
            this.consentMode = consentMode;
            this.consentTimeoutMs = consentTimeoutMs;
            this.initBudgetMs = initBudgetMs;
        }
    }

    /**
     * 解码 {@code plan.bin} 并建立会话。
     *
     * @param planBytes {@code plan.bin} 的完整字节
     * @return 会话句柄；失败返回 0
     */
    public static long createSession(byte[] planBytes) {
        try {
            if (planBytes == null || planBytes.length == 0) {
                lastError = "plan bytes empty";
                return 0L;
            }

            PlanLoader.PlanLoadResult result = PlanLoader.INSTANCE.load(planBytes);
            if (!(result instanceof PlanLoader.PlanLoadResult.Loaded)) {
                String reason = "";
                if (result instanceof PlanLoader.PlanLoadResult.Rejected) {
                    reason = ((PlanLoader.PlanLoadResult.Rejected) result).getReason();
                }
                lastError = "plan rejected: " + reason;
                return 0L;
            }

            PlanLoader.PlanLoadResult.Loaded loaded = (PlanLoader.PlanLoadResult.Loaded) result;
            long handle = NEXT_HANDLE.getAndIncrement();
            Session session = new Session(
                    loaded.getPlan(),
                    loaded.getAdapterIds(),
                    loaded.getPlanId(),
                    loaded.getPlan().getConsentMode(),
                    loaded.getPlan().getConsentTimeoutMs(),
                    loaded.getPlan().getInitBudgetMs());
            SESSIONS.put(Long.valueOf(handle), session);
            lastError = "";
            return handle;
        } catch (Throwable t) {
            // 绝不向外抛：JNI 抛出的未捕获异常会直接杀掉进程。
            lastError = "createSession failed: " + t.getClass().getName() + ": " + t.getMessage();
            return 0L;
        }
    }

    /**
     * 销毁会话（幂等）。
     *
     * @param handle 会话句柄
     */
    public static void destroySession(long handle) {
        try {
            if (handle == 0L) {
                return;
            }
            SESSIONS.remove(Long.valueOf(handle));
        } catch (Throwable t) {
            lastError = "destroySession failed: " + t.getClass().getName() + ": " + t.getMessage();
        }
    }

    /**
     * 调用 Core 求值。
     *
     * @param handle        会话句柄
     * @param eventId       事件（不参与判定，只用于诊断）
     * @param nowMs         当前时刻（毫秒，不参与判定）
     * @param consentState  同意状态
     * @param loginState    登录状态
     * @param executedMask  已执行掩码（位模式）
     * @param skippedMask   已跳过掩码（位模式）
     * @param triggeredMask 已到达的 trigger 掩码
     * @param outActions    输出缓冲，每条动作 3 个 int：action / sdk_id / reason
     * @param outCapacity   输出缓冲容量（int 个数）
     * @return 动作条数；-1 表示失败
     */
    public static int evaluate(
            long handle,
            int eventId,
            long nowMs,
            int consentState,
            int loginState,
            long executedMask,
            long skippedMask,
            int triggeredMask,
            int[] outActions,
            int outCapacity) {
        try {
            if (handle == 0L || outActions == null) {
                lastError = "evaluate: invalid arguments";
                return -1;
            }

            Session session = SESSIONS.get(Long.valueOf(handle));
            if (session == null) {
                lastError = "evaluate: unknown session " + handle;
                return -1;
            }

            // 掩码只保留低 32 位（core-abi.md §5.5：高位必须为 0）。
            RoState state = new RoState(
                    consentState,
                    loginState,
                    executedMask & 0xFFFFFFFFL,
                    skippedMask & 0xFFFFFFFFL,
                    triggeredMask,
                    0);

            RoActionBuffer buffer = session.buffer;
            boolean ok = RoCore.INSTANCE.onEventInto(
                    session.plan,
                    eventId,
                    nowMs,
                    state,
                    buffer);
            if (!ok) {
                // 非法输入 → 空动作集（core-abi.md §3：绝不崩溃）。
                return 0;
            }

            int count = buffer.getSize();
            if (count > MAX_ACTIONS) {
                count = MAX_ACTIONS;
            }
            if (count * 3 > outCapacity) {
                lastError = "evaluate: output buffer too small";
                return -1;
            }

            for (int i = 0; i < count; i++) {
                int base = i * 3;
                outActions[base] = buffer.actionAt(i);
                outActions[base + 1] = buffer.sdkIdAt(i);
                outActions[base + 2] = buffer.reasonAt(i);
            }
            return count;
        } catch (Throwable t) {
            lastError = "evaluate failed: " + t.getClass().getName() + ": " + t.getMessage();
            return -1;
        }
    }

    /**
     * 取计划的条目数。
     *
     * @param handle 会话句柄
     * @return 条目数；-1 表示失败
     */
    public static int entryCount(long handle) {
        try {
            if (handle == 0L) {
                return -1;
            }
            Session session = SESSIONS.get(Long.valueOf(handle));
            if (session == null) {
                return -1;
            }
            return session.plan.getEntries().length;
        } catch (Throwable t) {
            lastError = "entryCount failed: " + t.getClass().getName() + ": " + t.getMessage();
            return -1;
        }
    }

    /**
     * 取计划的条目表。
     *
     * @param handle      会话句柄
     * @param outEntries  输出缓冲，每条 6 个 int
     * @param outCapacity 输出缓冲容量（int 个数）
     * @return 条目数；-1 表示失败
     */
    public static int entries(long handle, int[] outEntries, int outCapacity) {
        try {
            if (handle == 0L || outEntries == null) {
                lastError = "entries: invalid arguments";
                return -1;
            }

            Session session = SESSIONS.get(Long.valueOf(handle));
            if (session == null) {
                lastError = "entries: unknown session " + handle;
                return -1;
            }

            RoSdkEntry[] entries = session.plan.getEntries();
            int count = entries.length;
            if (count > MAX_ENTRIES) {
                count = MAX_ENTRIES;
            }
            if (count * ENTRY_RECORD_INTS > outCapacity) {
                lastError = "entries: output buffer too small";
                return -1;
            }

            for (int i = 0; i < count; i++) {
                RoSdkEntry entry = entries[i];
                int adapterId = 0;
                if (session.adapterIds != null && i < session.adapterIds.length) {
                    adapterId = session.adapterIds[i];
                }

                int base = i * ENTRY_RECORD_INTS;
                outEntries[base] = entry.getSdkId();
                outEntries[base + 1] = adapterId;
                outEntries[base + 2] = entry.getTrigger();
                outEntries[base + 3] = entry.getRequiresConsent() | (entry.getRequiresLogin() << 1);
                outEntries[base + 4] = entry.getOnMainThread();
                outEntries[base + 5] = entry.getTimeoutMs();
            }
            return count;
        } catch (Throwable t) {
            lastError = "entries failed: " + t.getClass().getName() + ": " + t.getMessage();
            return -1;
        }
    }

    /**
     * 取 plan_id（十六进制文本）。
     *
     * @param handle 会话句柄
     * @return plan_id；失败返回空串
     */
    public static String planId(long handle) {
        try {
            if (handle == 0L) {
                return "";
            }
            Session session = SESSIONS.get(Long.valueOf(handle));
            if (session == null) {
                return "";
            }
            return session.planId == null ? "" : session.planId;
        } catch (Throwable t) {
            lastError = "planId failed: " + t.getClass().getName() + ": " + t.getMessage();
            return "";
        }
    }

    /**
     * 取同意模式（0=att 1=cmp 2=manual）。
     *
     * @param handle 会话句柄
     * @return 同意模式；失败返回 2（manual）
     */
    public static int consentMode(long handle) {
        try {
            if (handle == 0L) {
                return 2;
            }
            Session session = SESSIONS.get(Long.valueOf(handle));
            if (session == null) {
                return 2;
            }
            return session.consentMode;
        } catch (Throwable t) {
            lastError = "consentMode failed: " + t.getClass().getName() + ": " + t.getMessage();
            return 2;
        }
    }

    /**
     * 取同意等待超时（毫秒）。
     *
     * 供 C# 宿主实现「同意等待计时器」用（{@code spec/gate-semantics.md} §5.5）：
     * C# 侧的 plan 数据全部来自原生桥，它不自己解析 {@code plan.bin}，
     * 所以「同意还没到，等到什么时候为止」这个上限只能从这里取。
     *
     * @param handle 会话句柄
     * @return 等待上限毫秒数；未知句柄返回 0（不计时，与 {@code condition_timeout_ms} 同约定）
     */
    public static int consentTimeoutMs(long handle) {
        try {
            if (handle == 0L) {
                return 0;
            }
            Session session = SESSIONS.get(Long.valueOf(handle));
            if (session == null) {
                return 0;
            }
            return session.consentTimeoutMs;
        } catch (Throwable t) {
            lastError = "consentTimeoutMs failed: " + t.getClass().getName() + ": " + t.getMessage();
            return 0;
        }
    }

    /**
     * 取 init 总预算（毫秒）。
     *
     * @param handle 会话句柄
     * @return 预算毫秒数；失败返回 0（不限）
     */
    public static int initBudgetMs(long handle) {
        try {
            if (handle == 0L) {
                return 0;
            }
            Session session = SESSIONS.get(Long.valueOf(handle));
            if (session == null) {
                return 0;
            }
            return session.initBudgetMs;
        } catch (Throwable t) {
            lastError = "initBudgetMs failed: " + t.getClass().getName() + ": " + t.getMessage();
            return 0;
        }
    }

    /**
     * 取最近一次失败的原因（ASCII 文本）。
     *
     * @return 失败原因；无失败时返回空串
     */
    public static String lastError() {
        return lastError == null ? "" : lastError;
    }

    // ========================================================================
    // 遥测转发（T1.5 欠账② · 走原生桥）
    //
    // ## 这一段做什么
    //
    // C# 侧把 **编排事实** 送到这里，再由 Kotlin 的
    // `com.ro.core.host.RoUnityTelemetry` 门面用现成的 `TelemetryClient`
    // 产出 **规范格式** 的事件（`session_id` / `seq` / 双时钟 / `event_id` /
    // `spec_version` 全在原生侧）。
    //
    // > 这正是主计划 T1.5 推荐的修法：**走原生桥**，
    // > 而不是「在 C# 侧重写一份规范格式实现」（两套实现必然漂移）。
    //
    // ## 命名规则
    //
    // `telemetry` 前缀 + 门面方法名 —— 与 Kotlin 门面的方法名 **一一对应**
    // （`sessionStart` → `telemetrySessionStart`）。
    // `core/bindings/unity/tools/check_unity_telemetry.py` 会把
    // **四层**（C# / Java / Kotlin / Swift）按这套规则对账。
    //
    // ## 铁律照旧
    //
    // 每个方法都 `catch (Throwable)`：JNI 抛出的未捕获异常会直接杀掉进程。
    // ========================================================================

    /**
     * 装上遥测（宿主显式开启）。
     *
     * @param endpoint     接收端点（必填；为空 → 装不上）
     * @param platform     平台（必填）
     * @param appVersion   App 版本号（必填）
     * @param coldStart    冷启动三态：-1=未提供 0=否 1=是
     * @param deviceClass  设备档位分档；空串 = 未提供
     * @param sdkIds       SDK 编号表（可为空数组）
     * @param sdkVersions  与 sdkIds 平行的版本号表
     * @return 是否装上成功
     */
    public static boolean telemetryInstall(
            String endpoint,
            String platform,
            String appVersion,
            int coldStart,
            String deviceClass,
            int[] sdkIds,
            String[] sdkVersions) {
        try {
            if (endpoint == null || platform == null || appVersion == null) {
                lastError = "telemetryInstall: endpoint / platform / appVersion is null";
                return false;
            }

            Map<Integer, String> versions = new HashMap<Integer, String>();
            if (sdkIds != null && sdkVersions != null) {
                int count = Math.min(sdkIds.length, sdkVersions.length);
                for (int i = 0; i < count; i++) {
                    versions.put(Integer.valueOf(sdkIds[i]), sdkVersions[i] == null ? "" : sdkVersions[i]);
                }
            }

            Boolean cold = coldStart < 0 ? null : Boolean.valueOf(coldStart != 0);
            String device = deviceClass == null || deviceClass.length() == 0 ? null : deviceClass;

            boolean ok = RoUnityTelemetry.INSTANCE.install(
                    endpoint,
                    platform,
                    appVersion,
                    cold,
                    device,
                    versions,
                    null);
            if (!ok) {
                lastError = "telemetryInstall rejected by native facade";
            }
            return ok;
        } catch (Throwable t) {
            lastError = "telemetryInstall failed: " + t.getClass().getName() + ": " + t.getMessage();
            return false;
        }
    }

    /**
     * 卸下遥测（幂等）。
     */
    public static void telemetryUninstall() {
        try {
            RoUnityTelemetry.INSTANCE.uninstall();
        } catch (Throwable t) {
            lastError = "telemetryUninstall failed: " + t.getClass().getName() + ": " + t.getMessage();
        }
    }

    /**
     * 遥测是否已装上。
     *
     * @return 已装上返回 true
     */
    public static boolean telemetryInstalled() {
        try {
            return RoUnityTelemetry.INSTANCE.isInstalled();
        } catch (Throwable t) {
            lastError = "telemetryInstalled failed: " + t.getClass().getName() + ": " + t.getMessage();
            return false;
        }
    }

    /**
     * 发会话声明（ro.session.start）。
     *
     * @return 是否真的产出了会话声明
     */
    public static boolean telemetrySessionStart() {
        try {
            return RoUnityTelemetry.INSTANCE.sessionStart();
        } catch (Throwable t) {
            lastError = "telemetrySessionStart failed: " + t.getClass().getName() + ": " + t.getMessage();
            return false;
        }
    }

    /**
     * 上报 init 开始（ro.sdk.init.begin）。
     *
     * @param sdkId            SDK 编号
     * @param trigger          触发源
     * @param priority         调度优先级
     * @param requiresConsent  是否声明了 requires: [consent]
     */
    public static void telemetrySdkInitBegin(
            int sdkId,
            int trigger,
            int priority,
            boolean requiresConsent) {
        try {
            RoUnityTelemetry.INSTANCE.sdkInitBegin(sdkId, trigger, priority, requiresConsent);
        } catch (Throwable t) {
            lastError = "telemetrySdkInitBegin failed: " + t.getClass().getName() + ": " + t.getMessage();
        }
    }

    /**
     * 上报 init 结束（ro.sdk.init.end）。
     *
     * @param sdkId        SDK 编号
     * @param durationMs   耗时（毫秒）
     * @param result       ok / timeout / exception / native_crash
     * @param resultDetail 细节；空串 = 不带
     */
    public static void telemetrySdkInitEnd(
            int sdkId,
            int durationMs,
            String result,
            String resultDetail) {
        try {
            RoUnityTelemetry.INSTANCE.sdkInitEnd(
                    sdkId,
                    durationMs,
                    result == null ? "" : result,
                    resultDetail == null || resultDetail.length() == 0 ? null : resultDetail);
        } catch (Throwable t) {
            lastError = "telemetrySdkInitEnd failed: " + t.getClass().getName() + ": " + t.getMessage();
        }
    }

    /**
     * 上报 init 被跳过（ro.sdk.init.skipped）。
     *
     * @param sdkId         SDK 编号
     * @param reason        原因码
     * @param consentState  当时的同意状态（Core 侧三值：0=unknown 1=granted 2=denied）
     * @param businessState 同意**业务态**（granted / denied / revoked / unknown）；
     *                      给它时优先于由 consentState 派生的名字
     *                      （Core 的三值测不出「撤回」，那是宿主的账；遥测侧必须区分）；
     *                      空串或 null = 未提供 → 退回派生的名字（向后兼容）
     */
    public static void telemetrySdkInitSkipped(
            int sdkId,
            int reason,
            int consentState,
            String businessState) {
        try {
            RoUnityTelemetry.INSTANCE.sdkInitSkipped(
                    sdkId,
                    reason,
                    Integer.valueOf(consentState),
                    businessState == null || businessState.length() == 0 ? null : businessState);
        } catch (Throwable t) {
            lastError = "telemetrySdkInitSkipped failed: " + t.getClass().getName() + ": " + t.getMessage();
        }
    }

    /**
     * 上报同意状态变化（ro.consent.state）。
     *
     * @param state         同意状态（Core 侧三值：0=unknown 1=granted 2=denied）
     * @param source        同意来源
     * @param reason        原因；空串 = 不带
     * @param businessState 同意**业务态**（granted / denied / revoked / unknown）；
     *                      给它时优先于由 state 派生的名字
     *                      （Core 的三值测不出「撤回」，那是宿主的账；遥测侧必须区分）；
     *                      空串或 null = 未提供 → 退回派生的名字（向后兼容）
     */
    public static void telemetryConsentState(
            int state,
            int source,
            String reason,
            String businessState) {
        try {
            RoUnityTelemetry.INSTANCE.consentState(
                    state,
                    source,
                    reason == null || reason.length() == 0 ? null : reason,
                    businessState == null || businessState.length() == 0 ? null : businessState);
        } catch (Throwable t) {
            lastError = "telemetryConsentState failed: " + t.getClass().getName() + ": " + t.getMessage();
        }
    }

    /**
     * 上报预算超限（ro.budget.exceeded）。
     *
     * @param budgetKind 预算种类
     * @param actual     实际值
     * @param limit      上限值
     * @param sdkId      相关 SDK；-1 = 没有
     */
    public static void telemetryBudgetExceeded(
            String budgetKind,
            int actual,
            int limit,
            int sdkId) {
        try {
            RoUnityTelemetry.INSTANCE.budgetExceeded(
                    budgetKind == null ? "" : budgetKind,
                    actual,
                    limit,
                    sdkId < 0 ? null : Integer.valueOf(sdkId));
        } catch (Throwable t) {
            lastError = "telemetryBudgetExceeded failed: " + t.getClass().getName() + ": " + t.getMessage();
        }
    }

    /**
     * 发会话结束（ro.session.end）。
     *
     * <p>聚合字段的口径见遥测规范 §3.2.3；{@code partial} 由原生侧的遥测子系统
     * 自己判（它只能在试发之后才判得出来）。
     *
     * @param totalInitMs   Σ 全部 init.end.duration_ms
     * @param sdkCount      result = ok 的个数
     * @param deferredCount 从未被调度的 SDK 个数
     * @return 是否真的产出了会话结束事件
     */
    public static boolean telemetrySessionEnd(int totalInitMs, int sdkCount, int deferredCount) {
        try {
            return RoUnityTelemetry.INSTANCE.sessionEnd(totalInitMs, sdkCount, deferredCount);
        } catch (Throwable t) {
            lastError = "telemetrySessionEnd failed: " + t.getClass().getName() + ": " + t.getMessage();
            return false;
        }
    }

    /**
     * 冲一次遥测队列（不强制）。
     */
    public static void telemetryFlush() {
        try {
            RoUnityTelemetry.INSTANCE.flush();
        } catch (Throwable t) {
            lastError = "telemetryFlush failed: " + t.getClass().getName() + ": " + t.getMessage();
        }
    }
}
