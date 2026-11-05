# RO 适配器一致性套件（conformance）

> 对应规范：[`spec/adapter-interface.md`](../../spec/adapter-interface.md) §8。

---

## ⚠️ 先读这一段（不要误读结论）

**自动化只覆盖 C1 / C2 / C3 / C7。**

| # | 检查 | 本仓的实现方式 | 能证明什么 |
|---|---|---|---|
| **C1** | `sdkId` / `adapter_id` / artifact / 平台 / 初始化锚点 与规范一致 | **自动化**：与 `spec/sdk-enum.json`、`spec/adapter-enum.json` 交叉校验 | 编号与锚点 **不会** 错位 |
| **C2** | `requiresMainThread` 声明 | **自动化**（与评审基线比对）+ **人工复核** | 声明值 == 评审基线；**基线本身** 是否符合真机约束 **没有** 被证明 |
| **C3** | init 可抛异常 | **自动化**：让替身 SDK 抛异常 | 异常能 **穿出** 适配器，且 cause 链保留原始异常 |
| **C4** | init 不自行判断同意状态 | **静态扫描（近似）** + **人工评审** | 只覆盖 **文本级** 的明显写法 |
| **C5** | init 不读系统时钟做业务判断 | **静态扫描（近似）** + **人工评审** | 同上 |
| **C6** | init 内不调其它 SDK | **静态扫描（近似）** + **人工评审** | 同上 |
| **C7** | 重复 init 安全 | **自动化**：连续调用两次不崩 | 重复调用不会崩 |

> ## 🔴 结论必须原样写进客户交付物
>
> **C4 / C5 / C6 是语义约束，不是行为约束。**
> 任何自动化测试都 **无法完整证明** 它们成立——
> 反射、动态调用、字符串拼接出来的方法名都能骗过文本扫描
> （ADR-006：开源 CLI 里物理上不存在字节码解析器）。
>
> **通过 conformance ≠ 不存在门闩绕过。**
> 人工评审清单见 [`MANUAL-REVIEW.md`](MANUAL-REVIEW.md)。

---

## 1. 怎么跑

```bash
# 全部（构建 + 全部适配器单测 + conformance）
D:\workspace\learn\ai\.toolchain\gradle-8.14.3\bin\gradle.bat -p ro\adapters build

# 只跑 conformance
D:\workspace\learn\ai\.toolchain\gradle-8.14.3\bin\gradle.bat -p ro\adapters :conformance:roTest
```

`conformance:roTest` 会依次跑两个套件：

1. `runScannerTests()` —— 扫描器自身的测试（能抓违规、不误报）；
2. `runConformanceSuiteTests()` —— C1 / C2 / C3 / C7 + 注册表 + C4/C5/C6 扫描，并打印完整报告。

**测试框架**：无 JUnit、无 kotlin-test（本仓要求离线可构建），用纯 `main()` 运行器。

### 1.1 门禁

```bash
scripts/check-adapters-conformance.sh
```

⚠️ **别直接跑 `gradle` 就当过了** —— 退出码 0 **不等于**它跑了测试：

- 某个模块没声明 `mainClass` → 它的 `roTest` 被 `SKIPPED` → **一个用例都没跑**；
- 套件里的用例被删空 → `通过 0 / 失败 0` → 也是绿的。

门禁因此**从输出里把真实用例数算出来**，并**逐模块**断言 > 0；
同时核对「磁盘上的模块目录 ↔ `settings.gradle.kts` 的 `include` ↔ 注册表 ↔
注册表的 `when` 映射 ↔ `spec/adapter-enum.json` ↔ 本套件的被测清单」**六方一致**
—— 这六份清单各写各的，漂了没有任何单测会报错。

详见 [`adapters/README.md`](../README.md) §6.1。

---

## 2. 静态扫描器（C4 / C5 / C6）

源码：`conformance/src/main/kotlin/com/ro/conformance/SourceScanner.kt`

### 2.1 它怎么工作

1. **剥离注释与字符串字面量**（保留行号与列位置）。
   与 spec §5.2 的文本级语义一致：**注释里、字符串里的 init 调用不算调用**。
2. 逐行检查三条规则：

