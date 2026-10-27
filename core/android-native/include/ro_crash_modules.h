/*
 * RO · 已加载模块的基址快照 —— 公开接口。
 *
 * ## 为什么需要它
 * --------------
 * `stack_digest` 的 **全部价值** 在于「同一个崩溃在不同运行、不同设备上摘要相同」。
 * 而 Android **永远开着 ASLR**：同一个 .so 每次运行的加载基址都不一样。
 *
 * 所以崩溃现场里 **不能** 写绝对地址，必须写成
 * **「模块名 + 相对于模块基址的偏移」**——
 * 这个偏移跨运行、跨设备都稳定（只要 .so 是同一个构建）。
 *
 * ## 为什么在 **安装时** 快照，而不是在崩溃时查
 * --------------------------------------------
 * 信号处理器里 **不允许** 调用 `dladdr` / `dl_iterate_phdr`（它们会加锁、可能分配内存）。
 * 所以只能在 **安装时**（普通上下文）把已加载模块的基址抄下来，
 * 崩溃时只做 **算术查表**。
 *
 * ⚠️ **代价（必须写进宿主接入文档）**：
 * 安装之后 `dlopen` 的新 .so **不在表里** → 落在那些 .so 里的地址会被标成 `unknown`。
 * 宿主在加载完 SDK 的 .so 之后必须调 `ro_crash_signal_refresh_modules()` 重新快照。
 */
#ifndef RO_CRASH_MODULES_H
#define RO_CRASH_MODULES_H

#include "ro_crash_scene.h"

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/** 模块表最大长度。 */
#define RO_CRASH_MAX_MODULES 256

/**
 * **快照**当前进程已加载的模块。
 *
 * @param out  输出数组（至少 `cap` 项）。
 * @param cap  out 的容量。
 * @param count （可空）实际写入了多少项。
 * @return 0 = 成功；非 0 = 参数非法。
 *
 * ## ⚠️ **只能在普通上下文调用**
 * --------------------------
 * 它会遍历动态链接器的模块表（`dl_iterate_phdr`），
 * **不是** async-signal-safe —— 信号处理器里调用它 = 在崩溃现场再崩一次。
 */
int ro_crash_modules_snapshot(ro_crash_module_t *out, size_t cap, size_t *count);

#ifdef __cplusplus
}
#endif

#endif /* RO_CRASH_MODULES_H */
