package com.ro.core.telemetry

/**
 * **遥测规范的版本号** —— `spec/telemetry-spec.md` 标题里的 `spec_version`。
 *
 * 每条上报的事件都带这个键（见规范 §6.5.4）。
 *
 * ⚠️ **它必须与规范标题里的版本号一致**：
 * `scripts/check-telemetry-wire.sh` 的 `wireformat` 轮会断言这一点 ——
 * 规范改了版本号而端上没改 → 红；端上改了而规范没改 → 同样红。
 * 两边各改一半是最糟的情况：每一边单独看都「对得上自己的那一份」。
 */
const val TELEMETRY_SPEC_VERSION = "1.7"
