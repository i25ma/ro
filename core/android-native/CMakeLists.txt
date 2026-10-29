# =============================================================================
# RO · native 崩溃处理库（Android NDK 构建）
#
# 产出：`libro_crash.so`
#
# 用法（宿主 App 的 build.gradle.kts）
# ---------------------------------
#   android {
#       defaultConfig {
#           externalNativeBuild {
#               cmake {
#                   arguments += listOf("-DANDROID_STL=none")
#                   cFlags += listOf("-fno-omit-frame-pointer")
#               }
#           }
#       }
#       externalNativeBuild {
#           cmake {
#               path = file("src/main/cpp/CMakeLists.txt")
#               version = "3.18.1"
#           }
#       }
#   }
#
# ⚠️ `-fno-omit-frame-pointer` **不是可选项**：
#    崩溃回溯靠帧指针走链（见 src/ro_crash_signal.c 的 ro_walk_frames）。
#    缺了它，编译期就会把帧指针优化掉 → 回溯只剩崩溃点那一帧。
#
# ⚠️ `-DANDROID_STL=none` **不是可选项**：
#    本库是纯 C + 极薄的 JNI 壳，不链接 STL（C++ 部分只用了 JNI 头文件）。
#    带上 STL 会平白多出几百 KB 包体。
#
# 本文件**现在可以在本机构建了**（NDK r26 + CMake 3.22 + Ninja）：
#   export RO_ANDROID_NDK=<android-sdk>/ndk/26.3.11579264
#   export RO_ANDROID_CMAKE=<android-sdk>/cmake/3.22.1/bin/cmake
#   bash scripts/check-crash-native.sh
# 门禁里那一层会真编出 `libro_crash.so`（aarch64）并核对 JNI 导出符号。
#
# ⚠️ **为什么这一步来得这么晚**：本文件此前**从没被任何 CMake 跑过**，
# 于是它上面一个**编不过的函数式宏**（`target_compile_definitions` 里传
# `JNIEXPORT=__attribute__((visibility("default")))`，CMake 会把它拆成
# `-D) -DJNIEXPORT=__attribute__ -Ddefault -Dvisibility`）一直没人看见。
# 现在这一层进了门禁（`RO_ANDROID_NDK` 没给时显式 SKIP + 点名），
# CI 的 ubuntu 格也会装 NDK —— **这类错误不会再有藏身之处**。
# =============================================================================
cmake_minimum_required(VERSION 3.18)
project(ro_crash C CXX)

set(CMAKE_C_STANDARD 99)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(ro_crash SHARED
    src/ro_crash_scene.c
    src/ro_crash_io.c
    src/ro_crash_signal.c
    src/ro_crash_modules.c
    src/ro_crash_jni.cpp
)

target_include_directories(ro_crash
    PUBLIC  ${CMAKE_CURRENT_SOURCE_DIR}/include
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)

# 帧指针：崩溃回溯靠它（见文件头的说明）。
target_compile_options(ro_crash PRIVATE
    -Wall
    -Wextra
    -Werror
    -fno-omit-frame-pointer
    -fvisibility=hidden
)

# 只导出 JNI 需要的符号。
#
# ⚠️ **这里曾经写过一个 `JNIEXPORT=__attribute__((visibility("default")))` 的
#   `target_compile_definitions` —— 那是错的，CMake 不支持函数式宏走命令行**：
#   它会把定义拆成 `-D) -DJNIEXPORT=__attribute__ -Ddefault -Dvisibility`，
#   编译器随后报 `macro name must be an identifier`（`#define ) 1`）。
#   CMake 自己也会警告「Function-style preprocessor definitions may not be
#   passed on the compiler command line」。
#
#   **不需要它**：`jni.h`（Android NDK 自带）已经把 `JNIEXPORT` 定义成
#   `__attribute__ ((visibility ("default")))`，正是这里想要的效果。
#   隐藏可见性由上面的 `-fvisibility=hidden` 统一管，导出由 `JNIEXPORT` 管。
target_compile_definitions(ro_crash PRIVATE
    RO_CRASH_BUILDING_SHARED=1
)

find_library(ro-log-lib log)
if(ro-log-lib)
    target_link_libraries(ro_crash ${ro-log-lib})
endif()

find_library(ro-dl-lib dl)
if(ro-dl-lib)
    target_link_libraries(ro_crash ${ro-dl-lib})
endif()

# -----------------------------------------------------------------------------
# 单测（只在开发机上跑；Android 上没有可执行文件）
# -----------------------------------------------------------------------------
option(RO_CRASH_BUILD_TESTS "编译崩溃处理器的本地单测" OFF)
if(RO_CRASH_BUILD_TESTS)
    enable_testing()
    add_executable(ro_crash_scene_test tests/ro_crash_scene_test.c)
    target_include_directories(ro_crash_scene_test PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    target_link_libraries(ro_crash_scene_test PRIVATE ro_crash)
    add_test(NAME ro_crash_scene_test COMMAND ro_crash_scene_test)
endif()
