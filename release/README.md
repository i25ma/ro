# 发布签名（私有期）

## 这个文件是什么

`cosign.pub` 是**私有期发布产物的签名公钥** —— 仓库自有的那把，不在 Sigstore 任何
服务里注册过。

它是验签的**信任锚**：验证方拿这把公钥验签，因此它必须**在仓里、必须能被审阅**。
放在 GitHub Release 附件里是不行的 —— 能同时换掉附件和签名等于没签。

## 为什么需要它（而不是直接用 keyless）

公开仓的发布链用 **cosign keyless**（OIDC 身份绑定）：证书由 Fulcio 签发，证书里
带着「是哪个仓库的哪条流水线签的」，因此不需要存任何私钥。这是公开期的正确做法。

但仓库还私有的时候，keyless 有两个**不可接受**的性质：

1. **仓库身份会进公开的证书透明日志。**
   Fulcio 签发的证书带公开 CT 日志的 SCT，证书里含仓库 URI
   （仓库名 / workflow 路径 / tag）。CT 日志是公开且可检索的（crt.sh 之类的索引器
   能查到）→ **仓库还没开放，名字就已经公开了**。
   关掉 Rekor 的 tlog 上传**关不掉这一条** —— 它是另一本账。

2. **签名不是永久可验的。**
   keyless 证书有效期很短，而「证书签发时刻」这个时间锚原本来自 Rekor 条目里的
   `integratedTime`。私有期不写 Rekor，就少了这个锚 → 证书过期后验签会以
   `expected a signed timestamp to verify an expired certificate` 失败。

仓库自有密钥**同时解决这两条**：不产生任何证书 → 不进任何公开日志；
没有证书 → 没有过期 → 签名永久可验。

代价是**身份绑定方式变了**：私有期不再有 Fulcio 证书，身份由「谁持有私钥」决定
（私钥只存在于 GitHub Secret 里，不落仓）。

## 两期模型

| | 私有期（仓库未开放） | 公开期（仓库开放后） |
|---|---|---|
| 签名方式 | 仓库自有密钥（`--key`） | keyless（OIDC） |
| 写 Rekor | 否 | 是 |
| SLSA provenance | 不跑 | 跑 |
| 验签 | `--key cosign.pub` | `--certificate-identity-regexp` + `--certificate-oidc-issuer` |
| 签名可验多久 | **永久** | 永久（tlog 条目是时间锚） |

**切换是自动的**：由 `REPO_IS_PUBLIC`（= 仓库可见性）驱动，仓库开放后完整供应链证明
自动恢复，不依赖任何人记得把开关改回来。

两期的模型不许混 —— 公开仓的门禁 `scripts/check-release-plan.sh` 有断言 14 盯着，
并配 18 个变异用例（拆掉任一条保护即当场报红并点名正确理由）。

## cosign 的 CLI 契约

2026-10-31 第一次真跑流水线就炸在这里，值得把契约写下来：

```
cosign sign-blob [flags] <blob>
  --bundle=''      把验证所需的一切写进这个 FILE      ← 要吃一个值
  --key=''         私钥文件路径 / KMS URI             ← 要吃一个值
  --tlog-upload=true                                      ← 布尔（v3 已删）
  -y, --yes=false
```

**位置参数恰好一个** —— 那个就是被签名的文件。

### 参数顺序为什么是陷阱

pflag 对「要吃一个值」的 flag **无条件**取下一个 token，**哪怕那个 token 看起来像
另一个 flag**。所以事故形态：

```bash
cosign sign-blob --yes --bundle --key ../cosign.key ...
```

会被解析成「`--bundle` 的值 = `--key`」！后果是**三重**的：

- `--key` 这个 flag **根本没传进去** → cosign 退回 **keyless**
  （私有期于是去 Fulcio 申请带仓库 URI 的证书 → 仓库身份进了公开 CT 日志，
  **撤不回来**）；
- 真正的私钥路径变成了**位置参数** → cosign 去签**私钥文件**；
- bundle 被写到一个名为 `--key` 的文件里 → 产物里根本没有 `.sigstore.json`。

正确写法是**给 `--bundle` 一个明确的值，并且只留一个位置参数**：

```bash
cosign sign-blob --yes --key ../cosign.key --tlog-upload="$REPO_IS_PUBLIC" \
  --bundle "<产物>.sigstore.json" "<产物>"
```