| 规则 | 判据 |
|---|---|
| **C4** | 出现 `consent` / `granted` / `denied` 相关标识符（按 camelCase 分段识别），且不在 **契约白名单** 里 → 违规；<br>若该行同时含条件分支（`if` / `when` / `while` / `&&` / `\|\|` / `?:`）→ **无条件违规**（白名单也不豁免） |
| **C5** | 出现 `System.currentTimeMillis` / `System.nanoTime` / `SystemClock` / `Date(` / `Instant.now` / `Calendar.getInstance` / `LocalDate.now` / `elapsedRealtime` / `uptimeMillis` → 违规 |
| **C6** | 出现 **其它 SDK** 的符号（简单名整词匹配） → 违规 |

### 2.2 契约白名单（唯一已记录豁免）

```
RoConsentHook
onConsentGranted
onConsentDenied
```

这些是 `adapter-api` 里 `RoConsentHook` 契约的符号，**允许**出现在适配器中
（实现 `override fun onConsentGranted()`、把钩子作为字段持有）。

**白名单不能随便加**：conformance 会自动检查每个白名单条目
**是否仍在 `adapter-api` 里有声明**——条目失效（契约被删、白名单没清）= conformance 失败。

### 2.3 扫描范围

| 目录 | 是否扫描 | 原因 |
|---|---|---|
| `adapters/ro-adapter-*/src/main/kotlin` | ✅ | 生产代码 |
| `adapter-sdk/src/main/kotlin` | ✅ | 模板也要守规矩 |
| `*/src/test/kotlin` | ❌ | 测试代码本来就要构造违规样本 |
| `stubs/` | ❌ | 第三方替身，不是适配器代码 |
| `adapter-api/` | ❌ | 契约定义本身 |
| `conformance/` | ❌ | 扫描器自身 |

### 2.4 已知局限（必须写进交付物）

| 局限 | 说明 |
|---|---|
| 文本级 | 反射、动态调用、拼接出来的方法名都能骗过它 |
| 字符串模板 | `"${foo()}"` 里的代码会被当作字符串内容一并剥掉，扫不到 |
| 同名符号 | 简单名匹配，无法区分同名符号来自哪个包 |
| 行级启发 | 「某行含分支关键字」是行级判断，可能误报/漏报 |
| 全函数扫描 | 扫的是整个生产源码，不只 `init()` 方法体（比规范更严格） |

---

## 3. 反面样本

`conformance/fixtures/violating/ViolatingAdapter.kt` —— **故意违规** 的样本：

- C4：`if (consentGranted)` 自己判断同意状态；
- C5：`System.currentTimeMillis()`；
- C6：调用了 `OneSignal`。

它 **不在任何 source set 里，不会被编译**，只作为 **文本** 喂给扫描器。
`SourceScannerTest` 断言扫描器 **能** 抓到这三条，
同时断言扫描器 **不会** 在 8 个真实适配器与模板上误报。

---

## 4. 目录

| 路径 | 内容 |
|---|---|
| `src/main/kotlin/com/ro/conformance/MiniJson.kt` | 极简 JSON 解析（读 `spec/*.json`） |
| `src/main/kotlin/com/ro/conformance/RoRepoLayout.kt` | 定位 `ro/` 根目录 |
| `src/main/kotlin/com/ro/conformance/SdkSymbolTable.kt` | SDK 符号表（C6 判据） |
| `src/main/kotlin/com/ro/conformance/SourceScanner.kt` | **静态扫描器**（C4/C5/C6） |
| `src/main/kotlin/com/ro/conformance/ConformanceSuite.kt` | C1/C2/C3/C7 + 注册表 + 扫描驱动 |
| `src/main/kotlin/com/ro/conformance/ConformanceRunner.kt` | 命令行入口 |
| `src/test/kotlin/.../SourceScannerTest.kt` | 扫描器自身的测试 |
| `src/test/kotlin/.../ConformanceSuiteTest.kt` | 一致性套件测试 |
| `src/test/kotlin/.../ConformanceAllTest.kt` | 总入口 |
| `fixtures/violating/` | 反面样本（不编译） |
| `MANUAL-REVIEW.md` | **人工评审清单** |
