/*
 * RO · native 崩溃信号处理器 —— 公开接口。
 *
 * 契约见 `spec/crash-handler.md`。
 *
 * ## 这个库解决什么问题
 * --------------------
 * RO 的崩溃熔断器要回答两个问题：
 *   ① 「上次是不是崩了？崩的是哪个 SDK？」—— 决定下次启动要不要禁用它；
 *   ② 「崩在哪？」—— 只以 **摘要** 的形式进遥测（原始回溯永远不上传）。
 *
 * ① 需要 **当场** 落盘（进程马上就要死，来不及等任何别的机制）；
 * ② 需要 **跨 ASLR 稳定** 的地址表示（否则摘要每次都变，等于没有摘要）。
 *
 * 本库同时给出这两样东西。
 */
#ifndef RO_CRASH_SIGNAL_H
#define RO_CRASH_SIGNAL_H

#include "ro_crash_scene.h"

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/* 返回码。 */
#define RO_CRASH_SIGNAL_OK 0        /* 成功 */
#define RO_CRASH_SIGNAL_EINVAL 1     /* 参数非法 */
#define RO_CRASH_SIGNAL_EFAIL (-2)   /* 系统调用失败（sigaction / sigaltstack …） */
#define RO_CRASH_SIGNAL_ENOTSUP (-3) /* 当前平台不支持 */
/* 没有崩溃现场可消费（文件不在 / 已被消费）。 */
#define RO_CRASH_SIGNAL_ENOENT (-4)

/** 崩溃现场被消费后改成的文件名后缀（`<原名>.consumed`）。 */
#define RO_CRASH_SCENE_CONSUMED_SUFFIX ".consumed"

/**
 * **安装**崩溃信号处理器。
 *
 * 捕获的信号：`SIGSEGV` / `SIGABRT` / `SIGBUS` / `SIGFPE` / `SIGILL`。
 *
 * @param scene_path 崩溃现场文件路径（宿主给绝对路径，通常在 app 私有目录）。
 * @return `RO_CRASH_SIGNAL_OK` / `RO_CRASH_SIGNAL_EINVAL` / `RO_CRASH_SIGNAL_EFAIL`。
 *
 * ## 宿主的义务（顺序很重要）
 * --------------------------------
 * 1. **在任何 SDK init 之前**调用本函数 —— 装得越早，越能抓到 SDK 静态初始化期的崩溃；
 * 2. 加载完各 SDK 的 .so 之后，再调一次 `ro_crash_signal_refresh_modules()`；
 * 3. 每次 init 某个 SDK 前，调 `ro_crash_signal_set_sdk_id(sdk_id)`，
 *    让现场文件知道「崩的是哪个 SDK」；
 * 4. **下次启动**时（仍在任何 SDK init 之前）调 `ro_crash_signal_consume(...)`，
 *    把崩溃回放进熔断器 —— **必须早于** 熔断器的 `onLaunch()`。
 */
int ro_crash_signal_install(const char *scene_path);

/**
 * **重新快照**已加载模块。
 *
 * 必须在加载完 SDK 的 .so 之后调用（`dlopen` 出来的 .so 不在安装时的快照里，
 * 落在它们里的地址会被标成 `unknown`）。
 *
 * @return `RO_CRASH_SIGNAL_OK` / `RO_CRASH_SIGNAL_EFAIL`。
 */
int ro_crash_signal_refresh_modules(void);

/**
 * 设置「当前正在使用的 SDK」。
 *
 * 崩溃时这个值会被写进现场文件（`sdk_id` 行）。
 * 宿主在每次 init 某个 SDK **之前**调一次即可。
 *
 * @param sdk_id SDK 编号；`-1` = 未知。
 */
void ro_crash_signal_set_sdk_id(int sdk_id);

/**
 * **消费**崩溃现场：读出稳定栈区，并把现场文件改名成 `<原名>.consumed`。
 *
 * 改名而不是删除，是因为 **原始回溯地址必须留在设备上** 供客户离线符号化
 * （遥测侧永远只有摘要，见遥测规范 §7.2）。
 *
 * @param out （可空）输出崩溃记录。
 * @return `RO_CRASH_SIGNAL_OK` / `RO_CRASH_SIGNAL_ENOENT`（没有现场）/ `RO_CRASH_SIGNAL_EINVAL`。
 */
int ro_crash_signal_consume(ro_crash_record_t *out);

/**
 * 最后一次失败的描述（人类可读，**不含**任何地址）。
 *
 * @return 永远非 NULL（没有错误时返回空串）。
 */
const char *ro_crash_signal_last_error(void);

#ifdef __cplusplus
}
#endif

#endif /* RO_CRASH_SIGNAL_H */
