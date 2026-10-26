package com.ro.stub.template

/**
 * ⚠️ **模板用的假 SDK** —— 只在 `sdkStub` source set 里，**不进产物**。
 *
 * 真实接入时：删掉整个 `src/stub/` 目录，并把
 * `compileOnly(files(sdkStub.output))` 换成真实 SDK 坐标。
 *
 * 这里故意做得极简：真实 SDK 的方法签名以官方文档为准。
 */
object ExampleSdk {

    /** 已发生的调用序列（模板自测用）。 */
    val calls: MutableList<String> = java.util.Collections.synchronizedList(mutableListOf<String>())

    /** 下一次调用要抛出的异常（模板自测用）。 */
    @Volatile
    var failure: Throwable? = null

    /** TODO(适配器作者)：换成你 SDK 的真实初始化入口名。 */
    fun initialize(context: Any?, apiKey: String) {
        calls += "initialize"
        failure?.let { throw it }
    }

    /** 测试用：清空状态。 */
    fun reset() {
        calls.clear()
        failure = null
    }
}
