# Phase 1 任务矩阵（M0–M5 · 47 个任务）

> **本表是 Phase 1（M0–M5）47 个任务的公开摘录**：任务名与依赖派生自主计划 §4.1，
> **产物路径**写的是本仓（`ro`）里对应的位置，**状态**是可核对的事实陈述。
>
> 主计划全文保存在**闭源仓**的 `doc/` 目录，不随公开仓发布——见 [`README.md`](README.md)。

- **快照日期**：2026-11-04（Swift 本机全量编译+测试门禁接进之后 · 状态分布已按任务表逐行核对）
- **对应主计划**：v3.37 §4.1
- **任务总数**：47（T0.x 11 · T1.x 10 · T2.x 6 · T3.x 9 · T4.x 5 · T5.x 6）

---

## 状态图例

| 状态 | 含义 |
|---|---|
| **`已实现`** | 产物已在本仓落地，**验收要点可在本机直接检查并通过** |
| **`已实现·待 CI 验证`** | 产物与 CI 作业已就位，但**验收证据只能由 CI runner 产出**（本机没有 macOS / Linux runner，跨平台矩阵跑不了） |
| **`部分实现`** | 骨架或部分产物已落地，**验收尚未闭环** |
| **`未开始`** | 快照时本仓内无对应产物 |
| **`受阻（需真机或客户）`** | **本环境无法完成验收**：需要真机 / 真实客户 SDK 二进制 / Xcode 或 Android SDK / cosign 签名 / 客户签署 |

> **只有 `已实现` 计入完成。** `已实现·待 CI 验证`、`部分实现` 与 `未开始` 都**不算**做完了；
> `受阻（需真机或客户）` 是**环境限制**，不是"做不了"——这些任务的设计是成立的，
> 只是**验收证据必须来自真机、客户或 CI runner**，本环境拿不到就不标完成。

**分布**：已实现 12 · 已实现·待 CI 验证 4 · 部分实现 15 · 未开始 0 · 受阻 16（合计 47）。

> ⚠️ **这一版的分布比上一版少一个「已实现」** —— 不是有人把活儿做砸了，
> 而是**上一版把 T2.3 标成「已实现」是不成立的**（2026-11-03 订正）。
> 门闩规范的 **G-7 后半段**与 **G-8** 要求「宿主知道『撤销』这件事」，
> 而**三端宿主（Kotlin / Swift / Unity C#）里连『撤销』这个概念都不存在**
> （Core 只有 unknown/granted/denied 三值）。
> → 本轮已在 **Kotlin 与 Swift 两端补齐**（宿主入口 + 遥测 + 适配器停用钩子 + 宿主单测），
> **Unity（C#）那一路不需要 C ABI 的合同决定**（2026-11-04 订正：
> 「撤回」在 C# 宿主层本来就能表达；同意超时的「上限」也已由
> 新增的 `ro_core_session_consent_timeout` 打通）——
> 缺的是 **C# 侧的适配器钩子 / 遥测映射 / 计时器本体**，
> 而那 **只能由 Unity CI 编译验证** → T2.3 仍标 **部分实现**。

---

