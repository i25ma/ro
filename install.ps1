# =============================================================================
# ro-cli 在线安装器 —— Windows 原生入口（PowerShell 5.1+）
#
# 用法（一步式）：
#     irm https://raw.githubusercontent.com/ro-runtime/ro/<tag>/install.ps1 | iex
#
# 用法（推荐：先下载、看清再执行）：
#     irm https://raw.githubusercontent.com/ro-runtime/ro/<tag>/install.ps1 -OutFile install.ps1
#     notepad install.ps1
#     .\install.ps1
#
# 用法（带参数）：
#     .\install.ps1 -Version v0.1.0
#     .\install.ps1 -BinDir "$HOME\.local\bin"
#     .\install.ps1 -Check
#
# ## 它与 install.sh 的关系
# ----------------------
# 两份入口共用**同一张平台表**、同一套下载地址规则、同一个校验与安装流程；
# 差别只在「用哪种 shell 执行」。
#
# 安装目录**刻意取同一个**：$HOME\.local\bin —— 在 Git Bash 里这也是 ~/.local/bin。
# 于是同一个用户从 PowerShell 装、从 Git Bash 用，两边看到的是同一个 ro-cli。
#
# ## 设计约束（每一条都有门禁守着）
# ----------------------------------
#   · **不依赖外部解析器**；平台表内嵌，与 release-targets.json 双向比对锁死。
#   · **不读 stdin**：全程无交互，`irm | iex` 不会卡住。
#   · **不自动提权**：默认装到用户目录，不需要管理员权限。
#   · **sha256 校验是硬失败**：SHA256SUMS 拿不到、或清单里查不到这个归档，都直接失败。
#   · **原子安装**：先写 .new 再 Move-Item -Force。
#   · **幂等**：已装且版本一致就跳过（-Force 可强制重装）。
#   · **归档格式与其它平台一致（.tar.gz）**：所以解压需要 Windows 自带的 tar.exe
#     （Windows 10 1803+ / Windows 11 自带）。没有它会明确报错，**不静默换成 zip** ——
#     那正是「按平台分叉处理逻辑」的老毛病。
#
# ## 退出码
# ----------
#   0 = 成功（或 -Check 正常退出） · 1 = 失败
# =============================================================================

# ---- 部署事实 —— 与 release-targets.json 的 install 段同源 -------------------
# scripts/check-install-script.sh 会逐项双向核对。
$Repo = 'ro-runtime/ro'
$BaseUrl = 'https://github.com'
$ShasumsFile = 'SHA256SUMS'
$BinaryName = 'ro-cli'
$DefaultBinDir = Join-Path $HOME '.local\bin'
$CosignCertIdentity = 'https://github.com/ro-runtime/ro/.github/workflows/release.yml@refs/tags/*'
$CosignCertOidcIssuer = 'https://token.actions.githubusercontent.com'

$PlatformTableText = @'
# >>> PLATFORM_TABLE BEGIN
# 平台表：<platform-key>|<target-triple>|<archive-file>|<binary-inside-archive>
# 键的集合必须与 release-targets.json 的 platform_map 双向相等。
linux-x86_64|x86_64-unknown-linux-gnu|ro-cli-linux-x64.tar.gz|ro-cli
macos-x86_64|x86_64-apple-darwin|ro-cli-macos-x64.tar.gz|ro-cli
macos-aarch64|aarch64-apple-darwin|ro-cli-macos-arm64.tar.gz|ro-cli
windows-x86_64|x86_64-pc-windows-msvc|ro-cli-windows-x64.tar.gz|ro-cli.exe
# <<< PLATFORM_TABLE END
'@

# ---- 输出helpers（必须在参数解析之前定义：解析里也会用到 Die）--------------
function Say { param([string]$m) if (-not $Quiet) { Write-Host $m } }
function Ok  { param([string]$m) if (-not $Quiet) { Write-Host ("ok: " + $m) -ForegroundColor Green } }
function Die { param([string]$m) Write-Host ("error: " + $m) -ForegroundColor Red; exit 1 }

