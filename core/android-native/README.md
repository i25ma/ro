# RO · native 崩溃处理库（`core/android-native/`）

本目录是 RO 崩溃熔断器（主计划 **T4.4**）在 **native 侧** 的实现：
捕获 `SIGSEGV` / `SIGABRT` / `SIGBUS` / `SIGFPE` / `SIGILL`，
把崩溃现场 **当场** 写进设备本机的一个文件，
供下次启动回放进熔断器（→ 「下次启动禁用该 SDK」）。

> 契约以 [`spec/crash-handler.md`](../../spec/crash-handler.md) 为准。
> 本 README 是 **接入指南**，不重复合同条款。

---

## 一、它解决什么

崩溃熔断器要回答两个问题：

| 问题 | 由谁回答 | 怎么回答 |
|---|---|---|
| 「上次是不是崩了？崩的是哪个 SDK？」 | RO 崩溃熔断器 | 现场文件里有 `sdk_id` 行 |
| 「崩在哪？」 | 遥测（**只有摘要**） | `stack_digest` = SHA-256(稳定栈区) |

两个约束决定了实现：

1. **必须当场落盘。** native 崩溃时进程直接死，
   「等进程正常退出再记一笔」是不存在的选项 —— 记账必须发生在 **那一瞬间**。
2. **摘要必须跨 ASLR 稳定。** Android 永远开着 ASLR，
   同一个 .so 每次运行的加载基址都不一样。
   所以现场里 **不能** 写绝对地址，只能写 **「模块名 + 相对偏移」**。

---

## 二、目录

```
core/android-native/
├── include/
│   ├── ro_crash_scene.h      纯 C 核心：场景格式 / 摘要 / 栈区切分
│   ├── ro_crash_io.h         文件读写：原子写 / 读 / 改名
│   ├── ro_crash_modules.h    已加载模块的基址快照
│   └── ro_crash_signal.h     信号处理器的公开接口
├── src/
│   ├── ro_crash_scene.c      纯 C 核心（无 I/O、无分配）★ 可在开发机跑单测
│   ├── ro_crash_io.c         文件读写（POSIX / Win32 双分支）
│   ├── ro_crash_signal.c     POSIX 信号处理器 ★ 只能由 CI 的 gcc 验证
│   ├── ro_crash_modules.c    dl_iterate_phdr 模块枚举 ★ 同上
│   └── ro_crash_jni.cpp      JNI 桥 ★ 可用 JDK 的 jni.h 编译验证
├── java/com/ro/core/crash/
│   ├── RoCrashNative.java    JNI 门面
│   └── RoCrashRecord.java    一次崩溃的记录
├── tests/
│   ├── ro_crash_scene_test.c 纯 C 核心单测 ★ Windows(MSVC) / Linux(gcc) 都能跑
│   ├── ro_crash_signal_test.c POSIX 信号处理器集成测试 ★ 只能 CI 跑
│   └── digest_vectors.txt    摘要冻结向量的说明（真源在 golden/crash/）
├── tools/check_crash_native.py  门禁：Java ↔ JNI 对账 / async-signal-safe 静态检查
└── CMakeLists.txt            Android NDK 构建
```

---

## 三、宿主接入

### 3.1 引入 native 库

把本目录放进宿主工程（如 `app/src/main/cpp/`），
在 `build.gradle.kts` 里按 [CMakeLists.txt](CMakeLists.txt) 顶部的注释配置 `externalNativeBuild`。

⚠️ 两个不可省略的编译参数：

| 参数 | 为什么 |
|---|---|
| `-fno-omit-frame-pointer` | 崩溃回溯靠帧指针走链；缺了它，回溯只剩崩溃点那一帧 |
| `-DANDROID_STL=none` | 本库不链接 STL；带上会平白多几百 KB 包体 |

### 3.2 Java 侧接线

```java
import com.ro.core.crash.RoCrashNative;
import com.ro.core.crash.RoCrashRecord;
import com.ro.core.govern.CrashCircuitBreaker;
import com.ro.core.govern.CrashSignals;
import com.ro.core.govern.RoCrashSignals;

// ① 启动最早期（任何 SDK init 之前）：装信号处理器
RoCrashNative.install(context.getFilesDir() + "/ro_crash_scene.txt");

// ② 加载完各 SDK 的 .so 之后：刷新模块表
//    （否则 dlopen 出来的 .so 里的地址会被标成 unknown）
RoCrashNative.refreshModules();

// ③ 每次 init 某个 SDK 之前：告诉 native 层「现在用的是哪个 SDK」
RoCrashNative.setCurrentSdkId(sdkId);
initSdk(sdkId);

// ④ 下次启动（仍在任何 SDK init 之前）：把上次的崩溃回放进熔断器
//    ⚠️ 必须 **早于** breaker.onLaunch()
RoCrashRecord crash = RoCrashNative.consumeScene();
if (crash != null) {
    breaker.recordCrash(RoCrashSignals.nativeCrash(crash.sdkId, crash.stack));
}
LaunchState launch = breaker.onLaunch();
```

