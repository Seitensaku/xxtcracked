[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$OutputPath = "",
    [string]$ProjectDir = ""
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

if ([string]::IsNullOrWhiteSpace($ProjectDir)) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
} else {
    $ProjectRoot = (Resolve-Path $ProjectDir.TrimEnd('\')).Path
}
$WxsPath       = Join-Path $PSScriptRoot 'Product.wxs'
$WxlPath       = Join-Path $PSScriptRoot 'zh-CN.wxl'
$DialogBmpPath = Join-Path $PSScriptRoot 'dialog.bmp'
$BannerBmpPath = Join-Path $PSScriptRoot 'banner.bmp'
$SetupCsPath   = Join-Path $PSScriptRoot 'SetupBootstrapper.cs'
$ManifestPath  = Join-Path $PSScriptRoot 'setup.manifest'
$IconPath      = Join-Path $ProjectRoot 'launcher\app.ico'
$RuntimePy     = Join-Path $ProjectRoot 'runtime\python.exe'
$WixRoot       = Join-Path $ProjectRoot 'tools\wix'
$WixDll        = Join-Path $WixRoot 'cli\tools\net6.0\any\wix.dll'
$WixUiExt      = Join-Path $WixRoot 'ext\ui\wixext5\WixToolset.UI.wixext.dll'
$WixUtilExt    = Join-Path $WixRoot 'ext\util\wixext5\WixToolset.Util.wixext.dll'
$CscExe        = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'

# 1. 检查必要项目文件与编译工具
foreach ($req in @(
    (Join-Path $ProjectRoot 'app.py'),
    (Join-Path $ProjectRoot 'xuexitong cracked.exe'),
    $RuntimePy,
    $IconPath,
    $DialogBmpPath,
    $BannerBmpPath,
    $SetupCsPath,
    $ManifestPath,
    $WxsPath,
    $CscExe
)) {
    if (-not (Test-Path $req)) {
        throw "缺少必要文件或编译工具: $req`n请确认已先运行【一键构建独立环境.bat】！"
    }
}

# 2. 检查 dotnet 运行时
$dotnetCmd = Get-Command dotnet -ErrorAction SilentlyContinue
if (-not $dotnetCmd) {
    throw "未找到 dotnet 运行时，请先安装 .NET 6/8 Desktop Runtime 或 .NET Runtime。"
}

# 3. 检查并自动准备便携版 WiX 5.0.2（存放在 tools\wix，不随安装包分发）
if (-not ((Test-Path $WixDll) -and (Test-Path $WixUiExt) -and (Test-Path $WixUtilExt))) {
    Write-Host "[1/5] 首次打包：正在自动下载便携版 WiX 5.0.2 至 tools\wix ..." -ForegroundColor Cyan
    New-Item -ItemType Directory -Path $WixRoot -Force | Out-Null
    $pkgs = @(
        @{ id = 'wix';                    ver = '5.0.2'; dest = (Join-Path $WixRoot 'cli') },
        @{ id = 'wixtoolset.util.wixext'; ver = '5.0.2'; dest = (Join-Path $WixRoot 'ext\util') },
        @{ id = 'wixtoolset.ui.wixext';   ver = '5.0.2'; dest = (Join-Path $WixRoot 'ext\ui') }
    )
    foreach ($p in $pkgs) {
        $url = "https://api.nuget.org/v3-flatcontainer/$($p.id)/$($p.ver)/$($p.id).$($p.ver).nupkg"
        $tmp = Join-Path $env:TEMP "$($p.id).$($p.ver).zip"
        Write-Host "  - 下载 $($p.id) $($p.ver) ..."
        Invoke-WebRequest -Uri $url -OutFile $tmp
        if (Test-Path $p.dest) { Remove-Item $p.dest -Recurse -Force }
        Expand-Archive -Path $tmp -DestinationPath $p.dest -Force
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    }
} else {
    Write-Host "[1/5] [OK] 便携版 WiX 5.0.2 已就绪" -ForegroundColor Green
}

# 4. 读取默认版本号（来自 pyproject.toml），并支持手动输入新版本号
$defaultVersion = '2.0.0'
$pyproject = Join-Path $ProjectRoot 'pyproject.toml'
if (Test-Path $pyproject) {
    $content = Get-Content $pyproject -Raw -Encoding UTF8
    if ($content -match '(?m)^\s*version\s*=\s*"([0-9]+(?:\.[0-9]+){1,3})"') {
        $defaultVersion = $Matches[1]
    }
}

function Test-MsiVersion([string]$v) {
    if ($v -notmatch '^[0-9]+\.[0-9]+(?:\.[0-9]+){0,2}$') { return $false }
    $parts = $v.Split('.') | ForEach-Object { [int]$_ }
    if ($parts[0] -gt 255 -or $parts[1] -gt 255) { return $false }
    if ($parts.Count -ge 3 -and $parts[2] -gt 65535) { return $false }
    if ($parts.Count -ge 4 -and $parts[3] -gt 65535) { return $false }
    return $true
}

if ([string]::IsNullOrWhiteSpace($Version)) {
    while ($true) {
        $inputVer = Read-Host "请输入版本号（直接回车默认 $defaultVersion，格式如 2.0.1）"
        if ([string]::IsNullOrWhiteSpace($inputVer)) {
            $version = $defaultVersion
            break
        }
        $candidate = $inputVer.Trim().TrimStart('v', 'V')
        if (Test-MsiVersion $candidate) {
            $version = $candidate
            break
        }
        Write-Host "[提示] 版本号格式无效（需为数字点分格式，如 2.0.1，且主/次版本不超过 255），请重新输入。" -ForegroundColor Yellow
    }
} else {
    $candidate = $Version.Trim().TrimStart('v', 'V')
    if (-not (Test-MsiVersion $candidate)) {
        throw "版本号格式无效: $Version（需为数字点分格式，如 2.0.1，且主/次版本不超过 255）"
    }
    $version = $candidate
}

# 若输入了新版本号，自动同步写回 pyproject.toml 保持一致
if (($version -ne $defaultVersion) -and (Test-Path $pyproject)) {
    $pyText = [System.IO.File]::ReadAllText($pyproject, [System.Text.UTF8Encoding]::new($false))
    $pyNew  = [regex]::Replace($pyText, '(?m)^(\s*version\s*=\s*")[^"]+(")', "`${1}$version`${2}", 1)
    [System.IO.File]::WriteAllText($pyproject, $pyNew, [System.Text.UTF8Encoding]::new($false))
    Write-Host "  - 已同步更新 pyproject.toml 版本号为 v$version" -ForegroundColor Cyan
}

Write-Host "[2/5] 目标版本: v$version (x64, MSI 内核 + 现代安装器 EXE)"

if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $OutputPath = Join-Path $ProjectRoot "超星学习通【破解版】_v${version}_x64_安装包.exe"
}

# 5. 构建干净暂存目录与中间产物目录（位于 bat 所在目录下短路径 .msi_tmp，结束后自动清理）
$workDir  = Join-Path $ProjectRoot '.msi_tmp'
if (Test-Path $workDir) {
    Remove-Item $workDir -Recurse -Force
}
$stageDir = Join-Path $workDir 's'
$tempMsi  = Join-Path $workDir 'payload.msi'
$tempLogo = Join-Path $workDir 'logo.png'
$tempVer  = Join-Path $workDir 'version.txt'
$tempCode = Join-Path $workDir 'productcode.txt'
New-Item -ItemType Directory -Path $stageDir -Force | Out-Null

try {
    Write-Host "[3/5] 正在整理干净分发文件（排除 config.json、data 登录缓存、mobile 与 tools）..."
    $rootFiles = @(
        'xuexitong cracked.exe',
        'app.py',
        'pyproject.toml',
        'requirements.txt',
        'start.sh',
        'README.md'
    )
    foreach ($f in $rootFiles) {
        $src = Join-Path $ProjectRoot $f
        if (Test-Path $src) {
            Copy-Item -Path $src -Destination $stageDir -Force
        }
    }

    $rootDirs = @('core', 'web', 'desktop', 'launcher', 'runtime')
    foreach ($d in $rootDirs) {
        $srcDir = Join-Path $ProjectRoot $d
        if (Test-Path $srcDir) {
            Copy-Item -Path $srcDir -Destination (Join-Path $stageDir $d) -Recurse -Force
        }
    }

    Get-ChildItem -Path $stageDir -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    Get-ChildItem -Path $stageDir -Recurse -File -Filter '*.pyc' -ErrorAction SilentlyContinue |
        Remove-Item -Force -ErrorAction SilentlyContinue

    $fileCount = (Get-ChildItem -Path $stageDir -Recurse -File).Count
    Write-Host "  - 已整理 $fileCount 个文件，开始编译内嵌 MSI 内核（压缩约需 15~40 秒）..."

    Write-Host "[4/5] 正在编译标准 MSI 安装内核..."
    $wixArgs = @(
        $WixDll, 'build',
        $WxsPath,
        '-arch', 'x64',
        '-culture', 'zh-CN',
        '-loc', $WxlPath,
        '-pdbtype', 'none',
        '-ext', $WixUiExt,
        '-ext', $WixUtilExt,
        '-d', "ProductVersion=$version",
        '-d', "StageDir=$stageDir",
        '-d', "IconPath=$IconPath",
        '-d', "DialogBmpPath=$DialogBmpPath",
        '-d', "BannerBmpPath=$BannerBmpPath",
        '-o', $tempMsi
    )

    & $dotnetCmd.Source @wixArgs
    if ($LASTEXITCODE -ne 0) {
        throw "WiX 构建 MSI 内核失败，退出码: $LASTEXITCODE"
    }

    # 提取 MSI 自动生成的 ProductCode（用于现代安装器识别同版本重装/修复）
    $getCodePy = Join-Path $workDir 'get_code.py'
    @'
import msilib, sys, warnings
warnings.filterwarnings('ignore')
db = msilib.OpenDatabase(sys.argv[1], msilib.MSIDBOPEN_READONLY)
v = db.OpenView("SELECT Value FROM Property WHERE Property='ProductCode'")
v.Execute(None)
r = v.Fetch()
print(r.GetString(1) if r else '')
v.Close()
'@ | Set-Content -Path $getCodePy -Encoding UTF8
    $productCode = ((& $RuntimePy -W ignore $getCodePy $tempMsi) -join '').Trim()
    [System.IO.File]::WriteAllText($tempVer, $version, [System.Text.UTF8Encoding]::new($false))
    [System.IO.File]::WriteAllText($tempCode, $productCode, [System.Text.UTF8Encoding]::new($false))

    # 从 launcher\app.ico 中提取最高清 PNG 帧供现代安装向导窗口展示
    $icoBytes = [System.IO.File]::ReadAllBytes($IconPath)
    $icoCount = [BitConverter]::ToUInt16($icoBytes, 4)
    $bestIdx = 0; $bestW = 0
    for ($i = 0; $i -lt $icoCount; $i++) {
        $off = 6 + $i * 16
        $w = $icoBytes[$off]; if ($w -eq 0) { $w = 256 }
        if ($w -gt $bestW) { $bestW = $w; $bestIdx = $i }
    }
    $bestOff = 6 + $bestIdx * 16
    $pngSize = [BitConverter]::ToUInt32($icoBytes, $bestOff + 8)
    $pngOff  = [BitConverter]::ToUInt32($icoBytes, $bestOff + 12)
    $pngBytes = New-Object byte[] $pngSize
    [Array]::Copy($icoBytes, $pngOff, $pngBytes, 0, $pngSize)
    [System.IO.File]::WriteAllBytes($tempLogo, $pngBytes)

    if (Test-Path $OutputPath) {
        Remove-Item $OutputPath -Force
    }

    Write-Host "[5/5] 正在封装带软件 Logo 的现代安装程序 EXE..."
    $cscArgs = @(
        '/nologo',
        '/target:winexe',
        '/platform:x64',
        '/optimize+',
        '/utf8output',
        "/win32icon:$IconPath",
        "/win32manifest:$ManifestPath",
        '/r:System.dll',
        '/r:System.Drawing.dll',
        '/r:System.Windows.Forms.dll',
        "/resource:$tempMsi,payload.msi",
        "/resource:$tempLogo,logo.png",
        "/resource:$tempVer,version.txt",
        "/resource:$tempCode,productcode.txt",
        "/out:$OutputPath",
        $SetupCsPath
    )

    & $CscExe @cscArgs
    if ($LASTEXITCODE -ne 0) {
        throw "编译现代安装程序 EXE 失败，退出码: $LASTEXITCODE"
    }

    $mb = [math]::Round((Get-Item $OutputPath).Length / 1MB, 2)
    Write-Host ""
    Write-Host "[OK] 单文件安装程序生成完成！（中间 MSI 已自动清理）" -ForegroundColor Green
    Write-Host "输出路径: $OutputPath ($mb MB)" -ForegroundColor Green
}
finally {
    if (Test-Path $workDir) {
        Remove-Item $workDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
