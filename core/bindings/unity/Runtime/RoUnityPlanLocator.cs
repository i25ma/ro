// =============================================================================
// RO Unity 绑定 —— `plan.bin` 定位与读取
//
// ## 查找顺序
//
// 1. `StreamingAssets/plan.bin` —— 推荐（不进包体压缩策略、可以直接被覆盖更新）；
// 2. `Resources/plan` —— 兜底（`.bin` 会被导入成 `TextAsset`）。
//
// ## ⚠️ Android 上的坑（必读）
//
// Android 的 `Application.streamingAssetsPath` 指向 **APK 内部**
// （形如 `jar:file:///data/app/.../base.apk!/assets`），
// **不能用 `File.ReadAllBytes` 读**——会抛异常。
// 必须走 `UnityWebRequest`，它能处理 `jar:` 协议。
//
// 这也是为什么本类的读取是 **协程**（异步）而不是同步方法：
// `UnityWebRequest` 是异步的，而 `RuntimeInitializeOnLoadMethod` 是同步回调，
// 所以装配必然发生在首帧之后的某一刻。
// =============================================================================

using System;
using System.Collections;
using System.IO;
using UnityEngine;

namespace RoUnity.Runtime
{
    /// <summary>
    /// 定位并读取 `plan.bin`。
    /// </summary>
    public static class RoUnityPlanLocator
    {
        /// <summary>`StreamingAssets` 下的文件名。</summary>
        public const string PlanFileName = "plan.bin";

        /// <summary>`Resources` 下的资源名（不含扩展名）。</summary>
        public const string PlanResourceName = "plan";

        /// <summary>
        /// 读取 `plan.bin`。
        /// </summary>
        /// <param name="onLoaded">读成功时的回调（参数是完整字节）。</param>
        /// <param name="onFailed">读失败时的回调（参数是原因）。</param>
        /// <returns>协程枚举器，交给 `MonoBehaviour.StartCoroutine` 驱动。</returns>
        public static IEnumerator Load(Action<byte[]> onLoaded, Action<string> onFailed)
        {
            string streamingPath = Path.Combine(Application.streamingAssetsPath, PlanFileName);

#if UNITY_ANDROID && !UNITY_EDITOR
            // Android：StreamingAssets 在 APK 内，必须用 UnityWebRequest 读。
            using (UnityWebRequest request = UnityWebRequest.Get(streamingPath))
            {
                yield return request.SendWebRequest();

                if (request.result == UnityWebRequest.Result.Success && request.downloadHandler != null)
                {
                    byte[] data = request.downloadHandler.data;
                    if (data != null && data.Length > 0)
                    {
                        onLoaded(data);
                        yield break;
                    }
                }
            }
#else
            // 其它平台：StreamingAssets 是普通目录，直接读文件。
            if (File.Exists(streamingPath))
            {
                try
                {
                    byte[] data = File.ReadAllBytes(streamingPath);
                    if (data != null && data.Length > 0)
                    {
                        onLoaded(data);
                        yield break;
                    }
                }
                catch (Exception ex)
                {
                    Debug.LogWarning("[RO] 读取 StreamingAssets/" + PlanFileName + " 失败: "
                        + ex.GetType().Name + ": " + ex.Message);
                }
            }
#endif

            // 兜底：Resources。
            TextAsset asset = Resources.Load<TextAsset>(PlanResourceName);
            if (asset != null && asset.bytes != null && asset.bytes.Length > 0)
            {
                onLoaded(asset.bytes);
                yield break;
            }

            onFailed("找不到 " + PlanFileName
                + "（已查 StreamingAssets 与 Resources/" + PlanResourceName + "）");
        }
    }
}
