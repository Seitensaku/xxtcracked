@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 构建超星学习通【破解版】精简独立运行环境（系统 Edge WebView2）

set "RUNTIME_DIR=%~dp0runtime"
set "PY_EXE=%RUNTIME_DIR%\python.exe"

if exist "%PY_EXE%" (
    echo [1/4] [OK] 独立便携 Python 环境已存在: %RUNTIME_DIR%
) else (
    echo [1/4] 正在下载 Python 3.12.7 嵌入式绿色版至 runtime...
    if not exist "%RUNTIME_DIR%" mkdir "%RUNTIME_DIR%"
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
      "$ErrorActionPreference = 'Stop';" ^
      "$url = 'https://www.python.org/ftp/python/3.12.7/python-3.12.7-embed-amd64.zip';" ^
      "$zip = Join-Path $env:TEMP 'py_embed_3127.zip';" ^
      "Invoke-WebRequest -Uri $url -OutFile $zip;" ^
      "Expand-Archive -Path $zip -DestinationPath $env:RUNTIME_DIR -Force;" ^
      "Remove-Item $zip -Force"
    if errorlevel 1 (
        echo [错误] 下载或解压嵌入式 Python 失败！
        pause
        exit /b 1
    )
)

echo [2/4] 正在配置嵌入式 Python ._pth 路径...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$pth = Get-ChildItem (Join-Path $env:RUNTIME_DIR 'python*._pth') | Select-Object -First 1;" ^
  "if (-not $pth) { throw '未找到 python*._pth' };" ^
  "$lines = Get-Content $pth.FullName;" ^
  "$lines = $lines | ForEach-Object { $_ -replace '^\s*#\s*import site', 'import site' };" ^
  "if ($lines -notcontains '..') { $lines = @($lines[0], '.', '..') + ($lines | Select-Object -Skip 1 | Where-Object { $_ -ne '.' }) };" ^
  "if ($lines -notcontains 'import site') { $lines += 'import site' };" ^
  "Set-Content -Path $pth.FullName -Value $lines -Encoding ASCII"

"%PY_EXE%" -m pip --version >nul 2>&1
if errorlevel 1 (
    echo [3/4] 正在安装 pip...
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
      "$ErrorActionPreference = 'Stop';" ^
      "$getpip = Join-Path $env:TEMP 'get-pip.py';" ^
      "Invoke-WebRequest -Uri 'https://bootstrap.pypa.io/get-pip.py' -OutFile $getpip;" ^
      "& $env:PY_EXE $getpip --no-warn-script-location;" ^
      "Remove-Item $getpip -Force -ErrorAction SilentlyContinue"
) else (
    echo [3/4] [OK] pip 已就绪
)

echo [4/4] 正在安装轻量 WebView2 桥接库（pywebview + pythonnet，复用系统自带 Edge WebView2）...
"%PY_EXE%" -m pip install setuptools wheel -i https://pypi.tuna.tsinghua.edu.cn/simple --no-warn-script-location
if errorlevel 1 "%PY_EXE%" -m pip install setuptools wheel --no-warn-script-location

"%PY_EXE%" -m pip install pywebview --no-build-isolation -i https://pypi.tuna.tsinghua.edu.cn/simple --no-warn-script-location
if errorlevel 1 "%PY_EXE%" -m pip install pywebview --no-build-isolation --no-warn-script-location

"%PY_EXE%" -c "import webview, clr; print('[OK] pywebview + WebView2 桥接就绪')"
if errorlevel 1 (
    echo [错误] 环境校验失败！
    pause
    exit /b 1
)

echo [5/5] 正在编译原生 GUI 启动器【xuexitong cracked.exe】...
set "CSC_EXE=C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if exist "%CSC_EXE%" if exist "launcher\Launcher.cs" (
    if exist "launcher\app.ico" (
        "%CSC_EXE%" /nologo /target:winexe /optimize+ /win32icon:"launcher\app.ico" /r:System.Windows.Forms.dll /out:"xuexitong cracked.exe" "launcher\Launcher.cs"
    ) else (
        "%CSC_EXE%" /nologo /target:winexe /optimize+ /r:System.Windows.Forms.dll /out:"xuexitong cracked.exe" "launcher\Launcher.cs"
    )
)

echo.
echo ============================================================
echo 精简运行环境构建完成！
echo 直接双击【xuexitong cracked.exe】即可启动（支持固定到任务栏）。
echo ============================================================
pause
