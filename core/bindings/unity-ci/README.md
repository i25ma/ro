# Unity 绑定的 CI

> **「需要 licence 的那两半」已接进 `.github/workflows/unity-tests.yml`**（2026-10-30）。
> `static-conformance` 那一半在**主 CI** 的 `unity-static-conformance` 作业里
> （**不重复** —— 同一个检查跑两遍只是浪费 runner，两份配置迟早会漂移）。
>
> ⚠️ 那份 YAML **此前一直躺在 `core/bindings/unity-ci/` 里 —— 不在 `.github/workflows/`
> 下**，所以 GitHub **从来没跑过它**，而它在文档里一直看起来是「已就位」。
> 现在它被**移**（不是复制）到 `.github/workflows/unity-tests.yml`。
> 静态守卫 **C18** 现在守住这条（见 §3.3）。

---

## 1. 现状

| 作业 | 在哪儿 | 覆盖什么 |
|---|---|---|
| `static-conformance` | ✅ **主 CI**（作业名 `unity-static-conformance`，`ci.yml` §4c） | 静态一致性检查 + 检查器自检 |
| `unity-editmode` | ✅ **`.github/workflows/unity-tests.yml`**（2026-10-31 首跑全绿） | EditMode 测试（= Mono 后端） |
| `unity-il2cpp` | ✅ **同上**（2026-10-31 首跑全绿） | PlayMode 测试（IL2CPP 后端） |

> ⚠️ **「静态一致性检查」的编号范围不在本文档里写死** —— 门禁从检查器自己的
> `SUMMARY` 行里取（形如 `range=C1-C<n>`），人加一项检查，报红文案自动跟着变。
> ⚠️ 这里**故意不写死具体编号** —— 写死了就必然漂移（检查器已经到 C22）。

主计划 **T3.1** 的验收标准是：

> Unity 2021.3 / 2022.3 / 6000 三个版本均可编译运行；**IL2CPP 与 Mono 两种后端均通过**。

上面三个作业合起来正对应这条验收标准。

> ✅ **2026-10-31：GitHub 上的 Unity CI 首次全绿** —— `2022.3.62f1` 上
> **EditMode 与 IL2CPP 两个作业都真跑并通过**。**IL2CPP / PlayMode 后端因此闭合**
> （本机没装 IL2CPP 模块，那条路**只有 CI 能验**；本机担心的 6000 vs 2022.3
> **版本差异也没成为问题**）。
>
> **验收标准还差两个版本**（2021.3 / 6000）→ T3.1 **仍未闭合**；
> 且 ⚠️ `2021.3.62f1` 这个版本号**从来没发布过**（2021.3 最后是 **45f2**）
> → 写错会让 IL2CPP 作业**拉镜像就红**，而报错是「找不到镜像」，**跟测试没关系**。
> **2021.3 本身是有 il2cpp 镜像的**（`ubuntu-2021.3.45f2-linux-il2cpp-3` 实测存在）。
>
> ### 版本现状（2026-10-31 实测 + 官方支持状态）
>
> | 版本 | 最新 patch | Unity 官方支持 | GameCI `-linux-il2cpp-3` 镜像 |
> |---|---|---|---|
> | `2021.3` | `2021.3.45f2` | ❌ 已 EOL（2025-02-18） | ✅ 有 |
> | `2022.3` | `2022.3.62f3` | ❌ 已 EOL（2025-05-07） | ✅ 有 |
> | `6000.0` | `6000.0.84f1` | ❌ 已 EOL（**2026-10-16**） | ✅ 有 |
> | `6000.3` | `6000.3.25f1` | ✅ **当前 LTS**（EOL 2027-12-04） | ✅ 有 |
> | `6000.6` | `6000.6.7f1` | ✅ 活跃流（EOL 未公布） | ✅ 有 |
>
> - **官方还活着的只有 `6000.3` LTS 和 `6000.6`** —— `6000.0` LTS 在 2026-10-16 刚 EOL。
> - 但 **EOL ≠ 没人用**：`2021.3` / `2022.3` 是存量项目的两个主力 LTS。
>   而**我们 package 自己声明的就是 `"unity": "2021.3"`**（`package.json`）
>   → **2021.3 必须测**，否则就是在测一个自己不承诺支持的版本。
> - 镜像存在性是**逐个探测 registry manifest** 实测的（不是查文档）。
>   只有 `-linux-il2cpp-3` / `-3.2` / `-3.2.2` 这几种后缀存在；
>   `-linux-il2cpp`（不带数字）和 `-3`（不带 il2cpp）**都不存在**。