（本机用 **cosign v2.5.2** 实测过这个形态：`Using payload from: blob.bin` /
`Wrote bundle to file blob.bin.sigstore.json` / 退出码 0，
再 `cosign verify-blob --key cosign.pub --insecure-ignore-tlog` → `Verified OK`。）

### 谁在盯着

**断言 18** 判的是**参数结构**，不是「有没有某个 flag」：

| 检查 | 判什么 |
|---|---|
| `--bundle` 有明确的值 | 不能是另一个 flag —— 那正是 pflag 的取值规则 |
| 恰好一个位置参数 | 多了就说明某个 flag 的**值**被当成了参数（`--bundle` 吃掉 `--key` 时，私钥路径就会变成位置参数） |
| bundle 名与签名对象逐字对应 | `X` ↔ `X.sigstore.json`，否则验签侧在 Release 上找不到 bundle |

**为什么必须换判据**：事故之前，断言只看「命令里有没有 `--key` / `--tlog-upload`」——
字符串确实出现过，参数却被吃掉了 → 那批断言**全绿放行**了这次事故。

变异用例 **M18** 把形态改回事故形态，门禁必须当场报红并点名「恰好有一个位置参数」。

### cosign 的版本要钉死

workflow 里写死 `cosign-release: 'v2.5.2'`：cosign **v3 已经删掉了 `--tlog-upload`**，
而「私有期不写透明日志」正靠它实现。`sigstore/cosign-installer@v3` 的默认值会随其
大版本升级漂移 → **契约不能寄存在别人的默认行为里**。

### 2026-10-31 第一次真跑就炸的两处

除了上面的参数顺序，同一次运行里 xcframework 作业还红在
`scripts/build-xcframework.sh: line 117: PRODUCT?: unbound variable` ——
`$VAR` 后面紧跟一个多字节字符时，bash 会把那个字符**吃进变量名**。

那道缺陷由 `scripts/check-shell-portability.sh` 守着（静态扫描 + 13 条自检），
细节见仓根 `README.md` 与 `tools/check_shell_portability.py`。

**不可消除的暴露**（必须说清楚）：那次失败的运行误走了 keyless，4 个作业都拿到了
Fulcio 证书 → **证书里带仓库 URI**（仓库名 + workflow 路径 + tag `v0.1.0`），
其 SCT 进了**公开的 CT 日志** → **撤不回来**。私钥材料本身**没有泄漏**
（bundle 写到了一个名为 `--key` 的文件，未上传）。

这是「私有期不写透明日志」这条规则**第一次被真实触发**的代价 ——
而它同时证明了那道断言存在是有意义的。

### 2026-10-31 第二次真跑：`collect` 红在一个 glob 上

参数结构修好后重打 tag 再跑 —— **4 个 CLI 作业全绿**（含 cosign 签名），
但 `collect` 红了：

```
sha256sum: '*.zip': No such file or directory
Error: Process completed with exit code 1
```

**Release 没建、附件没上传 —— 一个产物都没发出去。**

#### 根因：软依赖被步骤体悄悄变回硬依赖

`collect` 要给所有产物算 SHA-256 清单。原来的写法是：

```bash
sha256sum *.tar.gz *.zip sbom.cdx.json > SHA256SUMS
```

**没有 `.zip` 时**（iOS 产物缺席），bash 把**不匹配的 glob 原样**传给 sha256sum →
它去算一个叫 `*.zip` 的文件 → 报错 → 步骤红 → collect 红。

而 `release-targets.json` 里 `ro-core-ios-xcframework` 写的是 **`required: false`**，
`collect` 的 `if:` 表达式也**确实**声明了「iOS 只是软依赖」——
**但步骤体自己兑现不了那个软依赖**。

> **为什么静态断言没抓到**：门禁判的是 `if:` 表达式，**看不见步骤体**。
> 「可选产物缺席」是一条**行为**约定，只能**真跑**那段 `run:` 来验。

#### 修法

```bash
set -euo pipefail
shopt -s nullglob
files=(*.tar.gz *.zip sbom.cdx.json)
```

- `nullglob` 让**不匹配的 glob 变成空**（而不是原样传下去）；
- **必发产物清单从 `release-targets.json` 推导**（不在 workflow 里写死计数）；
- 可选产物缺席 → 打 `::notice::`，**不当失败**。

