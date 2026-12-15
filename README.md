# Runtime Orchestrator · `ro`（开源部分）

> 坐在你已有的第三方 SDK（AppsFlyer / AppLovin MAX / OneSignal / Firebase…）之上，
> **统一决定「每个 SDK 什么时候初始化、要不要等用户同意、崩了怎么办、占多少包体」**，
> 并把结果变成 CI 里能卡住发版的硬指标。

```
orchestrator.yaml ──[ro-cli build]──▶ plan.bin（版本化 + hash 绑定）
                                                │
                    ┌───────────────────────────┼───────────────────────────┐
                    ▼                           ▼                           ▼
            Android AAR                   iOS XCFramework              Unity UPM
             (Kotlin)                        (Swift)                (Kotlin + C#)
```

## 这个仓里有什么

| 目录 | 内容 |
|---|---|
| `spec/` | **规范**：YAML schema · plan.bin 字节布局 · 遥测规范 · adapter 接口 · **门闩语义** · SDK 枚举（公开层） |
| `crates/ro-cli` | **薄壳**：`init` `validate` `build` `diff` `apply` `bypass-scan` `perf-gate` `upload` `plan list` |
| `crates/ro-build` | **库**：YAML → IR → `plan.bin`（确定性；变体测试 V1–V8） |
| `crates/ro-scan` | **库**：源码扫描内核（`init` 与 `bypass-scan` 共用） |
| `core/kotlin` `core/swift` `core/typescript` | **端上 Core**：纯函数状态机，**同一份 golden vectors 驱动，输出逐字节一致** |
| `core/bindings/cocos/` | **Cocos Creator 3.x 的 JS 层绑定**（`@ro/cocos`）：一行接入 · H5 场景**零原生桥** · 零运行时依赖 |
| `adapters/` | 各 SDK adapter + `adapter-sdk`（第三方厂商套件）+ `conformance`（一致性测试） |
| `golden/build/` | **字节契约**向量（YAML → plan.bin） |
| `golden/core/` | **行为契约**向量（plan → 期望动作序列） |
| `golden/plan/` | **`plan.bin` 字节布局**的冻结向量（各端解码器必须逐条复现） |
| `fixtures/` `harness/` | 绕过检测语料 · perf 测量宿主（android / ios） |
| `docs/adr/` | 选型决策记录，每条附「复议条件」 |

### `spec/` 里有什么

| 文件 | 回答什么问题 |
|---|---|
| [`orchestrator.schema.json`](spec/orchestrator.schema.json) | YAML 的合法形状与默认值（`consent.onTimeout` 默认 `deny`） |
| [`core-abi.md`](spec/core-abi.md) | Core 的**唯一权威**：数据结构 · 调度算法（§5.1）· 宿主义务（§5.2） |
| [`c-abi.md`](spec/c-abi.md) | Swift Core 对外的 **C ABI 契约**（`ro_core_*`）：符号清单 · 缓冲约定 · 线程安全 · 版本协商 |
| [`crash-handler.md`](spec/crash-handler.md) | **native 崩溃信号处理器契约**：崩溃现场格式 · 摘要算法 · 宿主义务与顺序 · async-signal-safe 约束 |
| [`gate-semantics.md`](spec/gate-semantics.md) | 同意门闩的**可执行行为规范**：超时 / 未知 / 拒绝 / 撤销 × 默认策略 × 降级动作 |
| [`gate-whitelist.json`](spec/gate-whitelist.json) | 扫描器的**合规 init 形态白名单**（机器可读，`bypass-scan` 直接消费） |
| [`plan-layout.md`](spec/plan-layout.md) · [`plan-format.md`](spec/plan-format.md) | `plan.bin` 的字节布局 · YAML→IR 映射 · 12 个错误码 |
| [`telemetry-spec.md`](spec/telemetry-spec.md) | 遥测的 33 字段闭集 · 8 事件闭集 · 去重与隐私 |
| [`adapter-interface.md`](spec/adapter-interface.md) | 适配器契约 · **SPI 单一真源** · conformance 套件 |
| [`sdk-enum.json`](spec/sdk-enum.json) · [`adapter-enum.json`](spec/adapter-enum.json) | 编号表（指纹库 v1） |
| [`upload-protocol.md`](spec/upload-protocol.md) | `ro-cli upload` 的协议（端点与鉴权全部配置化） |

## 三条正交调度维度

```yaml
sdks:
  - id: max
    trigger: firstFrame      # 时间：何时可以执行
    requires: [consent, login] # 状态：必须先满足什么业务状态
    dependsOn: [appsflyer]   # 顺序：必须排在谁之后
```

`trigger` / `requires` / `dependsOn` **互不替代**。依赖图在**构建期**解析并做环检测
（`E006`），拓扑序固化进 `plan.bin`——Core 因此保持**零分配**的纯函数。

## 30 秒上手

### 从源码装（贡献者 / 离线环境）

```bash
cargo install --path crates/ro-cli

ro-cli init                      # 扫工程依赖 → 生成 orchestrator.yaml 模板
ro-cli validate orchestrator.yaml
ro-cli build orchestrator.yaml --out plan.bin
```

### 在线安装（终端用户）

