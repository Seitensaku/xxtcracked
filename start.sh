#!/usr/bin/env sh
# 通用跨平台启动脚本（macOS 自动使用内置 runtime_macos 启动桌面版；其他平台启动纯网页模式）
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$SCRIPT_DIR" || exit 1
if [ "$(uname -s)" = "Darwin" ]; then
  if [ -x "$SCRIPT_DIR/xxtcracked-mac" ]; then
    exec "$SCRIPT_DIR/xxtcracked-mac" "$@"
  elif [ -x "$SCRIPT_DIR/runtime_macos/bin/python3" ]; then
    exec "$SCRIPT_DIR/runtime_macos/bin/python3" -B "$SCRIPT_DIR/app.py" "$@"
  fi
fi
exec python3 "$SCRIPT_DIR/app.py" --web-only --port 8765 "$@"
