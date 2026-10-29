# Unity 绑定的 CI

> **「需要 licence 的那两半」尚未接入主 CI。**
> `static-conformance` 那一半**已经接了**（主 CI 的 `unity-static-conformance` 作业）；
> 另外两半要在 `.github/workflows/` 下建一个独立 workflow，因此这里提供
> **可直接粘贴的片段**。启用方式见下方「怎么启用」。

---

## 1. 现状

| 作业 | 在 `ci.yml` 里？ | 覆盖什么 |
|---|---|---|
| `static-conformance` | ✅ **已接**（作业名 `unity-static-conformance`，`ci.yml` §4c） | 静态一致性检查（C1–C16）+ 检查器自检 |
| `unity-editmode` | ❌ | 2021.3 / 2022.3 / 6000 的 EditMode 测试（= Mono 后端） |
| `unity-il2cpp` | ❌ | 同三个版本的 PlayMode 测试（IL2CPP 后端） |

主计划 **T3.1** 的验收标准是：

> Unity 2021.3 / 2022.3 / 6000 三个版本均可编译运行；**IL2CPP 与 Mono 两种后端均通过**。

上面三个作业合起来正对应这条验收标准。

---

## 2. 为什么还没接

| # | 原因 | 谁能解 | 状态 |
|---|---|---|---|
| 1 | **需要 Unity licence**：`game-ci/unity-test-runner` 在容器里装 Unity Editor，必须有有效的 `UNITY_LICENSE`（个人或 Pro 的序列号 / 许可证文件）。 | 运维 / 技术负责人：申请 licence 并把它配成仓库 secret | **路线已定（2026-10-29）：Unity Personal 免费 licence** —— 见 §2.1 |
| 2 | **CI 机器要装三个 Unity 版本**：每个版本 ~5GB，`unityVersion` 矩阵意味着缓存要按版本分别保留。 | 运维：确认 runner 磁盘与缓存配额 | 待办 |
| 3 | **IL2CPP 的 PlayMode 运行需要 Linux IL2CPP 模块**：`unity3d` 镜像自带 Editor，但 IL2CPP 支持要额外确认。 | 在有 licence 的 CI 上试跑一次即可确认 | 待办 |
| 4 | **主 CI 的作业清单由 `ci.yml` 的 owner 维护**：本包不越权改那个文件。 | `ci.yml` 的 owner 合并本片段 | 待办 |

> 第 1 条是 **硬阻塞**：没有 licence，`game-ci/unity-test-runner` 会直接失败。
> 静态检查（`static-conformance`）**不需要 licence**，**已经接进主 CI 了**。

### 2.1 licence 路线：Unity Personal（免费）—— 2026-10-29 决定

三条候选里选了**零成本**的那条。结论和代价如下：

| 路线 | 结论 | 理由 |
|---|---|---|
| **Unity Personal 免费 licence** | ✅ **采用** | 0 元；GameCI 要求的三个 secret（`UNITY_LICENSE` / `UNITY_EMAIL` / `UNITY_PASSWORD`）**与本片段原本就写好的那三个完全一致** → 不用改代码 |
| Unity Build Automation（托管） | ❌ | 不用自己管激活，但按用量计费；**DevOps 的 free plan 一旦超额会直接锁掉项目**，不升级则**云存储 30 天后删除**。我们矩阵很重（3 版本 × 2 后端），超额风险高 |
| 不采购，接受 T3.1 差一步 | ❌ | 零成本零风险，但 **C# 真编译这一项永久缺失** —— 而这正是 T3.1 的验收标准本身 |

**路线 1 的前提与已知摩擦**（都是硬事实，不是推测）：

- **可商用**：Unity Personal 可用于商业开发，门槛是「与 Unity 相关的项目收入 + 公司总融资额，过去 12 个月 < $200K USD」。我们只跑自己包的 EditMode / PlayMode 测试、**不发布游戏**，落在门槛内。**这条门槛要自己确认一次。**
- **licence 不绑定 Unity 版本，也不绑定操作系统** → 可以在 Windows 上用 Unity Hub 激活拿到 `.ulf`，拿到 Ubuntu CI 上用。
- ⚠️ **Unity 已不再支持 Personal 的手动激活入口**（GameCI 官方记录）：只能走 `https://license.unity3d.com/manual` 上传 `.alf` 文件。
- ⚠️ **并发激活会让 Unity 启动数秒内 exit -1**（GameCI 官方记录的 LICENSE 类故障，处置是等 30 秒重试）→ `unity-tests.yml` 里两个 licence 作业**已加 `max-parallel: 1`**，并且 IL2CPP 作业**依赖** EditMode 作业 → 跨作业也不会并发激活。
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

