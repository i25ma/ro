@echo off
rem ===========================================================================
rem  RO 端上 Core（Kotlin）gradle 转发脚本（Windows）
rem
rem  本仓 **不提供 gradle wrapper**（wrapper jar 无法在离线环境可靠生成），
rem  因此这里用一个转发脚本代替：找到本机的 Gradle 8.14.3 并转发全部参数。
rem
rem  查找顺序：
rem    1. %RO_GRADLE_HOME%
rem    2. %GRADLE_HOME%
rem    3. D:\workspace\learn\ai\.toolchain\gradle-8.14.3（默认位置）
rem
rem  用法：
rem    gradlew.bat --offline test
rem    gradlew.bat --quiet --console=plain goldenRun --args="--vectors <VECTORS> --out <OUT>"
rem ===========================================================================
setlocal

set "RO_DEFAULT_GRADLE=D:\workspace\learn\ai\.toolchain\gradle-8.14.3"
set "RO_DEFAULT_JAVA=D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1"

set "RO_GRADLE_DIST=%RO_GRADLE_HOME%"
if "%RO_GRADLE_DIST%"=="" set "RO_GRADLE_DIST=%GRADLE_HOME%"
if "%RO_GRADLE_DIST%"=="" set "RO_GRADLE_DIST=%RO_DEFAULT_GRADLE%"

if not exist "%RO_GRADLE_DIST%\bin\gradle.bat" (
    echo [ERROR] 找不到本地 Gradle 8.14.3: "%RO_GRADLE_DIST%" 1>&2
    echo. 1>&2
    echo   请设置 RO_GRADLE_HOME 指向 Gradle 安装目录，例如： 1>&2
    echo     set RO_GRADLE_HOME=D:\workspace\learn\ai\.toolchain\gradle-8.14.3 1>&2
    echo   期望的默认位置: "%RO_DEFAULT_GRADLE%" 1>&2
    exit /b 1
)

if "%JAVA_HOME%"=="" if exist "%RO_DEFAULT_JAVA%\bin\java.exe" set "JAVA_HOME=%RO_DEFAULT_JAVA%"

call "%RO_GRADLE_DIST%\bin\gradle.bat" %*
exit /b %ERRORLEVEL%