---

## 2. 为什么是「独立 workflow」

| # | 事实 | 处置 |
|---|---|---|
| 1 | **需要 Unity licence**：`game-ci/unity-test-runner` 在容器里装 Unity Editor，必须有有效的 `UNITY_LICENSE`（个人或 Pro 的序列号 / 许可证文件）。 | ✅ **已解**（2026-10-30）：走 **Unity Personal 免费 licence**（见 §2.1），三个 secret 已配到仓库 |
| 2 | **CI 机器要装三个 Unity 版本**：每个版本 ~5GB，`unityVersion` 矩阵意味着缓存要按版本分别保留。 | ✅ **已放开**（2026-10-31，用户拍板）：矩阵 = `2021.3.45f2` / `2022.3.62f1` / `6000.3.25f1`，两个 licence 作业**都**是三版本 |
| 3 | **IL2CPP 的 PlayMode 运行需要 Linux IL2CPP 模块**：`unity3d` 镜像自带 Editor，但 IL2CPP 支持要额外确认。 | 待首跑确认 —— `needs` 链把两个失败原因**分开**：licence 不通 → EditMode 红、IL2CPP 跳过；licence 通但缺模块 → EditMode 绿、IL2CPP 红 |
| 4 | **主 CI 的作业清单由 `ci.yml` 的 owner 维护**：本包不越权改那个文件。 | → 改成**独立 workflow** `.github/workflows/unity-tests.yml`，**不越权改 `ci.yml`** |

> licence 路线见 §2.1；**licence 串行化的三道闸**见 §3.3。

### 2.1 licence 路线：Unity Personal（免费）—— 2026-10-29 决定

三条候选里选了**零成本**的那条。结论和代价如下：

| 路线 | 结论 | 理由 |
|---|---|---|
| **Unity Personal 免费 licence** | ✅ **采用** | 0 元；GameCI 要求的三个 secret（`UNITY_LICENSE` / `UNITY_EMAIL` / `UNITY_PASSWORD`）**与那个 workflow 里原本就写好的那三个完全一致** → 不用改代码 |
| Unity Build Automation（托管） | ❌ | 不用自己管激活，但按用量计费；**DevOps 的 free plan 一旦超额会直接锁掉项目**，不升级则**云存储 30 天后删除**。我们矩阵很重（3 版本 × 2 后端），超额风险高 |
| 不采购，接受 T3.1 差一步 | ❌ | 零成本零风险，但 **C# 真编译这一项永久缺失** —— 而这正是 T3.1 的验收标准本身 |

**路线 1 的前提与已知摩擦**（都是硬事实，不是推测）：