> ⚠️ **这条命令目前还用不了** —— 本仓**还没有远端**，也**还没有发布过任何 tag**，
> 所以 GitHub Release 上一个资产都没有。下面的命令要等**第一次发布**之后才会生效。
> 现在要用，请走上面的 `cargo install --path`。

```bash
# POSIX（Linux / macOS / Windows 的 Git Bash、WSL）
curl -fsSL https://raw.githubusercontent.com/i25ma/ro/<tag>/install.sh | sh

# Windows 原生（PowerShell 5.1+）
irm https://raw.githubusercontent.com/i25ma/ro/<tag>/install.ps1 | iex
```

安装器做三件事：**判定平台 → 下载该平台的预编译包 → 校验 SHA-256 → 装到
`~/.local/bin/ro-cli`**（不需要管理员权限）。

它和本仓其它东西一样，**不按平台分叉**：

| 维度 | 做法 |
|---|---|
| 平台表 | `release-targets.json` 的 `platform_map` 是**唯一真源**，两份入口内嵌的同一张表由门禁与之双向比对 |
| 归档格式 | 两个平台族都用 `.tar.gz`（Windows 也不例外 —— PowerShell 侧用系统自带的 `tar.exe`） |
| 来源校验 | **SHA-256 硬失败**：清单拿不到、清单里查不到这个归档，都直接拒绝安装。绝不「拿不到就靠 TLS 蒙混过关」 |
| 严格模式 | `--require-signature` 额外用 `cosign` 离线验签（验归档自己的 `.sigstore.json` bundle） |
| 私有化部署 | `--base-url` / `RO_INSTALL_BASE_URL` 覆盖下载源，可指向客户内网镜像 |

常用参数：`--version`（指定版本）、`--bin-dir`（安装目录）、`--check`（只打印地址不安装）、
`--force`（强制重装）、`--base-url`（换源）、`--require-signature`（验签）。

> 这道安装链由 `scripts/check-install-script.sh` 机械守着（声明一致性 + 端到端安装链），
> 端到端部分对着**本机 mock Release** 真的跑一遍「下载 → 校验 → 解压 → 原子安装 → 幂等」，
> 并验证「归档被篡改」「清单里的摘要被改」「清单缺失」三种情况**必须失败**，
> 而且失败原因**必须**是 sha256 校验（不是解压失败替它背锅）。
>
> 但它**证不了**「真的能从网上装上」—— 真实的 TLS 与真实的 GitHub 行为要等有远端、有第一次 tag。
> **门禁全绿 ≠ 能从网上装上。**

## 设计约束（不可协商）

| # | 规则 | 强制方式 |
|---|---|---|
| 1 | 开源二进制里**物理上不存在** DEX / Mach-O 解析器 | CI 断言 1（符号表 + strings 扫描） |
| 2 | 端上二进制里**不得有任何"我们的判断"**，只有机制 | CI 断言 2（字符串表扫描） |
| 3 | 本仓**永不引用** `ro-cloud` | CI 断言 3（源码树扫描） |
| 4 | 所有发布产物**必须签名 + 带构建来源证明** | CI 中签名校验失败即阻断发布 |
| 5 | 每个发布产物**声明自己的环境需求**，且**不因别的产物的构建环境而发不出去** | `release-targets.json` + CI 门禁 `check-release-plan.sh` |
| 6 | 同类产物的**处理逻辑必须逐项一致**；**Apple 专属工具链只出现在 Apple 渠道** | 同上（门禁逐项核对 `release-targets.json` ↔ `release.yml`） |

### 发布产物的渠道与环境需求

发布矩阵不是「四个 CLI + 一个 iOS 包」这么一句带过的事 ——
每个产物的**渠道归属**与**环境需求**（工具链 / runner / 归档 / 谁发布 / 谁验签），
写在 [`release-targets.json`](release-targets.json) 里：

| 产物 | 渠道 | 平台 | runner | 需要 | 构建 job |
|---|---|---|---|---|---|
| `ro-cli-linux-x64` | generic | linux | ubuntu-latest | rust · tar | `build` |
| `ro-cli-windows-x64` | generic | windows | windows-latest | rust · tar | `build` |
| `ro-cli-macos-arm64` | apple | macos | macos-latest | rust · tar | `build` |
| `ro-cli-macos-x64` | apple | macos | macos-latest | rust · tar | `build` |
| `RoCoreC.xcframework` | apple | ios | macos-latest | rust · **xcode** · swiftpm · ditto | `xcframework` |

两条不可协商的规则：

1. **同类产物的处理逻辑必须逐项一致。** 所有 CLI 产物的 `kind` / `requires` /
   `built_by` / `published_by` / `verified_by` / `required` / `archive_format`
   必须完全相同 —— 差别只允许在「哪台机器、什么 target、产物叫什么」。
   翻译成人话：**Windows 与 Linux 的支持必须一致**。

2. **Apple 专属工具链只允许出现在 apple 渠道。** Xcode / SwiftPM / ditto 是
   apple 渠道的特权，通用渠道的产物一律不许声明。
   翻译成人话：**macOS 仅仅针对 Apple 渠道**。

