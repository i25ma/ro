/*
 * RO · 崩溃现场的文件读写 —— 公开接口。
 *
 * RO-SIGNAL-SAFE-FILE: 本文件里出现的函数只允许调用 async-signal-safe 的东西。
 *
 * 「场景文件」是 **设备本机** 存原始回溯地址的地方：
 * 它 **不进入遥测上报**、**不上传**（遥测规范 §7.2），
 * 存在的唯一目的是让客户在拿到崩溃后能用 **自己版本的符号表离线符号化**。
 */
#ifndef RO_CRASH_IO_H
#define RO_CRASH_IO_H

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/* 返回码。 */
#define RO_CRASH_IO_OK 0        /* 成功 */
#define RO_CRASH_IO_EINVAL 1     /* 参数非法 */
#define RO_CRASH_IO_ENOENT (-2)  /* 没有这个文件（= 没有崩溃现场，正常情况） */
#define RO_CRASH_IO_EIO (-3)     /* 读写失败 */
#define RO_CRASH_IO_ESPACE (-4)  /* 缓冲不够 */

/**
 * **原子写**：先写临时文件，再改名。
 *
 * 为什么必须原子：写文件的过程中进程可能被杀（信号处理器就是在崩溃现场被调用的）。
 * 半截文件会被下一次消费当成「完整的崩溃现场」→ 摘要算错、栈是残缺的。
 *
 * @param path 目标路径。
 * @param data 内容。
 * @param len  字节数。
 * @return `RO_CRASH_IO_OK` / `RO_CRASH_IO_EINVAL` / `RO_CRASH_IO_EIO`。
 *
 * ## 平台差异（诚实说明）
 * ----------------------
 * * POSIX（Android / Linux）：`rename()` 是原子的 → 目标文件 **要么是旧的、要么是新的**，
 *   不会出现「不存在」的窗口。
 * * Windows：标准 C 的 `rename()` 在目标已存在时失败，因此这里先 `remove()` 再 `rename()`，
 *   存在一个极短的「目标不存在」窗口。**Windows 只是本机单测用的分支，不是发布目标。**
 */
int ro_crash_io_write_atomic(const char *path, const char *data, size_t len);

/**
 * **读**一个文件（不删除）。
 *
 * @param path 目标路径。
 * @param out  输出缓冲（**不含**结尾 '\0'）。
 * @param cap  out 的容量。
 * @param out_len （可空）实际读到的字节数。
 * @return `RO_CRASH_IO_OK` / `RO_CRASH_IO_ENOENT` / `RO_CRASH_IO_EIO` / `RO_CRASH_IO_ESPACE`。
 */
int ro_crash_io_read(const char *path, char *out, size_t cap, size_t *out_len);

/**
 * **改名**（把 `path` 移到 `dest`）。
 *
 * ## 为什么要改名而不是删除
 * ----------------------
 * 崩溃现场文件里有 **原始回溯地址**。遥测侧永远只带摘要（规范 §7.2），
 * 但这份文件是 **客户离线符号化** 的唯一依据——
 * 「不出问题就没人看，出问题却查不了」是最不能接受的结局。
 *
 * 所以：**读完不删，改名成 `*.consumed`**。
 * 它不再被下次启动当成「待处理的崩溃」（所以不会重复记账），
 * 但它 **仍然留在设备上**，等客户按自己的节奏拉走。
 *
 * @param path 源路径。
 * @param dest 目标路径（已存在则覆盖）。
 * @return `RO_CRASH_IO_OK` / `RO_CRASH_IO_EINVAL` / `RO_CRASH_IO_EIO`。
 */
int ro_crash_io_move(const char *path, const char *dest);

/**
 * **删除**一个文件（存在就删，不存在也不算错）。
 *
 * @return `RO_CRASH_IO_OK` / `RO_CRASH_IO_EINVAL` / `RO_CRASH_IO_EIO`。
 */
int ro_crash_io_remove(const char *path);

#ifdef __cplusplus
}
#endif

#endif /* RO_CRASH_IO_H */
