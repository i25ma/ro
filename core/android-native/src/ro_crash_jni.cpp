/*
 * RO · native 崩溃处理的 JNI 桥。
 *
 * 把 `com.ro.core.crash.RoCrashNative` 的 native 方法接到 C 实现上。
 *
 * ## 符号名的约定
 * --------------
 * JNI 的符号名是 **机械推导** 的：
 * `Java_` + 包名（`.` → `_`）+ `_` + 类名 + `_` + 方法名。
 * 少写一个下划线，链接期才发现；把 `int` 写成 `long`，**链接期完全发现不了**，
 * 真机上读到的是错位的参数。
 *
 * 因此 `scripts/check-crash-native.sh` 会对账：
 * **Java 侧的 native 声明 ↔ 本文件的导出符号 ↔ 两边的参数签名**。
 *
 * ## ⚠️ 字符串编码
 * ---------------
 * JNI 的 `GetStringUTFChars` / `NewStringUTF` 用的是 **modified UTF-8**
 * （NUL 用两字节表示），与标准 UTF-8 在 ASCII 区间 **完全一致**。
 * 本文件只传 ASCII：
 *   · 文件路径 —— 实践上是 ASCII；
 *   · 崩溃现场 —— 渲染器保证 **纯 ASCII**（非 ASCII 字节被替换成 '_'）。
 * 所以「C 侧算的摘要」与「Kotlin 侧算的摘要」逐字节相同。
 */
#include <jni.h>

#include "ro_crash_scene.h"
#include "ro_crash_signal.h"

#include <string.h>

/** native 库版本号（宿主可用来确认装的是哪一版）。 */
#define RO_CRASH_NATIVE_VERSION "1.0.0"

/** RoCrashRecord 的构造器描述符（与 Java 侧必须逐字一致）。 */
#define RO_CRASH_RECORD_CTOR "(IILjava/lang/String;Ljava/lang/String;Ljava/lang/String;)V"

extern "C" {

JNIEXPORT jint JNICALL
Java_com_ro_core_crash_RoCrashNative_install(JNIEnv *env, jclass clazz, jstring scene_path) {
    const char *path;
    jint result;

    (void)clazz;
    if (scene_path == NULL) return (jint)RO_CRASH_SIGNAL_EINVAL;

    path = env->GetStringUTFChars(scene_path, NULL);
    if (path == NULL) return (jint)RO_CRASH_SIGNAL_EINVAL;
    result = (jint)ro_crash_signal_install(path);
    env->ReleaseStringUTFChars(scene_path, path);
    return result;
}

JNIEXPORT jint JNICALL
Java_com_ro_core_crash_RoCrashNative_refreshModules(JNIEnv *env, jclass clazz) {
    (void)env;
    (void)clazz;
    return (jint)ro_crash_signal_refresh_modules();
}

JNIEXPORT void JNICALL
Java_com_ro_core_crash_RoCrashNative_setCurrentSdkId(JNIEnv *env, jclass clazz, jint sdk_id) {
    (void)env;
    (void)clazz;
    ro_crash_signal_set_sdk_id((int)sdk_id);
}

JNIEXPORT jobject JNICALL
Java_com_ro_core_crash_RoCrashNative_consumeScene(JNIEnv *env, jclass clazz) {
    ro_crash_record_t record;
    jclass record_class;
    jmethodID constructor;
    jstring stack_string;
    jstring digest_string;
    jstring scene_string;
    jobject result;

    (void)clazz;
    if (ro_crash_signal_consume(&record) != RO_CRASH_SIGNAL_OK) {
        /* 没有现场（ENOENT）或现场损坏 → 返回 null，宿主据此「这次没有崩溃」。 */
        return NULL;
    }

    record_class = env->FindClass("com/ro/core/crash/RoCrashRecord");
    if (record_class == NULL) return NULL;
    constructor = env->GetMethodID(record_class, "<init>", RO_CRASH_RECORD_CTOR);
    if (constructor == NULL) return NULL;

    stack_string = env->NewStringUTF(record.stack);
    digest_string = env->NewStringUTF(record.digest);
    scene_string = env->NewStringUTF(record.scene);
    if (stack_string == NULL || digest_string == NULL || scene_string == NULL) {
        return NULL;
    }

    result = env->NewObject(record_class, constructor,
                            (jint)record.signal_number,
                            (jint)record.sdk_id,
                            stack_string,
                            digest_string,
                            scene_string);
    return result;
}

JNIEXPORT jstring JNICALL
Java_com_ro_core_crash_RoCrashNative_lastError(JNIEnv *env, jclass clazz) {
    (void)clazz;
    return env->NewStringUTF(ro_crash_signal_last_error());
}

JNIEXPORT jstring JNICALL
Java_com_ro_core_crash_RoCrashNative_version(JNIEnv *env, jclass clazz) {
    (void)clazz;
    return env->NewStringUTF(RO_CRASH_NATIVE_VERSION);
}

}  /* extern "C" */
