/*
 * RO · native 崩溃信号处理器 —— POSIX 实现。
 *
 * RO-SIGNAL-SAFE-FILE: 本文件里出现的函数只允许调用 async-signal-safe 的东西。
 *
 * ⚠️ 本文件里 **只有信号处理器本身** 与它直接调用到的那几个函数
 *    必须是 async-signal-safe。安装 / 刷新 / 消费这些函数跑在普通上下文，
 *    它们可以调用普通函数 —— 但为了门禁能 **机械地** 检查，
 *    本文件统一按「全部 async-signal-safe」的标准写。
 *
 * ## 处理器的动作序列
 * ------------------
 *   1. 取出信号编号 / si_code / 故障地址；
 *   2. 沿帧指针回溯出若干帧地址；
 *   3. 把绝对地址换算成「模块名 + 偏移」（跨 ASLR 稳定）；
 *   4. 渲染成场景文本，**原子写**到现场文件；
 *   5. 恢复默认处理并 **re-raise** —— 让系统照常产出 tombstone / ANR，
 *      客户除了我们的现场文件，还有系统原生的崩溃报告。
 *
 * 第 5 步很关键：**我们不代替系统崩溃，只是把现场抄一份**。
 * 把信号吞掉会让进程「死得不明不白」，那比不装处理器更糟。
 */
/* ⚠️ **必须先定 _POSIX_C_SOURCE**：本文件用 `-std=c99`（严格 ISO）编译，
 *    而 glibc 在严格 ISO 模式下会**藏起 POSIX 声明**（clock_gettime / CLOCK_REALTIME /
 *    syscall …）→ 于是报 "storage size of 'ts' isn't known" 与一串 implicit declaration。
 *    → 必须在**任何 include 之前**定义它。
 */
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
/*
 * ⚠️ **还需要 _GNU_SOURCE**（glibc）：`-std=c99` + 纯 POSIX 下，glibc 会把
 *    `syscall` / `sigaltstack` / `ucontext` 的 `gregs` 成员与 `REG_RIP` / `REG_RBP` 宏
 *    一起藏起来 → 报 implicit declaration 与「mcontext_t has no member named 'gregs'」。
 *    _GNU_SOURCE 会连带打开 _DEFAULT_SOURCE（那才是 syscall/sigaltstack 的声明处）。
 *    （macOS 上它无效，但那一层本来就只在 ubuntu 闭合。）
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE 1
#endif

#include "ro_crash_signal.h"

#include "ro_crash_io.h"
#include "ro_crash_modules.h"
#include "ro_crash_scene.h"

#include <signal.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#if defined(__aarch64__) || defined(__arm64__) || defined(__x86_64__)
#include <ucontext.h>
#endif

#if defined(__linux__) || defined(__ANDROID__)
#include <sys/syscall.h>
#endif

/* ------------------------------------------------------------------ 状态 */

/** 崩溃现场文件路径（安装时写死，之后只读）。 */
static char g_scene_path[512];

/** 消费后的改名目标（`<路径>.consumed`）。 */
static char g_consumed_path[560];

/** 当前 SDK（宿主在 init 某个 SDK 前设置）。 */
static volatile sig_atomic_t g_sdk_id = -1;

/** 是否已安装。 */
static volatile sig_atomic_t g_installed = 0;

/**
 * **重入保护**：处理器里再崩一次（回溯时读到野指针）时置位。
 * 置位后处理器不再写任何东西，直接退出 —— 否则会无限递归。
 */
static volatile sig_atomic_t g_in_handler = 0;

/** 模块表（安装时 / 刷新时快照，处理器里只读）。 */
static ro_crash_module_t g_modules[RO_CRASH_MAX_MODULES];
static size_t g_module_count = 0;

/** 备用信号栈：栈溢出时，处理器自己也得有地方跑。 */
static char g_alt_stack[64 * 1024];

/** 最近一次错误（普通上下文写，处理器不写）。 */
static char g_last_error[256];

/* ------------------------------------------------------------------ 工具 */

static void ro_set_error(const char *message) {
    size_t len;
    if (message == NULL) message = "";
    len = strlen(message);
    if (len >= sizeof(g_last_error)) len = sizeof(g_last_error) - 1;
    memcpy(g_last_error, message, len);
    g_last_error[len] = '\0';
}

