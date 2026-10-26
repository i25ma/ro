// =============================================================================
// RO Unity 绑定 —— 编辑器工具
//
// 用途：在 **打包之前** 校验 `plan.bin` 的头部，避免把一份坏掉的计划带进包里。
//
// 打包后再发现计划坏了，代价是「游戏降级为全部手动初始化」——
// 也就是说 RO 静默失效，而客户可能要到商店审核反馈才知道。
//
// ⚠️ 这里只做 **头部** 校验（magic / 版本 / 段偏移）。
//    完整的解码校验（含 sha256）在端上由 native Core 负责。
// =============================================================================

using System.IO;
using RoUnity.Core;
using UnityEditor;
using UnityEngine;

namespace RoUnity.Editor
{
    /// <summary>
    /// 编辑器菜单工具。
    /// </summary>
    public static class RoUnityPlanMenu
    {
        /// <summary>
        /// 校验一份 `plan.bin` 的头部。
        /// </summary>
        [MenuItem("Tools/RO/校验 plan.bin")]
        public static void ValidatePlan()
        {
            string path = EditorUtility.OpenFilePanel("选择 plan.bin", string.Empty, "bin");
            if (string.IsNullOrEmpty(path))
            {
                return;
            }

            byte[] bytes;
            try
            {
                bytes = File.ReadAllBytes(path);
            }
            catch (System.Exception ex)
            {
                EditorUtility.DisplayDialog("RO", "读取失败:\n" + ex.Message, "好");
                return;
            }

            string error;
            RoPlanHeader header;
            if (!RoPlanHeader.TryParse(bytes, out header, out error))
            {
                EditorUtility.DisplayDialog("RO", "plan.bin 头校验 **不通过**:\n" + error, "好");
                return;
            }

            EditorUtility.DisplayDialog(
                "RO",
                "plan.bin 头校验通过\n\n"
                + "plan_id: " + header.PlanId + "\n"
                + "format_version: " + header.FormatVersion + "\n"
                + "core_abi_version: " + header.CoreAbiVersion + "\n"
                + "static_len: " + header.StaticLen + "\n"
                + "dynamic_len: " + header.DynamicLen,
                "好");
        }
    }
}
