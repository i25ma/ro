/*
 * RO · 崩溃现场的文件读写 —— 实现。
 *
 * RO-SIGNAL-SAFE-FILE: 本文件里出现的函数只允许调用 async-signal-safe 的东西。
 *
 * 这一层会被 **信号处理器** 直接调用（崩溃现场必须当场落盘，
 * 因为进程马上就要死，来不及等任何别的机制），所以：
 *   · 只用 open / write / read / close / rename / unlink / getpid；
 *   · 不用 stdio（fopen 会分配内存）；
 *   · 不用 snprintf（拼临时文件名用手写拼接）。
 */

/* ⚠️ 必须放在 **所有 include 之前**：MSVC 的 _CRT_SECURE_NO_WARNINGS 只影响
 * 它被定义之后才被包含的头文件。_open / _read / _write 是 POSIX 名字，
 * MSVC 建议改用 _sopen_s —— 但那些是「更安全」的等价物，不是我们要的语义。
 *
 * 顺带：本仓的 C 源码是 UTF-8 无 BOM，MSVC 编译时需要 /utf-8
 * （见 scripts/check-crash-native.sh），否则中文注释会被按本地代码页读坏。 */
#if defined(_WIN32)
#define _CRT_SECURE_NO_WARNINGS
#endif

#include "ro_crash_io.h"

#include <errno.h>
#include <stddef.h>
#include <stdio.h>   /* rename / remove */
#include <string.h>

#if defined(_WIN32)

/* ---- Windows 分支（**只用于本机单测**，不是发布目标） ---- */

#include <fcntl.h>
#include <io.h>
#include <process.h>
#include <sys/stat.h>

#define RO_FD_READ _O_RDONLY
#define RO_FD_WRITE (_O_WRONLY | _O_CREAT | _O_TRUNC | _O_BINARY)
#define RO_FD_EXCL (_O_WRONLY | _O_CREAT | _O_EXCL | _O_BINARY)

static int ro_open_read(const char *path) { return _open(path, RO_FD_READ | _O_BINARY); }
static int ro_open_write(const char *path, int excl) {
    return _open(path, excl ? RO_FD_EXCL : RO_FD_WRITE, _S_IREAD | _S_IWRITE);
}
static long ro_read(int fd, void *buf, unsigned int n) { return (long)_read(fd, buf, n); }
static long ro_write(int fd, const void *buf, unsigned int n) { return (long)_write(fd, buf, n); }
static int ro_close(int fd) { return _close(fd); }
static int ro_unlink(const char *path) { return _unlink(path); }
static int ro_pid(void) { return _getpid(); }
static int ro_errno_is_exists(void) { return errno == EEXIST; }

#else

/* ---- POSIX 分支（Android / Linux，发布目标） ---- */
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

#define RO_FD_READ O_RDONLY
#define RO_FD_WRITE (O_WRONLY | O_CREAT | O_TRUNC)

static int ro_open_read(const char *path) { return open(path, RO_FD_READ); }
static int ro_open_write(const char *path, int excl) {
    int flags = O_WRONLY | O_CREAT | O_TRUNC;
    if (excl) flags |= O_EXCL;
    return open(path, flags, 0600);
}
static long ro_read(int fd, void *buf, unsigned int n) { return (long)read(fd, buf, n); }
static long ro_write(int fd, const void *buf, unsigned int n) { return (long)write(fd, buf, n); }
static int ro_close(int fd) { return close(fd); }
static int ro_unlink(const char *path) { return unlink(path); }
static int ro_pid(void) { return (int)getpid(); }
static int ro_errno_is_exists(void) { return errno == EEXIST; }

#endif

/* 临时文件名后缀的上限：".tmp." + 10 位数字 + '\0'。 */
#define RO_TMP_SUFFIX_MAX 16

/**
 * 拼出临时文件名：`<path>.tmp.<pid>`。
 *
 * 手写拼接（不用 snprintf）—— snprintf 不在 POSIX 的 async-signal-safe 清单里。
 */
