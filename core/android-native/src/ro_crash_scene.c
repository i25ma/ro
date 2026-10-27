/*
 * RO · 崩溃现场 —— **纯 C 核心**。
 *
 * RO-SIGNAL-SAFE-FILE: 本文件里出现的函数只允许调用 async-signal-safe 的东西。
 *
 * 具体约束（由 `scripts/check-crash-native.sh` 的静态检查机械保证）：
 *   · 不分配内存（无 malloc / calloc / realloc / free）；
 *   · 不用 stdio（无 printf / fprintf / snprintf / fopen …）；
 *   · 不用 locale / 时间 / 环境变量（无 localtime / getenv …）；
 *   · 不用会加锁的库函数（无 pthread_* / backtrace / dladdr …）。
 *
 * 理由：这段代码会在 **信号处理器里** 被调用。
 * 在那种上下文里调用非 async-signal-safe 的函数，等于 **在崩溃现场再崩一次**——
 * 而且第二次崩溃往往连现场都留不下来，最难排查的那类问题就是这么来的。
 *
 * 契约见 `spec/crash-handler.md`。
 */
#include "ro_crash_scene.h"

#include <string.h>

/* ====================================================================== */
/* SHA-256（FIPS 180-4）                                                     */
/* ====================================================================== */

typedef struct {
    uint32_t state[8];
    uint64_t bit_len;
    uint8_t block[64];
    size_t block_len;
} ro_sha256_ctx;

static const uint32_t RO_SHA256_K[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u,
    0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u,
    0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu,
    0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u,
    0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u,
    0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u,
    0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u,
    0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
    0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u,
};

static uint32_t ro_rotr32(uint32_t x, uint32_t n) {
    return (x >> n) | (x << (32 - n));
}

static void ro_sha256_init(ro_sha256_ctx *ctx) {
    ctx->state[0] = 0x6a09e667u;
    ctx->state[1] = 0xbb67ae85u;
    ctx->state[2] = 0x3c6ef372u;
    ctx->state[3] = 0xa54ff53au;
    ctx->state[4] = 0x510e527fu;
    ctx->state[5] = 0x9b05688cu;
    ctx->state[6] = 0x1f83d9abu;
    ctx->state[7] = 0x5be0cd19u;
    ctx->bit_len = 0;
    ctx->block_len = 0;
}