## M0（W1–W2）· 基线、选型与骨架

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T0.1 | 完成 D1–D6 六项决策并记录到 ADR | M0 | — | `docs/adr/ADR-001.md` … `ADR-010.md`、`docs/adr/README.md`（10 份，每份含决策 / 理由 / 被否方案 / 影响面 / 复议条件五段） | **已实现** |
| T0.2 | 建立开源仓与私有仓骨架（含 §2.7.2 断言 1/2/3 作为 CI 作业） | M0 | T0.1 | `ro/`（Apache-2.0）与 `ro-cloud/`（商业授权）两个独立 git 仓，均有初始提交；`LICENSE`、`NOTICE`、`CONTRIBUTING.md`、`.gitignore`、`.gitattributes`；`.github/workflows/ci.yml` 的 `boundary-assertions` 作业跑断言 ① / ② / ③ | **已实现·待 CI 验证**（macOS 的 `xcodebuild` 一环只能由 CI 产出） |
| T0.3 | CI 基建：双端构建 + PR 门禁 + 产物归档 | M0 | T0.2 | `ci.yml` 10 个作业（`rust` / `kotlin` / `swift` / `boundary-assertions` / `native-crash` / `unity-static-conformance` / `determinism-build` / `determinism-compare` / `golden-core` / `artifact-archival`）、`codeql.yml`、`release.yml` | **已实现·待 CI 验证**（"每次 PR 自动跑且阻断合并"要 GitHub 侧生效） |
| T0.4 | Android 归因工具链（Macrobenchmark → p50/p95/TTID JSON） | M0 | T0.3 | `harness/android/ColdStartBenchmark.kt`、`PerfReportWriter.kt`、`thresholds.yaml`；输出 schema 与 T4.2 的 `ro-cli perf-gate` 同源 | **受阻（需真机或客户）** |
| T0.5 | iOS 归因工具链（XCTApplicationLaunchMetric + Instruments → JSON） | M0 | T0.3 | `harness/ios/ColdStartLaunchTests.swift`、`PerfReportWriter.swift`、`thresholds.yaml` | **受阻（需真机或客户）** |
| T0.6 | 采集现状基线表（2 款试点游戏的逐 SDK 归因） | M0 | T0.4,T0.5 | 产物为《基线归因表 v1》，**含客户信息，不入公开仓** | **受阻（需真机或客户）** |
| T0.7 | 冻结 `orchestrator.yaml` schema v1（含 `requires: login` 与 `dependsOn`） | M0 | T0.1 | `spec/orchestrator.schema.json`（`requires` 值域 `consent`/`login`；`dependsOn` 与 `requires` 正交；自依赖/重复 → `E005`、成环 → `E006`） | **已实现** |
| T0.8 | 冻结 `ro-cli build` 可执行级规范（映射表 / 继承 / 12 错误码 / 物理编码 / 变体测试 V1–V8） | M0 | T0.7 | `spec/plan-format.md`、`spec/plan-layout.md`、`crates/ro-build/`、`golden/build/`（E001–E012 每码 ≥1 向量，E006 含依赖环 + 继承环两种）；确定性回归 + V1–V8 + 拓扑序确定性测试全绿 | **已实现·待 CI 验证**（三平台同 sha256 需 CI 矩阵） |
| T0.9 | `ro-cli` 骨架 + 9 个子命令（三平台产物） | M0 | T0.8,T0.11 | `crates/ro-cli/src/`（`init`/`validate`/`build`/`diff`/`apply`/`bypass-scan`/`upload`/`perf-gate`/`plan`）、`crates/ro-scan/src/`、`fixtures/source/`；`release.yml` 用 `cargo build --release -p ro-cli --target <triple>` 直接构建（**不再用 cargo-dist**），三平台统一 `tar -czf` 归档 | **已实现·待 CI 验证**（**cosign keyless 签名 + SLSA provenance 已接好** —— 签名 / provenance / verify 三段都在，verify 失败会让整条流水线失败；**私有期由仓库可见性驱动**：私有仓 provenance 整个作业不跑、改用**仓库自有密钥**签名且不写 Rekor（**零公开透明日志暴露**），公开期**自动恢复**keyless + tlog + provenance；✅ **2026-10-31：Secret 已设齐 + 第一个 tag 的约定已落地** —— `COSIGN_PRIVATE_KEY` / `COSIGN_PASSWORD` 已在 `ro` 仓设好，本机密钥副本已清空；**版本约定**：首个 tag = `v0.1.0`，之后**只递增小版本**、**补丁号恒为 0**，版本真源 = `Cargo.toml` 的 `[workspace.package] version`；由门禁**断言 15 / 16 / 17** 机械守着（版本格式 / `build` 作业当场校验 tag 与版本一致 / 仓内其它声明点与真源一致），配 **4 条新变异用例**（M14–M17，拆掉即报红并点名正确理由），自检 **13 → 17**（17/17 全中）；原先「剩下的是 CI secret 与第一次打 tag」这句状态已过期——**Secret 已设齐，tag 已打**；✅ **2026-10-31 第一次真跑流水线红了 5 个作业**（4 个 CLI + xcframework），两处根因都已修并各有机械守卫：① **cosign 参数顺序** —— `--bundle` 是「要吃一个值」的 flag，而 pflag 取值时**不看下一个 token 是不是另一个 flag** → 它把 `--key` 吃成自己的值（后果三重：退回 keyless、私钥路径变成位置参数去签私钥、bundle 写进了名为 `--key` 的文件）；当时的断言只看「有没有 `--key`」→ **全绿放行**了这次事故，故改判据为**断言 18**（判**参数结构**：`--bundle` 有明确的值 / 恰好一个位置参数 / bundle 名与签名对象逐字对应）+ 变异 **M18**（改回事故形态必须报红并点名「恰好有一个位置参数」），自检 **17 → 18**（18/18 全中）；顺带把 `cosign-release: 'v2.5.2'` 钉死（cosign v3 已删 `--tlog-upload`，而「私有期不写透明日志」正靠它）；② **`$VAR` 紧跟多字节字符** —— `build-xcframework.sh: line 117: PRODUCT?: unbound variable`（bash 把全角逗号吃进变量名 → `set -u` 报未绑定变量）；新增 `scripts/check-shell-portability.sh`（**只能**静态扫描：本机 Git Bash 实测 C / POSIX / en_US.UTF-8 / C.UTF-8 四种 locale 都不复现，只有 macOS runner 会 → 行为型检查在本机恒返回「没问题」）+ 自检 **11 条**（2 条必须报红 + **9 条必须保持绿**的对照，防止守卫被「调宽正则」调到全绿）；⚠️ **不可消除的暴露**：那次失败的运行误走 keyless，Fulcio 证书里的仓库 URI（仓库名 + workflow 路径 + tag）进了**公开 CT 日志**，**撤不回来**（私钥材料本身未泄漏，bundle 写进了名为 `--key` 的文件且未上传）——这是「私有期不写透明日志」第一次被真实触发的代价，也证明了那道断言存在是有意义的）；✅ **2026-10-31 第二次真跑：`collect` 红在一个 glob 上** —— `sha256sum *.tar.gz *.zip sbom.cdx.json` 在**没有 `.zip`** 时 bash 把**不匹配的 glob 原样**传下去 → 报错 → 步骤红 → **把「软依赖」悄悄变回「硬依赖」**（`release-targets.json` 明写 `required: false`、`if:` 也声明了软依赖，**但步骤体自己兑现不了**；静态断言判 `if:`、**看不见步骤体**）→ **一个产物都没发出去**。修法 `shopt -s nullglob` + 必发清单**从 `release-targets.json` 推导** + 可选产物缺席只打 `::notice::`；**顺带**修一个跨平台缺陷（Python 在 Windows 文本模式下把 `\n` 翻译成 `\r\n` → 每个文件名带 `\r` → 每个必发产物都被误报缺失 → `\| tr -d '\r'`）。新守卫 `tools/selftest_collect_shasums.py`（**抠出那段 `run:` 真跑**：缺可选产物必须仍成功且清单齐全）+ 2 条变异；✅ **2026-10-31 第三次真跑：collect 过了**（4 个 CLI 产物齐全）→ **release 作业第一次真正执行**到「创建或更新 Release」→ `gh` 报「To use GitHub CLI in a GitHub Actions workflow, set the GH_TOKEN environment variable」并以**退出码 4** 失败 → **Release 仍没建、仍没发任何产物**。根因：`gh` 只认 `GH_TOKEN` / `GITHUB_TOKEN` **环境变量**，而 Actions **不会**把 `github.token` 自动放进环境变量；**前两轮没暴露是因为这个作业从没执行到那一步**（4 个 CLI 作业先红 → collect 不成立 → release 被跳过）——「**从没跑过的代码路径**」里藏着只有真跑才能发现的缺陷。修法：`release` 与 `verify` 两个作业加**作业级** `env: GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}`；新增门禁**断言 19**（凡是跑 `gh release` 的步骤，token 必须在该步骤或所属作业的 `env:` 里，且值必须来自 secret）+ 变异 **M19**（删掉那个 env 必须报红并点名理由），断言 **183 → 192**、自检 **18 → 19**（19/19 全中）；**xcframework 作业的诊断链同时补齐**（失败时先输出 `error:` 行而不是只给一串路径 + 构建日志作为 artifact 上传），门禁新增 5c 段 + 2 条变异（自检 **5 → 7**）；✅ **2026-10-31 第三次真跑续：iOS 的首因已确定** —— 用户从 CI 捞回 macOS 日志，第一行错误是 `RoCore.private.swiftinterface:188:18: error: 'RoTrigger' is not a member type of enum 'RoCore.RoCore'`；机制：`BUILD_LIBRARY_FOR_DISTRIBUTION=YES` 是**动态库**（resilient ABI）的概念 → 它会打开 `-enable-library-evolution` → 编译器为每个模块生成 `.swiftinterface`（模块 public API 的**文本**表示）→ 而本包的 public API **过不了 interface 往返**：模块名叫 `RoCore`，里面**又有一个顶层枚举也叫 `RoCore`**，`RoPlan.init` / `RoSdkEntry.init` 的**默认参数**引用了同模块的 `RoConsentMode` / `RoTrigger` → interface 把它们写成**模块限定名** `RoCore.RoTrigger` → 重新解析时 `RoCore` **被同名的枚举遮蔽** → 「枚举 `RoCore` 的成员 `RoTrigger`」不存在；**macOS 的 `swift build` 复现不了**（它不开 library evolution → 不生成 interface）→ 这就是「macOS 全绿 / iOS 全红」的唯一解释。处置：**两个分支都移除该 flag**（动态分支同样会撞上这个冲突）；守卫 = `check-xcframework.sh` **5d 段**（判**代码行**里该 flag 出现 **0 次** —— 注释行必须剥掉，否则这条断言会对着自己的说明报红；判禁令的**理由**必须留在文件里，否则后人会把它当历史包袱删掉；诊断「模块名 == 顶层类型名」冲突，模块名从 `Package.swift` 推导、不写死）+ 变异 **⑧**（把 flag 塞回静态分支 → 必须报红并点名），自检 **7 → 8**（8/8 全中）；⚠️ **冲突不是孤例**：扫全包还有第二处同形 —— 模块 `RoAdapter` 里也有顶层 `public protocol RoAdapter` 且**自引用**（`RoAdapterFactory.create` 返回 `RoAdapter?`）→ 「模块名 == 顶层类型名」是本仓的一种**写法习惯**，不是一处手滑 → 将来真要开 library evolution，则是**两处**一起改名（牵连 Kotlin 镜像 / 冻结向量 / 三方对账）= 一次**合同变更**，本轮以「禁用 library evolution」规避；✅ **2026-10-31 第四次真跑：构建成功了，却没有产物** —— 首因修掉后构建**第一次真正编过**，但打包脚本报「既没有 framework 也没有静态库」，而 `Products/Release-iphoneos/` 里**只有 `RoCoreC.swiftmodule`、没有 `libRoCoreC.a`**（构建本身是**成功**的）。根因：`Package.swift` 里那个 product **没写 `type:`** —— SwiftPM 的 `.library` 不写 `type` 就是 `automatic`，而 **xcodebuild 对 `automatic` 的 product 不产出静态库**（只编出模块与目标文件）（⚠️ **该首因已被第五次真跑订正** —— 显式 `type: .static` 之后症状**一模一样** → 它是**必要条件，不是充分条件**；真正的原因见下面的第五次真跑）；对称事实：产出 **framework** 也必须显式写 `type: .dynamic`（否则同样只出模块）。而契约明明写着 `library_type: static` → **两份真源可以漂移，且漂移的那份没人读**。处置：`Package.swift` 改成 `type: .static`（与契约对齐）+ 契约补 `configuration` 与每 slice 的 `sdk` + 构建脚本**从契约读**（不再写死 `-sdk iphoneos`）。**顺带修掉一个报错误导**：旧脚本只搜 `Build/Products` 一个目录 → 「产物落在别处」与「产物根本没生成」被报成同一句话；现在产物定位分三层（① **构建日志**里 xcodebuild 写的输出路径 `Touch`/`Libtool` —— 最权威 ② 标准路径 `Products/<config>-<sdk>/` ③ **整个 derived data 树**），失败诊断也加深（产物相关日志行 + Products 目录树深度 6 + `Intermediates.noindex` 的 target 目录）。守卫 = `check-xcframework.sh` **5e 段**（契约 ↔ `Package.swift` ↔ 构建脚本**三方对账**：product 的 `type:` 必须显式且与 `library_type` 一致 / 每 slice 的 `sdk` 必须与 `platform` 对得上 / 不许写死 sdk / 产物定位必须覆盖全树）+ 变异 **⑨⑩⑪**，自检 **8 → 11**（11/11 全中）；✅ **2026-10-31 第五次真跑：`.a` 还是**没有** —— 这是**第四次真跑的订正** —— 那次跑的 checkout **带着显式 `type: .static`**，而症状**一模一样**（`Products/Release-iphoneos/` 里仍然只有 `.swiftmodule` 与合并后的 `.o`，没有 `libRoCoreC.a`；构建**成功**，日志里明确写着 `Ld …/Build/Products/Release-iphoneos/RoCore.o normal`） → 「显式 `type:` 就够了」是**错的**：它是**必要条件，不是充分条件**；「xcodebuild 会替我把 product 打成库」**不是可以假设的事** —— 而这一步本来就是 `libtool -static` 一条命令。处置：① **静态库自己组装**（新脚本 `scripts/assemble-static-lib.sh`：`libtool -static` 打每个架构、多架构再 `lipo -create` 合并）；② **必须自包含** —— C ABI 的函数在 `RoCoreC` 里，但它调用 `RoCore`/`RoCoreHost` 的实现，只装 product 自己的对象 → 客户端**链接期缺符号**（本地怎么编都过，进了客户工程才炸）→ 静态库要装哪些模块 = product 的**依赖闭包**（`tools/swift_module_closure.py` 从 `Package.swift` **推导**，不写死清单；真值 = `RoAdapterKit RoCoreC RoCoreHost RoCoreKit RoDigest RoTelemetryKit`），组装完用 `ar -t` **逐模块核对归档成员**；③ **对象只从 `Products/` 取**（`Intermediates.noindex` 里是 `ld -r` 的**输入**（未经合并的原始对象），混进来就是重复符号）；④ **每个 slice 写自己的目录**（两个 slice 写同一个 `lib*.a` 时，后一个的「先删旧产物」会把前一个的库删掉 → `-create-xcframework` 拿到同一个路径两次）；⑤ **胖对象拆架构后成员名保持原样**（归档成员名 = 目标文件 basename；写成 `arm64-RoCore.o`/`x86_64-RoCore.o` → `lipo -create` 合出来的胖库里躺着**两份同名符号** → 客户端链接期 `duplicate symbol` —— 这条是**假工具自检**抓出来的）。守卫 = `check-xcframework.sh` **5f 段**（组装脚本存在 / 构建脚本调用它 / 闭包由 `Package.swift` 推导 / `libtool -static` / `ar -t` / 对象只从 `Products/` 取，**全部只看代码行**）+ **5g 段**（脚本里不许出现「双引号包反引号」—— 反引号在双引号里是**命令替换**，写 `.a` 会变成「执行 .a」，本轮真踩过）+ **闭包交叉对账**（门禁自己**独立算一遍**闭包，与构建脚本用的实现对账，不一致就报红）+ 变异 **⑪–⑱**（自检 **11 → 18**，18/18 全中）；另加**运行时自检** `tools/selftest_assemble_static_lib.py`（造**假产物树** + **假 `lipo`/`libtool`/`ar`**，把组装脚本真跑一遍：单架构 / 多架构 / 少模块 / 归档不全 / 参数不全 5 个用例，**每个负向用例都必须点名正确的理由**）→ 门禁新增第 9 步把它接上；⚠️ **假工具只模拟命令行契约**，不模拟 macOS 真实行为 → 「真实的 `lipo`/`libtool`/`ar` 是不是这么用」仍只能由 **macOS CI 的真跑**闭合；✅ **2026-10-31 第六次真跑：组装脚本**根本没跑起来**（`Permission denied`）** —— 新增的 `scripts/assemble-static-lib.sh` 在 git 里是 **100644**（**没有可执行位**）：仓里的 `.sh` **一律**是 100644（从 Windows 提交的新脚本默认就是 644，`git add` 不会补 `+x`），而本仓的约定一直是**经 `bash` 调用**；本机（Windows / Git Bash）上文件权限是**假的**（MSYS 报告一切皆可执行）→ **本机跑一百遍也不报错，只有 macOS / Linux runner 会**。处置：① 构建脚本改成 `bash "$SCRIPT_DIR/assemble-static-lib.sh"` —— 把抓手放在**调用方式**上，而不是文件模式上（权限位在不同平台的 checkout 上并不一致：Windows 提交 / tar 归档 / 制品同步都可能丢 `+x`）；② `tools/check_shell_portability.py` 新增一条**全仓**检查（扫 `.sh` 与 workflow 的 `run:` 块：命令位置上出现 `.sh` 路径 → 报红；`bash` / `sh` / `source` 放行）+ 自检 **M12**（直接执行必须报红）/ **M13**（经 `bash` 必须放行），自检 **11 → 13**（13/13 全中）；③ `check-xcframework.sh` 新增 **5h 段**钉住本链路的关键调用点 + 变异 **⑱**，xcframework 自检 **11 → 18**（18/18 全中）。；✅ **2026-11-01 门禁之外的扫描：字节卫生 —— 三处「早就坏在那儿」的缺陷已修 + 新增第 24 项硬门禁** —— 一次全仓字节扫描挖出三处**不是 CI 事故、而是本来就坏**的东西：① **`install.ps1`（发布资产）带两个 BOM**（`EF BB BF EF BB BF`）—— 门禁只判「**有** BOM」（`startswith` 对**两个** BOM 同样成立）→ 一直报绿 → 改成**恰好一个**、断言也改成「**恰好一个**」（⚠️ 实测 PowerShell 5.1 **容忍**前导 U+FEFF → `irm \| iex` 安装路径**没被打穿** → 修的是那条**断言**，不是「它炸了」这个结论）；② `tools/__pycache__/*.pyc` **被跟踪**（`.gitignore` 只对**未跟踪**的文件生效 → 对它**形同虚设**）→ `git rm --cached` 摘出索引；③ `scripts/check-spec-consistency.sh` 末尾**没有换行**。处置：新增第 **24** 项硬门禁 `scripts/check-byte-hygiene.sh`（`tools/check_byte_hygiene.py` + `tools/selftest_byte_hygiene.py`，**12 条用例**；**真源是 `.gitattributes`** → 判定范围不会与它漂移；**空转不算通过**），**并已接入 `ci.yml`**（`ci.yml` 是**逐项列举**门禁的、不跑 `run-all.sh` → **门禁不跑在流水线里就不算门禁**）。**仍未闭合**：**发布本身一次都没成功过** |
| T0.10 | 风险与依赖确认：2 家试点客户书面确认参与 | M0 | T0.1 | 内部记录，**不入公开仓** | **受阻（需真机或客户）** |
| T0.11 | SDK / adapter 枚举表 v1（＝指纹库 v1） | M0 | T0.7 | `spec/sdk-enum.json`、`spec/adapter-enum.json`；4 个 managed SDK + advisory；编号只增不复用；`sdk_id ∈ [0,31]`；只放结构事实（CI `forbidden-keys` 校验） | **已实现** |

