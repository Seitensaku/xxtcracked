@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 一键打包超星学习通【破解版】干净分发版

if not exist "app.py" (
    echo [错误] 当前目录缺少 app.py！
    pause
    exit /b 1
)
if not exist "runtime\python.exe" (
    echo [错误] 当前目录缺少 runtime 独立运行环境，请先运行【一键构建独立环境.bat】！
    pause
    exit /b 1
)

set "OUT_ZIP=%~dp0超星学习通【破解版】.zip"
echo 正在打包干净绿色分发版（自动排除个人 config.json、data 登录缓存与可选 tools）...
echo 输出路径: %OUT_ZIP%

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$base = (Get-Location).Path;" ^
  "$outZip = $env:OUT_ZIP;" ^
  "if (Test-Path $outZip) { Remove-Item $outZip -Force };" ^
  "$stage = Join-Path $env:TEMP ('xuexitong_dist_' + [guid]::NewGuid().ToString('N'));" ^
  "$pkgRoot = Join-Path $stage '超星学习通【破解版】';" ^
  "New-Item -ItemType Directory -Path $pkgRoot -Force | Out-Null;" ^
  "try {" ^
  "  foreach ($f in @('xuexitong cracked.exe', 'app.py', 'pyproject.toml', 'requirements.txt', 'start.sh', 'README.md', '一键构建独立环境.bat')) {" ^
  "    $src = Join-Path $base $f;" ^
  "    if (Test-Path $src) { Copy-Item $src -Destination $pkgRoot -Force }" ^
  "  };" ^
  "  foreach ($d in @('core', 'web', 'desktop', 'mobile', 'launcher', 'runtime')) {" ^
  "    $srcDir = Join-Path $base $d;" ^
  "    if (Test-Path $srcDir) { Copy-Item $srcDir -Destination (Join-Path $pkgRoot $d) -Recurse -Force }" ^
  "  };" ^
  "  Get-ChildItem $pkgRoot -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue;" ^
  "  Compress-Archive -Path $pkgRoot -DestinationPath $outZip -CompressionLevel Optimal -Force;" ^
  "  $mb = [math]::Round((Get-Item $outZip).Length / 1MB, 1);" ^
  "  Write-Host ('[OK] 分发包生成完成: ' + $outZip + ' (' + $mb + ' MB)');" ^
  "} finally {" ^
  "  if (Test-Path $stage) { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }" ^
  "}"

if errorlevel 1 (
    echo [错误] 打包失败！
    pause
    exit /b 1
)
pause
