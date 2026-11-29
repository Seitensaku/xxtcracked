@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 一键打包超星学习通【破解版】安装程序（MSI内核 + 现代安装器EXE）

set "BAT_DIR=%~dp0"
if "%BAT_DIR:~-1%"=="\" set "BAT_DIR=%BAT_DIR:~0,-1%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%BAT_DIR%\installer\build_msi.ps1" -ProjectDir "%BAT_DIR%"
if errorlevel 1 (
    echo.
    echo [错误] 安装包打包失败！请查看上方日志信息。
    pause
    exit /b 1
)

echo.
pause
