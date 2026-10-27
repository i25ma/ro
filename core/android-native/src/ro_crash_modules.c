/*
 * RO · 已加载模块的基址快照 —— 实现。
 *
 * ⚠️ **本文件不是 async-signal-safe**：它会调用 `dl_iterate_phdr`（遍历动态链接器的模块表）。
 *    它 **只在安装时 / 宿主显式刷新时** 调用，**信号处理器里绝对不许碰**。
 *    （这也是为什么本文件 **没有** 那个「信号安全文件」标记 ——
 *      `scripts/check-crash-native.sh` 会对带标记的文件做静态检查。）
 */

/* ⚠️ `_GNU_SOURCE` 必须在 **任何** include 之前定义：
 *    glibc 的 <features.h> 只在第一次被包含时判定一次，
 *    先包含了 <stddef.h> 再定义 _GNU_SOURCE 是 **不生效** 的。 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE 1
#endif

#include "ro_crash_modules.h"

#include <string.h>

#if defined(__linux__) || defined(__ANDROID__)

#include <elf.h>
#include <link.h>

struct ro_module_walk {
    ro_crash_module_t *out;
    size_t cap;
    size_t count;
};

/** 取路径的 basename（`/a/b/libfoo.so` → `libfoo.so`）。 */
static void ro_module_basename(const char *path, char *dst, size_t cap) {
    const char *slash;
    size_t len;

    if (path == NULL) {
        dst[0] = '\0';
        return;
    }
    slash = strrchr(path, '/');
    if (slash != NULL) {
        path = slash + 1;
    }
    len = strlen(path);
    if (len >= cap) {
        len = cap - 1;
    }
    memcpy(dst, path, len);
    dst[len] = '\0';
    if (dst[0] == '\0') {
        /* 主可执行文件在 Linux 上 dlpi_name 为空 → 给一个稳定的占位名。
         * 必须是 **稳定** 的：它会进摘要。 */
        memcpy(dst, "<main>", 6);
        dst[6] = '\0';
    }
}

static int ro_module_callback(struct dl_phdr_info *info, size_t size, void *data) {
    struct ro_module_walk *walk = (struct ro_module_walk *)data;
    ro_crash_module_t *module;
    uint64_t min_vaddr = 0;
    uint64_t max_vaddr = 0;
    int first = 1;
    int i;

    (void)size;
    if (walk->count >= walk->cap) return 1;   /* 表满了 → 停止遍历 */
    if (info == NULL || info->dlpi_phnum <= 0) return 0;

    /* ⚠️ 这里刻意 **不用** `ElfW(Phdr)` 宏（bionic 与 glibc 的定义有细微差别）：
     *    直接取字段，跨 libc 更稳。 */
    for (i = 0; i < info->dlpi_phnum; i++) {
        uint64_t vaddr;
        uint64_t memsz;
        if (info->dlpi_phdr[i].p_type != PT_LOAD) continue;
        vaddr = (uint64_t)info->dlpi_phdr[i].p_vaddr;
        memsz = (uint64_t)info->dlpi_phdr[i].p_memsz;
        if (first) {
            min_vaddr = vaddr;
            max_vaddr = vaddr + memsz;
            first = 0;
        } else {
            if (vaddr < min_vaddr) min_vaddr = vaddr;
            if (vaddr + memsz > max_vaddr) max_vaddr = vaddr + memsz;
        }
    }
    if (first) return 0;   /* 没有 PT_LOAD 段 → 不是可映射的模块 */

    module = &walk->out[walk->count];
    memset(module, 0, sizeof(*module));
    module->map_lo = (uint64_t)info->dlpi_addr + min_vaddr;
    module->map_hi = (uint64_t)info->dlpi_addr + max_vaddr;
    module->vaddr_bias = (uint64_t)info->dlpi_addr;
    ro_module_basename(info->dlpi_name, module->name, sizeof(module->name));
    if (info->dlpi_name != NULL) {
        size_t len = strlen(info->dlpi_name);
        if (len >= sizeof(module->path)) len = sizeof(module->path) - 1;
        memcpy(module->path, info->dlpi_name, len);
        module->path[len] = '\0';
    }
    walk->count++;
    return 0;
}

int ro_crash_modules_snapshot(ro_crash_module_t *out, size_t cap, size_t *count) {
    struct ro_module_walk walk;

    if (out == NULL || cap == 0) return 1;
    walk.out = out;
    walk.cap = cap;
    walk.count = 0;
    dl_iterate_phdr(ro_module_callback, &walk);
    if (count != NULL) *count = walk.count;
    return 0;
}

#else /* 非 Linux / Android：没有可用的模块枚举 → 全部地址都标成 unknown */

int ro_crash_modules_snapshot(ro_crash_module_t *out, size_t cap, size_t *count) {
    if (out == NULL || cap == 0) return 1;
    if (count != NULL) *count = 0;
    return 0;
}

#endif
