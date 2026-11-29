#!/usr/bin/env sh
# 通用跨平台启动脚本（适用于 Android Termux / macOS / Linux）
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$SCRIPT_DIR" || exit 1
exec python3 "$SCRIPT_DIR/app.py" --web-only --port 8765 "$@"
