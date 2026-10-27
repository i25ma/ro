package com.ro.core.crash;

/**
 * **RO native 崩溃处理的 JNI 门面**（Android 侧）。
 *
 * 对应的 native 库：`core/android-native/`（NDK 构建，产出 `libro_crash.so`）。
 *
 * ## 宿主接入的完整顺序
 * --------------------
 * ```java
 * // ① 启动最早期（任何 SDK init 之前）：装信号处理器
 * RoCrashNative.install(context.getFilesDir() + "/ro_crash_scene.txt");
 *
 * // ② 加载完各 SDK 的 .so 之后：刷新模块表
 * //    （否则 dlopen 出来的 .so 里的地址会被标成 unknown）
 * RoCrashNative.refreshModules();
 *
 * // ③ 每次 init 某个 SDK 之前：告诉 native 层「现在用的是哪个 SDK」
 * RoCrashNative.setCurrentSdkId(sdkId);
 * initSdk(sdkId);
 *
 * // ④ 下次启动（仍在任何 SDK init 之前）：把上次的崩溃回放进熔断器
 * //    ⚠️ 必须 **早于** breaker.onLaunch()，否则禁用会晚一个启动周期
 * RoCrashRecord crash = RoCrashNative.consumeScene();
 * if (crash != null) {
 *     breaker.recordCrash(RoCrashSignals.nativeCrash(crash.sdkId, crash.stack));
 * }
 * LaunchState launch = breaker.onLaunch();
 * ```
 *
 * ## ⚠️ 原始堆栈的边界
 * ------------------
 * * {@link RoCrashRecord#stack} 是 **模块相对** 的（跨 ASLR 稳定），RO 只取它的 **摘要**；
 * * {@link RoCrashRecord#scene} 含 **原始回溯地址**，它 **绝不进遥测、绝不上传**，
 *   只留在设备本机供客户离线符号化（遥测规范 §7.2）。
 *
 * @see com.ro.core.govern.CrashSignal
 * @see com.ro.core.govern.CrashCircuitBreaker
 */
public final class RoCrashNative {

    /** native 库名。 */
    public static final String LIBRARY_NAME = "ro_crash";

    /** 加载失败时的原因（{@code null} = 加载成功）。 */
    private static final String LOAD_ERROR;

    static {
        String error = null;
        try {
            System.loadLibrary(LIBRARY_NAME);
        } catch (UnsatisfiedLinkError e) {
            error = "加载 " + LIBRARY_NAME + " 失败：" + e.getMessage();
        }
        LOAD_ERROR = error;
    }

    private RoCrashNative() {
    }

    /**
     * native 库是否可用。
     *
     * @return 可用返回 {@code true}。
     */
    public static boolean isAvailable() {
        return LOAD_ERROR == null;
    }

    /**
     * 加载失败的原因。
     *
     * @return 可用时返回 {@code null}；否则返回人类可读的描述。
     */
    public static String loadError() {
        return LOAD_ERROR;
    }

    /**
     * 安装崩溃信号处理器。
     *
     * @param scenePath 崩溃现场文件路径（**绝对路径**，通常在 app 私有目录）。
     * @return 0 = 成功；非 0 = 失败（原因见 {@link #lastError()}）。
     */
    public static native int install(String scenePath);

    /**
     * 重新快照已加载模块。
     *
     * 加载完 SDK 的 .so 之后必须调一次，否则落在那些 .so 里的地址会被标成 unknown。
     *
     * @return 0 = 成功；非 0 = 失败。
     */
    public static native int refreshModules();

    /**
     * 设置「当前正在使用的 SDK」。
     *
     * @param sdkId SDK 编号；{@code -1} = 未知。
     */
    public static native void setCurrentSdkId(int sdkId);

    /**
     * 消费崩溃现场。
     *
     * 读出稳定栈区，并把现场文件改名成 {@code <scenePath>.consumed}
     * （**不是删除** —— 原始回溯地址必须留在设备上供客户离线符号化）。
     *
     * @return 没有崩溃现场时返回 {@code null}；否则返回一条崩溃记录。
     */
    public static native RoCrashRecord consumeScene();

    /**
     * 最近一次 native 侧失败的描述。
     *
     * @return 永远非 {@code null}（没有错误时是空串）。
     */
    public static native String lastError();

    /**
     * native 库的版本号。
     *
     * @return 版本串（如 {@code "1.0.0"}）。
     */
    public static native String version();
}
