/*
 * RO · 崩溃现场核心的单元测试（**零依赖**，只用标准 C）。
 *
 * 本文件由 `scripts/check-crash-native.sh` 编译并运行：
 *   · Linux / macOS（CI）：`cc`
 *   · Windows（本地）：MSVC 的 `cl`
 *
 * 它验证的是 **纯 C 核心**（渲染 / 摘要 / 切分 / 落盘），
 * **不**验证 POSIX 信号处理器那一层（那层只能由 CI 的 gcc + 真机闭合）。
 *
 * ⚠️ 本文件里的断言必须与 `golden/crash/digest_vectors.txt` 共用同一份期望值，
 *    否则「C 侧算的摘要」与「Kotlin 侧算的摘要」就没有钉子可对。
 */

/* ⚠️ 必须放在所有 include 之前（MSVC 只影响其后包含的头文件）。
 * 本仓的 C 源码是 UTF-8 无 BOM，MSVC 编译时需要 /utf-8。 */
#if defined(_WIN32)
#define _CRT_SECURE_NO_WARNINGS
#endif

#include "ro_crash_scene.h"
#include "ro_crash_io.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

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

/* ====================================================================== */
/* 工具                                                                    */
/* ====================================================================== */

static void make_module(ro_crash_module_t *m, uint64_t map_lo, uint64_t map_hi,
                        uint64_t vaddr_bias, const char *name, const char *path) {
    memset(m, 0, sizeof(*m));
    m->map_lo = map_lo;
    m->map_hi = map_hi;
    m->vaddr_bias = vaddr_bias;
    snprintf(m->name, sizeof(m->name), "%s", name);
    snprintf(m->path, sizeof(m->path), "%s", path);
}

/* ====================================================================== */
/* 1. SHA-256 官方测试向量                                                  */
/* ====================================================================== */

