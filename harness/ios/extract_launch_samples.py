#!/usr/bin/env python3
"""从 `.xcresult` 里导出**逐次**冷启动样本（宿主机侧跑，结果给 `ResultBundleLoader` 读）。

为什么需要它
------------
`XCTApplicationLaunchMetric` 的逐次值**只存在于 result bundle 里**，而 result bundle
要等这次测试**跑完**才存在 —— **测试进程内读不到它**（真机上连路径都不在设备上）。
所以这段提取只能在**宿主机侧**做：

```bash
# ① 跑测试并留下 result bundle
xcodebuild test -resultBundlePath /tmp/perf.xcresult ...

# ② 宿主机侧导出逐次样本（← 本脚本）
python3 harness/ios/extract_launch_samples.py \\
    --result /tmp/perf.xcresult --out /tmp/ro-launch-samples.json

# ③ 把导出的 JSON 作为 RO_XCRESULT_PATH 再喂回去，测试就能写出 perf-ios.json
RO_XCRESULT_PATH=/tmp/ro-launch-samples.json xcodebuild test ...
```

输出格式（与 `ResultBundleLoader.Payload` 一一对应）：

```json
{ "samples_seconds": [0.946163292, 0.928679542, ...] }
```

**单位**：`xcresulttool` 给的 `unitOfMeasurement` 是什么就换算成秒（`s` 原样、`ms` 除 1000、
`us`/`ns` 依次换算）—— 毫秒换算是 harness 那边的事（它乘 1000 回到 Android 侧的 ms 口径）。
"""

import argparse
import json
import subprocess
import sys

# 冷启动 metric 的标识（`xcresulttool` 的 `identifier` 字段）。
APP_LAUNCH_METRIC = "XCTMetric_ApplicationLaunch-AppLaunch.duration"

# 各单位换算到秒的系数。
UNIT_TO_SECONDS = {
    "s": 1.0,
    "sec": 1.0,
    "second": 1.0,
    "seconds": 1.0,
    "ms": 1e-3,
    "millisecond": 1e-3,
    "milliseconds": 1e-3,
    "us": 1e-6,
    "μs": 1e-6,
    "microsecond": 1e-6,
    "microseconds": 1e-6,
    "ns": 1e-9,
    "nanosecond": 1e-9,
    "nanoseconds": 1e-9,
}


def fetch_metrics(bundle: str) -> list:
    """调 `xcresulttool` 取全部 metric（JSON 数组）。"""
    cmd = [
        "xcrun", "xcresulttool", "get", "test-results", "metrics",
        "--path", bundle, "--compact",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    except FileNotFoundError:
        raise SystemExit("找不到 xcrun —— 需要 Xcode 命令行工具")
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"xcresulttool 失败：{exc.stderr.strip() or exc.stdout.strip()}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise SystemExit("xcresulttool 的输出不是合法 JSON")


def pick_metric(bundle: str, test_hint: str, metric_hint: str):
    """挑出要用的 metric：返回 (testIdentifier, unit, measurements)。"""
    runs = fetch_metrics(bundle)
    candidates = []
    for entry in runs:
        identifier = entry.get("testIdentifier") or ""
        if test_hint and test_hint not in identifier:
            continue
        for run in entry.get("testRuns", []):
            for metric in run.get("metrics", []):
                name = metric.get("identifier") or ""
                if metric_hint and metric_hint not in name:
                    continue
                measurements = metric.get("measurements") or []
                if measurements:
                    candidates.append((identifier, metric.get("unitOfMeasurement", ""), measurements))
    if not candidates:
        where = f"（测试匹配 '{test_hint}'）" if test_hint else ""
        raise SystemExit(f"在 result bundle 里没找到带逐次值的 metric{where}")
    # 有多个时取逐次值最多的那个。
    candidates.sort(key=lambda item: len(item[2]), reverse=True)
    return candidates[0]


def to_seconds(values: list, unit: str) -> list:
    factor = UNIT_TO_SECONDS.get((unit or "").strip().lower())
    if factor is None:
        raise SystemExit(f"不认识的单位 '{unit}'（已知：{', '.join(sorted(UNIT_TO_SECONDS))}）")
    return [value * factor for value in values]


def percentile(values: list, q: float) -> float:
    """线性插值分位数（与 harness 的 `Stats.of` 口径一致：排序后按比例取）。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="从 .xcresult 导出逐次冷启动样本（给 ResultBundleLoader 用）"
    )
    parser.add_argument("--result", required=True, help="result bundle 路径（.xcresult）")
    parser.add_argument("--out", required=True, help="输出 JSON 路径")
    parser.add_argument("--test", default="", help="按 testIdentifier 过滤（默认不筛）")
    parser.add_argument("--metric", default=APP_LAUNCH_METRIC,
                        help=f"metric 标识包含的片段（默认 {APP_LAUNCH_METRIC}）")
    args = parser.parse_args()

    identifier, unit, measurements = pick_metric(args.result, args.test, args.metric)
    samples = to_seconds(measurements, unit)

    payload = {"samples_seconds": samples}
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)

    p50 = percentile(samples, 0.50)
    p95 = percentile(samples, 0.95)
    print(f"测试      : {identifier}")
    print(f"单位      : {unit} → 秒")
    print(f"样本数    : {len(samples)}")
    print(f"p50 / p95 : {p50:.6f}s / {p95:.6f}s")
    print(f"已写出    : {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