static int ro_build_tmp_path(const char *path, char *out, size_t cap) {
    size_t path_len = strlen(path);
    size_t pos = 0;
    int pid = ro_pid();
    char digits[12];
    int n = 0;
    int i;

    if (path_len + RO_TMP_SUFFIX_MAX + 1 > cap) return RO_CRASH_IO_ESPACE;

    memcpy(out, path, path_len);
    pos = path_len;
    memcpy(out + pos, ".tmp.", 5);
    pos += 5;

    if (pid == 0) {
        digits[n++] = '0';
    } else {
        int v = pid;
        if (v < 0) v = -v;
        while (v > 0 && n < 11) {
            digits[n++] = (char)('0' + (v % 10));
            v /= 10;
        }
    }
    for (i = 0; i < n; i++) {
        out[pos + (size_t)i] = digits[n - 1 - i];
    }
    pos += (size_t)n;
    out[pos] = '\0';
    return RO_CRASH_IO_OK;
}

int ro_crash_io_write_atomic(const char *path, const char *data, size_t len) {
    char tmp_path[1024];
    int fd;
    size_t written = 0;
    int rc;

    if (path == NULL || (data == NULL && len > 0)) return RO_CRASH_IO_EINVAL;
    if (strlen(path) + RO_TMP_SUFFIX_MAX + 1 > sizeof(tmp_path)) return RO_CRASH_IO_ESPACE;

    rc = ro_build_tmp_path(path, tmp_path, sizeof(tmp_path));
    if (rc != RO_CRASH_IO_OK) return rc;

    /* 先用 O_EXCL 独占创建（避免两个写入者共用同一个临时文件）。
     * 上一轮的残留文件会导致 EEXIST → 退化成普通创建（覆盖）。 */
    fd = ro_open_write(tmp_path, 1);
    if (fd < 0 && ro_errno_is_exists()) {
        fd = ro_open_write(tmp_path, 0);
    }
    if (fd < 0) return RO_CRASH_IO_EIO;

    while (written < len) {
        long n = ro_write(fd, data + written, (unsigned int)(len - written));
        if (n <= 0) {
            ro_close(fd);
            ro_unlink(tmp_path);
            return RO_CRASH_IO_EIO;
        }
        written += (size_t)n;
    }

    if (ro_close(fd) != 0) {
        ro_unlink(tmp_path);
        return RO_CRASH_IO_EIO;
    }

    /* POSIX 的 rename 覆盖目标且是原子的；Windows 的 rename 在目标存在时会失败，
     * 所以先删再改名（Windows 不是发布目标，见头文件说明）。 */
    if (rename(tmp_path, path) != 0) {
#if defined(_WIN32)
        remove(path);
        if (rename(tmp_path, path) != 0) {
            ro_unlink(tmp_path);
            return RO_CRASH_IO_EIO;
        }
#else
        ro_unlink(tmp_path);
        return RO_CRASH_IO_EIO;
#endif
    }
    return RO_CRASH_IO_OK;
}

int ro_crash_io_read(const char *path, char *out, size_t cap, size_t *out_len) {
    int fd;
    size_t total = 0;

    if (path == NULL) return RO_CRASH_IO_EINVAL;

    fd = ro_open_read(path);
    if (fd < 0) {
#if defined(_WIN32)
        return RO_CRASH_IO_ENOENT;
#else
        if (errno == ENOENT) return RO_CRASH_IO_ENOENT;
        return RO_CRASH_IO_EIO;
#endif
    }

    for (;;) {
        long n;
        if (total >= cap) {
            ro_close(fd);
            return RO_CRASH_IO_ESPACE;
        }
        n = ro_read(fd, out + total, (unsigned int)(cap - total));
        if (n < 0) {
            ro_close(fd);
            return RO_CRASH_IO_EIO;
        }
        if (n == 0) break;
        total += (size_t)n;
    }
    ro_close(fd);

    if (out_len != NULL) *out_len = total;
    return RO_CRASH_IO_OK;
}

int ro_crash_io_move(const char *path, const char *dest) {
    if (path == NULL || dest == NULL) return RO_CRASH_IO_EINVAL;

    /* POSIX 的 rename 覆盖目标且是原子的；Windows 的 rename 在目标存在时会失败，
     * 所以先删再改名（Windows 不是发布目标，见头文件说明）。 */
    if (rename(path, dest) == 0) return RO_CRASH_IO_OK;
#if defined(_WIN32)
    remove(dest);
    if (rename(path, dest) == 0) return RO_CRASH_IO_OK;
#endif
    return RO_CRASH_IO_EIO;
}

int ro_crash_io_remove(const char *path) {
    if (path == NULL) return RO_CRASH_IO_EINVAL;
    if (ro_unlink(path) != 0) return RO_CRASH_IO_EIO;
    return RO_CRASH_IO_OK;
}
