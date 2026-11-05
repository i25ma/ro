# 不依赖 Unity 的测试工程

这个工程让 `Runtime/Core/`（纯程序集，`noEngineReferences: true`）的逻辑
**在没有 Unity 的机器上** 也能被单测。

```bash
cd core/bindings/unity/Tests/Standalone
dotnet test
```

## 它跑的是什么

| 来源 | 内容 |
|---|---|
| `../../Runtime/Core/**/*.cs` | 纯逻辑程序集（ABI 常量、状态、宿主执行层、空闲观察器） |
| `../FakeCoreBridge.cs` | 测试替身 |
| `../RoOrchestratorTests.cs` | 宿主执行层的职责（闩锁 / 掩码 / 门闩回升 / 派发） |
| `../RoPlanHeaderTests.cs` | `plan.bin` 头解析的 fail-safe 规则 |
| `../RoIdleWatcherTests.cs` | 空闲判定 |

**链接**（不是复制）Unity 侧的那几个文件——所以两边跑的是 **同一份断言**，
不会出现「Unity 侧改了、独立工程没改」的漂移。

## 它跑不了什么

| 跑不了 | 为什么 |
|---|---|
| `Runtime/`（Unity 宿主） | 依赖 `UnityEngine` |
| `Runtime/Interop/`（原生桥） | 依赖 `UnityEngine.AndroidJavaClass` / `DllImport` |
| 任何真机行为 | 需要真机 |

那些由 **Unity Test Runner**（`Tests/README.md`）与 **真机验证** 覆盖。

> ⚠️ 需要 **网络** 拉取 NUnit / Test SDK 包。离线环境请用 Unity Test Runner 那条路。