function Show-Usage {
    Write-Host @"
用法: install.ps1 [选项]

安装或升级 ro-cli（默认装到 $DefaultBinDir\$BinaryName.exe）

选项:
  --version TAG          安装指定版本（默认取最新 Release）
  --bin-dir DIR          安装目录（默认 $DefaultBinDir）
  --repo OWNER/NAME      托管 Release 的仓库（默认 $Repo）
  --base-url URL         下载源根（默认 $BaseUrl，用于内网镜像）
  --require-signature    额外用 cosign 验签（需要 cosign 在 PATH 上）
  --check                只打印将要安装的版本与地址，不安装
  --force                即使版本相同也重装
  --quiet                静默模式
  -h, --help             显示本帮助

环境变量:
  RO_INSTALL_REPO        同 --repo
  RO_INSTALL_BASE_URL    同 --base-url
  RO_INSTALL_BIN_DIR     同 --bin-dir
  RO_INSTALL_VERSION     同 --version
"@
}

# ---- 参数解析（手工解析，让 `irm | iex` 与 `.\install.ps1 --xxx` 都能用）----
$Version = ''
$BinDir = ''
$CheckOnly = $false
$Force = $false
$Quiet = $false
$RequireSignature = $false

$i = 0
while ($i -lt $args.Count) {
    $arg = [string]$args[$i]
    if ($arg.StartsWith('--version=')) {
        $Version = $arg.Substring('--version='.Length)
    } elseif ($arg -eq '--version') {
        $i++; if ($i -ge $args.Count) { Die '--version 需要参数' }; $Version = [string]$args[$i]
    } elseif ($arg.StartsWith('--bin-dir=')) {
        $BinDir = $arg.Substring('--bin-dir='.Length)
    } elseif ($arg -eq '--bin-dir') {
        $i++; if ($i -ge $args.Count) { Die '--bin-dir 需要参数' }; $BinDir = [string]$args[$i]
    } elseif ($arg.StartsWith('--repo=')) {
        $Repo = $arg.Substring('--repo='.Length)
    } elseif ($arg -eq '--repo') {
        $i++; if ($i -ge $args.Count) { Die '--repo 需要参数' }; $Repo = [string]$args[$i]
    } elseif ($arg.StartsWith('--base-url=')) {
        $BaseUrl = $arg.Substring('--base-url='.Length)
    } elseif ($arg -eq '--base-url') {
        $i++; if ($i -ge $args.Count) { Die '--base-url 需要参数' }; $BaseUrl = [string]$args[$i]
    } elseif ($arg -eq '--check') {
        $CheckOnly = $true
    } elseif ($arg -eq '--force') {
        $Force = $true
    } elseif ($arg -eq '--quiet') {
        $Quiet = $true
    } elseif ($arg -eq '--require-signature') {
        $RequireSignature = $true
    } elseif ($arg -eq '-h' -or $arg -eq '--help') {
        Show-Usage; exit 0
    } else {
        Die "install.ps1: 未知选项: $arg"
    }
    $i++
}

# 环境变量覆盖默认值（命令行优先）
if ([string]::IsNullOrEmpty($Repo))   { $Repo = if ($env:RO_INSTALL_REPO) { $env:RO_INSTALL_REPO } else { $Repo } }
if ([string]::IsNullOrEmpty($BaseUrl)) { $BaseUrl = if ($env:RO_INSTALL_BASE_URL) { $env:RO_INSTALL_BASE_URL } else { $BaseUrl } }
if ([string]::IsNullOrEmpty($BinDir))  { $BinDir = if ($env:RO_INSTALL_BIN_DIR) { $env:RO_INSTALL_BIN_DIR } else { $DefaultBinDir } }
if ([string]::IsNullOrEmpty($Version)) { $Version = if ($env:RO_INSTALL_VERSION) { $env:RO_INSTALL_VERSION } else { '' } }

# ---- 平台判定 ---------------------------------------------------------------
# Windows 原生入口只服务 Windows；arch 仍要分 x64 / arm64。
#
# ## 测试钩子（**故意不出现在 --help 里**）
# ---------------------------------------------------------
#   RO_INSTALL_PRINT_PLATFORM=1
#       只打印平台判定结果就退出。抄 rustup 的 `RUSTUP_INIT_SH_PRINT=arch` ——
#       它让「平台判定」这个**行为**可被观测，而不是只能靠人读代码。
#
#   RO_INSTALL_FORCE_PLATFORM=<key>
#       强制使用某个平台键。仅供本仓的 e2e 测试使用：它让
#       「下载 → 校验 → 解压 → 安装」这条链在**任何**宿主平台上
#       都能跑同一条路径。
#
# 两个钩子都**不改变校验强度**，也不跳过任何校验 —— 它们只影响「选哪个包」。
if ($env:RO_INSTALL_FORCE_PLATFORM) {
    $platformKey = $env:RO_INSTALL_FORCE_PLATFORM
} else {
    if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { $archKey = 'aarch64' } else { $archKey = 'x86_64' }
    $platformKey = "windows-$archKey"
}