> 这两条曾经都真的被违反过，而且都很隐蔽：
>
> · **归档按平台分叉** —— Windows 走 `python shutil.make_archive`（zip），
>   Linux / macOS 走 `tar -czf`。两端归档格式不同、处理逻辑分叉，
>   还多出一条从没在任何地方声明过的 `python` 隐式依赖。
>   现在三个平台走**同一条** `tar -czf` 命令，Windows 不再需要 Python 打包。
>
> · **Windows 产物签了名却从不被验** —— verify job 当时只验 Linux 的 CLI 产物
>   和 XCFramework。那等于把一个没验过的东西发给 Windows 用户，
>   却让他们以为验过了。现在 verify 是一个矩阵，**每一个产物**都过验签。

> 这几条不变量由 `scripts/check-release-plan.sh` 机械守着 ——
> 它读的是**文本**，所以在 Windows 开发机上也能跑（**检查**不需要 Xcode，**构建**才需要）。
> 门禁共 **250** 项断言，其中 **22 组关键保护**都做过**变异验证**：
> 把每个缺陷重新注入一次，门禁必须当场报红并指名道姓。
>
> 另有**一条行为级**的守护（`tools/selftest_collect_shasums.py`）：
> 静态断言判的是 `if:` 表达式，**看不见步骤体** —— 而「可选产物缺席」
> 这条软依赖**必须由步骤体自己兑现**。所以那一段 `run:` 会被**抠出来真跑**：
> 缺 `.zip` 时必须**仍然成功**，且清单里必须齐全。

### 发布产物的环境需求

**规则**：某一类产物的构建环境**不得**成为其它产物发布的前置条件。
翻译成人话：**Windows 的 `ro-cli` 不需要 Xcode**，macOS 的 XCFramework 也不需要 MSVC。

> 这条曾经真的被违反过：`collect` job 写着 `needs: [build, xcframework]` 且没有 `if`，
> 于是 macOS 上 Xcode 一坏，**Windows 的产物也发不出去** —— Windows 机器上根本没装 Xcode。
> 现在 `collect` 的 `if: always() && needs.build.result == 'success'` 让 iOS 构建成为**软依赖**：
> 建成时它进校验和与 SLSA provenance；建不成时 CLI 照发（流水线仍然红，因为 iOS 包确实没打出来）。
>
> 判「环境依赖」用的是**发布 job 所在 runner 的实际能力**
> （`runner_capabilities`），不是「这个产物自己需要什么」——
> iOS 产物的发布路径上确实有 CLI 的构建 job（共享同一个 Release 的先后顺序），
> 但 ubuntu runner 上本来就有 rust 和 tar，所以那不是环境耦合。

### 版本与 tag 的约定

**版本真源** = 仓根 `Cargo.toml` 的 `[workspace.package] version`（**唯一真源**）。

**约定**（2026-11-12 起）：版本号是三段式 `x.y.z`（`0.1.0` → `0.1.1` → `0.2.0` …）；
每次发布必须**严格大于**已发布的最高版本（**单调性**，由 `release.yml` 的版本闸当场判）。

「tag 是对外的名字，版本是仓里的事实」—— 两者可能悄悄错开
（改了版本忘了改 tag / tag 手滑写错），而错开的失败形态是**静默**的：
产物照发，名字是 `v0.1.1`，内容却不是 `0.1.1`，流水线一路全绿。

所以 `release.yml` 的 `build` 作业在 **checkout 之后的第一件事**就校验 tag 与版本，
不一致就 `exit 1` → `build` 作业红 → `collect` 不成立 → **一个产物都不会发**。