- **可商用**：Unity Personal 可用于商业开发，门槛是「与 Unity 相关的项目收入 + 公司总融资额，过去 12 个月 < $200K USD」。我们只跑自己包的 EditMode / PlayMode 测试、**不发布游戏**，落在门槛内。**这条门槛要自己确认一次。**
- **licence 不绑定 Unity 版本，也不绑定操作系统** → 可以在 Windows 上用 Unity Hub 激活拿到 `.ulf`，拿到 Ubuntu CI 上用。
- ⚠️ **曾经**踩过「Unity 下线 Personal 手动激活入口」的坑（`license.unity3d.com/manual` 只剩 Pro/Plus 选项）—— **但那是 v3 时代的绕法**：GameCI **v4** 官方 activation 文档给的 Personal 路线就是「Unity Hub → `.ulf` → secret」，**根本不需要 `.alf` 那一套**。我们实际走的正是 v4 的路线（2026-10-30 已在 Windows 上用 Hub 拿到 `.ulf`）。
- ⚠️ **并发激活会让 Unity 启动数秒内 exit -1**（GameCI 官方记录的 LICENSE 类故障，处置是等 30 秒重试）→ `.github/workflows/unity-tests.yml` 里两个 licence 作业**已加 `max-parallel: 1`**，IL2CPP 作业**依赖** EditMode 作业，workflow 顶层还有**独立的 `concurrency` 组** → 三道闸各管一段（见 §3.3）。
  这个取舍是路线 1 的直接代价：6 次激活**串行**跑，整轮会慢，但**不会随机地红**（随机红的门禁会被忽略）。

---

## 3. 怎么启用

### 3.1 先接不需要 licence 的那一半 —— ✅ **已接**

`static-conformance` 已经作为 `unity-static-conformance` 作业进了主 CI
（`.github/workflows/ci.yml` §4c，跑 `scripts/check-unity-conformance.sh`）。
它**不需要 Unity，也不需要 licence**，就能挡住「C# 与原生胶水的名字对不上」
「工作线程里调用了 Unity API」「托管异常会逃出原生边界」这三类 **真机上才会炸** 的问题。

> 这一半的检查项编号范围**不在文档里写死** —— 门禁从检查器自己的输出里取，
> 人加一项检查，报红文案自动跟着变（见 `scripts/check-unity-conformance.sh` 的注释）。

### 3.2 再接需要 licence 的那两半（路线 1 · Unity Personal）—— ✅ **已接**（2026-10-30）

1. ✅ **注册 / 登录一个 Unity 账号**（激活 Personal licence 用）。
2. ✅ **拿到 `.ulf` 许可文件**：
   - 装 Unity Hub → `Preferences` → `Licenses` → `Add` → 选 **Get a free personal license**
     → **必须点 `Add` 按钮走完激活流程**（licence 出现在 Hub 里 ≠ `.ulf` 已生成）
   - 文件位置：Windows `C:\ProgramData\Unity\Unity_lic.ulf` ·
     macOS `/Library/Application Support/Unity/Unity_lic.ulf` ·
     Linux `~/.local/share/unity3d/Unity/Unity_lic.ulf`
   - **如果 Hub 里只有「Unity Pro or Plus」选项** → 那是 `license.unity3d.com/manual`
     那条**历史**路径被 Unity 下线了；**v4 不需要走它**（v4 的 Personal 路线就是
     Hub → `.ulf`）—— 真拿不到 `.ulf` 时才需要回到 GameCI v3 文档里的 `.alf` 绕法
     （我们没走这条）
   - ✅ **licence 不绑定 Unity 版本、也不绑定操作系统** → 在 Windows 上激活，
     拿到 Ubuntu CI 上用
3. ✅ **配三个仓库 secret**（GameCI 要的就是这三个，与那个 workflow 里原本就写好的一致）：
   - `UNITY_LICENSE` = `.ulf` 的**文件内容**（不是路径）。
     ⚠️ **可以是 `.ulf` 原文，也可以是它的 base64** —— GameCI 会把 secret 的内容
     **原样**写成 `UnityLicenseFile.ulf` 再让 Unity 加载，所以**存 base64 时必须由
     workflow 先解码**：2026-10-30 首跑就是这么红的
     （`Cannot load ULF license: Data at the root level is invalid. Line 1, position 1.`
     —— base64 的第一个字符不是 `<`）。
     workflow 里那个「准备 licence」步骤会**解码 + 逐行遮蔽 + 用真 XML 解析校验**
     （静态守卫 **C21** 守住它）。
     ⚠️ **`.ulf` 原文结尾没有换行符**（本机实测 2541 字节，以 `</root>` 收尾）→
       写进 `GITHUB_ENV` 时如果直接 `cat`，heredoc 的**结束分隔符会粘在 `</root>`
       后面** → runner 报
       `Invalid value. Matching delimiter not found 'RO_LIC_EOF'`
       （**而且是在这一步结束之后才报** → 报错位置离原因很远）。
       workflow 里因此在内容后**补了一个换行**，并加了自检「结束分隔符必须**恰好**
       独占一行」（静态守卫 **C22** 守住它）。
       同一份文件还因此修好了一处：**末行不会被遮蔽**（`read` 读到最后一行时
       返回非 0）。
   - `UNITY_EMAIL` / `UNITY_PASSWORD` = Unity 账号
   —— **2026-10-30 已配好**。
