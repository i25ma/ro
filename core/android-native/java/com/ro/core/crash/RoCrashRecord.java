package com.ro.core.crash;

/**
 * **一次 native 崩溃的记录**（由 native 层读出，交给宿主）。
 *
 * ## 字段的隐私口径
 * ----------------
 * | 字段 | 内容 | 能不能进遥测 |
 * |---|---|---|
 * | {@link #signalNumber} | 信号编号（如 SIGSEGV=11） | 能（经 `fault_domain` 表达） |
 * | {@link #sdkId} | 崩溃的 SDK 编号 | 能（`sdk_id`） |
 * | {@link #stack} | **稳定栈区**（模块名 + 偏移，**不含绝对地址**） | **只能取摘要** |
 * | {@link #digest} | {@link #stack} 的 SHA-256 小写十六进制 | 能（`stack_digest`） |
 * | {@link #scene} | **完整现场文件**（含原始回溯、模块全路径） | **绝对不能** |
 *
 * {@link #scene} 留在设备本机，供客户用 **自己版本的符号表离线符号化**；
 * 它 **绝不进入遥测上报、绝不上传**（遥测规范 §7.2）。
 */
public final class RoCrashRecord {

    /** 信号编号（SIGSEGV=11 / SIGABRT=6 / SIGBUS=7 / SIGFPE=8 / SIGILL=4）。 */
    public final int signalNumber;

    /** 崩溃的 SDK 编号；`-1` = 未知。 */
    public final int sdkId;

    /**
     * **稳定栈区**——被摘要的输入。
     *
     * 它只含「模块名 + 相对偏移」，**不含绝对地址**，
     * 因此 **跨 ASLR 稳定**：同一个崩溃每次的摘要都一样。
     */
    public final String stack;

    /** {@link #stack} 的 SHA-256（小写十六进制，64 个字符）。 */
    public final String digest;

    /**
     * **完整现场文件**的内容（含原始回溯地址与模块全路径）。
     *
     * ⚠️ **绝不进遥测、绝不上传**。它只应该被宿主写进
     * 「客户自己的崩溃归档目录」，由客户决定什么时候、怎么交给自己的分析流程。
     */
    public final String scene;

    /**
     * @param signalNumber 信号编号。
     * @param sdkId 崩溃的 SDK（`-1` = 未知）。
     * @param stack 稳定栈区。
     * @param digest 稳定栈区的 SHA-256。
     * @param scene 完整现场文件内容。
     */
    public RoCrashRecord(
            int signalNumber,
            int sdkId,
            String stack,
            String digest,
            String scene) {
        this.signalNumber = signalNumber;
        this.sdkId = sdkId;
        this.stack = stack;
        this.digest = digest;
        this.scene = scene;
    }

    @Override
    public String toString() {
        return "RoCrashRecord(signal=" + signalNumber
                + ", sdkId=" + sdkId
                + ", digest=" + digest
                + ", stackBytes=" + (stack == null ? 0 : stack.length())
                + ")";
    }
}