---

## M1（W3–W4）· Core 调度引擎

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T1.1 | 冻结 Core ABI（`RoPlan` / `RoState` / `RoAction` + 事件与原因码枚举） | M1 | T0.7 | `spec/core-abi.md`（**ABI v3**：含跨事件 `skipped_mask` / `triggered_mask`）；Kotlin / Swift / Unity 三端等价 struct，数值逐值一致 | **已实现** |
| T1.2 | Core 纯函数实现（Kotlin）：trigger 判定 + 门闩 + 条件依赖 + 顺序依赖 + `executed_mask` 幂等 | M1 | T1.1 | `core/kotlin/src/main/kotlin/com/ro/core/`（`RoCore.kt` / `RoState.kt` / `RoEnums.kt` …）；`SourceScanTest.kt` 静态扫描无 I/O / 无线程 / 无分配 / 无时钟 | **已实现**（✅ **语句覆盖率 97.41%** —— 超过 T1.2 的 90% 验收线；覆盖率门禁的棘轮 0.74 → **0.95**；`com/ro/core` / `com/ro/core/govern` 两个包已 **100%**） |
| T1.3 | Core 纯函数实现（Swift），与 Kotlin 逐字节一致 | M1 | T1.2 | `core/swift/Sources/RoCoreKit/`、`RoCoreHost/`、`RoTelemetryKit/`；全部用例与 Kotlin **逐字节一致** | **部分实现**（一致性由 `core/swift/tools/core_mirror.py` 镜像证明；✅ **Swift 包本机已编译通过**（Swift 6.4.1，`swift build --build-tests` 绿）+ **`swift test` 9 个 target / **188** 个测试全绿**——此前该包**从未被任何编译器编译过**，本轮首次编译暴露并修掉 **12 处编译错误**与 **20 处测试失败**，详见 T1.3 的销账说明；✅ **2026-11-03：全量编译 + 全量测试变成了一道本机门禁**（`scripts/check-swift-build.sh`，第 25 项）——此前本地只跑选中的几个 Swift 测试，其余 ~170 个**只有 CI 会跑**，一处回归要等推送后才由 CI 报出来；实测条数 **176 → 188**（旧数是上一次的量，**按 XCTest 的 `Executed N tests` 重新逐 target 求和**得到，两条独立算法交叉对账；其中 **+1** 是新增的「撤回同意」宿主用例、**+2** 是新增的「同意等待超时」宿主用例、**+3** 是新增的 C ABI 同意超时 getter 用例 —— `RoCoreCTests` 从 12 → 15 条；**+3** 是 **2026-11-04** 新增的「宿主否决初始化」宿主用例（否决 ⇒ 改记 `skipped_mask` ⇒ 依赖方连带跳过）—— **185 → 188**）） |
| T1.4 | Golden vectors 套件（跨端共享，≥60 用例） | M1 | T1.2 | `golden/core/vectors.json`（**41 向量 / 101 用例**）；id 按数组位置单调 v001–vNNN（由生成器的位置守卫保证）；覆盖 4 trigger / 门闩 4 态 / 条件依赖 / 顺序依赖 / 超时 / 预算 / 空 plan / 非法 plan；两端共用同一份文件 | **已实现**（✅ **2026-11-04：T7.2 边界扩容** —— 64 → **101 条用例**（41 向量），新增 **15 个向量**、**37 条用例**，覆盖 **环依赖**（两节点 / 三节点）与 **预算溢出**（宿主耗尽预算 → 标记 `skipped_mask` → Core 幂等不重复上报、依赖方连带跳过 reason=7）；另补空 plan 变体 / 非法 plan 边界（`entry_count = 33` / 实际条目 33 条）/ 依赖扇出 / 多个依赖 / 计划中间被禁用 / 依赖指向不存在的 SDK / consent trigger 的闩锁 / 同意回升（宿主清空 `skipped_mask`）/ `event` 与超时字段不参与判定。⚠️ **「预算溢出」按规范只能冻成它在 Core 层的可观测形态** —— `budget(4)` 归宿主（`spec/core-abi.md` §4 的 reason 归属表），Core **永不产出**；⚠️ **`sdk_id` 只能在枚举表里**（`spec/sdk-enum.json` 登记 9 个：0..8；`max_sdk_id = 31` 只是掩码宽度，不是「SDK 存在」）—— 写未登记的 sdk_id 等于写一个不存在的 SDK 的计划；**参考实现 ↔ 冻结向量的一致性此前从未被任何 CI 检查过**，现由 `check-golden.sh` 的 ⓪ 层闭合（参考实现 + 契约自检 + 文档计数漂移探测 + **12 条变异**，含 2 条负向对照）） |
| T1.5 | 宿主执行层：读 `plan.bin` → 装配 → 转发事件 | M1 | T1.1 | `core/kotlin/.../host/{PlanLoader,PlanHeader,HostExecutor,RoOrchestrator}.kt`、`core/swift/Sources/RoCoreHost/`；ABI 不匹配 → **整份计划拒绝**（fail-safe 降级），Kotlin / Swift / Unity 三端一致；**会话生命周期入口** `beginSession` / `endSession`（遥测规范 §3.2 · `ro.session.start` / `ro.session.end` 的生产出口） | **已实现**（✅ **2026-11-04：宿主否决初始化时的位图口径定稿** —— `core-abi.md` 新增 **§5.2.2**（**宿主义务，不升 `core_abi_version`**）：宿主否决了一次初始化（适配器**根本没被调用**：预算耗尽 / 熔断 / 禁用 / 适配器未注册）⇒ 把那一位**从 `executed_mask` 撤回**、改记 `skipped_mask`；**判据 = 适配器的 `init` 有没有被真的调用**（调用过但超时/抛异常 ⇒ 保持 `executed_mask`）。⚠️ **Core 侧一直是对的**（冻结向量 `v035_budget_exhausted_by_host` 早就写死了这个口径），**错的是宿主没按它回写位图** → 依赖方被误判成「已就绪」而被拉起来。Kotlin / Swift / TypeScript **三端同步实现**，各一条端到端用例 + **变异验证**（三端各 2 条红）） |
| T1.6 | 宿主执行层：线程调度 + 主线程切换 + 超时中断 + 异常隔离 | M1 | T1.5 | `core/kotlin/.../host/{BudgetExecutor,HealthGuard}.kt`、`core/swift/Sources/RoCoreHost/{RoScheduler,BudgetExecutor,HealthGuard}.swift` | **已实现** |
| T1.7 | 触发源：`firstFrame`（Choreographer / CADisplayLink）/ `consent` / `manual` / `idle` | M1 | T1.5 | Kotlin：`core/kotlin/.../trigger/`（`TriggerSource`/`TriggerSink` + 4 个来源 + `RoTriggers` 门面 + 平台钩子接口）；Swift：`core/swift/Sources/RoTrigger/`（**对等移植**，由 `check_platform_parity.py` 锁定） | **部分实现**（两端组件齐备；**「100 次启动的帧时间戳断言」需真机**；✅ **Swift 代码本机已编译并跑通测试**） |
| T1.8 | Telemetry 端上子系统（8 事件 / 双时钟 / 会话上下文 / 去重 / 分级队列 / outbox / 幂等键 / 传输层 + `variant_id`） | M1 | T1.6 | `spec/telemetry-spec.md`（`spec_version = 1.8`，33 字段闭集 + **§5.1 幂等键的规范编码** + **§2.2.1 reason 的终局性** + **§2.3 登录态的可观测性边界（登录态**不**作为独立事件）** + **v1.5 新增 `sdk_version` / `host_engine`** + **v1.6 的 §2.4 会话上下文携带者**（`platform` / `app_version` / `cold_start` / `device_class` 也挂到 `ro.sdk.init.*` 上） + **v1.7 的 §6.5 线格式**（每条事件 = **一个平铺的 JSON 对象**；请求体 = 裸数组 或 `{"events": [...]}`；`severity` **不上线**））+ **v1.8 的 §3.2 会话生命周期与聚合字段口径**（`ro.session.start` 由 **P2 升 P1** 让**声明先到**服务端；四个会话级聚合字段的**算法写死**）+ Kotlin `core/kotlin/.../telemetry/` + Swift `core/swift/Sources/RoTelemetry/`；跨仓字段一致性由闭源仓 collector 的 `spec_consistency_test.rs` 逐字比对；**`event_id` 的跨端一致性由 `ro/golden/telemetry/event_id_vectors.txt` 冻结向量钉住**（Kotlin / Swift / 服务端三端各自断言）；**事件目录 / severity / 传输分级 / reason 枚举的跨端一致性由 `ro/scripts/check-telemetry-wire.sh` 的 `catalog` 轮对账**（规范 ↔ Kotlin ↔ Swift，事件数必须恰好是 8）；**「每个事件能带哪些字段」由同一脚本的 `carriers` 轮对账**（规范 §2 的两列 ↔ 两端声明 ↔ 两端实际写入点）；**「键在哪一层」由同一脚本的 `wireformat` 轮对账**（规范 §6.5 ↔ 两端顶层键 ↔ `spec_version` 三处一致）；**线格式的跨端字节级一致性由 `ro/golden/telemetry/wire_format_vectors.txt` 冻结向量钉住**（Kotlin / Swift / 服务端三端各自断言，服务端那一端是**端到端**解码断言） | **部分实现**（**归因误差 ≤±10ms 需与真机测量对比**；✅ `platform` / `app_version` / `cold_start` / `device_class` 的「发不出去」已由**规范 v1.6 换承载者**销账——改挂到 `ro.sdk.init.*` 上（那族事件有生产出口）；✅ **线上格式与服务端不兼容**已由**规范 v1.7**销账——此前两端各写各的**嵌套**形态（Android 的 `payload` / iOS 的 `fields`），服务端**一条都收不了**（集合闭合 ≠ 形状闭合），现统一为**平铺**并加了 `wireformat` 轮 + 冻结向量 + 服务端端到端对账；✅ `spec_version` 端上**未上报**已由**规范 v1.7**销账（两端每条事件都带 `"spec_version"`，§9.1 的版本协商机制**不再是休眠的**）；✅ **宿主门面的会话生命周期入口**已由**规范 v1.8 §3.2** 销账——门面新增 `beginSession` / `endSession` 两个入口，`ro.session.start` 由遥测子系统**自动补发**（保证它是本会话 `seq` 最小的那条），`ro.session.end` 按写死的口径结算 `total_init_ms` / `sdk_count` / `deferred_count` / `partial`；会话级汇总（`total_init_ms` / `sdk_count`）**从此有数据**） |
| T1.9 | 服务端 Collector：幂等去重 + 时序对齐 + `seq` 完整性校验 + 冲突提示 | M1 | T1.8 | **产物在私有仓** `ro-cloud/crates/rocloud-collector/`（**不是 `services/`** —— 那三个目录是 Phase 2 骨架）：重复 `event_id` 只落一条、跨 SDK 同 id 只标记不丢弃、`(session_id, seq)` 自然键兜底、闭集外字段丢弃并点名、整批校验、按 `variant_id` 切分三类编排指标 | **已实现** |
| T1.10 | 性能与体积基线（AAR ≤120KB / 二进制 ≤150KB / 冷启动 ≤8ms p95 / 20 台设备） | M1 | T1.8 | `harness/`（测量内核与阈值就位） | **受阻（需真机或客户）** |