4. ✅ **把那份 YAML 放进 `.github/workflows/`**。
   - ⚠️ **是「移」，不是「复制」** —— 复制会留下两份迟早漂移的 YAML，
     而漂移的那份正是「真正在跑」的那份的风险来源。
   - ⚠️ **GitHub 只认 `.github/workflows/`** —— 之前那份一直躺在
     `core/bindings/unity-ci/unity-tests.yml`，**从来没被 GitHub 跑过**。
   - 静态守卫 **C18** 现在守住这条：workflow 必须在 `.github/workflows/` 下，
     旧位置**不得留副本**。
5. ✅ **第一次跑只留一个版本**（`2022.3.62f1`）验证 licence 通路，通了再放开矩阵。
   —— ✅ **2026-10-31：licence 通路已打通** —— `2022.3.62f1` 上 **EditMode 与
     IL2CPP 两个作业都真跑并通过**（**IL2CPP / PlayMode 后端因此闭合**）。
   —— ✅ **2026-10-31：矩阵已放开**（用户拍板）—— 两个 licence 作业现在都是
     `2021.3.45f2` / `2022.3.62f1` / `6000.3.25f1` 三个版本。
     两条新承诺由 **C23** 钉住：两个作业的版本表**逐项一致**；
     **每个**作业都必须覆盖 `package.json` 声明的最低支持版本 `2021.3`
     （**逐作业**判定 —— 判并集的话，「删掉一个作业的最低版本」照样能过）。
   —— ⚠️ **矩阵变宽 = 激活次数翻三倍**（Personal licence 一次只能激活一个）→
     所以 `max-parallel: 1` 与 `needs: [unity-editmode]` 两道串行闸**必须留着**
     （§3.3）。整轮会更慢，但**不会随机地红**。
6. ⚠️ **不要删掉那个 workflow 里的三道闸** —— 见 §3.3。

> **合规自查**：Unity Personal 可商用，但门槛是「与 Unity 相关的项目收入 + 公司总融资额，
> 过去 12 个月 < $200K USD」。我们只跑自己包的 EditMode / PlayMode 测试、**不发布游戏**。
> **这条门槛需要自己确认一次**，确认结论写进本文件。

### 3.3 licence 串行化的三道闸（少一道就回到「随机红」）

Unity Personal 的 licence **一次只能激活一个**。并发激活会让 Unity 启动数秒内
`exit -1`（GameCI 官方记录的 LICENSE 类故障）。

**「随机红」比「确定地红」危险得多**：确定地红只浪费一次排查；随机红会让人
**不再相信这个信号** —— 而一个不被相信的门禁等于没有门禁。

| # | 闸 | 在哪 | 管住哪一段 |
|---|---|---|---|
| ① | workflow 级 `concurrency` | `.github/workflows/unity-tests.yml` 顶层 | 不同**运行**之间（`pull_request` 与 `push` 两轮可能同时在跑） |
| ② | `max-parallel: 1` | 两个 licence 作业的 `strategy` 里 | **矩阵内部**不并发 |
| ③ | `needs: [unity-editmode]` | `unity-il2cpp` 作业 | **跨作业**不并发 |

> ⚠️ `max-parallel` 只管**作业内部**，**管不到跨作业、更管不到跨运行** ——
> 三道闸**各管一段，缺一道就漏一段**。
>
> 静态守卫 **C18** 逐条守住这三道闸（外加「矩阵不得为空」与「三个 secret 不得缺」），
> 并配了 **7 个变异用例**证明它真的会红。