> **顺带一个跨平台缺陷**（只有本机验得出）：Python 在 Windows 文本模式下把 `\n`
> 翻译成 `\r\n`，命令替换只剥**尾部**换行 → 清单里每个文件名都带一个 `\r`
> → 每个**必发**产物都被误报缺失 → collect 红。
> GitHub 上有 `windows-latest` runner → 那会**真的**卡住发布。修法：`| tr -d '\r'`。

#### 谁在盯着

`tools/selftest_collect_shasums.py`（接在 `scripts/check-release-plan.sh` 第三步）：

- 把「生成 SHA256SUMS」那段 `run:` 从 `release.yml` 里**抠出来真跑**（真 bash）；
- 场景一：**缺可选产物** → 必须**仍然成功**，且清单里有全部必发归档 + sbom；
- 场景二：产物齐全 → 清单里必须含可选归档；
- 变异一：删掉 `nullglob` → 必须失败；
- 变异二：换回**完整事故形态**（去 `nullglob` + 裸 glob）→ 必须失败。

> ⚠️ 变异二最初写成「只换回裸 glob、留着 `nullglob`」—— **它逃过了**。
> 因为那**不是**缺陷形态（`nullglob` 在，裸 glob 也不会炸）。
> **变异没红先怀疑变异本身**，不是先怀疑守卫。

### 2026-10-31 第二次真跑：iOS 产物缺席（xcframework 作业）

xcframework 作业没出产物 → 上面那个 glob 才炸。
该作业本身**还没有 macOS 日志**，所以当时的**首因仍未确定** ——
本轮只修掉了四处**读代码即可确定**的缺陷（工作目录 / 静态库不能用 `archive` /
Mach-O 符号的前导下划线 / 契约 slice 的键序），详见仓根 `README.md`。

它由 `scripts/check-xcframework.sh` 的 5b 段机械钉住 +
`tools/selftest_xcframework_gate.py` 做变异验证。

> ✅ **首因已在第三次真跑之后确定**（靠用户从 CI 捞回的 macOS 日志截图）——
> 见下文「第三次真跑续：iOS 的首因」。

### 2026-10-31 第三次真跑：`gh` 栽在「没有 GH_TOKEN」

tag 重打到修好 collect 的提交再跑 → **collect 过了**（4 个 CLI 产物齐全）→
**release 作业第一次真正执行**到「创建或更新 Release」，然后：

```
gh: To use GitHub CLI in a GitHub Actions workflow, set the GH_TOKEN environment variable.
Error: Process completed with exit code 4.
```

**Release 仍然没建、仍然一个产物都没发出去。**

#### 机制：`gh` 不会自动用 `github.token`

`gh` 的认证来源只有三个：`GH_TOKEN` 环境变量、`GITHUB_TOKEN` 环境变量、
`~/.config/gh/hosts.yml`。而 **GitHub Actions 不会把 `github.token` 自动放进环境变量**
→ 不显式给，`gh` 就以**退出码 4** 失败。

#### 为什么前两轮没暴露

这个作业在第一次真跑里**从没执行到那一步**：4 个 CLI 作业先红了 → collect 不成立 →
release 被跳过。**「从没跑过的代码路径」里藏着只有真跑才能发现的缺陷。**
而门禁判的是 `if:` 表达式与产物处理逻辑，**从来不判 gh 的认证**。

#### 修法与守卫

`release` 与 `verify` 两个作业各加**作业级** `env: GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}`
（作业级给一次就够；步骤级再给一遍是第二份真源）。

**断言 19** 判三件事：① workflow 里**确实有** `gh release` 调用（否则这条断言空转）；
② 凡是跑 `gh release` 的步骤，token 必须在**该步骤**或**所属作业**的 `env:` 里；
③ token 的值必须来自 secret / 内置 token（**不许**写字面量 —— 那等于把 token 写进仓里）。

变异 **M19** 把 `release` 作业的 `env:` 删掉 → 门禁必须当场报红并点名理由。

> 顺带修掉了一个**门禁自己**的假红：解析步骤级 `env:` 时把 env 体「消费」掉了
> 却没留在 `step.raw` 里 → 既有断言（私钥口令必须来自 Secret）扫不到
> `secrets.COSIGN_PASSWORD` → **门禁立刻报红**。这正是门禁该做的事：
> 它把自己的破坏**当场抓住**，而不是等到下次有人读日志才发现。

### 2026-10-31 第三次真跑续：iOS 的首因 —— 静态库不许开 library evolution

