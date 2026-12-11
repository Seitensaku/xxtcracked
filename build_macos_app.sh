#!/usr/bin/env bash
# 一键打包超星学习通【破解版】macOS (Apple Silicon / arm64) 独立 .app 与 .dmg 安装镜像
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$SCRIPT_DIR"

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "[错误] 此打包脚本仅支持 Apple Silicon (arm64) macOS。"
  exit 1
fi

APP_NAME="超星学习通【破解版】"
BUNDLE_ID="com.xxtcracked.macos"
APP_VERSION="1.0.0"
RUNTIME_DIR="$SCRIPT_DIR/runtime_macos"
DIST_DIR="$SCRIPT_DIR/dist_macos"
APP_BUNDLE="$DIST_DIR/${APP_NAME}.app"
DMG_PATH="$DIST_DIR/${APP_NAME}-macOS-arm64.dmg"

if [ ! -x "$RUNTIME_DIR/bin/python3" ]; then
  echo "[0/5] 未检测到 runtime_macos，先自动构建 macOS 独立运行环境..."
  bash "$SCRIPT_DIR/build_runtime_macos.sh"
fi

echo "[1/5] 正在准备 .app 目录结构..."
rm -rf "$APP_BUNDLE" "$DMG_PATH"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"

echo "[2/5] 正在按 Apple macOS HIG 规范生成 AppIcon.icns..."
ICON_SRC="$SCRIPT_DIR/web/logo.png"
if [ -f "$ICON_SRC" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  TMP_ICON_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/xxt_icon.XXXXXX")"
  TMP_ICONSET="$TMP_ICON_ROOT/AppIcon.iconset"
  HIG_PNG="$TMP_ICON_ROOT/icon_1024_hig.png"
  mkdir -p "$TMP_ICONSET"
  "$RUNTIME_DIR/bin/python3" -B -c "
from pathlib import Path
from desktop.macos_shell import build_macos_hig_dock_icon
out = build_macos_hig_dock_icon(Path('$ICON_SRC'), size=1024)
if out:
    Path('$HIG_PNG').write_bytes(out)
" || true
  SRC_FOR_SIPS="$ICON_SRC"
  if [ -f "$HIG_PNG" ]; then
    SRC_FOR_SIPS="$HIG_PNG"
  fi
  for sz in 16 32 128 256 512; do
    sips -z "$sz" "$sz" "$SRC_FOR_SIPS" --out "$TMP_ICONSET/icon_${sz}x${sz}.png" >/dev/null 2>&1 || true
    sz2=$((sz * 2))
    sips -z "$sz2" "$sz2" "$SRC_FOR_SIPS" --out "$TMP_ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null 2>&1 || true
  done
  iconutil -c icns "$TMP_ICONSET" -o "$APP_BUNDLE/Contents/Resources/AppIcon.icns" 2>/dev/null || true
  rm -rf "$TMP_ICON_ROOT"
fi

echo "[3/5] 正在复制共享核心 (core/、web/、desktop/、app.py) 与内置 runtime_macos..."
RES_DIR="$APP_BUNDLE/Contents/Resources"
cp "$SCRIPT_DIR/app.py" "$RES_DIR/app.py"
rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.DS_Store' \
  "$SCRIPT_DIR/core" "$SCRIPT_DIR/desktop" "$SCRIPT_DIR/web" "$RES_DIR/"
rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.DS_Store' \
  "$RUNTIME_DIR" "$RES_DIR/"

cat > "$APP_BUNDLE/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>zh_CN</string>
  <key>CFBundleDisplayName</key>
  <string>${APP_NAME}</string>
  <key>CFBundleExecutable</key>
  <string>xxtcracked</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>${BUNDLE_ID}</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>${APP_NAME}</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${APP_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${APP_VERSION}</string>
  <key>LSArchitecturePriority</key>
  <array>
    <string>arm64</string>
  </array>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsArbitraryLoads</key>
    <true/>
    <key>NSAllowsArbitraryLoadsInWebContent</key>
    <true/>
  </dict>
  <key>NSLocationWhenInUseUsageDescription</key>
  <string>用于在地图选点与位置签到中定位当前位置。</string>
  <key>NSCameraUsageDescription</key>
  <string>用于扫码签到功能读取二维码。</string>
</dict>
</plist>
EOF

SDK_PATH="$(xcrun --show-sdk-path 2>/dev/null || true)"
SDK_VER="$(xcrun --show-sdk-version 2>/dev/null || echo unknown)"
echo "[3.5/5] 正在使用 macOS SDK ${SDK_VER} 编译原生 Mach-O 启动器 (启用官方 Liquid Glass 管线)..."
CLANG_ARGS=(-arch arm64 -mmacosx-version-min=15.0 -O2 -fobjc-arc -framework Foundation -framework AppKit)
if [ -n "$SDK_PATH" ]; then
  CLANG_ARGS+=(-isysroot "$SDK_PATH")
fi
clang "${CLANG_ARGS[@]}" "$SCRIPT_DIR/launcher/macos_launcher.m" -o "$APP_BUNDLE/Contents/MacOS/xxtcracked"
chmod +x "$APP_BUNDLE/Contents/MacOS/xxtcracked"

echo "[4/5] 正在进行本地 Ad-Hoc 签名..."
codesign --force --deep --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true

echo "[5/5] 正在生成 DMG 安装镜像..."
DMG_STAGE="$(mktemp -d "${TMPDIR:-/tmp}/xxt_dmg.XXXXXX")"
trap 'rm -rf "$DMG_STAGE"' EXIT
cp -R "$APP_BUNDLE" "$DMG_STAGE/"
ln -s /Applications "$DMG_STAGE/Applications"
hdiutil create -volname "$APP_NAME" \
  -srcfolder "$DMG_STAGE" \
  -ov -format UDZO \
  "$DMG_PATH" >/dev/null
rm -rf "$DMG_STAGE"
trap - EXIT

APP_SIZE="$(du -sh "$APP_BUNDLE" | awk '{print $1}')"
DMG_SIZE="$(du -sh "$DMG_PATH" | awk '{print $1}')"
echo ""
echo "============================================================"
echo "macOS (arm64) 打包完成！"
echo "  .app 应用包 : $APP_BUNDLE ($APP_SIZE)"
echo "  .dmg 安装包 : $DMG_PATH ($DMG_SIZE)"
echo "============================================================"