完整形态（谁在盯着、怎么改版本号、哪些版本号 **不属于**发布版本）
见 [`release/README.md`](release/README.md#版本与-tag-的约定)。

### 第一次真跑流水线（2026-10-31）红了两处

tag `v0.1.0` 的第一次运行红了 5 个作业（4 个 CLI + xcframework）。
两处的根因是同一个形状：**「看起来对」的东西，在真环境里不是那样**。
两处现在都有机械守卫 + 变异验证。

| 事故 | 根因 | 现在谁在盯着 |
|---|---|---|
| 4 个 CLI 作业红 | `cosign sign-blob --yes --bundle --key …` —— `--bundle` 是**要吃一个值**的 flag，而 pflag 取值时**不看下一个 token 是不是另一个 flag** → 它把 `--key` 吃成了自己的值 | 断言 18（判**参数结构**，不是「有没有某个 flag」）+ 变异 M18 |
| xcframework 作业红 | `echo "…（product=$PRODUCT，类型=…）"` —— `$PRODUCT` 后面紧跟一个**全角逗号**，bash 把那个字符**吃进变量名** → `set -u` 报 `unbound variable` | `scripts/check-shell-portability.sh`（静态扫描）+ 15 条自检 |

第二处**本机抓不到**：本机是 Git Bash（bash 5.x + MSYS2），那里**不会**把多字节字符
吃进变量名 —— 同一行代码本机**全绿**（实测 C / POSIX / en_US.UTF-8 / C.UTF-8 四种
locale 全都正常），只有 macOS runner 会。所以它**只能**是静态扫描：
任何「靠本机跑一遍来发现」的检查，在本机都会返回「没问题」。

两处的详细形态、以及那次事故留下的**不可消除的暴露**（误走 keyless，
仓库 URI 进了公开的 CT 日志，撤不回来）见 [`release/README.md`](release/README.md)。

### 第二次真跑流水线（2026-10-31）：4 个 CLI 绿了，collect 红在一个 glob 上

tag `v0.1.0` 重打到修好 cosign 参数结构之后的提交再跑 ——
**4 个 CLI 作业全绿**（含 cosign 签名），但 `collect` 红了：

```
sha256sum: '*.zip': No such file or directory
Error: Process completed with exit code 1
```

于是**一个产物都没发出去**（Release 没建、附件没上传）。

| 事故 | 根因 | 现在谁在盯着 |
|---|---|---|
| `collect` 红 | `sha256sum *.tar.gz *.zip sbom.cdx.json` —— 没有 `.zip` 时 bash 把**不匹配的 glob 原样**传给 sha256sum → 报错 → 步骤红 → collect 红 | `tools/selftest_collect_shasums.py`（把那段 `run:` 抠出来**真跑**：缺可选产物必须仍成功）+ 2 条变异 |
| iOS 产物缺席 | xcframework 作业没出产物 —— 原因见下节 | `scripts/check-xcframework.sh` 的 5b 段 + 5 条变异 |

这一处最刺眼的地方在于：**它把「软依赖」悄悄变回了「硬依赖」**。
`release-targets.json` 里 `ro-core-ios-xcframework` 明明写着 `required: false`
（「建不成时 CLI 照发」），`collect` 的 `if:` 表达式也确实声明了那个软依赖 ——
**但步骤体自己兑现不了**。静态断言判 `if:` 表达式，**看不见步骤体** → 漏了。

修法：`set -euo pipefail` + `shopt -s nullglob` + `files=(*.tar.gz *.zip sbom.cdx.json)`；
**必发产物清单从 `release-targets.json` 推导**（不在 workflow 里写死计数）；
可选产物缺席时打 `::notice::`，不再当失败。

> **还有一个跨平台的坑，只有本机才验得出**：Python 在 Windows 文本模式下把 `\n`
> 翻译成 `\r\n`，而命令替换只剥**尾部**换行 → 清单里每个文件名都带一个 `\r`
> → 每个**必发**产物都被误报缺失 → collect 红。
> GitHub 上有 `windows-latest` runner → 那会**真的**卡住发布。修法：`| tr -d '\r'`。

### 第三次真跑流水线（2026-10-31）：collect 过了，`gh` 栽在没拿到 token

tag `v0.1.0` 重打到修好 collect 的提交再跑 —— **collect 过了**（4 个 CLI 产物齐全），
**release 作业第一次真正执行**到「创建或更新 Release」，然后：

```
gh: To use GitHub CLI in a GitHub Actions workflow, set the GH_TOKEN environment variable.
Error: Process completed with exit code 4.
```

于是 **Release 仍然没建、仍然一个产物都没发出去**。

| 事故 | 根因 | 现在谁在盯着 |
|---|---|---|
| `gh` 以退出码 4 失败 | `gh` 只认 `GH_TOKEN` / `GITHUB_TOKEN` **环境变量**（或 `~/.config/gh/hosts.yml`），而 GitHub Actions **不会**把 `github.token` 自动放进环境变量 → 不显式给，`gh` 就不认证 | 断言 **19**（凡是跑 `gh release` 的步骤，token 必须在该步骤或所属作业的 `env:` 里，且值必须来自 secret）+ 变异 **M19** |
| xcframework 作业红 | 见下节；**首因已确定**（靠用户从 CI 捞回的 macOS 日志定位） | `scripts/check-xcframework.sh` 5b / 5c / 5d 段 + 8 条变异 |

> **为什么这个缺陷前两轮没暴露**：这个作业在第一次真跑里**从没执行到那一步**
> （4 个 CLI 作业先红了 → collect 不成立 → release 被跳过）。
> → **「从没跑过的代码路径」里藏着只有真跑才能发现的缺陷。**
> 而门禁判的是 `if:` 表达式与产物处理逻辑，**从来不判 gh 的认证**。

### 第四次真跑要盯的：xcframework 的日志必须**看得见**

「报错离原因很远」在这个作业上有**两层**，这次两层都堵了：

1. **诊断信息本身**要含错误行 —— 脚本失败时先 `grep` 出 `error:` 行，再给日志尾部。
   之前只给尾部，而 xcodebuild 的尾部是
   「The following build commands failed:」加一串 `Intermediates.noindex/.../xxx.o` 路径，
   **一行都没说为什么**（真正的 `error:` 在它上面几十行）。
2. **完整日志**要能被下载 —— workflow 把每个 slice 的构建日志作为 artifact 上传，
   「在手机上翻日志」不现实。

这两条由 `scripts/check-xcframework.sh` 的 **5c 段**机械钉住（判**每一处**构建调用
都配一次错误行输出），配 2 条新变异。

> ✅ **首因已确定**（靠用户从 CI 捞回的那张 macOS 日志截图）：
> 静态库不许开 library evolution —— 见下一节。
> 第四次真跑要盯的就只剩**这一条**：它绿了，iOS 产物才会第一次真的发出去。

### XCFramework 打包链路：七处**读代码就能确定**的缺陷

这条链路**从来没在 macOS CI 上跑通过**（第一次真跑就炸）。头四处
**不需要 macOS 就能确定**；第五处是**第三次真跑**的首因（靠 CI 日志定位，
但机制本身读源码即可核实）；第六、七处是**第四、第五次真跑**才暴露的 ——
它们的形态一次比一次怪：**构建成功了，却没有产物**；**产物还是还是没有**。

| # | 缺陷 | 不修的话会看到什么 |
|---|---|---|
| ① | `xcodebuild` 从**当前目录**找包，仓根没有 `Package.swift`（它在 `core/swift/`） | 「does not appear to be a Swift package」—— 看着像**包坏了**，实际是**跑错目录** |
| ② | 契约声明的是 `library_type: static`，而 `xcodebuild archive` **只支持可归档产物**（动态 framework / app） | archive 失败 —— 契约与命令**自相矛盾** |
| ③ | Mach-O 的 C 符号带**一个前导下划线**（`nm` 打印 `_ro_core_init`），头文件里是 `ro_core_init` | 符号检查**永远**判「缺失」（ELF 没这个下划线 → **只在 macOS 上出现**） |
| ④ | 契约的 slice 字段靠 **dict 插入顺序**读 | 契约里换个键序 → `destination` 与 `label` 互换 → xcodebuild 拿到不存在的 destination |
| ⑤ | 静态库不许开 library evolution（`BUILD_LIBRARY_FOR_DISTRIBUTION=YES` 是**动态库**概念） | `.swiftinterface` 生成后重解析失败：`'RoTrigger' is not a member type of enum 'RoCore.RoCore'`（**2026-11-05**：Swift 模块已改名 `RoCoreKit` → 遮蔽的成因已消失；**禁令本身不变**，它讲的是动态库 / 静态库的区别） |
| ⑥ | `Package.swift` 里那个 product **没写 `type:`** —— 契约写的是 `static`，`Package.swift` 什么都不写，**两份真源可以漂移**，而漂移的那份**没人读** | 两份真源对不上。⚠️ 第四次真跑当时把它判成「没有产物」的**首因**，**第五次真跑证伪**：显式 `type: .static` 之后症状**一模一样** → 它是**必要条件，不是充分条件** |
| ⑦ | **「xcodebuild 会替我把 product 打成库」不是可以假设的事** —— 而这一步本来就是 `libtool -static` 一条命令 | 构建**成功**，日志里明确写着 `Ld …/RoCore.o`，可**从头到尾没有产出 `.a`** → 打包脚本报「既没有 framework 也没有静态库」 |

打包因此改成**契约驱动**：静态库走 `xcodebuild build`（产物从 `<derivedData>/Build/Products`
里找出来），动态库走 `archive`；失败时打印产物目录树 + 日志尾部，便于下次定位。

头四处由 `scripts/check-xcframework.sh` 的 **5b 段**机械钉住，并由
`tools/selftest_xcframework_gate.py` 做**变异验证**（把构建脚本逐条改回那四种形态，
门禁必须当场报红并**点名正确的理由**；另有一条变异盯着门禁自己的递归哨兵）。
第六、七处由 **5e / 5f / 5g 段**钉住（见下面两节）。

### 第三次真跑续：iOS 的首因 —— 静态库不许开 library evolution

诊断链补上之后，用户从 CI 捞回了 macOS 的真实日志，第一行错误是：

```
RoCore.private.swiftinterface:188:18: error: 'RoTrigger' is not a member type of enum 'RoCore.RoCore'
```

机制（**读源码即可核实**）：

| 环节 | 事实 |
|---|---|
| 触发条件 | `BUILD_LIBRARY_FOR_DISTRIBUTION=YES` 是**动态库**（resilient ABI）的概念；它会打开 `-enable-library-evolution` → 编译器为每个模块生成 `.swiftinterface`（模块 public API 的**文本**表示） |
| 为什么静态库也炸 | 静态库没有 ABI 可演进，这个开关在静态库上不只是「无用」—— 它照样生成 interface |
| 为什么 interface 过不去 | **当年**模块名叫 `RoCore`，里面**又有一个顶层枚举也叫 `RoCore`**；`RoPlan.init` / `RoSdkEntry.init` 的**默认参数**引用了同模块的 `RoConsentMode` / `RoTrigger` → interface 把它们写成**模块限定名** `RoCore.RoTrigger` → 重新解析时 `RoCore` **被同名的枚举遮蔽** → 「枚举 `RoCore` 的成员 `RoTrigger`」不存在。⚠️ **2026-11-05 已处置**：Swift 模块改名 `RoCore` → **`RoCoreKit`**（**类型名** `RoCore` 不动）→ 模块限定名现在长成 `RoCoreKit.RoTrigger`，**遮蔽的成因已消失**；下面的禁令**仍然保留** |
| 为什么 macOS 全绿 | `swift build` **不开** library evolution → 不生成 interface → 同一份源码编译通过。**这就是「macOS 全绿 / iOS 全红」的唯一解释** |

处置：**两个分支都移除 `BUILD_LIBRARY_FOR_DISTRIBUTION=YES`**（动态分支同样会撞上这个冲突）。

由 `scripts/check-xcframework.sh` 的 **5d 段**机械钉住：

- 判构建脚本的**代码行**里 `BUILD_LIBRARY_FOR_DISTRIBUTION` 出现 **0 次**
  （**注释行必须剥掉** —— 禁令的理由就写在注释里，不剥注释的话这条断言会对着自己的说明报红）；
- 判禁令的**理由**必须留在文件里（`-enable-library-evolution` / `RoCoreKit.RoTrigger`）——
  否则后人会把它当成历史包袱删掉，而删掉之后的失败形态恰恰是最难自查的那种；
- 诊断「模块名 == 顶层类型名」的冲突（模块名从 `Package.swift` 推导，不写死）。

配 **1 条新变异**（把 flag 塞回静态分支 → 必须报红并点名），自检 **7 → 8**（8/8 全中）。

> ⚠️ **冲突不是孤例**：扫全包还有第二处同形的 —— 模块 `RoAdapter` 里也有顶层
> `public protocol RoAdapter` 且**自引用**（`RoAdapterFactory.create` 返回 `RoAdapter?`）。
> → 「模块名 == 顶层类型名」是本仓的一种**写法习惯**，不是一处手滑。
> → 将来真要开 library evolution，改名是**两处**一起改，且牵连 Kotlin 镜像、
> 冻结向量与三方对账 —— 那是一次**合同变更**，按「改合同 = 改三端 + 冻结向量 + 三方对账」
> 走，**不在打包脚本里偷偷做**。本轮以「禁用 library evolution」规避。
>
> ✅ **2026-11-05：其实是 _三处_，而且现在 _一处都不剩_** —— 第三处是模块 `RoTelemetry` 里的
> `public final class RoTelemetry`，当年**数漏了**。它是本轮新建的命名守卫
> `tools/check_naming.py`（门禁 `scripts/check-naming.sh`）**当场抓出来的**
> —— 那个守卫按 `Package.swift` 推导出的**每一个** target 扫「模块名 == 顶层类型名」。
> → 第三处随后**一并改名**（`RoTelemetry` → **`RoTelemetryKit`**）→ 这个形态一处都不剩。
> → 守卫的「已知冲突」表现在是**空的**；将来若再出现同形的冲突，
> **未登记**的一律**判红**，登记的必须写明「为什么不判红」。
> → 处理这类冲突要**改模块名**，**不是**改类型名 —— 类型名是三端契约的一部分。
>
> ✅ **2026-11-05：这两处都已经改掉了** —— Swift 的模块名
> `RoCore` → **`RoCoreKit`**、`RoAdapter` → **`RoAdapterKit`**。
> ⚠️ **改的只是 Swift 的模块名**（target / product / 目录 / `import`），
> **三端的「类型名」一个都没动**：Kotlin 的 `object RoCore`、Swift 的 `enum RoCore`、
> TypeScript 的 `const RoCore` 仍同名；Kotlin 客户 SPI `com.ro.adapter.RoAdapter`
> 与 Swift 协议 `RoAdapter` 也**一律不动**。
> → 收益只落在 Swift 的 import 路径上 → Kotlin / TypeScript 客户**零感知**，
> 冻结向量**一个字都不动**。
> → 「禁用 library evolution」这条禁令**仍然保留**（它讲的是动态库 / 静态库的区别），
> 但**遮蔽的成因已经消失** → 将来真要开 library evolution，只需再评估一次。

### 第四次真跑：构建**成功了**，却没有产物

第三次修掉首因后，构建**第一次真正编过了**（不再有 interface 重解析错误），
但打包脚本报：

```
[FAIL] slice ios-device 的构建产物里既没有 framework 也没有静态库
[FAIL] 在下面这些目录里都没找到 RoCoreC.framework / libRoCoreC.a：
…/dd-ios-device/Build/Products
…/dd-ios-device/Build/Products/Release-iphoneos
…/dd-ios-device/Build/Products/Release-iphoneos/RoCoreC.swiftmodule
```

**目录里只有 `.swiftmodule`，没有 `.a`** —— 而构建是**成功**的。

| 环节 | 事实 |
|---|---|
| 当时的判断 | `Package.swift` 里写的是 `.library(name: "RoCoreC", targets: ["RoCoreC"])` —— **没写 `type:`**。当时据此判为「SwiftPM 的 `.library` 不写 `type` 就是 `automatic`，而 xcodebuild 对 `automatic` 的 product 不产出静态库」 |
| 对称的事实 | 要产出 **framework** 也必须显式写 `type: .dynamic`（否则同样只出模块） |
| 为什么之前没发现 | 契约写的是 `library_type: static`，`Package.swift` **什么都没写** —— 两份真源可以漂移，而且漂移的那份**没人读** |
| ⚠️ **这个判断后来被证伪** | **第五次真跑的 checkout 带着显式 `type: .static`，症状一模一样** → `type:` 是**必要条件，不是充分条件**。当时的判断把「两份真源会漂移」这个**真问题**，误当成了「没有产物」的**首因** |

处置：`Package.swift` 改成 `type: .static`，**与契约对齐**；同时把契约补上
`configuration` 与每个 slice 的 `sdk`，构建脚本**从契约读**，不再自己写死
`-sdk iphoneos`。

> **顺带修掉一个「报错误导」的问题**：旧脚本只搜 `Build/Products` 一个目录，
> 于是「产物落在别处」和「产物根本没生成」被报成**同一句话** ——
> 而这两件事的处置完全不同。现在**产物定位分三层**：
> ① **构建日志**（xcodebuild 把自己写的输出路径记在日志里：`Touch` / `Libtool`）
> —— 最权威；② 标准路径 `Products/<config>-<sdk>/`；③ **整个 derived data 树**。
> 失败时的诊断也跟着加深：产物相关的日志行 + Products 目录树（深度 6）+
> `Intermediates.noindex` 下的 target 目录。

由 `scripts/check-xcframework.sh` 的 **5e 段**机械钉住（契约 ↔ `Package.swift` ↔ 构建脚本
**三方对账**）：product 的 `type:` 必须显式且与契约的 `library_type` 一致；
每个 slice 的 `sdk` 必须与 `platform` 对得上；构建脚本不许写死 sdk；
产物定位必须覆盖 derived data 全树。配 **3 条新变异**（⑨⑩⑪），
自检 **8 → 11**（11/11 全中）。

### 第五次真跑：`.a` 还是要**自己组装**，而且必须**自包含**

第五次真跑的 checkout **带着显式 `type: .static`**，而症状**一模一样**：
`Products/Release-iphoneos/` 里仍然只有 `.swiftmodule` 与合并后的 `.o`，
没有 `libRoCoreC.a`。日志里写得很清楚：

```
Ld …/Build/Products/Release-iphoneos/RoCore.o normal
Ld …/Build/Products/Release-iphoneos/RoAdapter.o normal
```

（⚠️ 2026-11-05 订正：模块改名后，这两行现在长成 `RoCoreKit.o` / `RoAdapterKit.o`
—— **对象文件名 = 模块名**。当年现场保留，它是「构建成功了却没产出 `.a`」的现场。）

—— xcodebuild 把每个模块**合并成了目标文件**，可**从头到尾没有产出 `.a`**。

> ⚠️ **这条订正了第四次的首因**：「显式 `type:` 就够了」是**错的**。
> `type:` 是**必要条件**（两份真源不许漂移），**不是充分条件**；
> 真正的处置是 —— **别指望 xcodebuild 打包，自己组装**。

| 环节 | 事实 |
|---|---|
| 自己组装 | 新脚本 `scripts/assemble-static-lib.sh`：`libtool -static` 打每个架构，多架构再 `lipo -create` 合并 |
| 必须**自包含** | C ABI 的函数定义在 `RoCoreC` 里，但它调用 `RoCoreKit` / `RoCoreHost` 的实现；只装 product 自己的对象 → 客户端**链接期缺符号**（本地怎么编都过，进了客户工程才炸）→ 静态库要装哪些模块 = product 的**依赖闭包** |
| 闭包**推导**不写死 | `tools/swift_module_closure.py` 从 `Package.swift` 解析依赖图（真值：`RoAdapterKit RoCoreC RoCoreHost RoCoreKit RoDigest RoTelemetryKit`）；写死的清单必然漂移，而漂移的现场在**客户端的链接器**里 |
| 对象**只从 `Products/` 取** | `Intermediates.noindex` 里躺着的是 `ld -r` 的**输入**（未经合并的原始对象），混进来就是**重复符号** |
| 每个 slice **写自己的目录** | 两个 slice 写同一个 `lib*.a` 时，后一个的「先删旧产物」会把前一个的库删掉 → `-create-xcframework` 拿到同一个路径两次 |
| 胖对象拆架构后**成员名保持原样** | 归档成员名 = 目标文件 basename；若写成 `arm64-RoCoreKit.o` / `x86_64-RoCoreKit.o`，`lipo -create` 合出来的胖库里躺着**两份同名符号** → 客户端链接期 `duplicate symbol` |

由 `scripts/check-xcframework.sh` 的 **5f 段**（组装脚本存在 / 构建脚本调用它 / 闭包由
`Package.swift` 推导 / `libtool -static` / `ar -t` 逐模块核对 / 对象只从 `Products/` 取
—— **全部只看代码行**）+ **5g 段**（脚本里不许出现「双引号包反引号」：反引号在双引号里是
**命令替换**，写 `.a` 会变成「执行 .a」—— 本轮真踩过）+ **闭包交叉对账**（门禁自己
**独立算一遍**闭包，与构建脚本用的实现对账，不一致就报红）机械钉住，
配 **8 条新变异**（⑪–⑱），自检 **11 → 18**（18/18 全中）。

静态守卫判不了**运行时行为**，所以另有**运行时自检**
`tools/selftest_assemble_static_lib.py`：造一棵**假产物树** + 三个**假 `lipo`/`libtool`/`ar`**，
把组装脚本**真跑一遍**（单架构 / 多架构 / 少模块 / 归档不全 / 参数不全 5 个用例，
**每个负向用例都必须点名正确的理由**），由门禁第 9 步接上。

> ⚠️ **假工具只模拟命令行契约**，不模拟 macOS 上这些工具的真实行为 ——
> 「真实的 `lipo`/`libtool`/`ar` 是不是这么用」仍然只能由 **macOS CI 的真跑**闭合。
> （「成员名带架构前缀」那个缺陷，就是这套假工具抓出来的。）

### 第六次真跑：`Permission denied` —— `.sh` 一律经 `bash` 调用

第六次真跑没走多远：组装脚本**根本没跑起来**。

```
scripts/build-xcframework.sh: line 422:
  /Users/runner/work/ro/ro/scripts/assemble-static-lib.sh: Permission denied
```

| 环节 | 事实 |
|---|---|
| 根因 | 新增的 `scripts/assemble-static-lib.sh` 在 git 里是 **100644** —— **没有可执行位** |
| 为什么 | 仓里的 `.sh` **一律**是 100644（从 Windows 提交的新脚本默认就是 644，`git add` 不会补 `+x`）；本仓的约定一直是**经 `bash` 调用** |
| 为什么本机看不出来 | Windows / Git Bash 上文件权限是**假的**（MSYS 报告一切皆可执行）→ 本机跑一百遍也不报错，**只有 macOS / Linux runner 会** |
| 处置 | 构建脚本改成 `bash "$SCRIPT_DIR/assemble-static-lib.sh"` —— 把抓手放在**调用方式**上 |

> ⚠️ **为什么约定落在「调用方式」而不是「文件模式」上**：
> 权限位在**不同平台的 checkout 上并不一致**（Windows 提交 / tar 归档 /
> 制品同步都可能丢 `+x`）→ 唯一稳定的抓手是「一律 `bash <脚本>`」。

由 `tools/check_shell_portability.py` 新增的那条检查守着（**全仓扫** `.sh` 与
workflow 的 `run:` 块：命令位置上出现 `.sh` 路径 → 报红；`bash` / `sh` / `source`
放行），配自检 **M12**（直接执行必须报红）与 **M13**（经 `bash` 调用必须放行）——
自检 **11 → 13**（13/13 全中）。

另在 `check-xcframework.sh` 加 **5h 段**钉住本链路的那个关键调用点，
配变异 **⑱** —— xcframework 自检 **11 → 18**（18/18 全中）。

### 门禁之外的扫描：字节卫生 —— 三个「早就坏在那儿」的缺陷

一次全仓字节扫描挖出三处**不是 CI 事故、而是本来就坏**的东西：

| 缺陷 | 为什么一直没被发现 | 现在谁在盯着 |
|---|---|---|
| `install.ps1` 带**两个** BOM（`EF BB BF EF BB BF`） | 门禁只判「**有** BOM」→ `startswith(BOM)` 对**两个** BOM 同样成立 → 一直报绿 | 断言 11 改成「**恰好一个**」+ 新规则 R3 |
| `tools/__pycache__/*.pyc` **被跟踪** | `.gitignore` 明明写着 `__pycache__/` 与 `*.py[cod]`，但 `.gitignore` 只对**未跟踪**的文件生效 → 这两个文件在初始提交时就已进索引 → 忽略规则对它们**形同虚设** | `git rm --cached` 摘出索引 + 新规则 R1（已跟踪却被忽略 → 报红） |
| `scripts/check-spec-consistency.sh` 末尾**没有换行** | 没人查 | 新规则 R7 |

> ⚠️ **双 BOM 差点被误判成「炸了」**：它看着像会让 `irm \| iex` 当场崩。
> 实测（PowerShell 5.1）—— `ScriptBlock::Create` 与 `Parser::ParseFile`
> **都通过**：PowerShell 会**容忍**前导 U+FEFF。
> → 安装路径**没被打穿**。但那是**运气**，不是设计 ——
> 所以该修的是「恰好一个」这条**断言**，而不是「它炸了」这个结论。

还有一条**差点被当成缺陷**的：`adapters/gradlew.cmd` 与 `core/kotlin/gradlew.bat`
是 **CRLF** —— 但 `.gitattributes` **明确声明**了 `*.cmd text eol=crlf`
（cmd.exe 按字节读 `.cmd`，LF-only 会被解析成乱码）→ **CRLF 才是正确状态**。
→ 所以例外清单**必须以 `.gitattributes` 为真源**，不能靠手抄一份例外表。

新增硬门禁 `scripts/check-byte-hygiene.sh`
= `tools/check_byte_hygiene.py` + `tools/selftest_byte_hygiene.py`（**14 条用例**）。
三条设计要点：

1. **真源是 `.gitattributes`** —— 「哪些文件是文本、它们的行尾该是什么」
   **问 git**（`git ls-files --eol`），不写死在检查器里
   → 判定范围不会和 `.gitattributes` 漂移。
2. **内容判工作区**（提交前语义：新文件带 BOM 在进仓前就被拦），
   **行尾与跟踪状态判索引**（那才是仓库的属性；工作区行尾是「属性 + 平台」
   推导出来的）。
3. **空转不算通过** —— 仓库里一个文件都没有 → **必须报红**。
   （本机真的踩过：只扫 `git status --porcelain` 的临时卫生脚本，在两仓都
   提交之后打印 `checked files: 0` + `byte hygiene: OK`。）

BOM 的例外清单**钉死**（只有 `install.ps1` = 1 个），自检里有一条专门盯它 ——
例外每多一个，就多一处「这里的脏字节是故意的」的盲区。


## 许可

Apache-2.0，见 [`LICENSE`](LICENSE) 与 [`NOTICE`](NOTICE)（含商标与能力边界声明）。

## 相关文档

- 完整技术方案与 12 个月任务清单 → 主计划 `runtime-orchestrator-m0-m5-plan.md`
- 面向销售与客户 POC 的产品说明 → `ro-game-product-sheet.md`
- 选型决策 → [`docs/adr/`](docs/adr/)
