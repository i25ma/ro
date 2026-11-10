# AAR 消费探针（Android）

## 它是什么

一个**最小 Android App 工程**，它的唯一依赖是端上 Core 的 AAR
（`app/libs/ro-core-android.aar`，由门禁在跑之前拷进来）。

## 为什么需要它

「AAR 的结构看起来对」**不等于**「AGP 能吃下它」。

真吃过亏的形态：manifest 少了 `package` 属性 → AGP 报
`Namespace not specified`；`aar-metadata.properties` 写了
`minAgpVersion=8.0.0` → Unity 2021（AGP 7.x）的客户**根本装不上**；
classes.jar 里混进了 kotlin-stdlib → 客户自己用 Kotlin 时 AGP 报
`Duplicate class kotlin.jvm.internal.Intrinsics` → **客户构建直接失败**。

这三个失败形态**没有一个**能被「检查 zip 里的条目」看出来 ——
它们只有在**真的被 AGP 消费**时才现形。

## 它怎么跑

`scripts/check-android-artifact.sh` 负责：把本工程拷到临时目录 →
把产出的 AAR 与它的 Maven 布局包拷进 `app/libs/` → 跑 `:app:assembleDebug`
（**真编译 + 真 dex**）。

- 本机没有 Android SDK → 这一步 **SKIP**（并说清楚缺了什么），不判红。
- 有 SDK 但构建失败 → **判红**。

## kotlin-stdlib 的版本**不写死**

端上 AAR **故意不含** kotlin-stdlib —— AAR 里的 jar 会被原样塞进客户 App 的
classpath，客户工程自己带 Kotlin 时就会 `Duplicate class` → 客户构建直接失败。
所以 stdlib 走 **POM 的依赖声明**，而客户（Unity 工程没有依赖解析）要自己放一份。

探针因此显式声明 stdlib，**版本从 Maven 布局包里的那份 POM 读**
（`app/build.gradle.kts` 在配置阶段解 zip、解析 POM）。
写死版本号的后果是**静默**的：Kotlin 一升级，探针测的就是
「POM 说 2.3.0、探针仍拉 2.2.10」这种客户根本不会有的组合，而门禁照样绿。
读不到 POM / POM 里没有 stdlib 依赖 → 探针**当场构建失败**，不许退回默认值。

`tools/check_android_artifacts.py` 的 **A14** 断言守住这件事：
探针里一旦出现写死的 `kotlin-stdlib:<版本>` 字面量就判红
（变异 **M13** 证明这条断言真的会红）。

## 探针里那点代码是干什么的

`ProbeActivity` **真的调一次** `RoCore.onEventInto` ——
不是为了测功能，而是为了让 R8 保留「可达的那部分 class」。
一个什么都不调的空壳 App 里，R8 会把整个 AAR 裁掉，
于是「产物能不能被消费」这件事就测不出来（连 dex 都不会生成）。

它调的类**正是 Unity Android 桥接真正用到的那一组**
（见 `core/bindings/unity/Plugins/Android/RoUnityBridge.java` 的 import 列表）：
`RoCore` / `RoPlan` / `RoState` / `RoSdkEntry` / `RoActionBuffer` /
`host.PlanLoader` / `host.RoUnityTelemetry`。

## ⚠️ 它**不是** Unity 编译器

Unity 的 Android 构建另有其事（`Assets/Plugins/Android/` + 自己的 Gradle 模板）。
这个探针证明的是「**AAR 是合法的、AGP 能消费、字节能被 dex**」，
不是「Unity 工程能跑起来」。后者要真机。
