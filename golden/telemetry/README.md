# `event_id` 冻结向量

**规范**：[`spec/telemetry-spec.md`](../../spec/telemetry-spec.md) §5.1（幂等键的规范编码）。

## 这是什么

`telemetry-spec.md` §5 的 L2 规则规定 `event_id` 是**确定性幂等键**：
传输失败重试时必须用**同一个** `event_id`，服务端按它幂等落库。
v1.1 只规定了输入 **顺序**，**没规定字节编码** —— 于是三份实现各写各的：

| 实现 | v1.1 时期的算法 | 输出 |
|---|---|---|
| Android（Kotlin） | `0x00` 分隔符 + SHA-256 前 16 字节 | 32 位 hex |
| iOS（Swift） | FNV-1a 64 位 | 16 位 hex |
| 服务端兜底（Collector） | 长度前缀，但字段顺序不同、输出完整摘要 | 64 位 hex |

三份实现**各自自洽**、各自测试全绿，**却从不产生相同的 `event_id`**。
之所以没人发现：三份实现的测试**都只断言「确定性」和「互异性」**，
从来没有一条断言「两端对同一组输入给出同一个值」。
**各自自洽的测试，证不了跨端一致。**

v1.2 把字节编码写进规范 §5.1，这个文件就是那根钉子：
**Kotlin 端、iOS 端、服务端兜底各自读同一份向量**，任何一端改了算法，它那一侧立刻红。

## 文件格式

```
<id> | <session_id> | <sdk_id> | <event_type> | <seq> | <expected>
```

- `sdk_id` = `-1` 表示「本事件不属于任何 SDK」（会话级事件）；
- `expected` = 32 个小写十六进制字符；
- 行尾 `LF`，UTF-8 **不带 BOM**；
- `#` 开头是注释行。

> ⚠️ 本文件是**测试夹具**，不是协议产物：
> `session_id` 不得包含 `|` 或换行符（否则列会错位）。
> **算法本身对任意 UTF-8 都成立** —— 这里的限制只是夹具格式的限制。

## 谁在消费它

| 消费方 | 载体 | 位置 |
|---|---|---|
| 规范 ↔ 向量 | `scripts/lib/event_id.py`（规范的可执行形态） | 公开仓 |
| 门禁 | `scripts/check-event-id.sh` | 公开仓 |
| Android 端 | `EventId` + `EventIdVectorTest` | `core/kotlin/` |
| iOS 端 | `RoEventId` + `EventIdVectorTests` | `core/swift/` |
| 服务端兜底 | `compute_event_id` + `event_id_test.rs` | 闭源仓（跨仓只读） |

## 怎么重新生成

**不要为了让某个实现「通过」而手改 `expected`** —— 改了它，三端断言同时变红，
这正是它存在的意义。

真正需要改的是**规范**（改规范就是改协议）。改完规范之后：

```bash
python scripts/lib/event_id.py generate --root . --force
python scripts/lib/event_id.py verify   --root .
```

`verify` 会核对三件事：

1. 规范 §5.1 的**参数表**与参考实现钉死的取值一致（规范被改而向量没改 → 红）；
2. 规范 §5.1 的**字节布局代码块**包含全部 6 个关键片段（规范被改到只剩一半 → 红）；
3. 每条向量的 `expected` 与参考实现的实算一致（向量被手改 → 红）。

## 用例设计

每条用例都要能**证伪某个具体错误**：

| 用例 | 证伪什么 |
|---|---|
| v02 / v03 / v04 / v05 | 四个输入维度任意一个漏进哈希 |
| v06 / v07 / v14 | 「无 SDK」哨兵值写错 |
| v10 | `len()` 按字符数算而不是按 **UTF-8 字节数**算 |
| v11 | 长度前缀用 1 字节而不是 4 字节（`session_id` 256 字节） |
| v12 | `sdk_id` 取值范围（最大合法值 31） |
| v13 / v14 | `seq` 用 u16 / i32 编码 |
| v15 / v16 | **分隔符式编码**的拼接歧义（`"ab"` vs `"a"` 必须给出不同的 id） |
| v17 | 空 `session_id`（退化输入，算法仍必须给出确定值而不是崩） |

---

# `wire_format` 冻结向量

**规范**：[`spec/telemetry-spec.md`](../../spec/telemetry-spec.md) §6.5（线格式）。

