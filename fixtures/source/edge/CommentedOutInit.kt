package com.example.game.legacy

import com.appsflyer.AppsFlyerLib

/**
 * 边界样本：init 调用被注释掉了（迁移到 RO 的过渡期常见）。
 *
 * 期望：**clean** —— 注释不是代码，不应产生 finding。
 *
 * 理由：误报会摧毁工具可信度。RO 的销售主张是「敢采购」，
 * 一个把注释当违规的工具不可能被放进客户的 CI 门禁。
 *
 * 顺带覆盖第二个负样本：文件里有锚点的 import，但**没有调用**。
 */
class CommentedOutBootstrap {

    fun setup() {
        // AppsFlyerLib.getInstance().init(settings, listener)
        /* AppsFlyerLib.getInstance().init(settings, listener) */
    }
}