诊断链（先捞 `error:` 行 + 日志作为 artifact 上传）补上之后，
用户从 CI 捞回了 macOS 的真实日志，第一行错误是：

```
RoCore.private.swiftinterface:188:18: error: 'RoTrigger' is not a member type of enum 'RoCore.RoCore'
```

机制（**读源码即可核实**，细节见仓根 `README.md`）：

- `BUILD_LIBRARY_FOR_DISTRIBUTION=YES` 是**动态库**（resilient ABI）的概念 →
  它会打开 `-enable-library-evolution` → 编译器为每个模块生成 `.swiftinterface`；
- 静态库没有 ABI 可演进，但这个开关照样生成 interface；
- 而本包的 public API **过不了 interface 往返**：**当年**模块名叫 `RoCore`，
  里面**又有一个顶层枚举也叫 `RoCore`**；`RoPlan.init` / `RoSdkEntry.init` 的
  **默认参数**引用了同模块的 `RoConsentMode` / `RoTrigger` → interface 把它们写成
  **模块限定名** `RoCore.RoTrigger` → 重新解析时 `RoCore` **被同名的枚举遮蔽** →
  「枚举 `RoCore` 的成员 `RoTrigger`」不存在；
- **macOS 的 `swift build` 复现不了**（它不开 library evolution）→
  这就是「macOS 全绿 / iOS 全红」的唯一解释。

> ✅ **2026-11-05 已处置**：Swift 模块改名 `RoCore` → **`RoCoreKit`**、
> `RoAdapter` → **`RoAdapterKit`**（**只改模块名**；三端的**类型名**一个都没动）→
> 模块限定名现在长成 `RoCoreKit.RoTrigger`，**遮蔽的成因已消失**。
> 「禁用 library evolution」这条禁令**仍然保留** —— 它讲的是**动态库 / 静态库**的区别。

处置：**两个分支都移除 `BUILD_LIBRARY_FOR_DISTRIBUTION=YES`**（动态分支同样会撞上这个冲突）。

守卫：`scripts/check-xcframework.sh` 的 **5d 段** ——
① 判构建脚本的**代码行**里该 flag 出现 **0 次**（**注释行必须剥掉**：
禁令的理由就写在注释里，不剥注释的话这条断言会对着自己的说明报红）；
② 判禁令的**理由**必须留在文件里（`-enable-library-evolution` / `RoCoreKit.RoTrigger`）——
否则后人会把它当成历史包袱删掉；③ 诊断「模块名 == 顶层类型名」的冲突
（模块名从 `Package.swift` 推导，不写死）。

变异 **⑧** 把 flag 塞回静态分支 → 门禁必须当场报红并点名；
自检 **7 → 8**（8/8 全中）。

> ⚠️ **冲突不是孤例**：扫全包还有第二处同形的 —— 模块 `RoAdapter` 里也有顶层
> `public protocol RoAdapter` 且**自引用**。→ 将来真要开 library evolution，
> 改名是**两处**一起改，且牵连 Kotlin 镜像、冻结向量与三方对账 ——
> 那是一次**合同变更**，本轮以「禁用 library evolution」规避。
>
> ✅ **2026-11-05：其实是 _三处_，而且现在 _一处都不剩_** —— 第三处是模块 `RoTelemetry` 里的
> `public final class RoTelemetry`，当年**数漏了**。它是本轮新建的命名守卫
> `tools/check_naming.py`（门禁 `scripts/check-naming.sh`）**当场抓出来的**。
> → 第三处随后**一并改名**（`RoTelemetry` → **`RoTelemetryKit`**）→ 这个形态一处都不剩。
> → 守卫的「已知冲突」表现在是**空的**；将来若再出现同形的冲突，
> **未登记**的一律**判红**，登记的必须写明「为什么不判红」。
>
> ✅ **2026-11-05：这两处都已经改掉了** —— Swift 的模块名
> `RoCore` → **`RoCoreKit`**、`RoAdapter` → **`RoAdapterKit`**
> （**只改 Swift 的模块名**：target / product / 目录 / `import`；
> **三端的类型名一个都没动** —— Kotlin 的 `object RoCore`、Swift 的 `enum RoCore`、
> TypeScript 的 `const RoCore` 仍同名；Kotlin 客户 SPI `com.ro.adapter.RoAdapter`
> 与 Swift 协议 `RoAdapter` 也不动）→ 收益只落在 Swift 的 import 路径上，
> Kotlin / TypeScript 客户**零感知**，冻结向量**一个字都不动**。