### 3.3 ⚠️ 顺序为什么重要

`CrashCircuitBreaker` 的两个动作有先后依赖：

| 顺序 | 结果 |
|---|---|
| **先** `consumeScene()` → `recordCrash()`，**后** `onLaunch()` | ✅ 本次启动就禁用该 SDK（这正是 T4.4 要的） |
| 先 `onLaunch()`，后 `recordCrash()` | ❌ 禁用 **晚一个启动周期** —— 闪退会连着发生两次才被拦住 |

原因：`recordCrash` 写下的是「下次启动禁用」标记，
而 `onLaunch` 负责 **消费** 这个标记并在本轮生效。
标记写晚了，消费就晚了。

### 3.4 ⚠️ 模块表必须刷新

模块基址表是 **安装时** 快照的（信号处理器里不允许遍历动态链接器）。
`dlopen` 出来的 .so 不在表里 → 落在那些 .so 里的地址会被标成 `unknown`
→ 摘要退化（不同 .so 的 unknown 帧看起来一样）。

所以：**加载完 SDK 的 .so 之后必须调 `refreshModules()`。**

### 3.5 编译宿主自己的 .so

如果宿主希望崩溃回溯能穿过自己的 native 代码，
宿主自己的 .so 也要加 `-fno-omit-frame-pointer`（帧指针一旦缺失，回溯链就断了）。

---

## 四、原始堆栈的边界（**必读**）

| 数据 | 在哪 | 能不能进遥测 | 能不能出设备 |
|---|---|---|---|
| `stack`（稳定栈区：模块名 + 相对偏移） | 内存 | ❌ 只能取摘要 | ❌ |
| `digest`（SHA-256，64 个小写十六进制） | 内存 | ✅ 就是 `stack_digest` | ✅ |
| `scene`（完整现场：原始回溯 + 模块全路径） | **设备本机** | ❌ **绝对不能** | ❌ **绝不** |

**为什么要留一份原始回溯在设备上？**
遥测里只有摘要，摘要 **不能** 还原出崩溃点。
真出问题时，客户手上必须有一份能用自己的符号表离线符号化的原始回溯 ——
「不出问题就没人看，出问题却查不了」是最不能接受的结果。

所以本库 **读完不删，只改名**（`<scenePath>.consumed`）：
它不再被下次启动当成「待处理的崩溃」（所以不会重复记账），
但它 **仍然留在设备上**，等客户按自己的节奏拉走。

宿主可以把 `.consumed` 文件复制到客户自己的崩溃归档目录，
由客户决定什么时候、怎么交给自己的分析流程。
**RO 不会把它传走，RO 也没有上传它的代码路径。**

---

## 五、离线符号化（客户侧怎么做）

现场文件里记的是 **「模块名 + 相对偏移」**：

```
ro-crash-scene 1
time_ms 1753600000000
pid 12345
thread 12399
module 0 libfoo.so /data/app/~~AbCdEf==/com.example.app-xyz/lib/arm64/libfoo.so
ro-crash-stack 1
sdk_id 7
signal 11
code 1
fault libfoo.so+0x3c4560
frames 3
frame 0 libfoo.so+0x1234
frame 1 libfoo.so+0x5678
frame 2 unknown
```

符号化步骤（以 NDK 的 `llvm-symbolizer` 为例）：

```bash
# 1. 从宿主 App 里取出与崩溃 **同一版本** 的 .so
#    （版本必须一致 —— 偏移是相对某个具体构建的）
adb shell run-as com.example.app cat lib/arm64/libfoo.so > libfoo.so

# 2. 符号化
llvm-symbolizer --obj=libfoo.so 0x3c4560 0x1234 0x5678
```

⚠️ **必须用同一个构建的 .so**：偏移是相对某个具体二进制的，
拿错版本的 .so 符号化出来的行号是错的（而且不会报错）。

`unknown` 表示那个地址 **不在快照的模块表里** ——
通常是「模块表没刷新」或「崩溃在一个后来 dlopen 的库里」。

---

## 六、已验证到哪一步（诚实说明）