static void test_sha256_known_vectors(void) {
    char hex[RO_CRASH_DIGEST_LENGTH + 1];

    ro_crash_digest("", 0, hex);
    CHECK(strcmp(hex, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855") == 0,
          "SHA-256(\"\") = %s", hex);

    ro_crash_digest("abc", 3, hex);
    CHECK(strcmp(hex, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") == 0,
          "SHA-256(\"abc\") = %s", hex);

    ro_crash_digest("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", 56, hex);
    CHECK(strcmp(hex, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1") == 0,
          "SHA-256(448-bit) = %s", hex);

    /* 一百万个 'a'（FIPS 180-4 的长消息向量）—— 跑得慢，但它是唯一能抓住
     * 「分块边界算错」的向量，所以保留。 */
    {
        char chunk[1000];
        memset(chunk, 'a', sizeof(chunk));
        {
            /* 用公开 API 分块喂进去，避免测试文件依赖内部结构。 */
            char hex2[RO_CRASH_DIGEST_LENGTH + 1];
            /* 1000 次 × 1000 字节 = 1,000,000 字节 */
            char *big = (char *)malloc(1000000);
            if (big != NULL) {
                size_t i;
                for (i = 0; i < 1000000; i++) big[i] = 'a';
                ro_crash_digest(big, 1000000, hex2);
                CHECK(strcmp(hex2, "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0") == 0,
                      "SHA-256(1e6 × 'a') = %s", hex2);
                free(big);
            } else {
                CHECK(0, "malloc 失败");
            }
        }
    }
}

/* ====================================================================== */
/* 2. 冻结向量文件（与 Kotlin / Python 共用同一份期望值）                     */
/* ====================================================================== */

/** 把 `\\n` / `\\\\` 还原成真实字节。 */
static size_t unescape(const char *src, size_t src_len, char *dst, size_t cap) {
    size_t i = 0;
    size_t o = 0;
    while (i < src_len) {
        if (src[i] == '\\' && i + 1 < src_len) {
            if (src[i + 1] == 'n') {
                if (o + 1 >= cap) return (size_t)-1;
                dst[o++] = '\n';
                i += 2;
                continue;
            }
            if (src[i + 1] == '\\') {
                if (o + 1 >= cap) return (size_t)-1;
                dst[o++] = '\\';
                i += 2;
                continue;
            }
        }
        if (o + 1 >= cap) return (size_t)-1;
        dst[o++] = src[i++];
    }
    dst[o] = '\0';
    return o;
}

static char *trim(char *s) {
    char *end;
    while (*s == ' ' || *s == '\t') s++;
    end = s + strlen(s);
    while (end > s &&
           (end[-1] == ' ' || end[-1] == '\t' || end[-1] == '\r' || end[-1] == '\n')) {
        end--;
    }
    *end = '\0';
    return s;
}

static void test_digest_vectors(const char *vector_path) {
    FILE *fh;
    char line[8192];
    int rows = 0;

    fh = fopen(vector_path, "rb");
    if (fh == NULL) {
        CHECK(0, "打不开冻结向量文件：%s", vector_path);
        return;
    }
    while (fgets(line, (int)sizeof(line), fh) != NULL) {
        char *sep1;
        char *sep2;
        char *id;
        char *input_escaped;
        char *expected;
        char input[4096];
        char hex[RO_CRASH_DIGEST_LENGTH + 1];
        size_t input_len;

        if (line[0] == '#') continue;
        if (strchr(line, '\n') == NULL && !feof(fh)) continue;   /* 超长行：跳过 */
        sep1 = strchr(line, '|');
        if (sep1 == NULL) continue;
        sep2 = strchr(sep1 + 1, '|');
        if (sep2 == NULL) continue;

        *sep1 = '\0';
        *sep2 = '\0';
        id = trim(line);
        input_escaped = trim(sep1 + 1);
        expected = trim(sep2 + 1);
        if (expected[0] == '\0') continue;

        input_len = unescape(input_escaped, strlen(input_escaped), input, sizeof(input));
        CHECK(input_len != (size_t)-1, "向量 %s 的输入过长，无法解转义", id);

        ro_crash_digest(input, input_len, hex);
        CHECK(strcmp(hex, expected) == 0,
              "向量 %s 的摘要不一致：期望 %s，实得 %s", id, expected, hex);
        rows++;
    }
    fclose(fh);
    CHECK(rows > 0, "冻结向量文件里没有任何数据行：%s", vector_path);
}

/* ====================================================================== */
/* 3. 渲染 + ASLR 稳定性                                                    */
/* ====================================================================== */

static void fill_capture(ro_crash_capture_t *capture) {
    memset(capture, 0, sizeof(*capture));
    capture->signal_number = 11;    /* SIGSEGV */
    capture->signal_code = 1;       /* SEGV_MAPERR */
    capture->has_fault_address = 1;
    capture->fault_address = 0x00007f1122334000ULL;
    capture->frame_count = 3;
    capture->frame_addresses[0] = 0x00007f1122334010ULL;
    capture->frame_addresses[1] = 0x00007f1100001000ULL;
    capture->frame_addresses[2] = 0x00007f1100002000ULL;
}

static void test_render_is_aslr_stable(void) {
    ro_crash_capture_t capture;
    ro_crash_module_t modules[2];
    char text_a[RO_CRASH_SCENE_MAX];
    char text_b[RO_CRASH_SCENE_MAX];
    char stack_a[RO_CRASH_STACK_MAX];
    char stack_b[RO_CRASH_STACK_MAX];
    size_t len_a = 0;
    size_t len_b = 0;
    size_t stack_len_a = 0;
    size_t stack_len_b = 0;
    const uint64_t shift = 0x10000000ULL;   /* 模拟 ASLR 的一次 256MB 偏移 */

    fill_capture(&capture);

    make_module(&modules[0], 0x00007f1100000000ULL, 0x00007f1100100000ULL, 0x00007f1100000000ULL,
                "libfoo.so", "/data/app/~~aaa==/lib/arm64/libfoo.so");
    make_module(&modules[1], 0x00007f1120000000ULL, 0x00007f1120100000ULL, 0x00007f1120000000ULL,
                "libbar.so", "/data/app/~~aaa==/lib/arm64/libbar.so");

    CHECK(ro_crash_scene_render(&capture, modules, 2, 7, 1700000000000ULL, 4242, 99,
                                 text_a, sizeof(text_a), &len_a) == 0, "第一次渲染失败");
    CHECK(ro_crash_scene_render(&capture, modules, 2, 7, 1700000000000ULL, 4242, 99,
                                 text_b, sizeof(text_b), &len_b) == 0, "第二次渲染失败");
    CHECK(len_a == len_b && memcmp(text_a, text_b, len_a) == 0, "同一输入两次渲染结果不同");

    /* 把所有基址与地址整体平移 shift（= 模拟 ASLR 换了一轮基址），
     * **稳定栈区必须逐字节相同** —— 这正是 stack_digest 有意义的前提。 */
    capture.fault_address += shift;
    capture.frame_addresses[0] += shift;
    capture.frame_addresses[1] += shift;
    capture.frame_addresses[2] += shift;
    modules[0].map_lo += shift;
    modules[0].map_hi += shift;
    modules[0].vaddr_bias += shift;
    modules[1].map_lo += shift;
    modules[1].map_hi += shift;
    modules[1].vaddr_bias += shift;

    CHECK(ro_crash_scene_render(&capture, modules, 2, 7, 1700000000000ULL, 4242, 99,
                                 text_b, sizeof(text_b), &len_b) == 0, "平移后渲染失败");

    CHECK(ro_crash_scene_stack_section(text_a, len_a, stack_a, sizeof(stack_a), &stack_len_a) == 0,
          "切不出稳定栈区（A）");
    CHECK(ro_crash_scene_stack_section(text_b, len_b, stack_b, sizeof(stack_b), &stack_len_b) == 0,
          "切不出稳定栈区（B）");
    CHECK(stack_len_a == stack_len_b && memcmp(stack_a, stack_b, stack_len_a) == 0,
          "ASLR 平移后稳定栈区变了 —— stack_digest 会失去意义");

    /* 易变头 **允许** 变（时间 / pid / 线程 / 全路径）—— 但这里只平移了基址，
     * 所以整份文本其实也该相同；这条断言把「基址不进文本」钉住。 */
    CHECK(len_a == len_b && memcmp(text_a, text_b, len_a) == 0,
          "平移后场景文本变了 —— 模块基址泄漏进了文本");
}

static void test_render_unknown_module(void) {
    ro_crash_capture_t capture;
    char text[RO_CRASH_SCENE_MAX];
    char stack[RO_CRASH_STACK_MAX];
    size_t len = 0;
    size_t stack_len = 0;

    fill_capture(&capture);

    /* 没有模块表 → 所有地址都变成 unknown，**绝不出现绝对地址**。 */
    CHECK(ro_crash_scene_render(&capture, NULL, 0, -1, 1700000000000ULL, 4242, 99,
                                 text, sizeof(text), &len) == 0, "渲染失败（无模块表）");
    CHECK(ro_crash_scene_stack_section(text, len, stack, sizeof(stack), &stack_len) == 0,
          "切不出稳定栈区");
    CHECK(strstr(stack, "unknown") != NULL, "无模块表时地址没有被标成 unknown");
    CHECK(strstr(stack, "0x00007f11") == NULL, "绝对地址泄漏进了稳定栈区");
}

static void test_render_is_ascii_and_bounded(void) {
    ro_crash_capture_t capture;
    ro_crash_module_t modules[1];
    char text[RO_CRASH_SCENE_MAX];
    char small[32];
    size_t len = 0;
    size_t i;

    fill_capture(&capture);
    make_module(&modules[0], 0x00007f1100000000ULL, 0x00007f1100100000ULL, 0x00007f1100000000ULL,
                "libfoo.so", "/data/app/\xE4\xB8\xAD\xE6\x96\x87/libfoo.so");

    CHECK(ro_crash_scene_render(&capture, modules, 1, 7, 1700000000000ULL, 4242, 99,
                                 text, sizeof(text), &len) == 0, "渲染失败");
    for (i = 0; i < len; i++) {
        unsigned char c = (unsigned char)text[i];
        /* 允许 '\n'（行分隔符）；其余控制字符与非 ASCII 都判非法。 */
        if (c != 0x0Au && (c < 0x20u || c > 0x7Eu)) {
            CHECK(0, "场景文本里出现了非可打印 ASCII 字节 0x%02X（第 %u 处）", c, (unsigned)i);
            break;
        }
    }
    CHECK(ro_crash_scene_render(&capture, modules, 1, 7, 1700000000000ULL, 4242, 99,
                                 small, sizeof(small), &len) != 0,
          "缓冲不够时居然返回成功");
}

static void test_stack_section_rejects_corrupt(void) {
    char out[RO_CRASH_STACK_MAX];
    size_t out_len = 0;
    const char *corrupt = "ro-crash-scene 1\ntime_ms 1\npid 2\n";
    const char *truncated = "ro-crack";

    CHECK(ro_crash_scene_stack_section(corrupt, strlen(corrupt), out, sizeof(out), &out_len) != 0,
          "缺少栈区标记的文本居然被接受了");
    CHECK(ro_crash_scene_stack_section(truncated, strlen(truncated), out, sizeof(out), &out_len) != 0,
          "被截断的文本居然被接受了");
    CHECK(ro_crash_scene_stack_section("ro-crash-stack 1\nabc\n", 21, out, 4, &out_len) != 0,
          "缓冲不够时居然返回成功");
}

/* ====================================================================== */
/* 4. 落盘 + 消费                                                          */
/* ====================================================================== */

static void test_write_and_consume(const char *tmp_path) {
    char scene[RO_CRASH_SCENE_MAX];
    char stack[RO_CRASH_STACK_MAX];
    char read_back[RO_CRASH_SCENE_MAX];
    char moved_path[1024];
    size_t len = 0;
    size_t stack_len = 0;
    size_t read_len = 0;
    ro_crash_capture_t capture;
    ro_crash_module_t modules[1];
    int rc;

    fill_capture(&capture);
    make_module(&modules[0], 0x00007f1100000000ULL, 0x00007f1100100000ULL, 0x00007f1100000000ULL,
                "libfoo.so", "/data/app/xx/libfoo.so");

    CHECK(ro_crash_scene_render(&capture, modules, 1, 7, 1700000000000ULL, 4242, 99,
                                 scene, sizeof(scene), &len) == 0, "渲染失败");

    ro_crash_io_remove(tmp_path);
    snprintf(moved_path, sizeof(moved_path), "%s.consumed", tmp_path);
    ro_crash_io_remove(moved_path);

    CHECK(ro_crash_io_write_atomic(tmp_path, scene, len) == RO_CRASH_IO_OK, "原子写失败");

    /* 读 */
    rc = ro_crash_io_read(tmp_path, read_back, sizeof(read_back), &read_len);
    CHECK(rc == RO_CRASH_IO_OK, "读失败（rc=%d）", rc);
    CHECK(read_len == len && memcmp(read_back, scene, len) == 0, "读回来的内容与写进去的不一致");

    /* 改名（不删除）—— 现场文件必须 **留在设备上** 供客户离线符号化 */
    CHECK(ro_crash_io_move(tmp_path, moved_path) == RO_CRASH_IO_OK, "改名失败");
    rc = ro_crash_io_read(tmp_path, read_back, sizeof(read_back), &read_len);
    CHECK(rc == RO_CRASH_IO_ENOENT, "改名后原文件还在（rc=%d）", rc);
    rc = ro_crash_io_read(moved_path, read_back, sizeof(read_back), &read_len);
    CHECK(rc == RO_CRASH_IO_OK && read_len == len, "改名后内容丢了");

    ro_crash_io_remove(moved_path);

    /* 切出的栈区要能被摘要 */
    CHECK(ro_crash_scene_stack_section(scene, len, stack, sizeof(stack), &stack_len) == 0,
          "切不出稳定栈区");
    {
        char hex[RO_CRASH_DIGEST_LENGTH + 1];
        ro_crash_digest(stack, stack_len, hex);
        CHECK(strlen(hex) == RO_CRASH_DIGEST_LENGTH, "摘要长度不是 64：%s", hex);
    }
}

static void test_int_field(void) {
    const char *stack =
        "ro-crash-stack 1\n"
        "sdk_id 7\n"
        "signal 11\n"
        "code 1\n"
        "frames 2\n"
        "frame 0 libfoo.so+0x1234\n"
        "frame 1 unknown\n";
    int64_t value = -999;

    CHECK(ro_crash_scene_int_field(stack, strlen(stack), "sdk_id", &value) == 0 && value == 7,
          "取 sdk_id 失败（value=%lld）", (long long)value);
    value = -999;
    CHECK(ro_crash_scene_int_field(stack, strlen(stack), "signal", &value) == 0 && value == 11,
          "取 signal 失败（value=%lld）", (long long)value);
    value = -999;
    CHECK(ro_crash_scene_int_field(stack, strlen(stack), "frames", &value) == 0 && value == 2,
          "取 frames 失败（value=%lld）", (long long)value);

    /* 负数 */
    value = -999;
    CHECK(ro_crash_scene_int_field("sdk_id -1\n", 9, "sdk_id", &value) == 0 && value == -1,
          "取负数 sdk_id 失败（value=%lld）", (long long)value);

    /* 找不到 / 键名只是前缀 / 值不是数字 → 一律判失败 */
    CHECK(ro_crash_scene_int_field(stack, strlen(stack), "sdk", &value) != 0,
          "键名前缀被当成了完整键");
    CHECK(ro_crash_scene_int_field(stack, strlen(stack), "nonexistent", &value) != 0,
          "不存在的键居然取到了值");
    CHECK(ro_crash_scene_int_field("sdk_id abc\n", 11, "sdk_id", &value) != 0,
          "非数字的值居然被接受了");
    CHECK(ro_crash_scene_int_field("sdk_id\n", 7, "sdk_id", &value) != 0,
          "缺值的行居然被接受了");
}

/* ====================================================================== */

int main(int argc, char **argv) {
    const char *vector_path = (argc > 1) ? argv[1] : "golden/crash/digest_vectors.txt";
    const char *tmp_path = (argc > 2) ? argv[2] : "ro_crash_scene_test.tmp";

    printf("RO · 崩溃现场核心单测\n");
    printf("冻结向量: %s\n", vector_path);

    test_sha256_known_vectors();
    test_digest_vectors(vector_path);
    test_render_is_aslr_stable();
    test_render_unknown_module();
    test_render_is_ascii_and_bounded();
    test_stack_section_rejects_corrupt();
    test_write_and_consume(tmp_path);
    test_int_field();

    ro_crash_io_remove(tmp_path);

    printf("断言 %d 条，失败 %d 条\n", g_checks, g_failures);
    if (g_failures > 0) {
        printf("[FAIL] 崩溃现场核心单测未通过\n");
        return 1;
    }
    printf("[PASS] 崩溃现场核心单测通过\n");
    return 0;
}