---

## 4. 本地怎么跑

### 4.1 静态检查（不需要 Unity）

```bash
cd core/bindings/unity
python tools/check_unity_conformance.py --verbose
python tools/selftest_conformance.py
```

### 4.2 Unity 测试（需要装了对应版本的 Unity Editor）

```bash
# EditMode（Mono 后端）
"$UNITY_EDITOR" \
  -batchmode -nographics -quit \
  -projectPath core/bindings/unity-ci/TestProject \
  -runTests -testPlatform EditMode \
  -testResults results/editmode.xml \
  -logFile results/editmode.log

# PlayMode（IL2CPP 后端）
"$UNITY_EDITOR" \
  -batchmode -nographics -quit \
  -projectPath core/bindings/unity-ci/TestProject \
  -scriptingBackend IL2CPP \
  -runTests -testPlatform PlayMode \
  -testResults results/playmode-il2cpp.xml \
  -logFile results/playmode-il2cpp.log
```

> ⚠️ **Windows 上 `-projectPath` 必须给相对路径**（相对当前工作目录）。
> 给绝对路径时 Unity 会把它当成相对路径再拼到 cwd 后面 → 找不到工程
> （2026-10-30 本机真跑踩到）。

> ⚠️ `-batchmode` 下 `WaitForEndOfFrame` **不会触发**，所以首帧触发器在 CI 里退化为
> 「第二帧的 `Update`」（见 `Runtime/RoUnityRuntime.cs` 的 `FireFirstFrame`）。

### 4.3 本机已经跑通的那一半（2026-10-30）

本机装了 Unity 6000.6.7f1 + Personal 免费 licence，**EditMode 这一半已经真跑通**：

```
total=26  passed=26  failed=0
```

这是 **C# 层第一次被真编译器编译**。此前它只被静态文本检查过，从未被任何编译器看过。
真跑一共挖出 **7 处只有编译/运行才能发现的缺陷**，已全部修复：

- **4 处代码缺陷**：`CS0121` 二义性、`CS1061` 方法名不存在、
  两个测试自身的期望值写错（`EvaluateCallCount` 比增量 / `NextActions` 一次性消费）；
- **3 处结构性问题**：`file:` 路径错一层、包内嵌工程导致的自引用递归、`Assets/` 缺失。

> ⚠️ 这两类**得分开说**：代码缺陷是「写得不对」，结构性问题是「摆得不对」——
> 后者清缓存修不了，只能改目录结构。

**还差的一半**：IL2CPP / PlayMode 后端（本机没装 IL2CPP 模块）与另外两个 Unity 版本 ——
这两半仍然只能由 Unity CI 闭合。


---

## 5. 测试工程

`TestProject/` 是一个 **最小 Unity 工程**，只做两件事：

| 文件 | 作用 |
|---|---|
| `Packages/manifest.json` | 用 `file:../../../unity` 引用本包，并把本包列入 `testables`（这样包里的 `Tests/` 才会被编译） |
| `ProjectSettings/ProjectVersion.txt` | 默认版本（CI 里由 action 按矩阵改写） |

它 **不是** 一个完整的游戏工程——没有场景、没有 `Assets/`。
本包的测试全部是 **EditMode / PlayMode 的纯逻辑测试**，不需要场景。

> ⚠️ `Assets/` 目录**必须存在**（放一个 `.gitkeep` 就行）：Unity 没有它会**直接拒绝打开**
> 这个工程（`Couldn't set project path to: …`）。这是 2026-10-30 本机真跑才发现的。

### 5.2 本地跑完 Unity，工作区会脏 —— 两个受版本控制的文件会被改写

Unity Editor 6000 打开这个工程时，会**改写两个受版本控制的文件**：