### 3.2 再接需要 licence 的那两半（路线 1 · Unity Personal）

1. **注册 / 登录一个 Unity 账号**（激活 Personal licence 用）。
2. **拿到 `.ulf` 许可文件**：
   - 装 Unity Hub → `Preferences` → `Licenses` → `Add` → 选 **Get a free personal license**
     → **必须点 `Add` 按钮走完激活流程**（licence 出现在 Hub 里 ≠ `.ulf` 已生成）
   - 文件位置：Windows `C:\ProgramData\Unity\Unity_lic.ulf` ·
     macOS `/Library/Application Support/Unity/Unity_lic.ulf` ·
     Linux `~/.local/share/unity3d/Unity/Unity_lic.ulf`
   - **如果 Hub 里只有「Unity Pro or Plus」选项** → Personal 的手动激活入口已被 Unity 下线
     → 走 `https://license.unity3d.com/manual` 上传 `.alf` 文件（GameCI 官方记录的绕法）
   - ✅ **licence 不绑定 Unity 版本、也不绑定操作系统** → 在 Windows 上激活，
     拿到 Ubuntu CI 上用
3. **配三个仓库 secret**（GameCI 要的就是这三个，与片段里已有的完全一致）：
   - `UNITY_LICENSE` = `.ulf` 的**文件内容**（不是路径）
   - `UNITY_EMAIL` / `UNITY_PASSWORD` = Unity 账号
4. **把 `unity-tests.yml` 整个文件复制到 `.github/workflows/unity-tests.yml`**。
5. **第一次跑只留一个版本**（`2022.3.62f1`）验证 licence 通路，通了再放开矩阵。
6. ⚠️ **不要删掉片段里的 `max-parallel: 1` 和跨作业的 `needs`** ——
   它们是路线 1 的**硬要求**：并发激活 licence 会让 Unity 启动数秒内 exit -1，
   门禁会**随机地红**（随机红的门禁会被忽略）。

> **合规自查**：Unity Personal 可商用，但门槛是「与 Unity 相关的项目收入 + 公司总融资额，
> 过去 12 个月 < $200K USD」。我们只跑自己包的 EditMode / PlayMode 测试、**不发布游戏**。
> **这条门槛需要自己确认一次**，确认结论写进本文件。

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
  -projectPath core/bindings/unity/ci/TestProject \
  -runTests -testPlatform EditMode \
  -testResults results/editmode.xml \
  -logFile results/editmode.log

# PlayMode（IL2CPP 后端）
"$UNITY_EDITOR" \
  -batchmode -nographics -quit \
  -projectPath core/bindings/unity/ci/TestProject \
  -scriptingBackend IL2CPP \
  -runTests -testPlatform PlayMode \
  -testResults results/playmode-il2cpp.xml \
  -logFile results/playmode-il2cpp.log
```

> `-batchmode` 下 `WaitForEndOfFrame` **不会触发**，所以首帧触发器在 CI 里退化为
> 「第二帧的 `Update`」（见 `Runtime/RoUnityRuntime.cs` 的 `FireFirstFrame`）。

---

## 5. 测试工程

`ci/TestProject/` 是一个 **最小 Unity 工程**，只做两件事：

| 文件 | 作用 |
|---|---|
| `Packages/manifest.json` | 用 `file:../../` 引用本包，并把本包列入 `testables`（这样包里的 `Tests/` 才会被编译） |
| `ProjectSettings/ProjectVersion.txt` | 默认版本（CI 里由 action 按矩阵改写） |

它 **不是** 一个完整的游戏工程——没有场景、没有 `Assets/`。
本包的测试全部是 **EditMode / PlayMode 的纯逻辑测试**，不需要场景。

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