$table = @{}
foreach ($line in ($PlatformTableText -split "`n")) {
    $t = $line.Trim()
    if ($t -eq '' -or $t.StartsWith('#')) { continue }
    $parts = $t -split '\|'
    if ($parts.Count -ge 4) { $table[$parts[0]] = @{ Target = $parts[1]; Archive = $parts[2]; Binary = $parts[3] } }
}

if (-not $table.ContainsKey($platformKey)) {
    Die ("本平台 (" + $platformKey + ") 没有预编译包。`n" +
         "请从源码安装：`n    cargo install --path crates/ro-cli`n" +
         "（预编译包覆盖的平台见 release-targets.json 的 platform_map）")
}

$target       = $table[$platformKey].Target
$archive      = $table[$platformKey].Archive
$binInArchive = $table[$platformKey].Binary

Say "平台:     $platformKey ($target)"
Say "仓库:     $Repo"
Say "下载源:   $BaseUrl"

# 测试钩子：只打印平台判定结果就退出（见平台判定处的说明）
if ($env:RO_INSTALL_PRINT_PLATFORM) {
    Write-Host "$platformKey $target $archive"
    exit 0
}

$downloadUrl = "$BaseUrl/$Repo/releases/latest/download/$archive"
$shasumsUrl  = "$BaseUrl/$Repo/releases/latest/download/$ShasumsFile"

if ([string]::IsNullOrEmpty($Version)) {
    try {
        $r = Invoke-WebRequest -Uri "$BaseUrl/$Repo/releases/latest" -UseBasicParsing -ErrorAction Stop
        $finalUri = $r.BaseResponse.ResponseUri
        if ($finalUri -and $finalUri.AbsoluteUri -match '/releases/tag/(.+)$') { $Version = $Matches[1] }
    } catch {
        # 拿不到 tag 不是致命的：只是没法判断「是否已是最新」。
    }
}

Say "版本:     $(if ($Version) { $Version } else { '<最新>' })"
Say "归档:     $archive"
Say "下载地址: $downloadUrl"

if ($CheckOnly) { Say '(--check) 不安装'; exit 0 }

# ---- 幂等：已装且版本一致就跳过 ---------------------------------------------
$existingBin = Join-Path $BinDir "$BinaryName.exe"
if ((Test-Path $existingBin) -and (-not $Force) -and $Version) {
    $current = ''
    try { $current = ([string](& $existingBin --version 2>$null | Select-Object -First 1)) } catch { }
    if ($current) {
        $current = ($current.Trim() -split '\s+')[-1]
        if ($current.TrimStart('v') -eq $Version.TrimStart('v')) {
            Ok "$BinaryName $current 已安装于 $existingBin（用 --force 强制重装）"
            exit 0
        }
    }
}

