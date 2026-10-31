# `tools/` —— 静态检查

> 两个脚本，**只需要 Python 3**（不需要 Unity、不需要 licence）。
> 它们是本包在 CI 上 **最先** 能跑起来的那道门。

---

## 1. `check_unity_conformance.py` —— 静态一致性检查

```bash
cd core/bindings/unity
python tools/check_unity_conformance.py --verbose
```

退出码：`0` = 全部通过；`1` = 有违规；`2` = 用法 / IO 错误。

### 为什么需要它

Unity 的原生桥接有几类错误 **编译期完全发现不了**，只会在真机上炸：

| 缺陷 | 真机症状 |
|---|---|
| `DllImport(EntryPoint=...)` 与 `.mm` 的 `extern "C"` 对不上 | `EntryPointNotFoundException`，**游戏启动路径上** |
| `CallStatic("...")` 与 `.java` 的方法对不上 | `AndroidJavaException: method not found` |
| 托管异常从 JNI / P/Invoke 边界逃出去 | **直接杀进程**（Android 会杀，iOS 会崩） |
| 工作线程里调用 `UnityEngine.*` | 「只能在主线程调用」→ 随机崩溃 |
| 漏掉 `[RuntimeInitializeOnLoadMethod]` | **不报错**，只是 RO 静默失效 |

最后一条最危险：游戏照常跑，只是 RO 根本没挂上。

### 检查项

| ID | 检查什么 |
|---|---|
| **C1** | C# 名字表 ↔ Java 方法名（**含参数个数**） |
| **C2** | C# 名字表 ↔ `.mm` 的 `extern "C"` 符号 ↔ `DllImport` 的 `EntryPoint` |
| **C3** | iOS 原生桥 **不依赖 Swift 薄壳**：`Plugins/iOS/` 下无 `.swift`、`.mm` 无 `NSClassFromString` / `@protocol RoUnityBridgeShim`、且 `#include "ro_core.h"` |
| **C4** | `CallStatic` 的方法名 ↔ Java 方法，且 **实参数一致** |
| **C5** | `[RuntimeInitializeOnLoadMethod]` 的方法必须是 `static`，且至少有一个 `AfterSceneLoad` |
| **C6** | `Runtime/Core/**` 不得引用 `UnityEngine`（纯程序集的机器可判定约束） |
| **C7** | 工作线程体（`new Thread` / `Task.Run` / `QueueUserWorkItem`）不得调用 `UnityEngine.*` |
| **C8** | 原生边界：每个 `try` 必有 `catch`，且不得 `throw;` 重抛 |
| **C9** | 不得有 TODO / FIXME / `NotImplementedException` / 空方法体 |
| **C10** | `.asmdef` 合法、引用可解析、Core 程序集必须 `noEngineReferences: true` |
| **C11** | `package.json` 合法 |
| **C12** | 每个 `.cs` 都被某个 `.asmdef` 覆盖，且都有文件头注释 |
| **C13** | C# 源码的括号配平（配平不过 = 编译不过） |
| **C14** | Unity 的 C# 侧**不得**使用规范事件的「探测方法名」—— 否则成熟度门禁会把 Unity 误判成规范格式事件的产出方 |
| **C15** | 每个 `IRoTelemetryForwarder` 实现都实现了接口的**全部**方法（方法名 + 参数个数都要一致） |
| **C16** | 遥测转发实现里**不得**有后台线程 / 定时器（发送归原生侧，Unity 侧要「关闭时零成本」） |
| **C17** | CI 测试工程必须在**包目录之外**，且用 `file:` 正确引用本包（否则 Unity 把 `file:` 包挂进工程 → 自引用递归） |
| **C18** | Unity CI 的 workflow 必须在 `.github/workflows/` 下（且旧位置不得留副本），且 **licence 串行三道闸**齐全 |
| **C19** | 每个 Unity licence 作业必须「拉镜像前先腾磁盘」+「失败时打印 daemon 日志」 |
| **C20** | Unity CI 的 workflow 必须给 `checks: write`（否则 GameCI 建 check run 会 403 → **测试过了作业却红**） |
| **C21** | licence 必须先被解码成 `.ulf` **原文**并校验；Unity action 不得再从 secret 直取（base64 会让 Unity 报「root level is invalid」） |
| **C22** | `GITHUB_ENV` 的 heredoc 结束分隔符必须**独占一行**；licence 最后一行也要被遮蔽 |
| **C23** | 版本矩阵必须**覆盖 `package.json` 声明的最低支持版本**，且两个 licence 作业的版本表**逐项一致** |

> **C23 为什么要有**（2026-10-31 把矩阵放开成三个版本时想到的）：
> `package.json` 的 `"unity": "2021.3"` 是一句**对外的承诺** ——
> 「本包支持 Unity 2021.3 及以上」。矩阵里跑哪些版本，决定这句话**是不是真的**。
> 而它必须**逐作业**判定：判**并集**的话，「删掉某一个作业的最低版本」照样能过。

> **C3 为什么改了**：旧版 C3 比的是「`.mm` 的 `@protocol` 选择器 ↔ Swift 薄壳的
> `@objc(...)` 选择器」。Swift 薄壳（`RoUnityBridgeSwift.swift`）**已被删除**——
> 改由 Swift 包本身的 C ABI（`ro_core_*`）承担（见 [`spec/c-abi.md`](../../../../spec/c-abi.md)）。
> 新的 C3 守的是 **新的硬约束**：iOS 插件目录里 **不得再有 `.swift`**，
> `.mm` **必须** 包含 `ro_core.h`。
>
> C ABI 那一侧的 **四方对账**（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ `.mm` 转发映射）
> 由 **另一道** 门禁负责：`bash scripts/check-c-abi.sh`。

---

## 2. `selftest_conformance.py` —— 检查器自检

```bash
cd core/bindings/unity
python tools/selftest_conformance.py --verbose
```

**一个永远通过的检查器比没有检查器更危险**——它给人「已经验过了」的错觉。

所以这个脚本对 **每个检查项故意注入一个缺陷**（在临时目录里跑，**不动真实文件**），
再断言检查器 **确实报出来**：

```
CAUGHT	C1	Plugins/Android/RoUnityBridge.java
CAUGHT	C2	Runtime/Interop/RoNativeBridge.iOS.cs
...
SELFTEST	cases=39	caught=39	missed=0
```

> 这个自检 **已经抓到过真问题**：C4 的初版正则只认字符串字面量，
> 而 C# 侧用的是名字表里的 **常量** —— 于是 C4 一直在 **空转**。
> 自检把它揪了出来。
>
> ⚠️ **自检里的变异也会过期**：矩阵变成三个版本之后，原来那条「矩阵被清空」
> 的变异（只删得掉一行）就**逃过了** —— 因为矩阵还剩两个版本。
> 「变异没红」的第一反应必须是**怀疑变异本身**，不是怀疑守卫。

---

## 3. 约束

- 仅使用 Python 3 标准库（与 `ro/scripts/lib/*` 一致）；
- 不写文件、不改文件（自检只动临时目录，退出时删掉）；
- Windows / Linux / macOS 行为一致。
