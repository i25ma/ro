@echo off
rem ===========================================================================
rem  RO 适配器层 gradle 转发脚本（Windows）
rem
rem  本仓**不提供** gradle wrapper（wrapper jar 无法在离线环境可靠生成）。
rem  本脚本把参数转发给本机已安装的 Gradle 8.14.3。
rem
rem  查找顺序：
rem    1. %RO_GRADLE_HOME%
rem    2. %GRADLE_HOME%
rem    3. D:\workspace\learn\ai\.toolchain\gradle-8.14.3 （本机默认位置）
rem
rem  JDK 选择顺序（RO 适配器层要求 JDK 17+）：
rem    1. %RO_JAVA_HOME%
rem    2. D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1 （本机默认位置）
rem    3. %JAVA_HOME%
rem
rem  用法：
rem    gradlew.cmd :adapters:ro-adapter-appsflyer-android:roTest
rem ===========================================================================
setlocal

set "RO_DEFAULT_GRADLE=D:\workspace\learn\ai\.toolchain\gradle-8.14.3"
set "RO_DEFAULT_JAVA=D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1"

rem ---- Gradle ----
set "RO_GRADLE_DIST="
if defined RO_GRADLE_HOME set "RO_GRADLE_DIST=%RO_GRADLE_HOME%"
if not defined RO_GRADLE_DIST if defined GRADLE_HOME set "RO_GRADLE_DIST=%GRADLE_HOME%"
if not defined RO_GRADLE_DIST set "RO_GRADLE_DIST=%RO_DEFAULT_GRADLE%"

if not exist "%RO_GRADLE_DIST%\bin\gradle.bat" (
    echo [ERROR] 找不到本地 Gradle： "%RO_GRADLE_DIST%"
    echo.
    echo   请设置 RO_GRADLE_HOME 指向 Gradle 8.14.3 安装目录，例如：
    echo     set RO_GRADLE_HOME=D:\workspace\learn\ai\.toolchain\gradle-8.14.3
    echo.
    echo   或直接调用 gradle.bat（本仓不携带 wrapper jar）：
    echo     "D:\workspace\learn\ai\.toolchain\gradle-8.14.3\bin\gradle.bat" ^<task^>
    exit /b 1
)

rem ---- JDK（必须 17+，否则编译产物无法加载）----
set "RO_JAVA_DIST="
if defined RO_JAVA_HOME set "RO_JAVA_DIST=%RO_JAVA_HOME%"
if not defined RO_JAVA_DIST set "RO_JAVA_DIST=%RO_DEFAULT_JAVA%"
if not exist "%RO_JAVA_DIST%\bin\java.exe" set "RO_JAVA_DIST=%JAVA_HOME%"

if exist "%RO_JAVA_DIST%\bin\java.exe" (
    set "JAVA_HOME=%RO_JAVA_DIST%"
) else (
    echo [WARN] 找不到本地 JDK 17，将使用 PATH 上的 java。
    echo        若构建报「class file version」错误，请设置：
    echo          set RO_JAVA_HOME=D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1
)

call "%RO_GRADLE_DIST%\bin\gradle.bat" %*
exit /b %ERRORLEVEL%
