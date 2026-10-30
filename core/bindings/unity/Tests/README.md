# 测试

> 两层测试，覆盖两种「有没有 Unity」的场景。

| 层 | 跑在哪 | 需要什么 | 覆盖什么 |
|---|---|---|---|
| **Unity Test Framework**（`RoOrchestratorTests.cs` 等） | Unity EditMode / PlayMode | Unity Editor | 宿主执行层的全部职责 |
| **静态一致性检查**（`tools/`） | 任何机器 | Python 3 | C# ↔ 原生胶水的名字 / 参数 / 线程 / 异常边界 |

---

## 1. 在 Unity 里跑

### 用 Test Runner

1. 用 Unity 打开 `core/bindings/unity-ci/TestProject`（最小测试工程；
   ⚠️ 它在**包目录之外**，理由见 `core/bindings/unity-ci/README.md` §5.3）；
2. `Window ▸ General ▸ Test Runner`；
3. 选 `EditMode`，点 `Run All`。

### 用命令行

```bash
"$UNITY_EDITOR" \
  -batchmode -nographics -quit \
  -projectPath core/bindings/unity-ci/TestProject \
  -runTests -testPlatform EditMode \
  -testResults results/editmode.xml \
  -logFile results/editmode.log
```

> ⚠️ `-batchmode` 下 `WaitForEndOfFrame` **不会触发**，首帧触发器退化为
> 「第二帧的 `Update`」。这不影响断言——首帧测试断言的是 **闩锁位**，
> 不是渲染时序。

---

## 2. 不装 Unity 也能跑的那部分

`Runtime/Core/` 是 **纯程序集**（`noEngineReferences: true`），不引用 `UnityEngine`。
因此它可以在 **任何有 .NET SDK 的机器上** 编译并跑测试：

```bash
cd core/bindings/unity/Tests/Standalone
dotnet test
```

（`Standalone/` 是一个不依赖 Unity 的 NUnit 工程，见其中的 README。）

---

## 3. 静态检查

```bash
cd core/bindings/unity
python tools/check_unity_conformance.py --verbose
python tools/selftest_conformance.py
```

这两条 **不需要 Unity**，所以它们是 CI 上 **最先** 能跑起来的门。

---

## 4. 测了什么

| 文件 | 覆盖 |
|---|---|
| `RoOrchestratorTests.cs` | 降级、trigger 闩锁、掩码维护、门闩回升、异常隔离、主线程派发 |
| `RoPlanHeaderTests.cs` | `plan.bin` 头解析的 fail-safe 规则 |
| `RoIdleWatcherTests.cs` | 空闲判定：一次空闲只触发一次、活动后能再次触发 |

> ⚠️ 这些测试 **不** 覆盖 Core 的调度算法——那由跨端 golden vectors 负责。
> 替身（`FakeCoreBridge`）只「按预设吐出动作」，测的是 **宿主职责**。
