"""Unified entry point for xxtcracked.

Usage:
  - Desktop (Windows Edge WebView2 / macOS WKWebView + HTML frontend):
      python app.py
  - Web-only / Termux / Mobile Server mode (pure stdlib, zero GUI deps):
      python app.py --web-only --host 127.0.0.1 --port 8765
"""

from __future__ import annotations

import argparse
import os
import sys
import webbrowser
from pathlib import Path

# Ensure neo/ root is on sys.path for embedded Python & mobile runners
NEO_ROOT = Path(__file__).resolve().parent
if str(NEO_ROOT) not in sys.path:
    sys.path.insert(0, str(NEO_ROOT))

from core.bridge import NullBrowserBridge, PipelineController
from core.paths import event_bus, log
from core.server import NeoAppServer


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="超星学习通【破解版】（HTML 前端 + 系统原生 WebView）")
    parser.add_argument(
        "--web-only",
        action="store_true",
        help="仅启动纯 Python 后端与 HTML 前端（适合手机 Termux / 无桌面环境）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="本地服务监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=0, help="本地服务端口（默认 0 自动分配空闲端口）")
    parser.add_argument("--no-browser", action="store_true", help="--web-only 模式下不自动打开浏览器")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    is_windows = os.name == "nt"
    is_macos = sys.platform == "darwin"

    if args.web_only or (not is_windows and not is_macos):
        bridge = NullBrowserBridge()
        controller = PipelineController(bridge)
        port = args.port if args.port > 0 else 8765
        server = NeoAppServer(controller, host=args.host, port=port)
        ui_url = server.start()
        event_bus.emit_log(f"纯网页后端已启动: {ui_url}")
        print(f"[xxtcracked] Web UI: {ui_url}")
        if not args.no_browser:
            try:
                webbrowser.open(ui_url)
            except Exception:
                pass
        try:
            import time

            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            server.stop()
        return 0

    if is_macos:
        # macOS Desktop mode: Native AppKit + WKWebView + Shared HTML Frontend
        from desktop.macos_shell import MacWKWebViewBridge, launch_macos_shell

        bridge = MacWKWebViewBridge()
        controller = PipelineController(bridge)
        server = NeoAppServer(controller, host=args.host, port=args.port)
        ui_url = server.start()
        log.info(f"本地 HTML 前端服务已启动 (macOS): {ui_url}")

        try:
            launch_macos_shell(bridge, controller, ui_url, on_close=server.stop)
        finally:
            server.stop()
        return 0

    # Windows Desktop mode: System Edge WebView2 + HTML Frontend
    from desktop.webview2_shell import WebView2Bridge, launch_desktop_shell

    bridge = WebView2Bridge()
    controller = PipelineController(bridge)
    server = NeoAppServer(controller, host=args.host, port=args.port)
    ui_url = server.start()
    log.info(f"本地 HTML 前端服务已启动: {ui_url}")

    try:
        launch_desktop_shell(bridge, controller, ui_url, on_close=server.stop)
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