---

## M2（W5–W6）· Consent Gate

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T2.1 | iOS ATT 集成：`requestConsent()` + 状态迁移 + 门闩事件上报 | M2 | T1.3,T1.5 | `core/swift/Sources/RoCoreHost/RoOrchestrator.swift`（`onLoginChanged` / `onFirstFrame` 入口与同意状态迁移） | **受阻（需真机或客户）** |
| T2.2 | Android CMP 集成：`setConsent(state)` + 门闩事件上报 | M2 | T1.2,T1.5 | `core/kotlin/.../host/RoOrchestrator.kt`（`onConsentChanged` + **门闩回升**：`skipped_mask` 清空后重新评估） | **受阻（需真机或客户）** |
| T2.3 | 门闩语义：超时 / 未知 / 拒绝 / 撤销四态的默认策略与降级动作 | M2 | T2.1,T2.2 | `spec/gate-semantics.md`（四态 × 默认策略 × 降级动作 × 可观测行为 + **12 条不变量 G-1~G-12**）+ 机器可读 `spec/gate-whitelist.json`；v1 冻结默认 `onTimeout=deny` / `onDeny=skip` / `onRevoke=skip`；两端单测锁定 | **部分实现**（**2026-11-03 订正：上一版标「已实现」不成立**；本轮已把**能落地的部分补齐**，剩下两处见下）。逐条核对 G-1~G-12：✅ G-1/G-2/G-3（`orchestrator.schema.json` 的三个 enum 各锁死成单值 `deny`/`skip`/`skip`）；✅ G-4/G-5/G-6（超时 / 未知 / 拒绝 → reason 2/2/1，冻结向量逐条覆盖）；✅ G-7（**本轮补齐**：`ro.consent.state` 的 `state` 记 `revoked`、skip 事件的 `consent_state` 记 `revoked` —— 宿主入口 `RoOrchestrator.onConsentRevoked()`，Kotlin `HostTest.kt` + Swift `OrchestratorTests.swift` **各一条**宿主单测）；✅ G-8（**本轮补齐**：执行器**留住成功初始化的适配器实例**，撤回时逐个调 `onConsentDenied()`；Swift 端**新增** `RoConsentHook` 协议对齐 Kotlin 端**早已存在**的同名接口 —— 此前 Swift SPI **连钩子都没有**，§5.4 那条承诺在 iOS 上根本无处落地）；✅ G-9（门闩回升清 `skipped_mask`，两端各有宿主单测）；✅ G-10/G-12（逐 SDK 门闩 / 连带跳过 reason 7，冻结向量 + Core 单测）；✅ G-11（被跳过的 SDK 不产 init.begin/end，遥测单测）；❌ **Unity（C#）宿主没有撤回入口** —— **2026-11-03 订正：此前写的「C ABI 的三值表达不了撤回」是错的** —— Core 侧本来就只认三值（`revoked ≡ denied(2)`），而 **Unity 的 C# 宿主自己就持有业务态**（只把 `denied(2)` 传给 Core）→ **撤回在这一层是可以表达的**。真正缺的是：① **C# 适配器的同意钩子**（对齐两端 `RoConsentHook`）+ 宿主**留住成功初始化的适配器实例**；② **遥测的 int → string 映射要认第 4 个值 `revoked`**（`ro.consent.state` 的 `state` 字段**合同本来就允许** `revoked`）；③ **本机没有 .NET / Unity 工具链** → 写出来的 C# **无法本地编译**，只能由 Unity CI 收口（该作业**首跑结果待确认**）→ **这一路不需要改 C ABI 合同**，但**缺本地编译证据**；❌ **Unity（C#）宿主没有同意超时计时器** —— ⚠️ **2026-11-04 订正**：此前的说法（「C ABI 没有 `consent_timeout_ms` → 拿不到等待上限 → 要等 C ABI 合同决定」）**已作废** —— C ABI 现已新增 `ro_core_session_consent_timeout`（`RO_CORE_ABI_VERSION` 3 → 4），**全链已通**（Swift 导出 → C 头 ×2 → `.mm` 的 `ro_unity_consent_timeout` → C# 名字表 / `IRoCoreBridge.GetConsentTimeoutMs` / `RoOrchestrator.ConsentTimeoutMs`；Android 侧是 `.java` 的 `consentTimeoutMs(long)`）。⚠️ **plan 契约版本 `core_abi_version` 保持 3 → 冻结向量未失效**（两个版本号已拆成两条独立断言，见 `tools/selftest_c_abi.py` 的 M11 / M12）。**剩下的**只有 C# 侧的 **计时器本体**（`RoConsentWait` 的 C# 版 + `tick()`）—— 本机 **无 .NET / Unity 工具链** → C# **无法本地编译** → 只能由 Unity CI 收口；✅ **同意超时计时器（Kotlin / Swift 两端本轮完成）** —— `RoConsentWait`（两端同名，公开成员逐条对应）+ `RoOrchestrator.tick()`（两端同名）；超时上报**一条** `ro.consent.state`（`state=unknown` / `reason=consent_unknown`），**不改** Core 的同意值（G-4）、**不碰** `skipped_mask`、**不**重新评估 → 新增不变量 **G-13**） |
| T2.4 | 把门闩语义作为**白名单**喂给扫描器（复用 T0.9 的 `bypass-scan`，不另起扫描逻辑） | M2 | T2.1,T0.9 | `crates/ro-scan/src/whitelist.rs`（R1 角色 → R2 编排器符号 → R3 同意状态 → R4 泛化词 → R5 兜底）+ `fixtures/source/`（**30 条语料** + manifest v2）+ 集成测试门禁 `crates/ro-scan/tests/fixture_corpus.rs` | **部分实现**（**误报 <2% 需真实客户语料**——合成语料证明不了这个数） |
| T2.5 | 网络层验证：未同意时追踪类 SDK 零请求（mitmproxy / Charles 抓包） | M2 | T2.1,T2.2 | 验收证据为抓包记录，**不入公开仓** | **受阻（需真机或客户）** |
| T2.6 | 门闩 + 调度器集成测试（拒绝 → 跳过 → 正常启动 → 改选热生效） | M2 | T2.3,T2.5 | `core/kotlin/src/test/kotlin/com/ro/test/HostTest.kt`（含「门闩回升：先拒绝后同意 → `skipped_mask` 清空、SDK 重新初始化（热生效）」用例） | **部分实现**（**抓包环节需真机**） |

---

