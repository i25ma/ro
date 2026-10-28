# RO Plan Upload Protocol v1（`upload_protocol_version = 1`）

> **本文件描述「客户端如何把一份编排计划发布到服务端、服务端如何把它下发到设备」的标准协议。**
>
> **设计立场（重要）**：协议本身是**公开**的，实现是**私有**的。
> `ro-cli upload` 留在开源仓里，但**端点、鉴权、租户全部由使用者配置**——
> 开源仓里**不存在任何默认服务端地址**。
> 这既是「仓库边界 = 能力边界」的直接体现，也意味着：
> **任何人都可以按本协议实现自己的服务端**，RO 不绑定任何一家。

---

## 1. 为什么上传协议要公开

| 理由 | 说明 |
|---|---|
| **私有化部署** | 客户要接自己的服务端，就必须能照着协议实现 |
| **协议即产品** | 客户的 SRE 能看懂协议 = 我们的部署摩擦低 |
| **边界清晰** | 开源仓只负责「产出正确的计划」+「按标准协议发出去」，不负责「云」 |

> **付费点在服务端，不在协议。** 客户端与协议免费开源；
> 托管的策略下发、看板、告警、审计是商业能力（见主计划 §2.5）。

---

## 2. 端点配置

**端点完全由环境变量指定，开源仓内无任何硬编码地址。**

| 变量 | 必填 | 说明 |
|---|---|---|
| `RO_UPLOAD_ENDPOINT` | 是（上传时） | 服务端根地址，如 `https://api.example.com`。**不带尾斜杠** |
| `RO_UPLOAD_TOKEN` | 是（上传时） | Bearer token。**只从环境变量读，绝不从命令行参数读**（命令行参数会进 shell history） |
| `RO_UPLOAD_TENANT` | 否 | 多租户标识；缺省为 `default` |
| `RO_UPLOAD_TIMEOUT_SECS` | 否 | HTTP 超时，默认 30 |

> **命令行参数只支持 `--endpoint` 覆盖地址**（CI 里常见），
> **token 永远只从 `RO_UPLOAD_TOKEN` 读**——`ro-cli upload --token xxx` 不是合法用法。

**没有任何配置时**：`ro-cli upload` 打印一段可执行的错误提示后**以退出码 2 退出**，
**不尝试任何默认地址**。

---

## 3. 上传（`ro-cli upload` → 服务端）

### 3.1 请求

```
POST {endpoint}/api/v1/plans
Content-Type: application/json; charset=utf-8
Authorization: Bearer {RO_UPLOAD_TOKEN}
X-RO-Tenant: {tenant}
X-RO-Protocol-Version: 1
```

### 3.2 请求体

```jsonc
{
  "protocol_version": 1,
  "plan": {
    "plan_id": "0f9a...",            // 16 字节 uuidv5，内容派生（见 §3.3）
    "static_hash": "hex64",          // 静态段 sha256
    "format_version": 1,
    "core_abi_version": 3,
    "spec_version": "1.0",
    "sdk_count": 4,
    "sdks": [
      { "sdk_id": 0, "adapter_id": 0, "trigger": 1, "priority": 10,
        "requires_mask": 0, "deps_mask": 0, "enabled": 1 }
    ]
  },
  "segments": {
    "static_base64": "....",         // 静态段（不含 HEADER）
    "dynamic_base64": "...."         // 动态段（可为空）
  },
  "source": {
    "config_sha256": "hex64",        // 源 YAML 的 sha256（用于溯源）
    "cli_version": "0.1.0"
  }
}
```

**字段说明**：

| 字段 | 必填 | 说明 |
|---|---|---|
| `plan.plan_id` | 是 | 由静态段内容派生（`uuidv5(NS_RO, static_hash)`），**不是随机生成的** |
| `plan.sdks[]` | 是 | **仅为可读性摘要**，服务端**不依赖**它做判定 |
| `segments.static_base64` | 是 | 静态段原始字节（**服务端只读，不允许通过任何接口修改**） |
| `segments.dynamic_base64` | 是 | 动态段原始字节（**唯一允许被下发改写的部分**） |
| `source.config_sha256` | 否 | 源 YAML 的哈希，用于「同一份 YAML 是否被反复上传」的对账 |

#### `plan.sdks[]` 的字段类型（协议 v1 冻结）