### 2026-10-31 第四次真跑：构建**成功了**，却没有产物

第三次修掉首因后，构建**第一次真正编过了** —— 但打包脚本报：

```
[FAIL] slice ios-device 的构建产物里既没有 framework 也没有静态库
…/dd-ios-device/Build/Products/Release-iphoneos/RoCoreC.swiftmodule
```

**目录里只有 `.swiftmodule`，没有 `libRoCoreC.a`**，而构建是**成功**的。

当时的根因判断：`Package.swift` 里写的是 `.library(name: "RoCoreC", targets: ["RoCoreC"])` ——
**没写 `type:`**。SwiftPM 的 `.library` 不写 `type` 就是 `automatic`，
于是判为「xcodebuild 对 `automatic` 的 product 不产出静态库」（只编出模块与目标文件）。
对称的事实：要产出 **framework** 也必须显式写 `type: .dynamic`（否则同样只出模块）。

而契约写的明明是 `library_type: static` —— **两份真源可以漂移，
且漂移的那份没人读**。处置：`Package.swift` 改成 `type: .static`（与契约对齐），
契约补上 `configuration` 与每个 slice 的 `sdk`，构建脚本**从契约读**。

顺带修掉一个**报错误导**：旧脚本只搜 `Build/Products` 一个目录，于是
「产物落在别处」和「产物根本没生成」被报成同一句话。现在产物定位分三层 ——
① **构建日志**（xcodebuild 把输出路径记在日志里：`Touch` / `Libtool`，最权威）
② 标准路径 `Products/<config>-<sdk>/` ③ **整个 derived data 树**；
失败诊断也加深（产物相关的日志行 + Products 目录树 + `Intermediates.noindex` 的 target 目录）。

守卫：`scripts/check-xcframework.sh` 的 **5e 段**（契约 ↔ `Package.swift` ↔ 构建脚本
**三方对账**）+ 变异 **⑨⑩⑪**，自检 **8 → 11**（11/11 全中）。

### 2026-10-31 第五次真跑：`.a` 还是要**自己组装**

第五次真跑的 checkout **带着显式 `type: .static`**，而症状**一模一样**：
`Products/Release-iphoneos/` 里仍然只有 `.swiftmodule` 与合并后的 `.o`，
没有 `libRoCoreC.a` —— 而构建是**成功**的。日志里写得很清楚：

```
Ld .../Build/Products/Release-iphoneos/RoCore.o normal
Ld .../Build/Products/Release-iphoneos/RoAdapter.o normal
```

（⚠️ 2026-11-05 订正：模块改名后，这两行现在长成 `RoCoreKit.o` / `RoAdapterKit.o`
—— **对象文件名 = 模块名**。当年现场保留，它是「构建成功了却没产出 `.a`」的现场。）

→ **第四次真跑那个首因判断被证伪**：`type:` 是**必要条件，不是充分条件**；
「xcodebuild 会替我把 product 打成库」**不是可以假设的事** ——
而这一步本来就是 `libtool -static` 一条命令。

处置（新脚本 `scripts/assemble-static-lib.sh`）：

- **自己组装**：`libtool -static` 打每个架构，多架构再 `lipo -create` 合并；
- **必须自包含**：C ABI 的函数在 `RoCoreC` 里，但它调用 `RoCoreKit` / `RoCoreHost` 的实现
  → 只装 product 自己的对象 = 客户端**链接期缺符号**；
  静态库要装哪些模块 = product 的**依赖闭包**，
  由 `tools/swift_module_closure.py` 从 `Package.swift` **推导**（不写死清单），
  组装完用 `ar -t` **逐模块核对归档成员**；
- **对象只从 `Products/` 取**（`Intermediates.noindex` 里是 `ld -r` 的**输入**，
  混进来就是重复符号）；
- **每个 slice 写自己的目录**（两个 slice 写同一个 `lib*.a` 时，后一个会把前一个删掉）；
- **胖对象拆架构后成员名保持原样**（归档成员名 = 目标文件 basename；
  写成 `arm64-RoCoreKit.o` / `x86_64-RoCoreKit.o` → 胖库里两份同名符号 → `duplicate symbol`）。