| 层 | 本机（Windows，NDK r26） | CI（ubuntu，gcc + NDK） | 真机 |
|---|---|---|---|
| 纯 C 核心（渲染 / 摘要 / 栈区切分 / 原子写 / 改名） | ✅ **MSVC 编译 + 45 条断言全绿** | ✅ 同一套单测 | — |
| 摘要与 Kotlin / Python 逐字节一致 | ✅ 冻结向量三方对齐 | ✅ | — |
| JNI 桥 | ✅ **用 JDK 的 `jni.h` 编译通过** | ✅ | — |
| Java 门面 | ✅ **`javac --release 8` 编译通过** | ✅ | — |
| POSIX 信号处理器 | ❌ 本机没有 POSIX 编译器 | ✅ gcc 编译 + 集成测试（fork → SIGSEGV → 现场落盘 → re-raise） | ❌ |
| `dl_iterate_phdr` 模块枚举 | ❌ 同上 | ✅ 同上 | ❌ |
| Android NDK 构建（`CMakeLists.txt`） | ✅ **真编出 `libro_crash.so`（aarch64）+ 18 个 JNI 导出符号核对通过** | ✅（CI 的 ubuntu 格会装 NDK） | — |
| 真机崩溃捕获与摘要正确性 | ❌ | ❌ | ❌ **未验证** |

> ⚠️ **POSIX 那一层只在 ubuntu 闭合**（2026-10-29 决定）。
> CI 的 `native-crash` 作业**只保留 ubuntu 一格**，macOS 那一格**已移除** ——
> 不是「懒得跑」，而是它**永远跑不出东西**：
> `core/android-native` 是 **Android 专用**产物（iOS 走 Swift 侧的
> `RoCoreC.xcframework`，**不经过这个目录**）；而 POSIX 那一层编的
> `ro_crash_signal.c` 在 `__aarch64__/__arm64__/__x86_64__` 下 `#include <ucontext.h>`，
> **macOS 只有 `<sys/ucontext.h>`**，且**结构体字段也不同**
> （macOS 是 `__darwin_mcontext64_t` 的 `__pc`/`__fp`，不是 Linux 的
> `uc_mcontext.pc` / `gregs[REG_RIP]`）→ 在 macOS 上编译会失败，
> 而门禁按「缺 POSIX 系统头文件 → 环境限制」把它归类成 **SKIP（不是红）** →
> 那一格**看起来绿，实际上这一层从来没跑过**。
> 这就是「假通过」：**格子在，层不在**；而 SKIP 的措辞还会把下一个人引去查环境。
> → **不要再把 macOS 加回来**，除非同时补 Darwin 分支（`__darwin_mcontext64_t`）
> **并且**有一台 macOS 能验证它。

**尚未闭合的三项**（按严重度）：

1. **真机从未验证过** —— 信号处理器能不能在真机的各种崩溃里都拿到正确的现场，
   只有真机能回答（崩在什么线程、在哪个信号、栈回溯能不能走对）。
2. **POSIX 那一层在本机从未跑过** —— 本机是 Windows，没有 POSIX C 编译器；
   这一层由 CI 的 **ubuntu** runner 用 gcc 闭合（**配远端后**才会真的跑）。
   （macOS 那一格已移除，见上。）
3. **iOS 侧没有对应实现** —— iOS 用的是 Mach exception，不是 POSIX 信号，
   本轮 **不动** iOS（属 Swift / Xcode 范畴）。
   iOS 端的崩溃记录仍由宿主用 `CrashSignal` 契约提供。

> ✅ **Android NDK 构建这一层已经闭合**（2026-10-29）。
> 此前 `CMakeLists.txt` **从没被任何 CMake 跑过** ——
> 于是它上面一个**编不过的函数式宏**（`target_compile_definitions` 里传
> `JNIEXPORT=__attribute__((visibility("default")))`，CMake 会把它拆成
> `-D) -DJNIEXPORT=__attribute__ -Ddefault -Dvisibility` → `#define ) 1`）
> 和一个**从未定义的常量**（`RO_CRASH_SIGNAL_ENOENT`，源码 / 头文件注释 / 单测
> 三处都在用）一直没人看见。两者都已修掉，并且现在有 **N-9 / N-10** 两道
> 机械守卫守着（变异验证过），CI 的 ubuntu 格也会装 NDK。

---

## 七、相关文件

| 文件 | 作用 |
|---|---|
| [`spec/crash-handler.md`](../../spec/crash-handler.md) | **合同**：场景文件格式、摘要算法、宿主义务 |
| [`spec/core-abi.md`](../../spec/core-abi.md) §5.6 | 熔断阈值与 native 崩溃的记账时机 |
| [`spec/telemetry-spec.md`](../../spec/telemetry-spec.md) §3 / §7.2 | `stack_digest` 字段与隐私边界 |
| `golden/crash/digest_vectors.txt` | 摘要的 **冻结向量**（C / Kotlin / Python 共用） |
| `scripts/check-crash-native.sh` | 门禁：Java ↔ JNI 对账 + 静态检查 + 编译跑单测 |