> 这张表是**机器可读**的：`tools/check_upload_protocol.py` 按它核对客户端实际发出的
> payload，闭源仓的 `upload_protocol_test.rs` 按它核对服务端的反序列化。
> **表与示例冲突时以表为准**，两者不一致会被门禁当场报红。

| 字段 | 类型 | 说明 |
|---|---|---|
| `sdk_id` | int | SDK 编号（`spec/sdk-enum.json`：`sdk_id ∈ [0,31]`） |
| `adapter_id` | int | 适配器编号 |
| `trigger` | int | 触发源枚举值（`consent` / `firstFrame` / `idle` / `manual`） |
| `priority` | int | 优先级，数值越小越先 |
| `requires_mask` | int | 状态依赖位掩码（bit N = 依赖 sdk_id N） |
| `deps_mask` | int | 顺序依赖位掩码（bit N = 依赖 sdk_id N） |
| `enabled` | int | **必须是 0/1 整数，不是布尔** |

> ⚠️ **`enabled` 在线路上是整数，静态段里才是 bit。**
>
> 计划二进制（`ro-plan-format`）的 `SdkEntry.enabled` 是 `bool` —— 那是**二进制布局**，
> 不是**线路格式**。上线路径一律用整数 0/1。
>
> 历史上客户端曾把 `bool` 直接透传成 JSON `true`，服务端按 `i32` 反序列化直接 400
> （`invalid type: boolean true, expected i32`）—— **整条 upload 链路不可用**，
> 而客户端与服务端**各自的单测都是绿的**：各自自洽不等于彼此一致。
>
> `plan.sdks[]` 只是可读性摘要、服务端不依赖它做判定，但它**仍然必须能被解析** ——
> 解析不了就是整条请求 400。

### 3.3 幂等性

`plan_id` 由内容派生 → **重复上传同一份计划是幂等的**：
服务端按 `plan_id` 去重，重复请求返回 `200` 且 `created: false`，**不产生新版本**。

> 这条很重要：CI 可能重跑，构建产物可能重传。
> 幂等靠**内容寻址**，不靠客户端去重逻辑。

### 3.4 响应

```jsonc
{
  "ok": true,
  "created": true,
  "plan_id": "0f9a...",
  "version": 7,                      // 该 plan 在服务端的新版本号
  "accepted_at": "2026-10-26T09:00:00Z",
  "warnings": []
}
```

### 3.5 错误响应

```jsonc
{
  "ok": false,
  "error": {
    "code": "STATIC_SEGMENT_IMMUTABLE",
    "message": "the static segment of a published plan is immutable",
    "detail": "..."
  }
}
```

| HTTP | `error.code` | 含义 |
|---|---|---|
| 400 | `MALFORMED_REQUEST` | 请求体不合法 |
| 401 | `UNAUTHORIZED` | token 无效或缺失 |
| 403 | `FORBIDDEN` | token 有效但无权发布到该租户 |
| 409 | `STATIC_SEGMENT_IMMUTABLE` | 试图修改已发布计划的静态段 |
| 409 | `VERSION_CONFLICT` | 同一 `plan_id` 已存在但内容不同（**理论上不可能**，除非有人伪造） |
| 422 | `UNSUPPORTED_ABI` | `core_abi_version` / `format_version` 服务端不识别 |
| 429 | `RATE_LIMITED` | 触发限流；`Retry-After` 给出建议等待秒数 |
| 5xx | `SERVER_ERROR` | 服务端故障；客户端按指数退避重试 |

> **`STATIC_SEGMENT_IMMUTABLE` 是一条独立的错误码，不是 400 的一部分。**
> 它的存在本身就是产品承诺：**云端下发永远改不了静态段**。

---

## 4. 设备侧拉取（服务端 → 端上）

> 端上协议由 Telemetry / Dispatch 客户端实现，**不属于本文件的实现范围**，
> 但协议本身在此定义，以免两端各写一套。

```
GET {endpoint}/api/v1/plans/current?platform=android&app_id=com.example.game&core_abi=3
Authorization: Bearer {device_token}
```

```jsonc
{
  "ok": true,
  "plan_id": "0f9a...",
  "version": 7,
  "format_version": 1,
  "core_abi_version": 3,
  "dynamic_base64": "....",          // 覆盖：trigger / priority / enabled / conditionTimeoutMs
  "kill_switch": { "sdk_id": 3, "enabled": false, "reason": "incident-2026-10-25" },
  "expires_at": "2026-11-25T09:00:00Z"
}
```