守卫：`scripts/check-xcframework.sh` 的 **5f 段**（只看代码行）+ **5g 段**
（不许「双引号包反引号」—— 反引号在双引号里是**命令替换**）+ **闭包交叉对账**
（门禁独立算一遍闭包，与构建脚本用的实现对账），配变异 **⑪–⑱**，
自检 **11 → 18**（18/18 全中）。

另加**运行时自检** `tools/selftest_assemble_static_lib.py`：造**假产物树** +
**假 `lipo`/`libtool`/`ar`**，把组装脚本真跑一遍（5 个用例，负向用例必须点名理由），
由门禁第 9 步接上。⚠️ 假工具只模拟命令行契约 → 「真实工具是不是这么用」
仍只能由 **macOS CI 的真跑**闭合。

### 2026-10-31 第六次真跑：`Permission denied` —— `.sh` 一律经 `bash` 调用

第六次真跑没走多远：组装脚本**根本没跑起来**。

```
scripts/build-xcframework.sh: line 422:
  /Users/runner/work/ro/ro/scripts/assemble-static-lib.sh: Permission denied
```

根因：新增的 `scripts/assemble-static-lib.sh` 在 git 里是 **100644** ——
**没有可执行位**。仓里的 `.sh` **一律**是 100644（从 Windows 提交的新脚本默认
就是 644，`git add` 不会补 `+x`），本仓的约定一直是**经 `bash` 调用**。
本机看不出来是因为 Windows / Git Bash 上文件权限是**假的**（MSYS 报告一切皆可执行）。

处置：构建脚本改成 `bash "$SCRIPT_DIR/assemble-static-lib.sh"` ——
把抓手放在**调用方式**上，而不是文件模式上（权限位在不同平台的 checkout 上
并不一致：Windows 提交 / tar 归档 / 制品同步都可能丢 `+x`）。

守卫：`tools/check_shell_portability.py` 新增一条**全仓**检查（扫 `.sh` 与 workflow 的
`run:` 块：命令位置上出现 `.sh` 路径 → 报红；`bash` / `sh` / `source` 放行），
配自检 **M12**（直接执行必须报红）/ **M13**（经 `bash` 必须放行），自检 **11 → 13**；
另在 `check-xcframework.sh` 加 **5h 段**钉住本链路的关键调用点 + 变异 **⑱**，
xcframework 自检 **11 → 18**（18/18 全中）。


## 版本与 tag 的约定

**版本真源** = 仓根 `Cargo.toml` 的 `[workspace.package] version`（**唯一真源**）。

| | |
|---|---|
| 版本格式 | 三段式 `x.y.z`（`0.1.0` → `0.1.1` → `0.2.0` …），且**不是** `0.0.0` |
| tag | 必须与真源**逐字一致**（`v0.1.1` ↔ `0.1.1`） |
| 单调性 | 每次发布必须**严格大于**仓里已发布的最高版本 |

> ⚠️ **约定变更（2026-11-12）**：原先的约定是「首个 tag = `v0.1.0`，之后
> **只递增小版本、补丁号恒为 0**」，由断言 15 用正则 `^\d+\.\d+\.0$` 守着。
> 那条约定**已退役** —— `v0.1.0` 已经是**公开发布过**的版本，之后要发
> **补丁版**（`v0.1.1`）；留着它会把**合法的**发布判红。
>
> 退役是有代价的：「只递增小版本」从此**没有机械保证**。补上的守卫是
> **单调性** —— 版本必须严格大于已发布的最高版本。
>
> **单调性比「补丁号恒为 0」更强**：后者挡不住「把 `0.2.0` 退回 `0.1.0`」，
> 而前者挡得住 —— 「版本不能倒退」本来就是那条约定真正想防的东西，
> 只是它当初**不在**断言 15 的射程内（那条断言只看**格式**）。

### tag 与版本必须一致，而且要**在流水线里**判

「tag 是对外的名字，版本是仓里的事实」—— 两者可能悄悄错开，
而错开的失败形态是**静默**的：产物照发，名字是 `v0.1.1`，内容却不是 `0.1.1`，
流水线一路全绿。所以校验必须发生在**流水线里**，而不是靠人记得改。

`release.yml` 的 `build` 作业在 **checkout 之后的第一件事**就校验：

```
tag=[v0.1.0]  仓库声明的版本=[v0.1.0]
::error::tag [v0.2.0] 与仓库声明的版本 [v0.1.0] 不一致 —— 先改 Cargo.toml 的 [workspace.package] version 再打 tag
```