## 这是什么

规范 §6.3 只规定「批量 POST + gzip」，**从未规定 JSON 的形态**。结果两端各写各的：

| | 规范说 | 服务端要 | Android 此前实际发 | iOS 此前实际发 |
|---|---|---|---|---|
| 每条事件 | **没写** | **平铺** | `{event_type, event_id, severity, payload:{…}}` | `{event_id, session_id, seq, event_type, fields:{…}}` |
| 请求体 | 没写 | 裸数组 或 `{"events":[…]}` | 裸数组 | `{"events":[…]}` |

**互不相同**，而且**都不是服务端要的那种** → 服务端**一条都收不了**：
嵌套键不在可接受键集合里被**丢弃并点名**，
顶层的 `session_id` / `t_mono` / `t_wall` 又不在 → 按必填校验**整批拒收**。

之所以长期没人发现：§3 的字段字典对账只查**字段名集合**，从不对账**键在哪一层**。
**集合闭合 ≠ 形状闭合。**

v1.7 把线格式写进规范（§6.5），这个文件就是那根钉子：
**Kotlin 端、iOS 端、服务端 Collector 各自读同一份向量**。

## 文件格式

**JSONL** —— 每行一个 JSON 对象：

```
{"id": "w01", "input": {…}, "expected": {…}}
```

- `id` = 用例编号；
- `input` = 端上用来构造事件的输入（**不含** `event_id` / `spec_version` ——
  前者由端上按 §5.1 的算法算出，后者由端上按规范版本号填）；
- `expected` = 端上编码后**必须逐键相同**的线格式事件（顶层平铺）。

> ⚠️ 比对方式是**逐键**（键集合 + 每个键的值），不是逐字节：
> 两端的键顺序不同（Kotlin 按固定写入序，Swift 按字母序），
> 线格式约束的是**形状**（哪些键、值是什么），不是顺序。

> ⚠️ 本文件是**测试夹具**：**键集合与值**不可改。
> 改了它，三端断言同时变红 —— 这正是它存在的意义。

## 谁在消费它

| 消费方 | 载体 | 位置 |
|---|---|---|
| 规范 ↔ 向量 | `scripts/lib/wire_format.py`（规范的可执行形态） | 公开仓 |
| 门禁 | `scripts/check-telemetry-wire.sh`（`wireformat` 轮 + 向量自洽核对） | 公开仓 |
| Android 端 | `TelemetryEvent.toJson()` + `WireFormatVectorTest` | `core/kotlin/` |
| iOS 端 | `RoWireFormat.eventObject()` + `WireFormatVectorTests` | `core/swift/` |
| 服务端 | `decode_events` + `wire_format_test.rs`（**端到端**：喂进去必须 **0 拒收、0 丢弃**） | 闭源仓（跨仓只读） |

## 怎么重新生成

**不要为了让某个实现「通过」而手改 `expected`** —— 改了它，三端断言同时变红。

真正需要改的是**规范**（改规范就是改协议）。改完规范之后：

```bash
python scripts/lib/wire_format.py generate --root . --force
python scripts/lib/wire_format.py verify   --root .
```

`verify` 会核对：

1. 规范 §6.5 的**条款锚点**齐全（条款被改到只剩一半 → 红）；
2. 每条向量的 `expected` 键集合 == 传输层字段 ∪ 负载字段（**不多不少**）；
3. 每个键都在「33 规范字段 + 3 传输层字段」的**可接受集合**里；
4. **没有嵌套信封键**、没有嵌套值；
5. 必填字段齐全、不得带该事件**不允许**的字段；
6. `spec_version` == 规范版本号；
7. `event_id` == 按 §5.1 的算法算出的值；
8. **8 个事件类型全部被覆盖**。

## 用例设计

| 用例 | 证伪什么 |
|---|---|
| w01 / w03 / w04 / w06 / w07 | 各事件类型的基本形状 |
| w02 | 「可选字段被无条件写成 null / 空串」 |
| w04 vs w05 | 「`result_detail` 无条件上报」（`ok` 时**不得**带） |
| w06 | 「携带者集合照抄 init.end」（`skipped` 不带 `stack_digest`） |
| w08 | 「`sdk_id` 无条件上报」（`ro.consent.state` **不带**它） |
| w10 | `ro.session.end` 的 `deferred_count` / `partial` |
