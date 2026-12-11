#!/usr/bin/env bash
# 构建超星学习通【破解版】macOS (Apple Silicon / arm64) 精简独立运行环境（系统原生 WKWebView）
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$SCRIPT_DIR"

if [ "$(uname -s)" != "Darwin" ]; then
  echo "[错误] 此脚本仅适用于 macOS。"
  exit 1
fi
if [ "$(uname -m)" != "arm64" ]; then
  echo "[错误] 此脚本仅支持 Apple Silicon (arm64) Mac，当前架构: $(uname -m)"
  exit 1
fi

RUNTIME_DIR="$SCRIPT_DIR/runtime_macos"
PY_EXE="$RUNTIME_DIR/bin/python3"
PY_VERSION="3.12.16"
PY_TAG="20261201"
PY_ARCHIVE="cpython-${PY_VERSION}+${PY_TAG}-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/cpython-${PY_VERSION}%2B${PY_TAG}-aarch64-apple-darwin-install_only_stripped.tar.gz"

if [ -x "$PY_EXE" ]; then
  echo "[1/3] [OK] macOS 独立便携 Python 环境已存在: $RUNTIME_DIR"
else
  echo "[1/3] 正在下载 Python ${PY_VERSION} (arm64-apple-darwin 精简独立版) 至 runtime_macos..."
  TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/xxt_py_mac.XXXXXX")"
  trap 'rm -rf "$TMP_DIR"' EXIT
  curl -fL --retry 3 --connect-timeout 20 -o "$TMP_DIR/$PY_ARCHIVE" "$PY_URL"
  rm -rf "$RUNTIME_DIR"
  mkdir -p "$RUNTIME_DIR"
  tar -xzf "$TMP_DIR/$PY_ARCHIVE" -C "$TMP_DIR"
  # python-build-standalone 解压后根目录为 python/
  mv "$TMP_DIR/python"/* "$RUNTIME_DIR"/
  rm -rf "$TMP_DIR"
  trap - EXIT
  if [ ! -x "$PY_EXE" ]; then
    echo "[错误] 解压后未找到 $PY_EXE"
    exit 1
  fi
fi

echo "[2/3] 正在安装 macOS 原生 AppKit / WKWebView / Quartz 桥接库 (PyObjC)..."
export PIP_DISABLE_PIP_VERSION_CHECK=1
PKGS=(
  "pyobjc-core"
  "pyobjc-framework-Cocoa"
  "pyobjc-framework-WebKit"
  "pyobjc-framework-Quartz"
)

if ! "$PY_EXE" -m pip install --upgrade --only-binary=:all: \
  -i https://pypi.tuna.tsinghua.edu.cn/simple "${PKGS[@]}"; then
  echo "[提示] 清华源失败，回退至官方 PyPI 安装..."
  "$PY_EXE" -m pip install --upgrade --only-binary=:all: "${PKGS[@]}"
fi

echo "[3/3] 正在精简体积并校验 macOS 原生桥接..."
# 清理便携环境内不需要的测试与缓存文件
rm -rf \
  "$RUNTIME_DIR/lib/python3.12/test" \
  "$RUNTIME_DIR/lib/python3.12/idlelib" \
  "$RUNTIME_DIR/lib/python3.12/tkinter" \
  "$RUNTIME_DIR/lib/python3.12/turtledemo" \
  "$RUNTIME_DIR/lib/python3.12/ensurepip" \
  "$RUNTIME_DIR/share" 2>/dev/null || true
find "$RUNTIME_DIR" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true

"$PY_EXE" -B -c "
import sys, objc, AppKit, Foundation, WebKit, Quartz
print(f'[OK] Python {sys.version.split()[0]} ({sys.platform}) + AppKit/WKWebView/Quartz 桥接就绪')
"

if [ -f "$SCRIPT_DIR/launcher/macos_launcher.m" ] && command -v clang >/dev/null 2>&1; then
  SDK_PATH="$(xcrun --show-sdk-path 2>/dev/null || true)"
  SDK_VER="$(xcrun --show-sdk-version 2>/dev/null || echo unknown)"
  echo "[4/4] 正在使用 macOS SDK ${SDK_VER} 编译原生 Liquid Glass 启动器【xxtcracked-mac】..."
  CLANG_ARGS=(-arch arm64 -mmacosx-version-min=15.0 -O2 -fobjc-arc -framework Foundation -framework AppKit)
  if [ -n "$SDK_PATH" ]; then
    CLANG_ARGS+=(-isysroot "$SDK_PATH")
  fi
  clang "${CLANG_ARGS[@]}" "$SCRIPT_DIR/launcher/macos_launcher.m" -o "$SCRIPT_DIR/xxtcracked-mac"
  codesign --force --sign - "$SCRIPT_DIR/xxtcracked-mac" >/dev/null 2>&1 || true
fi

SIZE_HUMAN="$(du -sh "$RUNTIME_DIR" | awk '{print $1}')"
echo ""
echo "============================================================"
echo "macOS (arm64) 精简运行环境构建完成！($RUNTIME_DIR, 体积约 $SIZE_HUMAN)"
echo "直接运行: ./xxtcracked-mac 或 ./start.sh"
echo "或运行 ./build_macos_app.sh 打包为 .app 与 .dmg 安装镜像。"
echo "============================================================"