不一致 → `exit 1` → `build` 作业红 → `collect` 的
`if: always() && needs.build.result == 'success'` 不成立 → **一个产物都不会发**。

（本机实测：三种形态 —— `v0.1.0` 通过 / `v0.2.0` 报错退出 1 /
`refs/tags/v0.1.0` 报错退出 1。）

**外加单调性**：同一步还会把「本次版本」与**仓里已发布的最高版本**比 ——
不大于就 `exit 1`。

> ⚠️ 这一段依赖 `checkout` 的 **`fetch-depth: 0`**：浅克隆（默认 `depth=1`）
> 里**只有当前这个 tag** → 比不出历史 → 它会走「仓里没有其它 tag」那条分支
> → 打印「跳过」→ **放行**。
> 也就是说：**守卫还在，但它永远不会被触发**（红不了）——
> 这比守卫缺失更难发现，因为肉眼看代码「它还在啊」。
> → 所以 `fetch-depth: 0` 本身也被断言 16 盯着（变异 M21）。

### 谁在盯着

`scripts/check-release-plan.sh`（`tools/check_release_plan.py`）：

| 断言 | 管什么 |
|---|---|
| 15 | 版本**格式**：三段式 `x.y.z`，且不是 `0.0.0` |
| 16 | `build` 作业在 checkout 之后**立刻**校验 tag 与版本一致**并且**校验单调性（版本必须大于已发布的最高版本），不一致就 `exit 1`；checkout 必须 `fetch-depth: 0`，否则单调性检查**静默失效** |
| 17 | 仓里**其它声明同一个版本**的地方必须与真源一致 |

断言 17 盯的两处，都是「各自写了一份副本」的地方：

- **`crates/ro-plan-format/Cargo.toml` 的 `version`** —— 它**不继承** workspace
  （要能被另一个仓单独引用），所以自己声明了一份。它自己的注释写着
  「CI 会比对两处」—— 而在断言 17 之前，**没有任何东西在比对**
  （注释说有、实际没有）。现在那句话是真的了。
- **`scripts/check-sbom.sh` 的 `--subject-version`** —— 写死它 = 版本一改，
  SBOM 里的 subject 版本就悄悄过期，而门禁拿旧值去比对同样写着旧值的文件，
  **照样全绿**。所以它必须从真源推导。

六条变异用例（M14–M17、M20、M21）分别拆掉这些保护，
**拆掉即当场报红并点名正确理由**（自检 **21/21** 全中）。

M20 拆掉**单调性检查本身**，M21 拆掉它的**前提**（`fetch-depth: 0`）——
后一条更阴：代码一个字没少，守卫也还在，但它**永远不会被触发**。

### 改版本号怎么做

**先看下面那两张表**（哪些要跟着改 / 哪些不要），再按这几步走：

1. 改 `Cargo.toml` 的 `[workspace.package] version`（`0.1.0` → `0.1.1`），
   **并且**必须比仓里已发布的最高版本**大**（否则版本闸的单调性检查会拦）；
2. **同步**改表里列的其它声明点（契约 crate 的清单、两个 Gradle 模块版本、
   文档里的坐标 …）—— 断言 17 会把它们逐个抓出来；
3. **重新生成** `Cargo.lock` 与 `sbom/cyclonedx.json`（别手改：第三方 crate
   也可能是 `0.1.0`，例如 `num-cmp`）；
4. 跑门禁（`scripts/run-all.sh`）；
5. 打 tag 并推：`git tag v0.1.1 && git push origin v0.1.1`。

> ⚠️ 第 2 步里**最容易漏的是 Gradle 模块版本** —— 它**必须**等于发布版本
> （构建脚本按 `ro-core-${RO_VERSION}.jar` 精确查找产物）。
> 2026-11-12 的版本提升就是漏了它 → 全量门禁里报「找不到端上 Core 的 jar」。
> 现在断言 17 会当场抓，但**第一次撞上它时**它已经在 37 项门禁的最后几项了
> —— 等一轮全量跑批只为看一条报错，很贵。

闭源仓的依赖 pin 记录了这个跨仓 crate 的版本 —— 版本一改，
那边的 pin 与 SBOM 必须同步刷新（那边有它自己的门禁盯着）。

### 哪些版本号**不是**发布版本（不要跟着改）