const char *ro_crash_signal_last_error(void) {
    return g_last_error;
}

void ro_crash_signal_set_sdk_id(int sdk_id) {
    g_sdk_id = (sig_atomic_t)sdk_id;
}

/** 墙上时钟毫秒（`clock_gettime` 是 async-signal-safe 的）。 */
static uint64_t ro_now_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_REALTIME, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000u + (uint64_t)(ts.tv_nsec / 1000000L);
}

/** 当前线程号（非 Linux 平台返回 0）。 */
static int64_t ro_current_thread_id(void) {
#if defined(__linux__) || defined(__ANDROID__)
#ifdef __NR_gettid
    return (int64_t)syscall(__NR_gettid);
#else
    return 0;
#endif
#else
    return 0;
#endif
}

/* ------------------------------------------------------------------ 回溯 */

/**
 * 沿 **帧指针** 回溯。
 *
 * ## 为什么不用 `backtrace()` / `_Unwind_Backtrace`
 * -----------------------------------------------
 * glibc 的 `backtrace()` 第一次调用会 **dlopen libgcc** → 分配内存 → 加锁 →
 * **不是** async-signal-safe。在崩溃现场调用它 = 二次崩溃。
 *
 * 帧指针回溯只读内存，是纯算术 ✅。代价：编译时需要 `-fno-omit-frame-pointer`
 * （本库的 CMakeLists 已经加了；宿主自己的 .so 若也想要完整回溯，同样要加）。
 *
 * ## 为什么必须做「单调性检查」
 * --------------------------
 * 帧指针可能已经被踩坏（野指针、栈已释放）。沿着野指针读会再次触发 SIGSEGV。
 * 所以：帧指针必须 **严格递增**，且单次步进不超过 1 MiB；否则立刻停。
 * 万一还是踩到了野内存，靠 `g_in_handler` 重入保护兜底（见处理器）。
 */
static uint32_t ro_walk_frames(void *ucontext, uint64_t *out, uint32_t max) {
    uint32_t count = 0;

#if defined(__aarch64__) || defined(__arm64__)
    {
        ucontext_t *ctx = (ucontext_t *)ucontext;
        uint64_t pc = (uint64_t)ctx->uc_mcontext.pc;
        uint64_t fp = (uint64_t)ctx->uc_mcontext.regs[29];
        uint32_t guard = 0;

        if (pc != 0 && count < max) out[count++] = pc;
        while (fp != 0 && count < max && guard < 256) {
            const uint64_t *frame = (const uint64_t *)fp;
            uint64_t next_fp = frame[0];
            uint64_t ret = frame[1];
            guard++;
            if (ret == 0) break;
            out[count++] = ret;
            if (next_fp <= fp || (next_fp - fp) > (1024u * 1024u)) break;
            fp = next_fp;
        }
    }
#elif defined(__x86_64__)
    {
        ucontext_t *ctx = (ucontext_t *)ucontext;
        uint64_t pc = (uint64_t)ctx->uc_mcontext.gregs[REG_RIP];
        uint64_t bp = (uint64_t)ctx->uc_mcontext.gregs[REG_RBP];
        uint32_t guard = 0;

        if (pc != 0 && count < max) out[count++] = pc;
        while (bp != 0 && count < max && guard < 256) {
            const uint64_t *frame = (const uint64_t *)bp;
            uint64_t next_bp = frame[0];
            uint64_t ret = frame[1];
            guard++;
            if (ret == 0) break;
            out[count++] = ret;
            if (next_bp <= bp || (next_bp - bp) > (1024u * 1024u)) break;
            bp = next_bp;
        }
    }
#else
    (void)ucontext;
    (void)out;
    (void)max;
    /* 其他架构：只给故障地址，不给回溯。诚实降级，不猜。 */
#endif

    return count;
}

/* ------------------------------------------------------------------ 处理器 */

/**
 * **恢复默认处理并 re-raise**。
 *
 * 目的：让系统照常产出 tombstone / ANR / 系统级崩溃报告。
 * 我们只是「抄了一份现场」，**不代替** 系统崩溃。
 */