| 文件 | 它会改成什么 | 为什么不能提交 |
|---|---|---|
| `TestProject/Packages/manifest.json` | 补上 7 个 `com.unity.modules.*` + `com.unity.multiplayer.center`，并把 `com.unity.test-framework` 从 `1.1.33` 升到 `1.8.0` | **版本专属**：`com.unity.multiplayer.center` 只有 6000 有 → 提交进去会打断 2021.3 / 2022.3 矩阵 |
| `TestProject/ProjectSettings/ProjectVersion.txt` | `2022.3.62f1` → `6000.6.7f1` | 本机 Editor 版本；CI 是**按矩阵改写**它的 |

还原办法：

```bash
git checkout -- core/bindings/unity-ci/TestProject/Packages/manifest.json \
                core/bindings/unity-ci/TestProject/ProjectSettings/ProjectVersion.txt
```

> ⚠️ **`git checkout --` 是从「暂存区」还原的**。如果你改了这两个文件但**还没 `git add`**，
> 这一条命令会把你的修改一起退回去 —— 2026-10-30 本轮就被这个坑过一次
> （刚写好的 `file:../../../unity` 被还原成了旧的 `file:../../`）。
> → 正确顺序：**先 `git add`，再跑 Unity，最后 `git checkout --`**。

其余 Unity 产物（`Library/` / `Temp/` / `Logs/` / `UserSettings/` / `*.meta` /
`packages-lock.json` / `ProjectSettings/*.asset`）都由 `.gitignore` 挡住，不进仓。

### 5.3 为什么测试工程在**包目录之外**

本目录（`core/bindings/unity-ci/`）是本包的**同级目录**，不是包目录的一部分。
这不是随手摆的，是被 Unity 的实际行为逼出来的（2026-10-30 本机真跑）：

Unity 会把 `file:` 引用的本地包**挂进工程**（`Packages/com.ro.unity` 是个 junction）。
如果测试工程在包目录里面，就会形成**自引用递归**：

```
core/bindings/unity/           ← 包
└── ci/TestProject/            ← 工程（2026-10-30 之前放这里）
    └── Packages/com.ro.unity  ← junction 指回上面那个包
```

工程挂载包 → 包里又装着这个工程 → Unity 扫资源时无限下钻，实测报出四类故障：

| 现象 | Unity 的原话 |
|---|---|
| 资源树里嵌了 Library | `Detected Library folder embedded in an asset folder` |
| 同一份 ProjectSettings 出现两次 | `GUID [...] conflicts with:` |
| API Updater 挑错同名程序集 | `Multiple matches found for assembly name 'UnityEngine.TestRunner'` |
| 目录监控被递归撑爆 | `Directory monitor buffer overflow for 'Packages/com.ro.unity'` |

**这不是「清一下 `Library/`」能修的** —— 递归的根源在**目录结构**上。
所以工程搬到了包外面，`manifest.json` 的引用相应改成 `file:../../../unity`
（`file:` 的相对基准是 **`manifest.json` 所在目录**，也就是 `Packages/`）。

> ⚠️ **别把工程搬回包目录**。要加新的 Unity 工程测试，也放在 `core/bindings/unity-ci/` 下面。


---

## 6. 真机验证（本地跑不了的部分）

CI 只能证明「逻辑对」。下面这几条 **必须** 在真机上做：

| # | 验证什么 | 怎么做 |
|---|---|---|
| 1 | Android 的 JNI 通路真的通 | 出包安装，看 `[RO] RO 已装配: plan_id=...` 这行日志 |
| 2 | iOS 的 P/Invoke 真的通 | 同上 |
| 3 | 空闲线程不崩 | 静置 60 秒，确认 `trigger: idle` 的 SDK 被初始化了，且游戏无异常 |
| 4 | 主线程适配器真的在主线程 | 适配器里打印 `Thread.CurrentThread.ManagedThreadId` |
| 5 | 未同意时追踪类 SDK 零请求 | mitmproxy / Charles 抓包 |

这些对应主计划 T3.8（双端真机兼容测试）与 T2.5（网络层验证），不属于本包。