## M3（W7–W8）· 宿主适配 + 前 3 个 SDK 适配器

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T3.1 | Unity Adapter：`RuntimeInitializeOnLoadMethod` 挂载 + IL2CPP 桥（JNI / ObjC） | M3 | T1.5 | `core/bindings/unity/`（Runtime / Editor / Plugins Android+iOS / Interop / Tests）、`core/bindings/unity-ci/`（TestProject，**在包目录之外**）、`.github/workflows/unity-tests.yml`（**真编译那两半的 workflow**）、`core/bindings/unity/tools/check_unity_conformance.py`（**23 项静态检查（C1–C23）/ 314 条断言**）+ `selftest_conformance.py`（注入缺陷自检 **39/39 全部抓到**）、`docs/onboarding/unity.md`；**静态一致性那一半已接进 `ci.yml` 的 `unity-static-conformance` 作业**（**不需要 Unity，也不需要 licence**，本机实测 314 项断言 / 0 违规） | **部分实现**（✅ **2026-10-30：C# 层第一次被真编译器编译** —— 本机 Unity 6000.6.7f1 + Personal licence，EditMode **26/26 全绿**；真跑挖出 7 处只有编译/运行才能发现的缺陷（4 处代码 + 3 处结构性）并已修复。✅ **2026-10-31：GitHub 上的 Unity CI 首次全绿** —— `2022.3.62f1` 上 **EditMode 与 IL2CPP 两个作业都真跑并通过** → **IL2CPP / PlayMode 后端闭合**（本机没装 IL2CPP 模块，那条路**只有 CI 能验**；本机担心的 6000 vs 2022.3 **版本差异也没成为问题**）。**仍未闭合**：另外两个 Unity 版本（2021.3 / 6000）—— ✅ **三版都有 il2cpp 镜像**（2026-10-31 逐个探测 registry）：`2021.3.45f2` / `2022.3.62f1` / `6000.3.25f1`（**当前 LTS**）；⚠️ 上一版记的「`2021.3.62f1` 没有 il2cpp 镜像」是**误判** —— 真因是**那个版本号从来没发布过**（2021.3 最后是 45f2），**2021.3 本身有 il2cpp 镜像**。**GitHub 上的首跑结果已闭合**（workflow 已接进 `.github/workflows/unity-tests.yml`，第一轮只跑 `2022.3.62f1` 验 licence 通路，绿了再放开矩阵 —— ✅ **2026-10-31：矩阵已放开成三个版本**（用户拍板）：`2021.3.45f2` / `2022.3.62f1` / `6000.3.25f1`（两个 licence 作业**都**改成三版本，`max-parallel: 1` 与 `needs: [unity-editmode]` 两道串行闸保留）；两条新承诺由 **C23** 机械钉住：① 两个 licence 作业的版本表**逐项一致**；② **每个**作业的矩阵都必须覆盖 `package.json` 声明的最低支持版本 `2021.3` —— **逐作业**判定（不是并集，否则「删掉一个作业的最低版本」照样能过）；licence 串行化由 **C18** 守住三道闸（**C18** 另守住「矩阵里不得出现**从来没发布过**的版本号」—— `2021.3.62f1` 就是把 `2022.3.62f1` 复制粘贴写错的），**磁盘余量与失败诊断由 C19** 守住，**check run 权限由 C20** 守住——2026-10-30 第二次首跑实测：镜像**确实拉成功了**（daemon 日志 `image pulled` + digest 与 registry 独立验到的 index digest **一致**，容器随后还跑了 5 分钟）→ `Unable to find image … locally` **不是错误**，它是 docker 的**必现提示行**，真错在 **Unity 那一步**；同时查明 GameCI 的 action **默认**用 `${{ github.token }}` 建「Test Results」check run，缺 `checks: write` 会 **403** → **测试过了作业却红**；第三次首跑拿到 Unity licensing 日志 → 真因是 **`UNITY_LICENSE` secret 里存的是 base64**，而 GameCI 会把它**原样**写成 `UnityLicenseFile.ulf` → Unity 报 `Cannot load ULF license: Data at the root level is invalid. Line 1, position 1.`（base64 第一个字符不是 `<`）→ 已在 workflow 里**先解码 + 校验 XML**（**C21** 守住）；**第四次首跑**（licence 已经解码对了）<br>又轮到下一个：`Invalid value. Matching delimiter not found 'RO_LIC_EOF'` →<br>`.ulf` 原文**结尾没有换行符** → heredoc 的结束分隔符**粘在 `</root>` 后面**<br>→ 已在 workflow 里**补换行 + 自检「结束分隔符必须恰好独占一行」**，<br>并修好**末行未被遮蔽**（**C22** 守住）；**第五次首跑 → 全绿**：`.ulf` 的结尾换行修好后，**EditMode 与 IL2CPP 两个作业都真跑并通过**）） |
| T3.2 | 原生 Android Adapter（供 Cocos / 自研使用） | M3 | T1.5 | `adapters/adapter-api/`（**SPI 唯一真源**）、`adapters/adapters/`（8 个适配器 + registry）、`adapters/stubs/`、`adapters/conformance/`、`adapters/testkit/` | **部分实现**（**「纯 Android 工程一行代码接入」需 Android SDK 验证**） |
| T3.3 | AppsFlyer 适配器（含 ATT 门闩集成） | M3 | T2.1,T3.1 | `adapters/adapters/ro-adapter-appsflyer-android/`、`.../ro-adapter-appsflyer-ios/`（代码已就位） | **受阻（需真机或客户）** |
| T3.4 | AppLovin MAX 适配器 | M3 | T2.2,T3.1 | `adapters/adapters/ro-adapter-max-android/`、`.../ro-adapter-max-ios/`（代码已就位） | **受阻（需真机或客户）** |
| T3.5 | OneSignal 适配器 | M3 | T3.1 | `adapters/adapters/ro-adapter-onesignal-android/`、`.../ro-adapter-onesignal-ios/`（代码已就位） | **受阻（需真机或客户）** |
| T3.6 | Firebase Analytics 适配器 | M3 | T3.1 | `adapters/adapters/ro-adapter-firebase-analytics-android/`、`.../ro-adapter-firebase-analytics-ios/`（代码已就位） | **受阻（需真机或客户）** |
| T3.7 | 适配器规范文档 + 适配器 SDK 模板工程（新增一个 ≤2 人天） | M3 | T3.3–T3.6 | `spec/adapter-interface.md`、`adapters/adapter-sdk/`（模板工程）、`adapters/conformance/`（行为一致性套件）、`adapters/testkit/` | **部分实现**（**「≤2 人天实测」未实测**） |
| T3.8 | 双端真机兼容测试（低配机优先：Android ≤4GB RAM / iPhone ≤iPhone XR 档） | M3 | T3.3–T3.6 | 测试脚本与报告，**不入公开仓** | **受阻（需真机或客户）** |
| T3.9 | 登录态来源抽象（`onLoginChanged(state)`，≥3 种来源可注入） | M3 | T1.5,T2.1,T2.2 | Kotlin：`core/kotlin/.../login/`（`RoLoginSource` push + 客户回调 / token 存在性 / 宿主轮询 3 种形态 + `RoLoginCoordinator` 归一化 / 转发 / 条件超时）；Swift：`core/swift/Sources/RoLogin/`（**对等移植**）；形态档案 `docs/client-profiles.md` | **部分实现**（两端组件齐备 + 对等门禁锁定；✅ **Swift 代码本机已编译并跑通测试**） |

---

## M4（W9–W10）· 预算闸门 + 崩溃隔离

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T4.1 | 运行时预算执行器：init 累计预算 + 单项超时 + 预算耗尽降级 | M4 | T1.5 | `core/kotlin/.../host/BudgetExecutor.kt`、`core/swift/Sources/RoCoreHost/BudgetExecutor.swift` | **已实现**（✅ **2026-11-04：Kotlin 端 `0` 预算的语义订正为「不限」** —— 此前 Kotlin 把 `BudgetExecutor(0)` 判成「**已耗尽**」，而 Swift 的 `unlimited`、Kotlin 自己的 `UNLIMITED` 常量、以及 Unity 的 C# 注释（**「与 Kotlin 的 `BudgetExecutor.UNLIMITED` 一致」**）**都说是「不限」** → 一份 `init_budget_ms = 0` 的计划在 **Android 端一个 SDK 都初始化不了**、在 iOS 端照常初始化。**三端现在同口径**；Kotlin 侧那条「预算耗尽 → 不再 init」的用例原先用 `BudgetExecutor(0)` 来造耗尽 → **把缺陷行为锁进了测试**，现改成**真的**耗尽一份预算） |
| T4.2 | CI 性能闸门：`ro-cli perf-gate` 子命令 + 阈值判定 + CI 门禁（冷启动 / 包体 / 内存） | M4 | T0.4,T0.5 | `crates/ro-cli/src/cmd_perf.rs`、`scripts/perf-gate.sh`、`scripts/check-perf-gate-selftest.sh`（**闸门失败路径自检**：真机报告不存在时 perf-gate 只走 SKIP 分支，「它能不能拦住回归」此前一次都没被执行过；现用合成报告把超标 / 缺字段 / 达标三条分支都跑一遍，并断言输出**点名了指标与阈值**）、`harness/PERF-REPORT-SCHEMA.md`、`harness/{android,ios}/thresholds.yaml`；失败余量 + 绝对阈值 + 方差判定 | **部分实现**（**需真机产出的 `perf-report.json` 才能真正触发判定**——但**闸门自身的失败路径已用合成报告验证过**；✅ **2026-11-04：闸门本体已接进 CI**（`boundary-assertions` 作业）—— 普通 CI 没有真机报告 ⇒ **显式 SKIP**（**不是**「测过了」），但**万一有人把一份报告提交进仓，它会真的去比阈值**，而不是没人看） |
| T4.3 | Health Guard：Java/OC 异常隔离 + 单 SDK 熔断 + 降级动作 | M4 | T1.3 | `core/kotlin/.../host/HealthGuard.kt`、`core/swift/Sources/RoCoreHost/HealthGuard.swift` | **已实现** |
| T4.4 | Native crash 熔断：检测 + 上报 + 下次启动禁用该 SDK | M4 | T4.3 | Kotlin：`core/kotlin/.../govern/`（`CrashSignal` / `CrashStateStore` / `CrashCircuitBreaker` / `RoStackDigest` / `RoAlertSink`）+ `host/SdkDisableGate.kt`；Swift：`core/swift/Sources/RoGovern/`（**对等移植**）；**native**：`core/android-native/`（POSIX 信号处理器 · 崩溃现场文件 · JNI 桥） | **部分实现**（native 信号处理器 **源码已交付**：`core/android-native/` + 合同 `spec/crash-handler.md`；纯 C 核心单测 45 条本机全绿、JNI 与 Java 编译通过；✅ **2026-11-03 订正：Android NDK 构建这一环早已闭合** —— 上一版写的「本机与 CI 均无 NDK」是**过时**的：CI 的 `native-crash` 作业装 NDK r26.3.11579264 + CMake 3.22.1 后**真编出 aarch64 的 `libro_crash.so`** 并核对 18 个 JNI 导出符号（门禁日志 `[PASS] Android NDK 构建通过（libro_crash.so · aarch64 · 18 个 JNI 导出符号）`）；本机也装了同一套 NDK + CMake，`scripts/check-crash-native.sh` 的五层里 ①②④⑤ **全 PASS**（只有 POSIX 信号处理器那一层受环境限制）。**未闭合**：真机验证（没有任何 CI 能替代真机）） |
| T4.5 | 远程降级与开关（云端下发 kill-switch，≤60s 生效） | M4 | T1.5 | 端上：Kotlin `core/kotlin/.../govern/RemotePolicy*.kt` + `SdkDisableRegistry.kt`；Swift `core/swift/Sources/RoGovern/`（**对等移植**）；下发服务：**私有仓** `ro-cloud/crates/rocloud-dispatch/`（静态段不可变守卫 + 动态段 4 旋钮白名单 + 越权 409 + 审计 + 60s 轮询契约 + 离线兜底） | **部分实现**（**「≤60s 实际生效」需真机**） |