**版本兼容**：设备上报自己支持的 `core_abi`；服务端只下发**兼容的**版本，
不兼容则返回 `409` + `UNSUPPORTED_ABI`，设备保持使用本地缓存的最后一份可用计划。

**离线**：拉取失败时，设备使用**本地缓存的最后一份可用计划**（含其 kill-switch）。
缓存过期策略由端上实现决定，服务端通过 `expires_at` 提供建议。

---

## 5. kill-switch

```
PUT {endpoint}/api/v1/plans/{plan_id}/kill-switch
```

```jsonc
{
  "enabled": false,
  "sdk_id": 3,
  "reason": "incident-2026-10-25",
  "expires_at": null
}
```

**约束**：

1. kill-switch **只能关，不能开**——打开一个被关掉的 SDK 需要走正常的策略发布流程（留痕、评审）。
2. kill-switch **可以单独生效**，不必重新发布整份计划（这是它存在的意义：**60 秒内生效**）。
3. 每次 kill-switch 操作**写审计日志**（谁、何时、为什么、影响哪个 sdk_id）。

---

## 6. 回滚

```
POST {endpoint}/api/v1/plans/{plan_id}/rollback
```

服务端把当前版本切回**上一个已发布版本**，并记审计日志。
回滚**不删除**任何版本——版本链完整保留，可来回切换。

**版本链模型**（服务端）：

```
plan_id = 0f9a...
  ├── v1  dynamic: (empty)
  ├── v2  dynamic: (empty)        ← 回滚目标
  ├── v3  dynamic: trigger override for sdk 3
  └── v4  dynamic: (empty)        ← 当前
```

---

## 7. 静态段不可变（**产品承诺**）

**服务端在任何接口下都不得修改已发布计划的静态段。**

| 段 | 可否被云端改写 | 为什么 |
|---|---|---|
| **静态段** | ❌ **永不** | 静态段包含 **SDK 身份、依赖图、拓扑序**——依赖图错了会导致 SDK 初始化顺序错误，进而导致归因数据错误。改静态段 = 改归因事实 = 不可接受 |
| **动态段** | ✅ 可以 | 动态段只有 4 个可热更的旋钮：`trigger` / `priority` / `enabled` / `conditionTimeoutMs`。改错了最多是「时机不对」，不会造成依赖错误 |

**被依赖方被跳过 → 依赖方连带跳过**这条语义由 Core 保证（`REASON_DEPEND_BLOCKED`），
**云端下发无法绕过**——因为云端只能改 `enabled` 这一个布尔，而跳过传染是 Core 的固定语义。

> **这是「依赖传染不可配置」这条决策的直接收益**：
> 即使云端下发被攻破，也不能让一个「依赖链」绕过同意门闩。

---

## 8. 安全要求

| 项 | 要求 |
|---|---|
| 传输 | 生产环境**必须** HTTPS；服务端拒绝明文 HTTP（可显式配置内网例外） |
| 凭据 | token 只从环境变量读；**不写入日志、不写入产物、不写进 shell history** |
| 审计 | 所有写操作（发布 / kill-switch / 回滚）记审计日志 |
| 幂等 | 全部写接口按内容寻址幂等，重试安全 |
| 限流 | 按 token + 租户限流 |
| 最小权限 | 发布 token 与设备拉取 token **分离**，设备 token 不能写 |

---

## 9. 客户端行为约定（`ro-cli upload`）

| 约定 | 说明 |
|---|---|
| **不重试非幂等错误** | 400/401/403/409/422 **立即失败**，不重试 |
| **5xx 与网络错误指数退避重试** | 最多 3 次，退避 1s / 2s / 4s |
| **`--dry-run` 只做本地校验** | 解析 YAML、装配 plan、算 hash，**不发任何网络请求** |
| **`--format json` 输出机器可读结果** | 与其它子命令一致的 JSON envelope |
| **退出码** | 见 [`plan-format.md`](plan-format.md) §7 的统一退出码表 |

---

## 10. 版本

| 变更 | 允许 | `protocol_version` |
|---|---|---|
| 新增可选字段 | ✅ | minor |
| 新增接口 | ✅ | minor |
| **删除**字段或接口 | ❌ | —— |
| 修改字段语义 | ❌ | —— |
| 修改「静态段不可变」这条约束 | ❌ | —— |

客户端必须在请求头带 `X-RO-Protocol-Version`，服务端据此识别不兼容客户端并拒绝。