static void ro_reset_and_reraise(int signo) {
    struct sigaction sa;
    sigset_t unblock;

    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = SIG_DFL;
    sigemptyset(&sa.sa_mask);
    sigaction(signo, &sa, (struct sigaction *)0);

    /*
     * ⚠️ **必须先解除这个信号的屏蔽，再 raise()**：
     *    内核在调用处理器期间会**自动屏蔽**该信号（除非装处理器时给了 SA_NODEFER），
     *    所以此刻 raise(signo) 只会把它标成 **pending** 就返回 → 进程**不会死于信号**，
     *    反而落到下面的 _exit(70) → 父进程看到的是「退出码 70」而不是「死于 SIGSEGV」。
     *    （2026-12-26 CI 实测：子进程 status=17920 = 70<<8。）
     *    → 这条路径的**全部意义**就是让系统照常产出 tombstone / ANR；不解除屏蔽就达不到。
     */
    sigemptyset(&unblock);
    sigaddset(&unblock, signo);
    sigprocmask(SIG_UNBLOCK, &unblock, (sigset_t *)0);

    raise(signo);

    /* 走到这里说明默认处理没有终止进程（极少见）。
     * 直接退出，避免在崩溃状态里继续跑。 */
    _exit(70);
}

static void ro_crash_handler(int signo, siginfo_t *info, void *ucontext) {
    ro_crash_capture_t capture;
    char scene[RO_CRASH_SCENE_MAX];
    size_t scene_len = 0;

    /* 重入保护：处理器里又崩了 → 什么都不做，直接退出。
     * （否则会无限递归，最终栈溢出，连现场都留不下。） */
    if (g_in_handler) {
        _exit(71);
    }
    g_in_handler = 1;

    memset(&capture, 0, sizeof(capture));
    capture.signal_number = signo;
    capture.signal_code = (info != NULL) ? info->si_code : 0;
    capture.has_fault_address = 0;
    capture.fault_address = 0;

    if (info != NULL) {
        /* 只有「取指型」信号才有意义明确的故障地址。 */
        if (signo == SIGSEGV || signo == SIGBUS || signo == SIGFPE || signo == SIGILL) {
            capture.has_fault_address = 1;
            capture.fault_address = (uint64_t)(unsigned long)info->si_addr;
        }
    }
    capture.frame_count = ro_walk_frames(ucontext, capture.frame_addresses,
                                         (uint32_t)RO_CRASH_MAX_FRAMES);

    if (ro_crash_scene_render(&capture, g_modules, g_module_count, (int)g_sdk_id,
                               ro_now_ms(), (int32_t)getpid(), ro_current_thread_id(),
                               scene, sizeof(scene), &scene_len) == 0) {
        /* 写不成功也无所谓：下面的 re-raise 才是必须的。 */
        (void)ro_crash_io_write_atomic(g_scene_path, scene, scene_len);
    }

    ro_reset_and_reraise(signo);
}

/* ------------------------------------------------------------------ 公开接口 */

int ro_crash_signal_refresh_modules(void) {
    size_t count = 0;
    if (ro_crash_modules_snapshot(g_modules, RO_CRASH_MAX_MODULES, &count) != 0) {
        ro_set_error("模块快照失败");
        return RO_CRASH_SIGNAL_EFAIL;
    }
    g_module_count = count;
    return RO_CRASH_SIGNAL_OK;
}

