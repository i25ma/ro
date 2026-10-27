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
# 本机（Windows / 无 NDK）**无法**构建本文件 ——
#   POSIX 那一层由 CI 的 ubuntu runner 用 gcc 编译验证（scripts/check-crash-native.sh）。
#   可在开发机上真跑的是「纯 C 核心」那一层（ro_crash_scene.c / ro_crash_io.c），
#   它的单测用 MSVC 就能跑。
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
target_compile_definitions(ro_crash PRIVATE
    JNIEXPORT=__attribute__((visibility("default")))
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
