package com.example.game

import android.app.Application
import com.ro.core.RoOrchestrator

/**
 * 合规样本：宿主 Application 只做一件事——把 plan.bin 交给编排器装一次。
 *
 * 这里**没有任何第三方 SDK 的 init 调用**：
 *  - 何时初始化由 plan.bin（构建期由 ro-cli build 从 orchestrator.yaml 编译）决定；
 *  - 耗时进遥测、崩溃被 Health Guard 隔离、executed_mask 保证只初始化一次；
 *  - 门闩因此不会被绕过。
 */
class GameApplication : Application() {

    override fun onCreate() {
        super.onCreate()

        // plan.bin 随 assets 打包；YAML 永不进包
        val planBytes = assets.open("plan.bin").use { it.readBytes() }
        RoOrchestrator.instance.install(
            context = this,
            planBytes = planBytes
        )
    }
}