---

## M5（W11–W12）· 真机验证 + 商业化准备

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T5.1 | 2–3 个真实游戏接入 RO（试点，跑通完整发版周期） | M5 | T3.3–T3.9,T4.1–T4.5 | 客户工程，**不入公开仓** | **受阻（需真机或客户）** |
| T5.2 | 效果归因报告：试点接入前 vs 接入后对比（p50 / p95 / 包体 / crash-free） | M5 | T5.1 | 报告含客户数据，**不入公开仓** | **受阻（需真机或客户）** |
| T5.3 | 接入文档：5 分钟快速接入指南 + API 参考 + 故障排查 + 客户侧签名校验片段 | M5 | T5.1 | `docs/onboarding/quickstart-5min.md`、`docs/onboarding/README.md`、`docs/onboarding/unity.md`、`docs/client-profiles.md` | **部分实现**（**「没参与开发的工程师 ≤1 小时接入」需实测**；✅ **2026-11-03 做过一次「文档 ↔ 实现」逐条对账**，修掉三处：① **「撤回」原先被写成「拒绝」**（`onConsent(DENIED)`）→ 与 `spec/gate-semantics.md` §5.4 直接冲突（撤回要停用**已初始化**的 SDK、遥测记 `revoked`）→ 已改成**独立入口**并补了 denied / revoked 对照表；② Android / iOS 那两段引用的是 **v1 对外门面**（`RoOrchestrator.instance` / `ROOrchestrator.shared` / `install()` / `onConsent()`），而**本仓库当前版本 `0.1.0` 并没有那一层**（仓里只有内部宿主 API：Kotlin `com.ro.core.host.RoOrchestrator` / Swift `RoCoreHost.RoOrchestrator`，**没有单例、没有 `install()`**）→ 已加**版本适用范围横幅**（写明「哪几节现在能用、哪几节是目标形态」），而不是把内部 API 写成对外合同；③ `docs/client-profiles.md` 里 3 处类名同样指向那层不存在的门面 → 已改成**真实的**全限定名；Unity 那篇用的**本来就是**真实存在的 C# API（`RoUnityRuntime.Instance.Orchestrator.OnConsentChanged`）→ 未动） |
| T5.4 | 云端控制台 v0：策略下发 + 性能看板 + 告警 + 运行期内容通道客户端接口 | M5 | T1.5,T4.5 | 私有仓 `ro-cloud/crates/rocloud-console/`（每 SDK 耗时 / 时机 / 结果 + 告警页 + 审计 + 策略下发转发）+ 端上内容通道接口 `core/kotlin/.../content/RoContentChannel.kt`；Swift `core/swift/Sources/RoContent/`（**对等移植**） | **部分实现**（**「≥1 个试点客户主动打开看板 ≥3 次/周」需客户**） |
| T5.5 | 定价模型与商务材料（1 页定价说明） | M5 | T5.4 | **含商务信息，不入公开仓** | **受阻（需真机或客户）** |
| T5.6 | v1 复盘 + v2 范围确定（哪些假设被证伪、v2 是否做多商店出包编排） | M5 | T5.1–T5.5 | 闭源仓 `doc/phase-1-retrospective.md`（**含内部信息，不入公开仓**）：§3 列出 **23 条被证伪的假设**（归纳为 6 种错误模式 + 6 条教训）、§8 给出 v2 范围结论（**多商店出包编排暂不投入** —— 从「既定排期」降级为「有前置条件的候选」，附两道启动条件） | **已实现**（三个交付项完成 2 个；**「真实客户原话」有意留空** —— T5.1 / T5.2 尚无客户数据，编出来比空着更糟） |

---

## 逐条验收中仍未闭环的子项

**已标 `已实现` 的任务里，仍有下列子项拿不到本机证据**——它们不是"没做"，而是"证据必须来自别的地方"：

| 任务 | 未闭环的子项 | 证据来源 |
|---|---|---|
| T1.5 | plan 装配耗时 <1ms | 真机基准 |
| T1.8 | 归因误差 ≤±10ms | 真机（与 T0.4 同批测量对比） |
| T2.3 | ① **Unity（C#）宿主**的撤回入口 —— **不必改 C ABI**（C# 宿主自己持有业务态，Core 侧仍传 `denied(2)`）；缺 C# 适配器同意钩子 + 留住已初始化实例 + 遥测映射认 `revoked`；② **Unity（C#）宿主**的同意超时计时器 —— ⚠️ **2026-11-04 订正**：「上限拿不到 → 要等 C ABI 合同决定」**已作废**（C ABI 已加 `ro_core_session_consent_timeout`，全链已通）；剩下的是 **C# 计时器本体** | ① **Unity CI 编译验证**（本机无 .NET / Unity 工具链 → 写出来的 C# **无法本地编译**；该作业**首跑结果待确认**）——**不需要合同决定**；② **C# 计时器本体** + Unity CI 编译验证（**C ABI 合同已不再卡**）。**Kotlin / Swift 两端 ①② 本轮均已完成并有宿主单测** |
| T4.1 | 100 次启动中预算判定误触发率 <1% | 真机 |
| T0.11 | 三处硬前置（T0.7 / T0.9 / T6.1）的联合校验 | T6.1 落地后 |

> ⚠️ **T2.3 这一行是 2026-11-03 新加的** —— 它把一条**一直存在、但台账没写**的缺口摆到了明面上：
> 门闩规范要求宿主区分「拒绝」与「撤销」，而**三端宿主都只认 Core 的三值同意态**。
> 与上面几行不同，**这一行不需要真机**（纯宿主逻辑 + 单测）→ 属于本机可闭合的那一类。

---

## 受阻任务一览（为什么标受阻）

| 任务 | 缺什么 | 谁能解 |
|---|---|---|
| T0.4 / T0.5 / T1.10 | Android SDK + 物理设备 / macOS + Xcode + 物理设备 | 设备农场 CI（主计划 M0/M1 的前置条件） |
| T0.6 / T0.10 | 2 家试点游戏的 release 包 + 书面确认 | 商务（PM） |
| T2.1 / T2.2 / T2.5 / T2.6 | Xcode / Android SDK + 设备 + 抓包环境 | 同上 |
| T3.1 | Unity Editor + `UNITY_LICENSE` secret + 三个 Unity 版本 × Mono/IL2CPP 矩阵 | Unity CI（`.github/workflows/unity-tests.yml` 已就位，**首跑结果待确认**） |
| T3.3 – T3.6 | 真实第三方 SDK 二进制 + 真机（字节码断言与抓包验证）——**适配器代码已就位，缺的是验收证据** | 适配器 owner + 真机环境 |
| T3.8 | 低配真机（Android ≤4GB RAM / iPhone ≤iPhone XR 档） | 设备农场 |
| T5.1 / T5.2 | 2–3 个真实游戏 + 完整发版周期 | 商务 + 客户 |
| T5.5 | 客户付费意向（LOI 或付费试用） | 商务 |

> **「受阻」指的是验收证据拿不到，不是设计不成立。** 例如 T3.3–T3.6 的适配器代码已经在仓里，
> 但「未同意时 `AppsFlyerLib.init` 未被调用」这条断言需要真实 SDK 二进制 + 真机 + 字节码检查，
> 本环境一样都给不了——**没有证据就不标完成**。
>
> T0.9 的发布签名链（**cosign keyless 签名 + SLSA provenance**）**已在 `release.yml` 接好** ——
> 签名、provenance、verify 三段都在，verify 失败会让整条流水线失败。
> 剩下的是 **CI secret（Sigstore OIDC）与第一次打 tag**，本环境拿不到 ——
> **签名校验就绪前不得发布产物**（ADR-007 硬规则 3）。
>
> **私有期的供应链强度是刻意降低的，且开关由仓库可见性驱动**
> （`REPO_IS_PUBLIC: ${{ github.event.repository.visibility == 'public' }}`）：
> 仓库还私有时，provenance 作业**整个不跑**、cosign **不写 Rekor** ——
> 因为 Rekor 条目里带着 Fulcio 证书，证书里有仓库 URI，写进去就是**永久公开**。
> 仓库开放后完整供应链证明**自动恢复**，不依赖任何人记得把开关改回来。
> 私有期用**仓库自有密钥**而不是 keyless，是因为 keyless 有两个不可接受的后果：
> ① keyless 证书带公开 CT 日志的 SCT → 证书里的仓库 URI 会进公开的**证书**透明日志
> （crt.sh 之类可检索）→ **关掉 Rekor 关不掉这一条**；
> ② 没有 tlog 条目就没有时间锚 → 证书过期后签名就验不过（**不是永久可验**）。
> 自有密钥**同时解决两条**：不产生证书 → 不进任何公开日志；没有证书 → 没有过期。
> 信任锚是仓内的 `release/cosign.pub`（可审阅）；私钥只在 GitHub Secret 里，不落仓。

---

## 机器门禁清单（改代码，而不是改断言）

边界纪律要成立，就得**每次 `cargo test` 都自动检查**，而不是靠人记得跑脚本：

