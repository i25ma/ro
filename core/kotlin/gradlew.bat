@echo off
rem ===========================================================================
rem  RO 端上 Core（Kotlin）gradle 转发脚本（Windows）
rem
rem  本仓 **不提供 gradle wrapper**（wrapper jar 无法在离线环境可靠生成），
rem  因此这里用一个转发脚本代替：找到本机的 Gradle 并转发全部参数。
rem
rem  Gradle 查找顺序：
rem    1. %RO_GRADLE_HOME%
rem    2. %GRADLE_HOME%
rem    3. D:\workspace\learn\ai\.toolchain\gradle-8.14.3（本机默认位置）
rem    4. PATH 上的 `gradle`          <-- **CI 走这一条**
rem
rem  第 4 条是 CI 能不能跑起来的前提：GitHub 的 runner 上没有
rem  RO_GRADLE_HOME / GRADLE_HOME，而本仓**不提供 wrapper** ——
rem  于是没有这条回退，gradlew.bat 在 CI 上必然报「找不到 Gradle」。
rem  适配器层的转发脚本早就补上了这一条（adapters\gradlew.cmd），这里跟上。
rem
rem  Gradle **版本**必须与 `adapters\gradle-version.txt` 一致 —— 那是仓内唯一真源
rem  （CI 从它读版本号再装 Gradle）。端上 Core 与适配器层必须用同一个 Gradle：
rem  两者通过 composite build 共用同一套适配器构建，版本漂了 -> 产物行为可能悄悄变。
rem
rem  用法：
rem    gradlew.bat --offline test
rem    gradlew.bat --quiet --console=plain goldenRun --args="--vectors <VECTORS> --out <OUT>"
rem ===========================================================================
setlocal

set "RO_SCRIPT_DIR=%~dp0"
set "RO_DEFAULT_GRADLE=D:\workspace\learn\ai\.toolchain\gradle-8.14.3"
set "RO_DEFAULT_JAVA=D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1"
set "RO_VERSION_FILE=%RO_SCRIPT_DIR%..\..\adapters\gradle-version.txt"

rem ---- Gradle ----
set "RO_GRADLE_BIN="
if defined RO_GRADLE_HOME if exist "%RO_GRADLE_HOME%\bin\gradle.bat" set "RO_GRADLE_BIN=%RO_GRADLE_HOME%\bin\gradle.bat"
if not defined RO_GRADLE_BIN if defined GRADLE_HOME if exist "%GRADLE_HOME%\bin\gradle.bat" set "RO_GRADLE_BIN=%GRADLE_HOME%\bin\gradle.bat"
if not defined RO_GRADLE_BIN if exist "%RO_DEFAULT_GRADLE%\bin\gradle.bat" set "RO_GRADLE_BIN=%RO_DEFAULT_GRADLE%\bin\gradle.bat"
rem PATH 回退 —— CI 上没有 RO_GRADLE_HOME / GRADLE_HOME，但 runner 上有 gradle。
if not defined RO_GRADLE_BIN for /f "delims=" %%G in ('where gradle.bat 2^>nul') do if not defined RO_GRADLE_BIN set "RO_GRADLE_BIN=%%G"
if not defined RO_GRADLE_BIN for /f "delims=" %%G in ('where gradle 2^>nul') do if not defined RO_GRADLE_BIN set "RO_GRADLE_BIN=%%G"

if not defined RO_GRADLE_BIN (
    echo [RO-GRADLE-MISSING] no usable Gradle - check RO_GRADLE_HOME / GRADLE_HOME / default path / PATH
    echo [ERROR] 找不到 Gradle。
    echo.
    echo   请设置 RO_GRADLE_HOME 指向 Gradle 安装目录，例如：
    echo     set RO_GRADLE_HOME=D:\workspace\learn\ai\.toolchain\gradle-8.14.3
    echo   或把 gradle 装进 PATH。
    echo   期望的默认位置: "%RO_DEFAULT_GRADLE%"
    exit /b 1
)

rem ---- 版本必须与唯一真源一致 ----
set "RO_WANT_VERSION="
if exist "%RO_VERSION_FILE%" for /f "usebackq tokens=1" %%V in ("%RO_VERSION_FILE%") do set "RO_WANT_VERSION=%%V"
set "RO_HAVE_VERSION="
set "RO_VER_FILE=%TEMP%\ro-gradle-version-%RANDOM%.txt"
rem 必须用 **call**：cmd 不带 call 调用另一个 .bat 时本代的控制权会永久转移。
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

rem ---- JDK ----
if "%JAVA_HOME%"=="" if exist "%RO_DEFAULT_JAVA%\bin\java.exe" set "JAVA_HOME=%RO_DEFAULT_JAVA%"

call "%RO_GRADLE_BIN%" %*
exit /b %ERRORLEVEL%