# ---- 临时目录 ---------------------------------------------------------------
$tmpdir = Join-Path ([System.IO.Path]::GetTempPath()) ("ro-cli-install-" + [System.Guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path $tmpdir -Force | Out-Null

# ---- 下载 SHA256SUMS（硬失败）---------------------------------------------
Say '下载校验和清单'
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $shasumsUrl -OutFile (Join-Path $tmpdir $ShasumsFile) -UseBasicParsing -ErrorAction Stop
} catch {
    Die ("下载 SHA256SUMS 失败: " + $shasumsUrl + "`n没有校验和清单就不安装 —— 这一步不做，下载到的东西无法验证来源。")
}
$shasumsPath = Join-Path $tmpdir $ShasumsFile
if (-not (Test-Path $shasumsPath) -or (Get-Item $shasumsPath).Length -eq 0) {
    Die "SHA256SUMS 是空的: $shasumsUrl"
}

# 从 SHA256SUMS 查期望摘要（兼容 `<hash>  <name>` 与 `<hash> *<name>`）
$expected = ''
foreach ($line in (Get-Content $shasumsPath)) {
    $t = $line.Trim()
    if ($t -eq '') { continue }
    $parts = $t -split '\s+', 2
    if ($parts.Count -ne 2) { continue }
    $name = $parts[1].TrimStart('*')
    if ($name -eq $archive) { $expected = $parts[0]; break }
}
if (-not $expected) {
    Die ("SHA256SUMS 里没有 $archive 的条目 —— 不安装`n" +
         "（清单与产物不一致时继续安装，等于放弃校验。）")
}

# ---- 下载归档 ---------------------------------------------------------------
Say "下载 $archive"
$archivePath = Join-Path $tmpdir $archive
try {
    Invoke-WebRequest -Uri $downloadUrl -OutFile $archivePath -UseBasicParsing -ErrorAction Stop
} catch {
    Die "下载失败: $downloadUrl"
}
if (-not (Test-Path $archivePath) -or (Get-Item $archivePath).Length -eq 0) {
    Die "下载到的归档是空的: $downloadUrl"
}

# ---- 校验（硬失败）--------------------------------------------------------
$got = (Get-FileHash -Path $archivePath -Algorithm SHA256).Hash.ToLower()
if ($got -ne $expected.ToLower()) {
    Die ("SHA-256 不匹配`n  期望: $expected`n  实际: $got`n不安装。")
}
Ok 'SHA-256 校验通过'

if ($RequireSignature) {
    if (-not (Get-Command cosign -ErrorAction SilentlyContinue)) {
        Die '--require-signature 需要 cosign 在 PATH 上（https://github.com/sigstore/cosign）'
    }
    $bundle = "$archivePath.sigstore.json"
    if (-not (Test-Path $bundle)) { Die "找不到签名证书包: $bundle" }
    & cosign verify-blob --bundle $bundle `
        --certificate-identity-regexp $CosignCertIdentity `
        --certificate-oidc-issuer $CosignCertOidcIssuer `
        $archivePath
    if ($LASTEXITCODE -ne 0) { Die "签名校验失败: $archive" }
    Ok "签名校验通过: $archive"
}

# ---- 解压 -------------------------------------------------------------------
# 归档格式与其余平台一致（.tar.gz），所以需要 Windows 自带的 tar.exe
# （Windows 10 1803+ / Windows 11 自带）。**不静默换成 zip** ——
# 那正是「按平台分叉处理逻辑」的老毛病。
if (-not (Get-Command tar -ErrorAction SilentlyContinue)) {
    Die ("找不到 tar.exe。Windows 10 1803+ 与 Windows 11 自带它；`n" +
         "若你的镜像精简掉了它，可改用 install.sh（Git Bash 自带 tar）。")
}
Say '解压'
& tar -xzf $archivePath -C $tmpdir
if ($LASTEXITCODE -ne 0) { Die "解压失败: $archive" }

$srcBin = Join-Path $tmpdir $binInArchive
if (-not (Test-Path $srcBin)) {
    $found = Get-ChildItem -Path $tmpdir -Recurse -File -Filter $binInArchive -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { $srcBin = $found.FullName }
}
if (-not (Test-Path $srcBin)) { Die "归档里找不到 $binInArchive" }

# ---- 原子安装 ---------------------------------------------------------------
New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
$newBin = Join-Path $BinDir "$BinaryName.exe.new"
Copy-Item -Path $srcBin -Destination $newBin -Force
Move-Item -Path $newBin -Destination $existingBin -Force

Ok "已安装 $BinaryName$(if ($Version) { " $Version" }) → $existingBin"

if (-not $Quiet) {
    Write-Host ''
    $binDirNorm = $BinDir.TrimEnd('\')
    $pathEntries = @($env:PATH -split ';' | ForEach-Object { $_.TrimEnd('\') })
    if ($pathEntries -notcontains $binDirNorm) {
        Write-Host "注意: $BinDir 不在 PATH 上。"
        Write-Host '把它加进用户环境变量（[Environment]::SetEnvironmentVariable）：'
        Write-Host ''
        Write-Host ('    [Environment]::SetEnvironmentVariable("PATH", $env:PATH + ";' + $BinDir + '", "User")')
        Write-Host ''
    }
    Write-Host "运行: $existingBin --help"
}

exit 0