这张表是**跟随 / 不跟随**的完整清单 —— 下一次改版本号时不必重新推导。
判断口径只有一条：**这个版本号是不是「发布出去的产物」的版本**。

| 位置 | 是什么 | 跟随发布版本吗 |
|---|---|---|
| `core/bindings/unity/package.json` 的 `1.0.0` | Unity 包版本（UPM 惯例从 1.0.0 起） | **否** —— 另一套编号 |
| `spec/*.md` 的 `spec_version` / `core_abi_version` | 协议 / ABI 版本 | **否** —— 改了要按「改合同」走（改三端 + 冻结向量 + 三方对账） |
| `core/bindings/android-ci/.../build.gradle.kts` 的 `versionName` | 消费探针**自己**的版本（它用 `files(...)` 装 AAR，不按坐标解析版本） | **否** |
| `core/typescript/package.json`、`core/bindings/cocos/package.json`、`adapters/**/package.json` | npm 包版本 | **否** —— 另一套编号 |
| `tools/mock_release_server.py` + `scripts/test-install-e2e.sh` 的版本 | 测试夹具（成对出现、彼此自洽） | **否** |
| `install.sh` / `install.ps1` / `bug_report.yml` / `upload-protocol.md` 里的示例 | 文档示例 | **否** |
| `README.md` 与本文件里 tag `v0.1.0` 的**历史记录** | 过去发生过的事 | **否** —— 改错历史比留着历史数字更糟 |

### 哪些版本号**要**跟着改（跟着就漏）

| 位置 | 为什么必须跟着 |
|---|---|
| `Cargo.toml` 的 `[workspace.package] version` | **唯一真源** |
| `crates/ro-plan-format/Cargo.toml` 的 `version` | 跨仓契约 crate（不继承 workspace） |
| `core/kotlin/build.gradle.kts`、`adapters/build.gradle.kts` 的 `version` | **Gradle 模块版本事实上就是发布版本** —— `scripts/build-android-artifacts.sh` 按 `ro-core-${RO_VERSION}.jar` / `adapter-api-${RO_VERSION}.jar` **精确**查找产物，版本对不上就是「找不到端上 Core 的 jar」 |
| `core/kotlin/build.gradle.kts` 的 `com.ro.adapters:adapter-api:<v>` 依赖坐标 | 它带的是**模块版本**，与上一行同源 |
| `adapters/README.md` 与 `tools/build_android_artifacts.py` 里的 jar 名 | 由模块版本推出来的**文件名** |
| 文档里的**源码坐标**（`com.ro.core:ro-core:<v>` 等） | 由模块版本推出来的坐标（它们仍**未发布成 artifact** —— 那是另一回事） |
| `Cargo.lock` / `sbom/cyclonedx.json` | 由真源推导，**重新生成**（别手改：第三方 crate 也可能是 `0.1.0`，例如 `num-cmp`） |
| 文档里的**已发布坐标** `com.ro.core:ro-core-android:<v>`、install URL 里的 tag、`ro-cli --version` 的输出 | 它们指的是**发布出去的那一份** |

> ⚠️ **Gradle 模块版本这条是 2026-11-09 建立的，不是约定**：
> Android 发布链落地时，`build-android-artifacts.sh` 就开始按 `RO_VERSION`
> 精确查找产物了 → 从那一刻起，Gradle 模块版本**必须**等于发布版本。
> 2026-11-12 的版本提升顶出了它（全量门禁里报「找不到端上 Core 的 jar」）
> —— 现在由**断言 17 的第三块**钉住（变异 M22），不用等构建才发现。


## 私钥在哪

**不在这个仓库里。** 私钥只存在于 GitHub Secret `COSIGN_PRIVATE_KEY`
（口令在 `COSIGN_PASSWORD`）。本机的那份在仓库之外，用完即删。

## 怎么验一个私有期产物

```bash
cosign verify-blob \
  --bundle <产物>.sigstore.json \
  --key release/cosign.pub \
  --insecure-ignore-tlog \
  <产物>
```

`--insecure-ignore-tlog` 是**必须**的：私有期没有写 Rekor，bundle 里没有条目，
不带这个开关 cosign 会去 Rekor 查条目并以
`signature not found in transparency log` 失败。

（本机用 cosign v2.4.1 受控实测过：签名、验签、防串签、防伪造、公钥不在仓里
这五种情况都验过。）
