package com.ro.adapter.template

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoPlatform
import com.ro.stub.template.ExampleSdk

/**
 * 适配器骨架（模板）。
 *
 * 复制本目录 → 改名 → 填下面 4 处 TODO 即可。
 * 完整清单见 `adapters/adapter-sdk/README.md`。
 *
 * ## 不可越界的 5 条（spec §5.1）
 *
 * 1. **不得自行判断同意状态**——「要不要初始化」由 RO Core 的门闩决定；
 * 2. **不得在 init 之外触发网络请求**；
 * 3. **不得读取系统时钟做业务判断**；
 * 4. **不得持有跨会话的可变状态**（熔断计数属于宿主）；
 * 5. **不得调用别的 SDK**——顺序由 `dependsOn` 表达，由 RO Core 决定。
 *
 * 另外：异常要能 **穿出** 适配器（宿主据此隔离），但要包装成
 * [RoAdapterException] 并保留原始异常作为 `cause`。
 */
class TemplateAdapter(
    /**
     * TODO(适配器作者)：SDK 需要的密钥 / appId 之类，从这里构造期注入。
     *
     * `RoAdapter` 接口 **没有配置参数**（spec §3.1），
     * 所以配置只能走构造期注入——由宿主或构建期注册表传进来。
     */
    private val apiKey: String = API_KEY_PLACEHOLDER,
) : RoAdapter, RoAdapterDeclaration {

    // TODO 1：改成 spec/sdk-enum.json 里分配给你的 sdk_id。
    override val sdkId: Int = SDK_ID_PLACEHOLDER

    // TODO 2：按该 SDK 的 **真实** 约束声明。
    //   - 填 true  → 宿主保证在主线程调用你；
    //   - 填 false → 宿主可以把你放到工作线程（更适合冷启动优化）。
    //   不确定时填 false，并在 README 里写明理由 + 真机验证结论。
    override val requiresMainThread: Boolean = false

    // TODO 3：改成 spec/adapter-enum.json 里分配给你的 adapter_id（只增不改）。
    override val adapterId: Int = ADAPTER_ID_PLACEHOLDER

    // TODO 4：artifact 名，必须是 `ro-adapter-<sdk>-<platform>`。
    override val artifactName: String = "ro-adapter-template-android"

    override val platform: RoPlatform = RoPlatform.ANDROID

    // TODO 5：改成 spec/sdk-enum.json 里你的 SDK `id`。
    override val sdkKey: String = "template"

    // TODO 6：改成 spec/sdk-enum.json 里你 SDK 在本平台的 init_anchor。
    override val entryPointSymbol: String = "ExampleSdk"
    override val entryPointSignature: String = "initialize(Any?, String)"

    /**
     * 执行初始化。
     *
     * TODO 7：**只** 调用 SDK 的初始化入口。就这一件事。
     *   - ❌ 不要自己判断同意状态；
     *   - ❌ 不要读系统时钟；
     *   - ❌ 不要调用别的 SDK；
     *   - ❌ 不要在 init 之外发请求；
     *   - ✅ 失败时抛 [RoAdapterException]，把原始异常放进 `cause`。
     *
     * @param context 宿主上下文；真机上 `appContext` 就是 `android.content.Context`。
     * @param timeoutMs 超时预算，**由宿主据此中断**；你不要读时钟。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        val appContext = context.appContext
            ?: throw RoAdapterException("适配器初始化需要宿主提供 appContext")

        try {
            // TODO 8：换成你 SDK 的真实初始化调用。
            ExampleSdk.initialize(appContext, apiKey)
        } catch (t: Throwable) {
            throw RoAdapterException("适配器初始化失败（adapter_id=$adapterId）", t)
        }
    }

    companion object {
        // TODO：把占位值换成真实编号。
        const val SDK_ID_PLACEHOLDER: Int = -1
        const val ADAPTER_ID_PLACEHOLDER: Int = -1
        const val API_KEY_PLACEHOLDER: String = "RO_ADAPTER_PLACEHOLDER_API_KEY"
    }
}
