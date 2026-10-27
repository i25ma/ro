/*
 * RO · 崩溃现场（crash scene）—— **纯 C 核心**的公开接口。
 *
 * 这个头文件里的东西 **不碰操作系统**：没有文件、没有线程、没有信号。
 * 它只做三件事：
 *
 *   ① 把「一次崩溃的原始捕获」渲染成 **场景文本**；
 *   ② 从场景文本里切出 **崩溃栈区**（被摘要的那一段）；
 *   ③ 算 **堆栈摘要**（SHA-256 → 小写十六进制）。
 *
 * 为什么要拆出这么纯的一块
 * ----------------------
 * 信号处理器里能调用的函数极少（POSIX 只允许 async-signal-safe 的那一小撮）。
 * 所以「渲染 + 摘要」必须是 **不分配内存、不用 stdio、不碰 locale** 的纯函数，
 * 否则它在真机上会二次崩溃（讽刺到没法排查）。
 *
 * 纯核心还有一个副作用：它 **能在开发机上被真的编译、真的跑单测**，
 * 而信号处理器那层只能靠 CI 的 gcc 验。这是刻意的分工，不是偷懒。
 *
 * 契约见 `spec/crash-handler.md`。
 */
#ifndef RO_CRASH_SCENE_H
#define RO_CRASH_SCENE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------ 常量 */

/** 场景文件的格式版本（易变头 + 稳定栈区）。 */
#define RO_CRASH_SCENE_VERSION 1

/** 崩溃栈区的格式版本。**栈区的字节就是被摘要的输入**，改它等于改摘要。 */
#define RO_CRASH_STACK_VERSION 1

/** SHA-256 的小写十六进制长度（= 遥测字段 `stack_digest` 的 `string(64)`）。 */
#define RO_CRASH_DIGEST_LENGTH 64

/** 单次崩溃最多记录的帧数。 */
#define RO_CRASH_MAX_FRAMES 64

/** 模块名（basename）最大长度，含结尾 '\0'。 */
#define RO_CRASH_MODULE_NAME_MAX 128

/** 模块全路径最大长度，含结尾 '\0'。 */
#define RO_CRASH_MODULE_PATH_MAX 512

/** 场景文本最大长度，含结尾 '\0'。 */
#define RO_CRASH_SCENE_MAX 8192

/** 崩溃栈区最大长度，含结尾 '\0'。 */
#define RO_CRASH_STACK_MAX 4096

/** 「不知道是哪个 SDK」。 */
#define RO_CRASH_SDK_ID_UNKNOWN (-1)

/* ------------------------------------------------------------------ 类型 */

/**
 * **一个已加载模块**。
 *
 * ## 为什么有两套坐标
 * ------------------
 * 「这个地址属于哪个模块」和「这个地址在模块里的偏移是多少」**是两个问题**，
 * 答案不一定来自同一个数：
 *
 * * 归属判定要用 **实际映射区间** `[map_lo, map_hi)`；
 * * 符号化要用 **ELF 虚拟地址**（`address - vaddr_bias`），
 *   因为 `addr2line` / `llvm-symbolizer` 吃的是这个。
 *
 * 绝大多数 .so 的第一个 PT_LOAD 的 `p_vaddr` 是 0，两者恰好重合；
 * 但「恰好」不能当契约 —— 分开存，就不用赌。
 *
 * @c map_lo     映射区间下界（含）。
 * @c map_hi     映射区间上界（不含）。
 * @c vaddr_bias load bias；符号化偏移 = `address - vaddr_bias`。
 * @c name       模块 **basename**（如 `libfoo.so`）——**摘要只认它**。
 * @c path       模块全路径——**只写进易变头，不参与摘要**。
 *
 * ## 为什么只认 basename
 * --------------------
 * Android 上同一个 .so 的全路径每次安装都不一样
 * （`/data/app/~~随机哈希==/com.example-xxx/lib/arm64/libfoo.so`）。
 * 如果摘要吃进全路径，**同一个崩溃每次的摘要都不一样** → 摘要失去意义。
 * basename 跨安装、跨设备、跨运行都稳定。
 */
typedef struct {
    uint64_t map_lo;
    uint64_t map_hi;
    uint64_t vaddr_bias;
    char name[RO_CRASH_MODULE_NAME_MAX];
    char path[RO_CRASH_MODULE_PATH_MAX];
} ro_crash_module_t;

/**
 * **一次崩溃的原始捕获**（尚未做「模块相对化」）。
 *
 * @c signal_number  信号编号（SIGSEGV=11 …）。
 * @c signal_code   `siginfo_t::si_code`（如 SEGV_MAPERR=1）。
 * @c has_fault_address  是否有故障地址。
 * @c fault_address 故障地址（崩溃点，**最值钱的一个地址**）。
 * @c frame_count   帧数（<= RO_CRASH_MAX_FRAMES）。
 * @c frame_addresses 回溯帧地址。
 */
typedef struct {
    int signal_number;
    int signal_code;
    int has_fault_address;
    uint64_t fault_address;
    uint32_t frame_count;
    uint64_t frame_addresses[RO_CRASH_MAX_FRAMES];
} ro_crash_capture_t;

/**
 * **一次崩溃的记录**（消费现场文件之后拿到的东西）。
 *
 * @c sdk_id        崩溃的 SDK（`-1` = 未知）。
 * @c signal_number 信号编号。
 * @c stack         稳定栈区（= 被摘要的输入，**不含绝对地址**）。
 * @c stack_len     stack 的字节数。
 * @c digest        stack 的 SHA-256（小写十六进制，64 字符 + '\0'）。
 * @c scene         完整现场文件内容（**含原始回溯地址，绝不进遥测**）。
 * @c scene_len     scene 的字节数。
 */
