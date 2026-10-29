// =============================================================================
// RO Unity 绑定 —— 遥测配置（纯 C#，无 UnityEngine 依赖）
//
// ## 它是什么
//
// 宿主开启遥测时交给 `IRoTelemetryForwarder.Install` 的 **一次性** 配置。
//
// ## 字段的口径（遥测规范 §3 / §2.4）
//
// | 字段 | 规范字段 | 宿主不提供时 |
// |---|---|---|
// | `Endpoint` | 接收端点 | **装不上**（没有默认端点，也 **绝不** 隐式上报） |
// | `Platform` | `platform` | **装不上**（`ro.session.start` 的必填字段） |
// | `AppVersion` | `app_version` | **装不上**（`ro.session.start` 的必填字段） |
// | `ColdStart` | `cold_start` | 字段 **不存在**（不是空串、不是 `"unknown"`） |
// | `DeviceClass` | `device_class` | 字段 **不存在**（同上） |
// | `SdkVersions` | `sdk_version` | 该字段 **不存在**（同上） |
//
// ## 为什么由宿主提供
//
// 这几个值端上 **推断不出来**（规范 §2.4.2）：
// 平台、App 版本、冷启动判定、机型分档都只有宿主知道。
//
// > ⚠️ **不提供 `Endpoint` 就等于「不上报」** —— 本包 **没有** 默认端点，
// > 也不会把任何数据发到任何地方。遥测 **默认关闭**。
// =============================================================================

using System.Collections.Generic;

namespace RoUnity.Core
{
    /// <summary>
    /// 遥测配置（宿主一次性提供）。
    /// </summary>
    public sealed class RoTelemetryOptions
    {
        /// <summary>
        /// 接收端点（**必填**）。
        /// </summary>
        /// <remarks>
        /// 为空 → <see cref="IRoTelemetryForwarder.Install"/> 失败，遥测保持关闭。
        /// </remarks>
        public string Endpoint { get; set; }

        /// <summary>
        /// 平台（**必填**）：<c>android</c> / <c>ios</c> / <c>web</c> / <c>pc</c>。
        /// </summary>
        public string Platform { get; set; }

        /// <summary>
        /// App 版本号（**必填**）。
        /// </summary>
        public string AppVersion { get; set; }

        /// <summary>
        /// 本次会话是否为冷启动；<c>null</c> = 不上报该字段。
        /// </summary>
        public bool? ColdStart { get; set; }

        /// <summary>
        /// 设备档位分档（**不含任何设备标识**）；<c>null</c> = 不上报该字段。
        /// </summary>
        public string DeviceClass { get; set; }

        /// <summary>
        /// <c>sdk_id → 版本号</c> 对照；查不到的 <c>sdk_id</c> → 不上报 <c>sdk_version</c>。
        /// </summary>
        public IDictionary<int, string> SdkVersions { get; set; }
    }
}
