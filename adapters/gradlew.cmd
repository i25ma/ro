@echo off
rem ===========================================================================
rem  RO 适配器层 gradle 转发脚本（Windows）
rem
rem  本仓**不提供** gradle wrapper（wrapper jar 无法在离线环境可靠生成）。
rem  本脚本把参数转发给本机已安装的 Gradle。
rem
rem  查找顺序：
rem    1. %RO_GRADLE_HOME%
rem    2. %GRADLE_HOME%
rem    3. D:\workspace\learn\ai\.toolchain\gradle-8.14.3 （本机默认位置）
rem    4. PATH 上的 `gradle.bat`     <- **CI 走这一条**
rem
rem  Gradle **版本**必须与 `adapters\gradle-version.txt` 一致。
rem  那个文件是**唯一真源**；版本漂了 -> Kotlin 插件能否解析、产物行为都可能悄悄变。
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

set "RO_SCRIPT_DIR=%~dp0"
set "RO_DEFAULT_GRADLE=D:\workspace\learn\ai\.toolchain\gradle-8.14.3"
set "RO_DEFAULT_JAVA=D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1"
set "RO_VERSION_FILE=%RO_SCRIPT_DIR%gradle-version.txt"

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

rem ---- Gradle ----
set "RO_GRADLE_BIN="
if defined RO_GRADLE_HOME if exist "%RO_GRADLE_HOME%\bin\gradle.bat" set "RO_GRADLE_BIN=%RO_GRADLE_HOME%\bin\gradle.bat"
if not defined RO_GRADLE_BIN if defined GRADLE_HOME if exist "%GRADLE_HOME%\bin\gradle.bat" set "RO_GRADLE_BIN=%GRADLE_HOME%\bin\gradle.bat"
if not defined RO_GRADLE_BIN if exist "%RO_DEFAULT_GRADLE%\bin\gradle.bat" set "RO_GRADLE_BIN=%RO_DEFAULT_GRADLE%\bin\gradle.bat"
rem PATH 回退 —— CI 上没有 RO_GRADLE_HOME / GRADLE_HOME，但 runner 上有 gradle。
for /f "delims=" %%G in ('where gradle.bat 2^>nul') do if not defined RO_GRADLE_BIN set "RO_GRADLE_BIN=%%G"

if not defined RO_GRADLE_BIN (
    echo [RO-GRADLE-MISSING] no usable Gradle - check RO_GRADLE_HOME / GRADLE_HOME / default path / PATH
    echo [ERROR] 找不到 Gradle。
    echo.
    echo   请设置 RO_GRADLE_HOME 指向 Gradle 安装目录，例如：
    echo     set RO_GRADLE_HOME=D:\workspace\learn\ai\.toolchain\gradle-8.14.3
    echo.
    echo   或把 gradle 装进 PATH。
    exit /b 1
)

rem ---- 版本必须与唯一真源一致 ----
set "RO_WANT_VERSION="
if exist "%RO_VERSION_FILE%" for /f "usebackq tokens=1" %%V in ("%RO_VERSION_FILE%") do set "RO_WANT_VERSION=%%V"
set "RO_HAVE_VERSION="
set "RO_VER_FILE=%TEMP%\ro-gradle-version-%RANDOM%.txt"
rem — 必须用 **call**：cmd 不带 call 调用另一个 .bat 时本代的控制权会永久转移。
call "%RO_GRADLE_BIN%" --version > "%RO_VER_FILE%" 2>nul
for /f "tokens=2" %%V in ('findstr /r /c:"^Gradle " "%RO_VER_FILE%"') do set "RO_HAVE_VERSION=%%V"
del /q "%RO_VER_FILE%" 2>nul

if defined RO_WANT_VERSION if defined RO_HAVE_VERSION if not "%RO_WANT_VERSION%"=="%RO_HAVE_VERSION%" (
    echo [ERROR] Gradle 版本不符。
    echo        期望 %RO_WANT_VERSION% - 唯一真源 adapters\gradle-version.txt
    echo        实际 %RO_HAVE_VERSION% - %RO_GRADLE_BIN%
    echo   请把 RO_GRADLE_HOME 指向 %RO_WANT_VERSION% 的安装目录。
    exit /b 1
)

call "%RO_GRADLE_BIN%" %*
exit /b %ERRORLEVEL%