int ro_crash_signal_install(const char *scene_path) {
    static const int signals[] = {SIGSEGV, SIGABRT, SIGBUS, SIGFPE, SIGILL};
    struct sigaction sa;
    stack_t alt;
    size_t i;
    size_t len;

    if (scene_path == NULL) return RO_CRASH_SIGNAL_EINVAL;
    len = strlen(scene_path);
    if (len == 0 || len >= sizeof(g_scene_path) - sizeof(RO_CRASH_SCENE_CONSUMED_SUFFIX)) {
        ro_set_error("崩溃现场文件路径为空或过长");
        return RO_CRASH_SIGNAL_EINVAL;
    }
    if (g_installed) {
        ro_set_error("已经安装过了");
        return RO_CRASH_SIGNAL_EINVAL;
    }

    memcpy(g_scene_path, scene_path, len);
    g_scene_path[len] = '\0';
    memcpy(g_consumed_path, scene_path, len);
    memcpy(g_consumed_path + len, RO_CRASH_SCENE_CONSUMED_SUFFIX,
           sizeof(RO_CRASH_SCENE_CONSUMED_SUFFIX));

    /* 备用栈：栈溢出时处理器自己也得有地方跑。 */
    memset(&alt, 0, sizeof(alt));
    alt.ss_sp = g_alt_stack;
    alt.ss_size = sizeof(g_alt_stack);
    alt.ss_flags = 0;
    if (sigaltstack(&alt, (stack_t *)0) != 0) {
        ro_set_error("sigaltstack 失败");
        return RO_CRASH_SIGNAL_EFAIL;
    }

    memset(&sa, 0, sizeof(sa));
    sa.sa_sigaction = ro_crash_handler;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = SA_SIGINFO | SA_ONSTACK;

    for (i = 0; i < sizeof(signals) / sizeof(signals[0]); i++) {
        if (sigaction(signals[i], &sa, (struct sigaction *)0) != 0) {
            ro_set_error("sigaction 失败");
            return RO_CRASH_SIGNAL_EFAIL;
        }
    }

    /* 模块快照必须在装好处理器 **之后** 再做？
     * 不 —— 顺序无所谓，但要在 install 返回前做完，
     * 因为下次崩溃时处理器要用这张表。 */
    if (ro_crash_signal_refresh_modules() != RO_CRASH_SIGNAL_OK) {
        return RO_CRASH_SIGNAL_EFAIL;
    }

    g_installed = 1;
    ro_set_error("");
    return RO_CRASH_SIGNAL_OK;
}

int ro_crash_signal_consume(ro_crash_record_t *out) {
    char scene[RO_CRASH_SCENE_MAX];
    char stack[RO_CRASH_STACK_MAX];
    size_t scene_len = 0;
    size_t stack_len = 0;
    int64_t value = 0;
    int rc;

    if (out == NULL) return RO_CRASH_SIGNAL_EINVAL;
    if (g_scene_path[0] == '\0') {
        ro_set_error("还没安装过，没有可消费的现场");
        return RO_CRASH_SIGNAL_EINVAL;
    }

    rc = ro_crash_io_read(g_scene_path, scene, sizeof(scene), &scene_len);
    if (rc == RO_CRASH_IO_ENOENT) {
        ro_set_error("");
        return RO_CRASH_SIGNAL_ENOENT;
    }
    if (rc != RO_CRASH_IO_OK) {
        ro_set_error("读崩溃现场失败");
        return RO_CRASH_SIGNAL_EFAIL;
    }

    if (ro_crash_scene_stack_section(scene, scene_len, stack, sizeof(stack), &stack_len) != 0) {
        /* 现场文件损坏（可能被截断）→ 仍然改名移走，避免下次启动再撞一次；
         * 但不返回栈（**绝不猜**）。 */
        (void)ro_crash_io_move(g_scene_path, g_consumed_path);
        ro_set_error("崩溃现场文件损坏（缺少栈区标记）");
        return RO_CRASH_SIGNAL_EFAIL;
    }

    /* 改名（不是删除）：原始回溯地址必须留在设备上供客户离线符号化。 */
    (void)ro_crash_io_move(g_scene_path, g_consumed_path);

    out->sdk_id = -1;
    if (ro_crash_scene_int_field(stack, stack_len, "sdk_id", &value) == 0) {
        out->sdk_id = (int)value;
    }
    out->signal_number = 0;
    if (ro_crash_scene_int_field(stack, stack_len, "signal", &value) == 0) {
        out->signal_number = (int)value;
    }

    memcpy(out->stack, stack, stack_len);
    out->stack[stack_len] = '\0';
    out->stack_len = stack_len;
    (void)ro_crash_digest(stack, stack_len, out->digest);

    memcpy(out->scene, scene, scene_len);
    out->scene[scene_len] = '\0';
    out->scene_len = scene_len;

    ro_set_error("");
    return RO_CRASH_SIGNAL_OK;
}