| 门禁 | 位置 | 检查什么 |
|---|---|---|
| 产物无私有仓引用 | `crates/ro-cli/tests/public_boundary.rs` | 编译出的 `ro-cli` 二进制 + 公开源码树 + **文件名** 里都不出现私有仓名的 5 种写法 |
| 产物无经验判断字段名 | 同上 | 二进制里不出现 `init_cost` / `suggested_trigger` / `regional_risk` / `maturity_score` 等（构建期剪枝保证） |
| 适配器 SPI 只有一份定义 | `crates/ro-scan/tests/spi_uniqueness.rs` | `com.ro.adapter` 全仓唯一，且全部位于 `adapters/adapter-api/` |
| 语料与清单一致 | `crates/ro-scan/tests/fixture_corpus.rs` | manifest 逐条断言，且**没有未登记的 fixture** |
| 跨端 golden 一致 | `scripts/check-golden.sh` | **Kotlin / Swift / TypeScript 三端**输出逐字节相同（**优先跑真的 Swift runner**；Swift runner 尚未构建时退回 Python 镜像，并打印「镜像**不**证明 Swift 能编译」；**TypeScript 缺席时只少比一端**、其余端照常比对 —— 不能因为「少一端」就让整项变成跳过）；⓪ **参考实现 ↔ 冻结向量**（`tools/gen_core_vectors.py` 是 `spec/core-abi.md` §5.1 的可执行孪生体，此前**没有任何检查比对过两者** → 改了参考实现不改向量会**静默**通过）+ **契约自检**（Core 可产出的 action/reason 闭集 —— `login_pending(3)` / `budget(4)` / `circuit_open(5)` / `disabled(6)` **归宿主**；用例数 ≥100；四类边界覆盖）+ **文档计数漂移探测**（文档里出现的**向量数 / 用例数 / 闩锁冲突数 / 故意非法向量数**必须与真源一致；写法必须带标签或限定词，否则分不清说的是哪一族）+ **12 条变异**自检（含 **2 条负向对照**：无关的计数与历史增量**不许**被误报） |
| **TypeScript 端 Core（第三份实现）** | `scripts/check-typescript.sh` + `tools/check_typescript.py` + `tools/selftest_typescript.py`（第 27 项） | **第三份**实现（Web / 小游戏端，Phase 2 的 T7.1）：① 断言 `ci.yml` 里**恰好一处**接了它（接线断了没人会注意到）；② **ABI 枚举常量与 Core 公开成员三端逐条对账**（TS ↔ Kotlin ↔ Swift —— 「两端都是 3」这件事此前**没有任何检查**保证过；符号按**作用域分层**抽取，函数体里的局部变量**不算**公开成员；端特有成员走**显式白名单**，不登记就报红）；③ 单测**真跑**且**真实用例数 > 0**（`node --test` 的退出码 0 ≠ 跑了测试 —— 更隐蔽的是**空测试文件**会被 Node 记成「一条通过的测试」，所以必须把「文件级占位」与「真实用例」分开数）；④ golden runner **真产出**且行数 == 向量里的用例数（只看退出码会被「入口没触发」骗过去 —— 本仓真踩过：`file://` 手工拼路径在 Windows 上少一个斜杠 → 入口永不触发 → 退出码 0、输出文件不存在）；⑤ `tsc --noEmit`（本机没 tsc 时**显式 SKIP** 并点名由 CI 的 node job 闭合，不假装通过）—— **入口用包内真实入口 `node_modules/typescript/bin/tsc`**，**不选 `.bin/tsc`**：后者是 npm 的**平台相关派生产物**（Linux 符号链接 / Windows cmd shim / 被拷贝或解引用后的普通副本），它内部那条 `require('../lib/tsc.js')` 的**解析基准是「文件自己所在的目录」** → 副本落在 `.bin/` 就找不到 `node_modules/lib/tsc.js` → 加载失败（2026-11-03 CI 首次真跑踩到）。配自检 **19 条变异**（**19/19 全中**），其中 **M12 重新注入「入口失效」**（**且必须与平台无关** —— 历史形态只在 Windows 显形：POSIX 上手工拼的 `file://` **恰好**拼对 → 变异在 Linux 上根本不生效 → CI 上判「这条变异没被抓住」）、**M16 三端同时漂移**（静态对账与自洽单测**都看不出来**，只有冻结向量的 `expect` 能兜住）、**M18 哨兵被摘掉 → 递归必须当场报红而不是无限套娃**、**M19 类型检查入口又依赖 `.bin/tsc` 形态 → 必须红**（自检的临时树**主动**把 `.bin/tsc` 造成最坏形态，让「门禁不依赖 `.bin` 形态」这条性质在任何平台都被本地基线覆盖） |
| **`@ro/cocos` 绑定包（T7.3 · Cocos Creator 3.x 的 JS 层绑定）** | `scripts/check-cocos-binding.sh` + `tools/check_cocos_binding.py` + `tools/selftest_cocos_binding.py` + `core/bindings/cocos/tools/plan-runner.ts` | ① **CI 接线**：断言 `ci.yml` 里**恰好一处**调用它（**注释行不算** —— 否则「在注释里解释这道门禁」会被判成「接了两次」）；② **参考实现 ↔ 冻结向量**：`tools/gen_plan_vectors.py --check`（Python 参考**编码器**重新生成一遍 + 文档计数漂移探测 + **22 条拒绝分支每一条都要被覆盖过**）；③ **跨端对账**（本门禁最要紧的一环）：TS 解码器解出来的结果 ↔ `golden/plan/vectors.json` 的 `expect`。⚠️ **为什么不能「让各端自己测自己」**：TS 端若只用「TS 构造器 → TS 解码器」自测，它证明的只是「TS 跟自己一致」—— 而 TS 编码侧的布局理解与 Python 参考编码器**不一致**时它照样全绿；→ ③ 把 **Python 编码出来的字节**喂给 **TS 解码器**。**这一层第一次真跑就抓到 4 处真缺陷**（全在参考编码器一侧：`entry_count` 参数**根本没接上**、`requires_mask` 那条向量实际编码出**合法**掩码、另两条的期望关键词与字节**实际命中的分支**对不上）—— 没有它，TS 解码器会被**改成**去迎合错误的期望值；④ **plan 布局常量四方对账**（Python ↔ Kotlin ↔ Swift ↔ TypeScript；某一端把常量改名 / 内联推导 / 删了 → 当场报红并点名是哪一端缺了）；⑤ **包契约**：`package.json` 的形状（零运行时依赖 / `private` / ESM / exports）+ `src/` 的「**零原生桥**」静态扫描（`node:*` / `require(` / `process.*` / Cocos 的 `cc` 模块 —— **零例外**，因为 runner 已放进 `tools/`）；⑥ **单测真跑**（退出码 0 ≠ 跑了测试 —— 空测试文件会被 Node 记成「一条通过的测试」→ 复用 `check_typescript.py tap` 的两条独立算法交叉对账）；⑦ **类型检查**（`tsc --noEmit`，入口用**包内真实入口** `node_modules/typescript/bin/tsc` 而非 `.bin/tsc`）；⑧ **变异自检 21 条**（注入缺陷 → 每一轮都必须报红**并点名正确的理由**；含 **3 条负向对照** —— 无害改动不许被误报，**会误报的门禁比没有门禁更坏**） |
| **Web 端适配器（T7.5 · GA4 / Facebook Pixel 的 TS 变体）** | `scripts/check-web-adapters.sh` + `tools/check_web_adapters.py` + `tools/selftest_web_adapters.py` + `tools/tsscan.py` | ① **CI 接线**：`ci.yml` 与 `scripts/run-all.sh` 里**各恰好一处**调用它（**注释行不算** —— 否则「在注释里解释这道门禁」会被判成「接了两次」）；② **枚举表自洽** + **web 平台这一族真的存在**（每个 web SDK 都必须有 `platform=web` 的初始化锚点，否则「这个 SDK 在 Web 上怎么初始化」没有结构化事实）；③ **三方对账**：**目录名 ↔ `adapter-enum.json` ↔ 源码里的 `sdk_id` 常量**逐条对上，且**枚举表登记的初始化锚点必须真的被调**（判「调用点上的实参」而不是「这个字面量出现过」—— 后者会被「适配器里还留着别的同名字符串」骗过去）；④ **SPI 全仓唯一真源**（`RoAdapter` 接口全仓只允许有一份；扫描范围是**全仓**而不是某个子目录 —— 只扫一部分 = 断言比它声称的弱）；⑤ **适配器红线扫描**（R1 不得自行判断同意 / R2 不得读系统时钟 / R3 不得自己发请求 / R4 不得按 `sdk_id` 分支 / R5 不得调用别的 SDK；**只扫 `src/`** —— 红线是关于**出货代码**的约束，而 `test/` 本就该能自由谈论「同意」「时钟」）；⑥ **「初始化时机可编排」的端到端用例**（同一份计划里 GA4 的 trigger 是 `consent`、Facebook 是 `firstFrame` → 同意那一刻只初始化前者、首帧到达才初始化后者 —— 这就是验收标准本身的字面含义）；⑦ **单测真跑**（三个包：两个适配器 + 编排端到端；真实用例数 > 0，空转报红）+ **类型检查**（`tsc --noEmit`，入口用包内真实入口而非 `.bin/tsc`）；⑧ **变异自检 31 条**（注入缺陷 → 每一轮都必须报红**并点名正确的理由**；含 **7 条负向对照** —— 注释里的违规字样、`test/` 里的违规字样、无害改动**都不许**被误报，**会误报的门禁比没有门禁更坏**） |
| Swift 模块依赖自洽 | `core/swift/tools/check_swift_imports.py` | 读 `Package.swift` 拿每个 target 的依赖表；`import` 了未声明的模块 → 失败（18 target / 60 文件） |
| Swift 分隔符配平 | `core/swift/tools/check_swift_braces.py` | 剥掉字符串与注释后括号是否配平（61 文件） |
| 跨端组件对等 | `core/swift/tools/check_platform_parity.py` | Kotlin 组件层每有一个类型，Swift 就必须有一个（4 包 / 52 类型 / 52 已对应）；另加**适配器同意钩子**（`RoConsentHook`）两端方法**逐条对应** —— Kotlin 端一直有，**Swift 端 2026-11-03 才补上**（此前 iOS 侧**连停用通道都没有**，§5.4 那条承诺无处落地）；两端方法名一旦漂移，宿主那端只是 `as?` 判一次 → **静默 no-op**，所以要钉死；另加**同意等待计时器**（`RoConsentWait`）两端**公开成员逐条对应**（`host` 包不在类型级对照范围内）—— 一端漂移 → 那一端的超时**永远不会发生**，而超时**不改任何行为**（只少一条 `ro.consent.state`）→ **没有任何机制会发现**；两条比对都带**负向对照**（把一端改名后必须判为不一致，否则「检查本身坏了」→ 当场判红） |
| **遥测线格式三方对账** | `scripts/lib/telemetry_wire.py`（由 `scripts/check-telemetry-wire.sh` 包装） | 规范 §3 字段字典 ↔ Kotlin `TelemetryPayload` 属性类型 ↔ Swift `payload.set` 实参形态，逐字段比对（33/33/33）；**未知实参形态一律判失败**，绝不静默放过 |
| **C ABI 四方对账 + 两个版本号各自闭合** | `scripts/check-c-abi.sh` + `core/swift/tools/check_c_abi.py` + `tools/selftest_c_abi.py` | Swift 导出 ↔ C 头（真源）↔ Unity 头（**逐字节副本**）↔ `.mm` 转发层 **四方对账**（符号集合双向相等 + 每个签名的参数个数 / 类别 / 基本类型 / 返回类型相同）；**两个版本号各自闭合** —— ① **C ABI 版本**（C 头 ↔ Swift ↔ `spec/c-abi.md`）② **plan 契约版本**（`spec/core-abi.md` ↔ `plan-layout.md` ↔ Kotlin ↔ Swift ↔ C# ↔ Rust，**六方**）。⚠️ **2026-11-04**：此前是「C 头 == Swift == `core_abi_version`」**三方强制相等** —— 把两个**互不相干**的版本号绑在一起 → 给 C ABI 加一个只读 getter 也被迫升 plan 契约版本 → 全部冻结向量 + 三端全废；现在拆成两条独立断言，**plan 契约版本保持 3**（冻结向量未失效）。配自检 **12 条变异**（**10 条单点漂移**必须红且**点名对应的那一族**、**M11 / M12 两条整族升级**必须证明**另一族仍然全绿**，**12/12 全中**）—— 自检第一次运行就抓出一个**真缺陷**：检查器里 `os.path.relpath` 以 **CWD** 为基准，跨盘符（临时树 `C:` / 仓 `D:`）直接抛 `ValueError` 崩掉，而那条路径**从没被真跑过** |
| Unity 绑定静态一致性 | `core/bindings/unity/tools/check_unity_conformance.py` | **23 项检查**（C1–C23）/ **320 条断言**；`selftest_conformance.py` 注入缺陷自检 **39/39 全部抓到** |
| **Kotlin 语句覆盖率（棘轮）** | `scripts/check-kotlin-coverage.sh` + `scripts/lib/kotlin_coverage.py` | 给 `roTest` 挂 **JaCoCo agent** → 出 XML 报告 → 断言**语句覆盖率**不低于**棘轮**（**当前 0.95**，防回退；实测 **97.41%** = 2368/2431 行）；⚠️ **棘轮已抬到 0.90 验收线之上** → 门禁从此**真的会守住 0.90**，不再只是「打印缺口」。⚠️ JaCoCo **不进仓**（二进制 + 自带许可证 + 公开仓要求离线可构建）→ 没有它时**显式 SKIP**，由 CI 的 **kotlin** job 闭合。⚠️ **路径必须用 `-Dro.jacoco.agent=` / `-Dro.jacoco.cli=` 传**（不是只靠环境变量）——Gradle **daemon 的环境变量是启动时的快照**，复用 daemon 时不刷新 |
| **遥测线格式第 4 轮：`wireformat`** | `scripts/lib/telemetry_wire.py`（同一脚本的第四轮） | 规范 §6.5 条款锚点齐全；两端**顶层键集合** ⊆ 服务端可接受键（36 个）且**两端完全相同**；公共必填（`session_id`/`seq`/`t_mono`/`t_wall`）与三个传输层字段（`event_id`/`spec_version`/`event_type`）必须在顶层；顶层**不得**出现嵌套信封键（`payload`/`fields`/`data`/`body`）；`severity` 不得上线；`spec_version` 在规范标题 / Kotlin 常量 / Swift 常量**三处相等** |
| **线格式冻结向量（三端各自断言）** | `golden/telemetry/wire_format_vectors.txt` + Kotlin `WireFormatVectorTest.kt` + Swift `WireFormatVectorTests.swift` + 闭源仓 `wire_format_test.rs` | 10 条向量覆盖全部 8 个事件类型；Kotlin / Swift 逐键比对自身产出；**服务端那一端是端到端解码断言**（喂进去必须 0 拒收 0 丢弃）——这是「真机数据到底收不收得到」的唯一直接证据 |
| **Swift 包「能不能编译 + 测试过不过」** | `core/swift` 的 `swift build --build-tests` + `swift test`（CI 的 **swift** job，现已由下一行那道门禁接管） | 9 个 test target / **185 个测试 / 0 失败**（实测：按 XCTest 每个 target 的 `Executed N tests` 求和，另用「逐条用例行」独立数一遍，两条算法必须相等）。⚠️ **此前该包从未被任何编译器编译过**（旧的 SwiftPM 构建缓存把编译错误掩盖了），首次真编译暴露并修掉 **12 处编译错误**与 **20 处测试失败**。⚠️ **杀掉 Swift 构建会留下陈旧的模块缓存锁**（`.build/out/ModuleCache.noindex/*.swiftmodule.lock`），下一次构建会**无限挂起**——遇到构建卡死先清这个目录 |
| **Swift 全量编译 + 测试门禁（本机 + CI）** | `scripts/check-swift-build.sh` + `tools/check_swift_build.py` + `tools/selftest_swift_build.py`（第 25 项） | **为什么要有它**：本地门禁原本**只跑选中的几个** Swift 测试（golden runner + `EventIdVectorTests` 4 个），其余 ~170 个**只有 CI 会跑** → 一处 Swift 回归在本地**看不见**，要等推送之后才由 CI 报出来；而**每次推送都烧 CI 额度** → 把全量搬到本地就是在烧额度**之前**把它拦住。最要紧的一条：**断言「真的跑了测试」** —— `swift test` 的**退出码 0 不等于它跑了测试**（本仓用 XCTest，输出末尾那行「Test run with 0 tests in 0 suites」是 **swift-testing** 框架的汇总，不是 XCTest 的总数）→ 判定器从 `Executed N tests` 取真实数并**断言 > 0**，空转必须报红；另断言 **`ci.yml` 里恰好一处**调用了这道门禁（接线断了没人会注意到）。配自检 **7 条**（正常 / 编译错 / 空转 / 断言失败 + 接线在 / 接线被删 / 接线接两处，**7/7 全中**） |
| **Phase 1 台账结构** | `scripts/check-task-matrix.sh` + `tools/check_task_matrix.py` + `tools/selftest_task_matrix.py`（第 26 项） | 本表是 Phase 1 的**唯一台账**，而它是**手写的** Markdown 表格 —— 手写的东西会漂，而且**没人会发现**（表格看着还是齐整）。挡三类「看起来没问题、实际上错了」的缺陷：① 「**分布**」行与 47 行状态各写各的；② 单元格里塞了**硬换行** → GFM **当场关掉整张表**（2026-11-03 实踩：T3.1 的状态格里有 4 个硬换行 → **M3 那张表从 T3.1 处断开**，T3.2~T3.9 八行任务在 GitHub 上不再是表格）；③ 单元格里出现**未转义的 `|`**（代码块里的 shell 管道）→ 状态列被挤到第二列。⚠️ **4 个空格缩进的 `|` 行也算断表**（那是缩进代码块）—— 只判「是否以 `|` 开头」会漏掉它。配自检 **8 条变异**（改状态 / 删行 / 未转义竖线 / 断行 / 缩进竖线 / 改表头条数 / **空行劈开表格** + 基线，**8/8 全中**）。⚠️ **2026-11-04 又补一条**：**空行也会劈开表格** —— 门禁表的最后 4 行之前曾有一个空行 → 那 4 行脱离表格、渲染成裸文本，而那道门禁**当时是绿的**（它只查「表格行 + 续行」，**没查「空行劈开」）→ 补了断言 5b + 变异 **M8**（在门禁表中间插一个空行 → 必须报红并点名「空行」） |
| **XCFramework 打包链路** | `scripts/check-xcframework.sh`（5a–5h 段）+ `scripts/assemble-static-lib.sh` + `tools/swift_module_closure.py` | 契约 ↔ `Package.swift` ↔ CI 接线**三方对账**；静态库**自己组装**（`libtool -static` + `lipo -create`）且**必须自包含** —— 要装哪些模块 = `Package.swift` 的**依赖闭包**（**推导**而不是写死清单 → 门禁**独立算一遍**做**交叉对账**，组装完用 `ar -t` **逐模块核对归档成员**）；对象**只从 `Products/` 取**（`Intermediates.noindex` 里躺的是 `ld -r` 的**输入**，混进来 = **重复符号**）；**每个 slice 写自己的目录**；胖对象拆架构后**成员名保持原样**（否则胖库里两份同名符号 → `duplicate symbol`）；**禁用 library evolution**（5d 段 —— 静态库开了会生成 `.swiftinterface`，模块名与顶层类型名同名 → 编译失败）；`.sh` **一律经 `bash` 调用**（5h 段 —— 仓里的 `.sh` 一律 100644、**没有可执行位**，直接执行在 macOS / Linux runner 上就是一句 `Permission denied`）；配变异 ⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱，自检 **11 → 18**（**18/18 全中**） |
| **静态库组装的运行时自检** | `tools/selftest_assemble_static_lib.py` | **假产物树** + **假 `lipo` / `libtool` / `ar`** 把组装脚本**真跑一遍**（单架构 / 多架构 / 少模块 / 归档不全 / 参数不全 5 个用例，**每个负向用例都必须点名正确的理由**）—— 它抓出了两个**静态守卫判不出**的真缺陷：两个 slice 写同一个 `lib*.a`（后者「先删旧产物」把前一个删掉）、胖对象拆架构后成员名带架构前缀（`arm64-RoCore.o`）→ 胖库两份同名符号。⚠️ **假工具只模拟命令行契约** → 真实工具的行为仍只能由 **macOS CI 的真跑**闭合 |
| **Shell 可移植性** | `scripts/check-shell-portability.sh` + `tools/check_shell_portability.py` + `tools/selftest_shell_portability.py` | ① `$VAR` 紧跟**多字节字符** → bash 把那个字符**吃进变量名** → `set -u` 报 unbound variable（**本机 Git Bash 实测四种 locale 都不复现**，只有 macOS runner 会 → 只能**静态扫**）；② **直接执行 `.sh`** → 仓里的 `.sh` 一律 100644（**没有可执行位**），macOS / Linux runner 上直接执行就是一句 `Permission denied`（**Windows / Git Bash 上文件权限是假的** → 本机复现不了）→ 一律 `bash <脚本>` 调用；配自检 **11 → 13**（**13/13 全中**） |
| **字节卫生** | `scripts/check-byte-hygiene.sh` + `tools/check_byte_hygiene.py` + `tools/selftest_byte_hygiene.py` | 入库内容的 **BOM / 行尾 / 末尾换行 / U+FFFD / 索引漂移**（已跟踪却被 `.gitignore` 忽略）—— 本仓的「跨平台确定性」硬要求（同一份输入在三个 runner 上产出**逐字节相同**的 `plan.bin`）靠它兜底。**真源是 `.gitattributes`**（行尾与文本属性**问 git** → 判定范围不会与它漂移）；**内容判工作区**（新文件带 BOM **进仓前**就拦）、**行尾与跟踪状态判索引**（那才是仓库的属性）；**空转不算通过**（一个文件都没有 → 必须报红）；BOM 例外清单**钉死**（只有 `install.ps1` = 1 个 —— 「**有** BOM」分不清一个和两个）。配 12 条自检用例 |
> 这几道门禁**每一道都做过变异验证**：故意注入缺陷 → 必须报红 → 回滚 → 必须报绿。
> 一道没被变异验证过的门禁，不能算门禁——它可能只是永远返回 0 的空壳。

---

## 与主计划的关系

- 本表是**摘录**，不是主计划的替代品；**冲突时以主计划为准**。
- 任务名、依赖、里程碑归属派生自 **主计划 §4.1**；
  受阻判定依据 **主计划 §4.1 的验收标准列**与本环境的实际能力。
- 涉及工时、编制、定价、客户名的一切内容**不在本表**——见 [`README.md`](README.md) §1。