typedef struct {
    int sdk_id;
    int signal_number;
    char stack[RO_CRASH_STACK_MAX];
    size_t stack_len;
    char digest[RO_CRASH_DIGEST_LENGTH + 1];
    char scene[RO_CRASH_SCENE_MAX];
    size_t scene_len;
} ro_crash_record_t;

/* ------------------------------------------------------------------ 摘要 */

/**
 * **堆栈摘要**：`lowercase_hex(SHA-256(data))`。
 *
 * @param data 被摘要的字节（**UTF-8**）。
 * @param len  字节数。
 * @param out  输出缓冲，至少 `RO_CRASH_DIGEST_LENGTH + 1` 字节，写入结尾 '\0'。
 * @return 0 = 成功；非 0 = 参数非法。
 *
 * 与 Kotlin 端 `com.ro.core.govern.RoStackDigest.of()` **逐字节等价**
 * （冻结向量：`golden/crash/digest_vectors.txt`）。
 */
int ro_crash_digest(const char *data, size_t len, char out[RO_CRASH_DIGEST_LENGTH + 1]);

/* -------------------------------------------------------------- 模块相对化 */

/**
 * 把一个绝对地址换算成 **模块相对** 的表示：`<basename>+0x<偏移>`。
 *
 * 找不到归属模块时写入 `unknown`（**不写绝对地址**——那会让摘要不稳定）。
 *
 * @return 0 = 成功；非 0 = 参数非法。
 */
int ro_crash_module_offset(const ro_crash_module_t *modules, size_t module_count,
                           uint64_t address, char *out, size_t cap);

/* ------------------------------------------------------------------ 渲染 */

/**
 * **渲染场景文本**。
 *
 * 输出的结构：
 *
 * ```
 * ro-crash-scene 1              ← 易变头（时间 / pid / 线程 / 模块全路径）
 * time_ms 1699999999999
 * pid 12345
 * thread 140234
 * module 0 libfoo.so /data/app/xx/libfoo.so
 * ro-crash-stack 1              ← ★ 稳定栈区：从这行到文件末尾
 * sdk_id 7                       ←   这段的字节就是被摘要的输入
 * signal 11
 * code 1
 * fault libfoo.so+0x3c4560
 * frames 3
 * frame 0 libfoo.so+0x1234
 * frame 1 libfoo.so+0x5678
 * frame 2 unknown
 * ```
 *
 * ## 为什么拆成两段
 * ----------------
 * `stack_digest` 的**全部价值**在于「同一个崩溃在不同运行、不同设备上摘要相同」。
 * 所以被摘要的输入里 **不允许** 出现任何每次都变的东西
 * （时间、pid、线程 id、模块全路径、绝对地址）。
 * 而现场文件又确实需要那些信息供客户排查——于是拆成「易变头 + 稳定栈区」，
 * **只对稳定栈区取摘要**。
 *
 * @param capture  原始捕获。
 * @param modules  模块表（可为空，此时所有地址都变成 `unknown`）。
 * @param module_count 模块表长度。
 * @param sdk_id   崩溃的 SDK（`-1` = 未知）。
 * @param time_ms  墙上时钟毫秒（易变头）。
 * @param pid      进程号（易变头）。
 * @param thread_id 线程号（易变头）。
 * @param out     输出缓冲，至少 `RO_CRASH_SCENE_MAX` 字节。
 * @param cap     out 的容量。
 * @param out_len （可空）实际写入的字节数（不含结尾 '\0'）。
 * @return 0 = 成功；非 0 = 参数非法或缓冲不够。
 *
 * ## ⚠️ 本函数 **不分配内存、不调用 stdio**
 * --------------------------------------
 * 它会被信号处理器直接调用，因此必须是 async-signal-safe 的
 * （见 `spec/crash-handler.md` §4 与 `scripts/check-crash-native.sh` 的静态检查）。
 */
int ro_crash_scene_render(const ro_crash_capture_t *capture,
                           const ro_crash_module_t *modules, size_t module_count,
                           int sdk_id,
                           uint64_t time_ms, int32_t pid, int64_t thread_id,
                           char *out, size_t cap, size_t *out_len);

/**
 * **切出稳定栈区**（被摘要的输入）。
 *
 * 规则：从 `ro-crash-stack ` 那一行的 **行首** 到文本末尾。
 * 找不到该标记 → 返回非 0（**绝不猜**）。
 *
 * @param text 场景文本。
 * @param len  文本字节数。
 * @param out  输出缓冲，至少 `RO_CRASH_STACK_MAX` 字节。
 * @param cap  out 的容量。
 * @param out_len （可空）实际写入的字节数（不含结尾 '\0'）。
 * @return 0 = 成功；非 0 = 没找到标记 / 缓冲不够。
 */
int ro_crash_scene_stack_section(const char *text, size_t len,
                                  char *out, size_t cap, size_t *out_len);

/**
 * **从稳定栈区里取一个整数字段**。
 *
 * 稳定栈区是「每行一个 `键 值`」的格式，本函数按行首匹配键名
 * （`sdk_id` / `signal` / `code` / `frames` …）。
 *
 * @param stack 稳定栈区文本。
 * @param len  字节数。
 * @param key  键名（**不带**尾随空格）。
 * @param out  （可空）取到的值。
 * @return 0 = 找到；非 0 = 没找到 / 格式不对（**绝不猜**）。
 */
int ro_crash_scene_int_field(const char *stack, size_t len, const char *key, int64_t *out);

#ifdef __cplusplus
}
#endif

#endif /* RO_CRASH_SCENE_H */
