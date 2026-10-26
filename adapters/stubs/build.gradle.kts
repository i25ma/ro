plugins {
    kotlin("jvm")
}

description = "第三方 SDK 的编译期替身（stub）——不进任何发布产物"

dependencies {
    // 只有 Kotlin stdlib。
}

// 这个模块 **不会** 被任何适配器以 implementation/api 方式依赖：
// 适配器一律用 compileOnly(project(":stubs")) 引用它，
// 因此替身类不会进入适配器产物、也不会传递给下游工程。
// 真实接入时，删掉本模块，把 compileOnly 换成真实 SDK 坐标即可。
