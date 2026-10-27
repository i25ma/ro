/*
 * RO · POSIX 信号处理器的集成测试（**只能在 POSIX 平台跑**）。
 *
 * 本机（Windows）没有 POSIX 编译器 → 这个文件由 **CI 的 ubuntu runner** 用 gcc 编译运行
 * （见 scripts/check-crash-native.sh 与 .github/workflows/ci.yml）。
 *
 * 它验证的是 **信号处理器真的能在崩溃现场把现场写下来**：
 *   ① 子进程触发 SIGSEGV；
 *   ② 处理器把现场写到文件；
 *   ③ 处理器 **恢复默认处理并 re-raise** → 子进程以 SIGSEGV 死掉（而不是被我们吞掉）。
 *
 * ③ 尤其重要：**吞掉信号** 会让进程「死得不明不白」，
 * 客户拿到的系统级崩溃报告（tombstone / ANR）也就没有了。
 */
#include "ro_crash_scene.h"
#include "ro_crash_signal.h"

#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

static int g_checks = 0;
static int g_failures = 0;

#define CHECK(cond, ...)                                              \
    do {                                                              \
        g_checks++;                                                   \
        if (!(cond)) {                                                \
            g_failures++;                                             \
            printf("[FAIL] ");                                        \
            printf(__VA_ARGS__);                                      \
            printf("\n");                                             \
        }                                                             \
    } while (0)

/** 故意崩掉：写坏内存。 */
static void ro_deliberate_crash(void) {
    volatile int *bad = (volatile int *)0;
    *bad = 1;
}

int main(void) {
    char scene_path[512];
    char consumed_path[560];
    char scene[RO_CRASH_SCENE_MAX];
    char stack[RO_CRASH_STACK_MAX];
    size_t scene_len = 0;
    size_t stack_len = 0;
    pid_t child;
    int status = 0;
    FILE *fh;
    int64_t signal_number = 0;

    snprintf(scene_path, sizeof(scene_path), "/tmp/ro_crash_scene_test_%d.txt", (int)getpid());
    snprintf(consumed_path, sizeof(consumed_path), "%s.consumed", scene_path);
    (void)remove(scene_path);
    (void)remove(consumed_path);

    /* 装处理器。 */
    CHECK(ro_crash_signal_install(scene_path) == RO_CRASH_SIGNAL_OK,
          "安装信号处理器失败：%s", ro_crash_signal_last_error());
    ro_crash_signal_set_sdk_id(3);

    /* 子进程崩溃。 */
    child = fork();
    if (child == 0) {
        ro_deliberate_crash();
        _exit(0);   /* 不会走到 */
    }
    CHECK(child > 0, "fork 失败");
    (void)waitpid(child, &status, 0);

    /* 子进程必须 **因 SIGSEGV 而死**（说明我们 re-raise 了，没有吞掉信号）。 */
    CHECK(WIFSIGNALED(status), "子进程不是被信号杀死的（status=%d）", status);
    if (WIFSIGNALED(status)) {
        CHECK(WTERMSIG(status) == SIGSEGV, "子进程死于信号 %d，不是 SIGSEGV", WTERMSIG(status));
    }

    /* 现场文件必须存在。 */
    fh = fopen(scene_path, "rb");
    CHECK(fh != NULL, "崩溃现场文件没有生成：%s", scene_path);
    if (fh != NULL) {
        size_t n = fread(scene, 1, sizeof(scene) - 1, fh);
        fclose(fh);
        scene[n] = '\0';
        scene_len = n;
        CHECK(scene_len > 0, "崩溃现场文件是空的");
    }

    if (scene_len > 0) {
        CHECK(strstr(scene, "ro-crash-scene 1") == scene, "现场文件的头部不对");
        CHECK(strstr(scene, "signal 11") != NULL, "现场文件里没有 signal 11（SIGSEGV）");
        CHECK(strstr(scene, "sdk_id 3") != NULL, "现场文件里没有 sdk_id 3");
        CHECK(ro_crash_scene_stack_section(scene, scene_len, stack, sizeof(stack), &stack_len) == 0,
              "切不出稳定栈区");
        CHECK(stack_len > 0, "稳定栈区是空的");
        CHECK(ro_crash_scene_int_field(stack, stack_len, "signal", &signal_number) == 0 &&
              signal_number == 11, "栈区里的 signal 不是 11");
    }

    /* 消费：读出栈区，并把现场改名成 .consumed（**不是删除**）。 */
    {
        ro_crash_record_t record;
        memset(&record, 0, sizeof(record));
        CHECK(ro_crash_signal_consume(&record) == RO_CRASH_SIGNAL_OK,
              "消费崩溃现场失败：%s", ro_crash_signal_last_error());
        CHECK(record.signal_number == 11, "记录里的信号编号不是 11：%d", record.signal_number);
        CHECK(record.sdk_id == 3, "记录里的 sdk_id 不是 3：%d", record.sdk_id);
        CHECK(strlen(record.digest) == RO_CRASH_DIGEST_LENGTH, "摘要长度不对");
        CHECK(record.stack_len > 0, "记录里的栈区是空的");
        CHECK(record.scene_len > 0, "记录里的完整现场是空的");
    }

    /* 现场文件改名了，但 **内容还在**（客户要靠它离线符号化）。 */
    fh = fopen(consumed_path, "rb");
    CHECK(fh != NULL, "消费后 .consumed 文件不存在 —— 原始回溯被弄丢了");
    if (fh != NULL) fclose(fh);
    fh = fopen(scene_path, "rb");
    CHECK(fh == NULL, "消费后原文件还在 —— 下次启动会重复记账");
    if (fh != NULL) fclose(fh);

    /* 再消费一次 → 没有现场了。 */
    {
        ro_crash_record_t record;
        memset(&record, 0, sizeof(record));
        CHECK(ro_crash_signal_consume(&record) == RO_CRASH_SIGNAL_ENOENT,
              "第二次消费居然又拿到了现场");
    }

    (void)remove(scene_path);
    (void)remove(consumed_path);

    printf("断言 %d 条，失败 %d 条\n", g_checks, g_failures);
    if (g_failures > 0) {
        printf("[FAIL] POSIX 信号处理器测试未通过\n");
        return 1;
    }
    printf("[PASS] POSIX 信号处理器测试通过\n");
    return 0;
}