static void ro_sha256_compress(ro_sha256_ctx *ctx, const uint8_t block[64]) {
    uint32_t w[64];
    uint32_t a, b, c, d, e, f, g, h;
    uint32_t s0, s1, ch, maj, t1, t2;
    int i;

    for (i = 0; i < 16; i++) {
        w[i] = ((uint32_t)block[i * 4] << 24)
             | ((uint32_t)block[i * 4 + 1] << 16)
             | ((uint32_t)block[i * 4 + 2] << 8)
             | ((uint32_t)block[i * 4 + 3]);
    }
    for (i = 16; i < 64; i++) {
        s0 = ro_rotr32(w[i - 15], 7) ^ ro_rotr32(w[i - 15], 18) ^ (w[i - 15] >> 3);
        s1 = ro_rotr32(w[i - 2], 17) ^ ro_rotr32(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }

    a = ctx->state[0];
    b = ctx->state[1];
    c = ctx->state[2];
    d = ctx->state[3];
    e = ctx->state[4];
    f = ctx->state[5];
    g = ctx->state[6];
    h = ctx->state[7];

    for (i = 0; i < 64; i++) {
        s1 = ro_rotr32(e, 6) ^ ro_rotr32(e, 11) ^ ro_rotr32(e, 25);
        ch = (e & f) ^ ((~e) & g);
        t1 = h + s1 + ch + RO_SHA256_K[i] + w[i];
        s0 = ro_rotr32(a, 2) ^ ro_rotr32(a, 13) ^ ro_rotr32(a, 22);
        maj = (a & b) ^ (a & c) ^ (b & c);
        t2 = s0 + maj;
        h = g;
        g = f;
        f = e;
        e = d + t1;
        d = c;
        c = b;
        b = a;
        a = t1 + t2;
    }

    ctx->state[0] += a;
    ctx->state[1] += b;
    ctx->state[2] += c;
    ctx->state[3] += d;
    ctx->state[4] += e;
    ctx->state[5] += f;
    ctx->state[6] += g;
    ctx->state[7] += h;
}

static void ro_sha256_update(ro_sha256_ctx *ctx, const uint8_t *data, size_t len) {
    size_t i = 0;
    ctx->bit_len += (uint64_t)len * 8u;
    while (i < len) {
        size_t take = 64 - ctx->block_len;
        size_t left = len - i;
        if (take > left) take = left;
        memcpy(ctx->block + ctx->block_len, data + i, take);
        ctx->block_len += take;
        i += take;
        if (ctx->block_len == 64) {
            ro_sha256_compress(ctx, ctx->block);
            ctx->block_len = 0;
        }
    }
}

static void ro_sha256_final(ro_sha256_ctx *ctx, uint8_t out[32]) {
    uint8_t pad[72];
    size_t pad_len;
    uint64_t bits = ctx->bit_len;
    int i;

    /* 0x80 + 0x00… + 64 位大端比特长度，使总长 ≡ 56 (mod 64)。 */
    pad_len = (ctx->block_len < 56) ? (56 - ctx->block_len) : (120 - ctx->block_len);
    memset(pad, 0, sizeof(pad));
    pad[0] = 0x80;
    for (i = 0; i < 8; i++) {
        pad[pad_len + i] = (uint8_t)((bits >> (56 - 8 * i)) & 0xFFu);
    }
    ro_sha256_update(ctx, pad, pad_len + 8);

    for (i = 0; i < 8; i++) {
        out[i * 4] = (uint8_t)((ctx->state[i] >> 24) & 0xFFu);
        out[i * 4 + 1] = (uint8_t)((ctx->state[i] >> 16) & 0xFFu);
        out[i * 4 + 2] = (uint8_t)((ctx->state[i] >> 8) & 0xFFu);
        out[i * 4 + 3] = (uint8_t)(ctx->state[i] & 0xFFu);
    }
}

/* ====================================================================== */
/* 无分配、无 stdio 的输出拼装                                              */
/* ====================================================================== */

/** 缓冲不足的哨兵值。 */
#define RO_APPEND_OVERFLOW ((size_t)-1)

static size_t ro_append_bytes(char *buf, size_t cap, size_t pos, const char *s, size_t n) {
    if (pos == RO_APPEND_OVERFLOW) return RO_APPEND_OVERFLOW;
    if (pos + n + 1 > cap) return RO_APPEND_OVERFLOW;
    memcpy(buf + pos, s, n);
    buf[pos + n] = '\0';
    return pos + n;
}

static size_t ro_append_str(char *buf, size_t cap, size_t pos, const char *s) {
    return ro_append_bytes(buf, cap, pos, s, strlen(s));
}

static size_t ro_append_u64(char *buf, size_t cap, size_t pos, uint64_t v) {
    char tmp[20];
    int n = 0;
    if (v == 0) {
        tmp[n++] = '0';
    } else {
        while (v > 0 && n < 20) {
            tmp[n++] = (char)('0' + (int)(v % 10u));
            v /= 10u;
        }
    }
    /* 逆序输出。 */
    {
        int i;
        char out_buf[20];
        for (i = 0; i < n; i++) {
            out_buf[i] = tmp[n - 1 - i];
        }
        return ro_append_bytes(buf, cap, pos, out_buf, (size_t)n);
    }
}

static size_t ro_append_i64(char *buf, size_t cap, size_t pos, int64_t v) {
    uint64_t magnitude;
    if (v < 0) {
        pos = ro_append_bytes(buf, cap, pos, "-", 1);
        /* 避免对 INT64_MIN 取负（UB）：用 -(v+1)+1。 */
        magnitude = (uint64_t)(-(v + 1)) + 1u;
    } else {
        magnitude = (uint64_t)v;
    }
    return ro_append_u64(buf, cap, pos, magnitude);
}

/** 追加 `0x` + 16 位小写十六进制（定宽，便于跨实现对齐）。 */
static size_t ro_append_hex64(char *buf, size_t cap, size_t pos, uint64_t v) {
    static const char HEX[] = "0123456789abcdef";
    char digits[16];
    int i;
    for (i = 0; i < 16; i++) {
        digits[i] = HEX[(v >> (60 - 4 * i)) & 0x0Fu];
    }
    pos = ro_append_bytes(buf, cap, pos, "0x", 2);
    return ro_append_bytes(buf, cap, pos, digits, 16);
}

/**
 * 把模块名 / 路径里的非可打印 ASCII 字节替换成 '_'。
 *
 * 场景文件必须是 **纯 ASCII**：JNI 用 `NewStringUTF` 把它变成 Java 字符串，
 * 而 Java 字符串再按 UTF-8 编回字节时必须与 C 侧 **逐字节相同**，
 * 否则 C 侧算的摘要和 Kotlin 侧算的摘要就对不上。
 * 替换规则是确定性的 → 不影响摘要稳定性。
 *
 * 空格也换掉：场景文件是 **按行分字段** 的文本，字段里不能有空格。
 */
static size_t ro_append_ascii(char *buf, size_t cap, size_t pos, const char *s, size_t n) {
    size_t i;
    for (i = 0; i < n; i++) {
        unsigned char c = (unsigned char)s[i];
        char ch = (c >= 0x21u && c <= 0x7Eu) ? (char)c : '_';
        pos = ro_append_bytes(buf, cap, pos, &ch, 1);
        if (pos == RO_APPEND_OVERFLOW) return RO_APPEND_OVERFLOW;
    }
    return pos;
}

/* ====================================================================== */
/* 公开接口                                                                */
/* ====================================================================== */

int ro_crash_digest(const char *data, size_t len, char out[RO_CRASH_DIGEST_LENGTH + 1]) {
    static const char HEX[] = "0123456789abcdef";
    ro_sha256_ctx ctx;
    uint8_t digest[32];
    int i;

    if (out == NULL) return 1;
    if (data == NULL && len > 0) return 1;

    ro_sha256_init(&ctx);
    if (len > 0) {
        ro_sha256_update(&ctx, (const uint8_t *)data, len);
    }
    ro_sha256_final(&ctx, digest);

    for (i = 0; i < 32; i++) {
        out[i * 2] = HEX[(digest[i] >> 4) & 0x0Fu];
        out[i * 2 + 1] = HEX[digest[i] & 0x0Fu];
    }
    out[64] = '\0';
    return 0;
}

int ro_crash_module_offset(const ro_crash_module_t *modules, size_t module_count,
                           uint64_t address, char *out, size_t cap) {
    size_t i;
    size_t best = module_count;
    size_t pos;

    if (out == NULL || cap < 8) return 1;
    if (modules == NULL && module_count > 0) return 1;

    /* 归属判定：取 **跨度最小** 的命中模块（最具体的那一个）。 */
    for (i = 0; i < module_count; i++) {
        const ro_crash_module_t *m = &modules[i];
        if (m->map_hi <= m->map_lo) continue;
        if (address < m->map_lo || address >= m->map_hi) continue;
        if (best == module_count || (m->map_hi - m->map_lo) < (modules[best].map_hi - modules[best].map_lo)) {
            best = i;
        }
    }

    if (best == module_count) {
        /* 找不到归属 → 写 "unknown"，**绝不写绝对地址**（那会让摘要每次都变）。 */
        return ro_append_str(out, cap, 0, "unknown") == RO_APPEND_OVERFLOW ? 1 : 0;
    }

    pos = 0;
    pos = ro_append_ascii(out, cap, pos, modules[best].name, strlen(modules[best].name));
    if (pos == RO_APPEND_OVERFLOW) return 1;
    pos = ro_append_bytes(out, cap, pos, "+", 1);
    if (pos == RO_APPEND_OVERFLOW) return 1;
    pos = ro_append_hex64(out, cap, pos, address - modules[best].vaddr_bias);
    if (pos == RO_APPEND_OVERFLOW) return 1;
    return 0;
}

int ro_crash_scene_render(const ro_crash_capture_t *capture,
                           const ro_crash_module_t *modules, size_t module_count,
                           int sdk_id,
                           uint64_t time_ms, int32_t pid, int64_t thread_id,
                           char *out, size_t cap, size_t *out_len) {
    size_t pos = 0;
    size_t i;
    char offset[RO_CRASH_MODULE_NAME_MAX + 24];

    if (capture == NULL || out == NULL) return 1;
    if (modules == NULL && module_count > 0) return 1;

    /* ---- 易变头：时间 / pid / 线程 / 模块全路径 ---- */
    pos = ro_append_str(out, cap, pos, "ro-crash-scene ");
    pos = ro_append_u64(out, cap, pos, (uint64_t)RO_CRASH_SCENE_VERSION);
    pos = ro_append_bytes(out, cap, pos, "\n", 1);
    pos = ro_append_str(out, cap, pos, "time_ms ");
    pos = ro_append_u64(out, cap, pos, time_ms);
    pos = ro_append_bytes(out, cap, pos, "\n", 1);
    pos = ro_append_str(out, cap, pos, "pid ");
    pos = ro_append_i64(out, cap, pos, (int64_t)pid);
    pos = ro_append_bytes(out, cap, pos, "\n", 1);
    pos = ro_append_str(out, cap, pos, "thread ");
    pos = ro_append_i64(out, cap, pos, thread_id);
    pos = ro_append_bytes(out, cap, pos, "\n", 1);
    for (i = 0; i < module_count; i++) {
        pos = ro_append_str(out, cap, pos, "module ");
        pos = ro_append_u64(out, cap, pos, (uint64_t)i);
        pos = ro_append_bytes(out, cap, pos, " ", 1);
        pos = ro_append_ascii(out, cap, pos, modules[i].name, strlen(modules[i].name));
        pos = ro_append_bytes(out, cap, pos, " ", 1);
        pos = ro_append_ascii(out, cap, pos, modules[i].path, strlen(modules[i].path));
        pos = ro_append_bytes(out, cap, pos, "\n", 1);
    }

    /* ---- 稳定栈区：从这里到文件末尾，**逐字节**就是被摘要的输入 ---- */
    pos = ro_append_str(out, cap, pos, "ro-crash-stack ");
    pos = ro_append_u64(out, cap, pos, (uint64_t)RO_CRASH_STACK_VERSION);
    pos = ro_append_bytes(out, cap, pos, "\n", 1);
    pos = ro_append_str(out, cap, pos, "sdk_id ");
    pos = ro_append_i64(out, cap, pos, (int64_t)sdk_id);
    pos = ro_append_bytes(out, cap, pos, "\n", 1);
    pos = ro_append_str(out, cap, pos, "signal ");
    pos = ro_append_i64(out, cap, pos, (int64_t)capture->signal_number);
    pos = ro_append_bytes(out, cap, pos, "\n", 1);
    pos = ro_append_str(out, cap, pos, "code ");
    pos = ro_append_i64(out, cap, pos, (int64_t)capture->signal_code);
    pos = ro_append_bytes(out, cap, pos, "\n", 1);

    if (capture->has_fault_address) {
        if (ro_crash_module_offset(modules, module_count, capture->fault_address,
                                   offset, sizeof(offset)) != 0) {
            return 1;
        }
    } else {
        offset[0] = 'u';
        offset[1] = 'n';
        offset[2] = 'k';
        offset[3] = 'n';
        offset[4] = 'o';
        offset[5] = 'w';
        offset[6] = 'n';
        offset[7] = '\0';
    }
    pos = ro_append_str(out, cap, pos, "fault ");
    pos = ro_append_str(out, cap, pos, offset);
    pos = ro_append_bytes(out, cap, pos, "\n", 1);

    {
        uint32_t frame_count = capture->frame_count;
        if (frame_count > (uint32_t)RO_CRASH_MAX_FRAMES) {
            frame_count = (uint32_t)RO_CRASH_MAX_FRAMES;
        }
        pos = ro_append_str(out, cap, pos, "frames ");
        pos = ro_append_u64(out, cap, pos, (uint64_t)frame_count);
        pos = ro_append_bytes(out, cap, pos, "\n", 1);
        for (i = 0; i < (size_t)frame_count; i++) {
            if (ro_crash_module_offset(modules, module_count, capture->frame_addresses[i],
                                       offset, sizeof(offset)) != 0) {
                return 1;
            }
            pos = ro_append_str(out, cap, pos, "frame ");
            pos = ro_append_u64(out, cap, pos, (uint64_t)i);
            pos = ro_append_bytes(out, cap, pos, " ", 1);
            pos = ro_append_str(out, cap, pos, offset);
            pos = ro_append_bytes(out, cap, pos, "\n", 1);
        }
    }

    if (pos == RO_APPEND_OVERFLOW) return 1;
    if (out_len != NULL) *out_len = pos;
    return 0;
}

int ro_crash_scene_stack_section(const char *text, size_t len,
                                  char *out, size_t cap, size_t *out_len) {
    static const char MARKER[] = "ro-crash-stack ";
    const size_t marker_len = sizeof(MARKER) - 1;   /* 含结尾的空格 */
    size_t pos = 0;

    if (text == NULL || out == NULL) return 1;

    while (pos < len) {
        size_t line_start = pos;
        size_t line_end = pos;
        while (line_end < len && text[line_end] != '\n') {
            line_end++;
        }
        if (line_end - line_start >= marker_len &&
            memcmp(text + line_start, MARKER, marker_len) == 0) {
            size_t section_len = len - line_start;
            if (section_len + 1 > cap) return 1;
            memcpy(out, text + line_start, section_len);
            out[section_len] = '\0';
            if (out_len != NULL) *out_len = section_len;
            return 0;
        }
        pos = line_end + 1;
    }
    /* 找不到标记 → 判失败（**绝不猜**）。 */
    return 1;
}

int ro_crash_scene_int_field(const char *stack, size_t len, const char *key, int64_t *out) {
    size_t key_len;
    size_t pos = 0;

    if (stack == NULL || key == NULL) return 1;
    key_len = strlen(key);
    if (key_len == 0) return 1;

    while (pos < len) {
        size_t line_start = pos;
        size_t line_end = pos;
        size_t i;
        int negative = 0;
        int64_t value = 0;
        int digits = 0;

        while (line_end < len && stack[line_end] != '\n') {
            line_end++;
        }

        if (line_end - line_start > key_len &&
            memcmp(stack + line_start, key, key_len) == 0 &&
            stack[line_start + key_len] == ' ') {
            i = line_start + key_len + 1;
            if (i < line_end && stack[i] == '-') {
                negative = 1;
                i++;
            }
            while (i < line_end && stack[i] >= '0' && stack[i] <= '9') {
                if (value > (int64_t)0x0FFFFFFFFFFFFFFFll) return 1;   /* 溢出 → 判失败 */
                value = value * 10 + (int64_t)(stack[i] - '0');
                i++;
                digits++;
            }
            if (digits == 0) return 1;
            if (i != line_end) return 1;   /* 键后面还有别的东西 → 不认 */
            if (out != NULL) *out = negative ? -value : value;
            return 0;
        }
        pos = line_end + 1;
    }
    return 1;
}
