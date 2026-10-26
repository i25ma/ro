# Unity 绑定的 CI

> **本目录的内容尚未接入主 CI。**
> `.github/workflows/ci.yml` 不属于本包，因此这里只提供 **可直接粘贴的片段**。
> 启用方式见下方「怎么启用」。

---

## 1. 现状

| 作业 | 在 `ci.yml` 里？ | 覆盖什么 |
|---|---|---|
| `static-conformance` | ❌ | 静态一致性检查（C1–C12）+ 检查器自检 |
| `unity-editmode` | ❌ | 2021.3 / 2022.3 / 6000 的 EditMode 测试（= Mono 后端） |
| `unity-il2cpp` | ❌ | 同三个版本的 PlayMode 测试（IL2CPP 后端） |

主计划 **T3.1** 的验收标准是：

> Unity 2021.3 / 2022.3 / 6000 三个版本均可编译运行；**IL2CPP 与 Mono 两种后端均通过**。

上面三个作业合起来正对应这条验收标准。

---

## 2. 为什么还没接

| # | 原因 | 谁能解 |
|---|---|---|
| 1 | **需要 Unity licence**：`game-ci/unity-test-runner` 在容器里装 Unity Editor，必须有有效的 `UNITY_LICENSE`（个人或 Pro 的序列号 / 许可证文件）。仓库里没有这个 secret。 | 运维 / 技术负责人：申请 licence 并把它配成仓库 secret |
| 2 | **CI 机器要装三个 Unity 版本**：每个版本 ~5GB，`unityVersion` 矩阵意味着缓存要按版本分别保留。 | 运维：确认 runner 磁盘与缓存配额 |
| 3 | **IL2CPP 的 PlayMode 运行需要 Linux IL2CPP 模块**：`unity3d` 镜像自带 Editor，但 IL2CPP 支持要额外确认。 | 在有 licence 的 CI 上试跑一次即可确认 |
| 4 | **主 CI 的作业清单由 `ci.yml` 的 owner 维护**：本包不越权改那个文件。 | `ci.yml` 的 owner 合并本片段 |

> 第 1 条是 **硬阻塞**：没有 licence，`game-ci/unity-test-runner` 会直接失败。
> 静态检查（`static-conformance`）**不需要 licence**，可以先接。

---

## 3. 怎么启用

### 3.1 先接不需要 licence 的那一半

把 `unity-tests.yml` 里的 `static-conformance` 作业复制进 `.github/workflows/ci.yml`：

```yaml
  unity-static-conformance:
    name: Unity 静态一致性检查
    runs-on: ubuntu-latest
    defaults:
      run:
        shell: bash
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: 静态检查（C1–C12）
        run: python core/bindings/unity/tools/check_unity_conformance.py
      - name: 检查器自检
        run: python core/bindings/unity/tools/selftest_conformance.py
```

这一步 **马上** 有价值：它不需要 Unity，就能挡住「C# 与原生胶水的名字对不上」
「工作线程里调用了 Unity API」「托管异常会逃出原生边界」这三类 **真机上才会炸** 的问题。

### 3.2 再接需要 licence 的那两半

1. 申请 Unity licence，把内容放进仓库 secret `UNITY_LICENSE`；
2. 把 `unity-tests.yml` 整个文件复制到 `.github/workflows/unity-tests.yml`；
3. 第一次跑只留一个版本（`2022.3.62f1`）验证 licence 通路，再放开矩阵。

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
