package com.example.game.auth

import com.ro.core.RoLoginState
import com.ro.core.RoOrchestrator

/**
 * 合规样本：登录态来源抽象。
 *
 * 客户自有账号系统 / PlayFab / Firebase Auth / 客服代登录，
 * 统统调这一个入口——RO 只消费"登录了没有"，**不持有任何用户标识**。
 */
class LoginStateBridge {

    fun onLoginSucceeded() {
        RoOrchestrator.instance.onLoginChanged(RoLoginState.LOGGED_IN)
    }

    fun onLoginRevoked() {
        // 登出也必须上报：requires:[login] 的 SDK 要随之被撤销
        RoOrchestrator.instance.onLoginChanged(RoLoginState.LOGGED_OUT)
    }
}
