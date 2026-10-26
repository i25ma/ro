// =============================================================================
// RO Unity 绑定 —— 日志出口
//
// `Debug.Log*` 是 Unity 少数 **线程安全** 的 API（官方文档明确说明可从任意线程调用），
// 因此本类可以被空闲后台线程使用。
//
// 但仍然统一加 `[RO]` 前缀，方便在客户的日志里一眼过滤出 RO 的输出。
// =============================================================================

using RoUnity.Core;
using UnityEngine;

namespace RoUnity.Runtime
{
    /// <summary>
    /// 把 RO 的日志接到 Unity 的 `Debug`。
    /// </summary>
    public sealed class RoUnityLogger : IRoLogger
    {
        /// <summary>日志前缀。</summary>
        public const string Prefix = "[RO] ";

        /// <inheritdoc />
        public void Info(string message)
        {
            Debug.Log(Prefix + message);
        }

        /// <inheritdoc />
        public void Warn(string message)
        {
            Debug.LogWarning(Prefix + message);
        }

        /// <inheritdoc />
        public void Error(string message)
        {
            Debug.LogError(Prefix + message);
        }
    }
}
