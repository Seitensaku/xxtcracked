"""Windows Edge WebView2 dual-pane desktop shell (reuses system Chromium, ~0 MB browser footprint).

Features:
- Full Windows 11 Fluent Design integration: live sync with Windows Dark/Light mode,
  7-shade system AccentPalette, Transparency Effects toggle, and Animation Effects toggle
- Selectable Windows 11 22H2+ Mica / Acrylic material, with synchronized toolbar painting
  composited transparently behind the right-side HTML WebView2 panel, with automatic
  opaque Fluent fallback when Windows transparency effects are disabled
- Left pane : Chaoxing browser (persistent cookies, cross-origin iframe tracking, CDP screenshots)
- Right pane: Responsive HTML/CSS/JS control frontend served by neo.core.server
- Auto-opening & auto-closing embedded OAuth browser dialog for CLI account login
"""

from __future__ import annotations

import base64
import ctypes
import json
import math
import os
import threading
import webbrowser
import winreg
from pathlib import Path
from typing import Any

from core.bridge import BrowserBridge, CHAOXING_HOME_URL, FrameInfo, PipelineController
from core.config import load_config
from core.paths import NEO_ROOT, PROFILE_DIR, event_bus, log
from core.scripts import build_always_foreground_init_js
from desktop.windows_material import apply_acrylic_backdrop, set_client_alpha
from desktop.windows_controls import _coalesce_mousemove_x


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02x}{max(0, min(255, int(g))):02x}{max(0, min(255, int(b))):02x}"


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = (hex_color or "").strip().lstrip("#")
    if len(h) == 6:
        try:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        except ValueError:
            pass
    return 0, 120, 212


def _mix_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], ratio: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, float(ratio)))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _contrast_text_for_rgb(r: int, g: int, b: int) -> str:
    """Microsoft Fluent / WCAG 2.1 relative luminance check for TextOnAccentFillColorPrimary."""
    def _lin(ch: int) -> float:
        s = ch / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    lum = 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)
    return "#000000" if lum > 0.179 else "#ffffff"


def is_windows_dark_mode() -> bool:
    """Read Windows AppsUseLightTheme registry key (0 = Dark, 1 = Light)."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(val) == 0
    except Exception:
        return False


def is_windows_transparency_enabled() -> bool:
    """Read Windows EnableTransparency setting (1 = Enabled, 0 = Solid fallback)."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "EnableTransparency")
            return int(val) != 0
    except Exception:
        return True


def is_windows_animations_enabled() -> bool:
    """Read Windows Settings -> Accessibility -> Visual effects -> Animation effects (SPI_GETCLIENTAREAANIMATION)."""
    try:
        enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        if ok:
            return bool(enabled.value)
    except Exception:
        pass
    return True


def is_win11_22h2_or_later() -> bool:
    """DWMWA_SYSTEMBACKDROP_TYPE (Mica) requires Windows 11 Build 22621+."""
    try:
        import sys
        ver = sys.getwindowsversion()
        return ver.major > 10 or (ver.major == 10 and ver.build >= 22621)
    except Exception:
        return False


def read_windows_accent_palette() -> dict[str, str]:
    """Read Windows 11 official 7-shade Fluent AccentPalette from Explorer\\Accent registry."""
    # Default Windows 11 Fluent Blue fallback
    base_rgb = (0, 120, 212)
    palette_hex: list[str] = []
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Accent",
        ) as key:
            try:
                raw, _ = winreg.QueryValueEx(key, "AccentPalette")
                if isinstance(raw, (bytes, bytearray)) and len(raw) >= 28:
                    palette_hex = [
                        _rgb_to_hex(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, 28, 4)
                    ]
            except OSError:
                pass
            if not palette_hex:
                try:
                    abgr, _ = winreg.QueryValueEx(key, "AccentColorMenu")
                    abgr = int(abgr)
                    base_rgb = (abgr & 0xFF, (abgr >> 8) & 0xFF, (abgr >> 16) & 0xFF)
                except OSError:
                    pass
    except Exception:
        pass

    if not palette_hex:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
                abgr, _ = winreg.QueryValueEx(key, "AccentColor")
                abgr = int(abgr)
                base_rgb = (abgr & 0xFF, (abgr >> 8) & 0xFF, (abgr >> 16) & 0xFF)
        except Exception:
            pass

    if len(palette_hex) >= 7:
        return {
            "light3": palette_hex[0],
            "light2": palette_hex[1],
            "light1": palette_hex[2],
            "base": palette_hex[3],
            "dark1": palette_hex[4],
            "dark2": palette_hex[5],
            "dark3": palette_hex[6],
        }

    return {
        "light3": _rgb_to_hex(*_mix_rgb(base_rgb, (255, 255, 255), 0.72)),
        "light2": _rgb_to_hex(*_mix_rgb(base_rgb, (255, 255, 255), 0.45)),
        "light1": _rgb_to_hex(*_mix_rgb(base_rgb, (255, 255, 255), 0.22)),
        "base": _rgb_to_hex(*base_rgb),
        "dark1": _rgb_to_hex(*_mix_rgb(base_rgb, (0, 0, 0), 0.16)),
        "dark2": _rgb_to_hex(*_mix_rgb(base_rgb, (0, 0, 0), 0.34)),
        "dark3": _rgb_to_hex(*_mix_rgb(base_rgb, (0, 0, 0), 0.54)),
    }


def read_windows_theme_info() -> dict[str, Any]:
    """Assemble full Windows 11 Fluent theme payload (Dark/Light + Accent ramp + Mica + Animations)."""
    is_dark = is_windows_dark_mode()
    can_mica = is_win11_22h2_or_later() and is_windows_transparency_enabled()
    pal = read_windows_accent_palette()

    # Microsoft WinUI 3 Fluent Design accent token rules:
    # - Dark mode: AccentFillColorDefault = SystemAccentColorLight2, hover = slightly softer/darker toward Light1
    # - Light mode: AccentFillColorDefault = SystemAccentColorDark1, hover = SystemAccentColorDark2
    if is_dark:
        primary_hex = pal["light2"]
        hover_rgb = _mix_rgb(_hex_to_rgb(pal["light2"]), _hex_to_rgb(pal["light1"]), 0.45)
        hover_hex = _rgb_to_hex(*hover_rgb)
        text_accent_hex = pal["light3"]
    else:
        primary_hex = pal["dark1"]
        hover_hex = pal["dark2"]
        text_accent_hex = pal["dark2"]

    pr, pg, pb = _hex_to_rgb(primary_hex)
    on_primary = _contrast_text_for_rgb(pr, pg, pb)
    return {
        "theme": "dark" if is_dark else "light",
        "material": load_config().get("ui_material", "mica"),
        "transparent": can_mica,
        "animations": is_windows_animations_enabled(),
        "accent": pal["base"],
        "primary": primary_hex,
        "primary_hover": hover_hex,
        "text_accent": text_accent_hex,
        "on_primary": on_primary,
        "primary_rgb": f"{pr}, {pg}, {pb}",
        "palette": pal,
    }


class _DwmMargins(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


def apply_dwm_window_backdrop(
    hwnd: int, is_dark: bool, enable_mica: bool = True, material: str = "mica"
) -> bool:
    """Apply the selected material, clearing the other policy on every switch."""
    if not hwnd:
        return False
    mica_ok = False
    try:
        # Mica and AccentPolicy must never own the same client surface.
        apply_acrylic_backdrop(hwnd, is_dark, enabled=False)
        set_client_alpha(hwnd, enabled=False)
        dwmapi = ctypes.windll.dwmapi
        dark_val = ctypes.c_int(1 if is_dark else 0)
        # Attribute 20 (Win10 2004+ / Win11), fallback to 19
        hr = dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val)
        )
        if hr != 0:
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 19, ctypes.byref(dark_val), ctypes.sizeof(dark_val)
            )
        # Windows 11 原生连续圆角窗口边框 (DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2)
        corner_pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref)
        )
        # Windows 11 22H2+ 系统云母背景材质 (DWMWA_SYSTEMBACKDROP_TYPE = 38):
        # 2 = DWMSBT_MAINWINDOW (Mica 云母 — Win11「设置」同款), 1 = DWMSBT_NONE (实体背景)
        if is_win11_22h2_or_later():
            if enable_mica:
                margins = _DwmMargins(-1, -1, -1, -1)
                dwmapi.DwmExtendFrameIntoClientArea(ctypes.c_void_p(hwnd), ctypes.byref(margins))
                backdrop = ctypes.c_int(1 if material == "acrylic" else 2)
                hr_bd = dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop)
                )
                if material == "acrylic":
                    set_client_alpha(hwnd, enabled=True)
                    mica_ok = apply_acrylic_backdrop(hwnd, is_dark)
                    if not mica_ok:
                        set_client_alpha(hwnd, enabled=False)
                else:
                    mica_ok = hr_bd == 0
            else:
                margins = _DwmMargins(0, 0, 0, 0)
                dwmapi.DwmExtendFrameIntoClientArea(ctypes.c_void_p(hwnd), ctypes.byref(margins))
                backdrop = ctypes.c_int(1)
                dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop)
                )
    except Exception:
        pass
    return mica_ok


def _make_child_opaque_layered(hwnd: int) -> bool:
    """Give a Win32 child control (e.g. TextBox) WS_EX_LAYERED + alpha=255 so DWM extended glass never corrupts its GDI alpha."""
    if not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        gwl_exstyle = -20
        ws_ex_layered = 0x00080000
        lwa_alpha = 0x00000002
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            get_wl = user32.GetWindowLongPtrW
            set_wl = user32.SetWindowLongPtrW
            get_wl.restype = ctypes.c_ssize_t
            get_wl.argtypes = [ctypes.c_void_p, ctypes.c_int]
            set_wl.restype = ctypes.c_ssize_t
            set_wl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        else:
            get_wl = user32.GetWindowLongW
            set_wl = user32.SetWindowLongW
            get_wl.restype = ctypes.c_long
            get_wl.argtypes = [ctypes.c_void_p, ctypes.c_int]
            set_wl.restype = ctypes.c_long
            set_wl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        ex = get_wl(ctypes.c_void_p(hwnd), gwl_exstyle)
        if not (ex & ws_ex_layered):
            set_wl(ctypes.c_void_p(hwnd), gwl_exstyle, ex | ws_ex_layered)
        user32.SetLayeredWindowAttributes.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_ubyte,
            ctypes.c_uint,
        ]
        return bool(user32.SetLayeredWindowAttributes(ctypes.c_void_p(hwnd), 0, 255, lwa_alpha))
    except Exception:
        return False


def _add_webview2_dll_path() -> Path:
    """Locate Microsoft.Web.WebView2 DLLs bundled inside pywebview's site-packages."""
    import webview  # type: ignore

    lib_dir = Path(webview.__file__).resolve().parent / "lib"
    if not (lib_dir / "Microsoft.Web.WebView2.Core.dll").exists():
        raise FileNotFoundError(f"未找到 WebView2 桥接组件: {lib_dir}")

    for arch_folder in ("win-x64", "win-arm64", "win-x86"):
        native_dir = lib_dir / "runtimes" / arch_folder / "native"
        if native_dir.exists():
            os.environ["PATH"] = str(native_dir) + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(str(native_dir))
                except OSError:
                    pass
    return lib_dir


class WebView2Bridge(BrowserBridge):
    """Implements BrowserBridge against the left-pane Windows Edge WebView2 control."""

    platform_name = "windows_webview2"

    def __init__(self) -> None:
        self._form: Any = None
        self._chaoxing_wv: Any = None
        self._ready = threading.Event()
        self._frames_lock = threading.Lock()
        self._frames: dict[str, Any] = {}
        self._current_url: str = CHAOXING_HOME_URL
        self._action_type: Any = None
        self._task_str_action_type: Any = None
        self._sync_scheduler: Any = None
        self._auth_opener: Any = None
        self._auth_closer: Any = None
        self._map_picker_opener: Any = None
        self._onboarding_toggler: Any = None
        self._file_saver: Any = None
        self._theme_refresher: Any = None
        self._muted: bool = bool(load_config().get("browser_muted", True))

    def attach_shell_handlers(
        self,
        form: Any,
        action_type: Any,
        auth_opener: Any,
        auth_closer: Any,
        map_picker_opener: Any,
        onboarding_toggler: Any,
        file_saver: Any = None,
    ) -> None:
        """Bind form-level shell callbacks immediately on Shown (works even while Panel1 is collapsed during onboarding)."""
        self._form = form
        self._action_type = action_type
        self._auth_opener = auth_opener
        self._auth_closer = auth_closer
        self._map_picker_opener = map_picker_opener
        self._onboarding_toggler = onboarding_toggler
        self._file_saver = file_saver

    def attach(
        self,
        form: Any,
        chaoxing_wv: Any,
        action_type: Any,
        task_str_action_type: Any,
        sync_scheduler: Any,
        auth_opener: Any,
        auth_closer: Any,
        map_picker_opener: Any = None,
        onboarding_toggler: Any = None,
    ) -> None:
        self._form = form
        self._chaoxing_wv = chaoxing_wv
        self._action_type = action_type
        self._task_str_action_type = task_str_action_type
        self._sync_scheduler = sync_scheduler
        self._auth_opener = auth_opener
        self._auth_closer = auth_closer
        self._map_picker_opener = map_picker_opener
        if onboarding_toggler is not None:
            self._onboarding_toggler = onboarding_toggler
        self._ready.set()

    def register_frame(self, frame: Any) -> None:
        try:
            fid = str(getattr(frame, "FrameId", id(frame)))
        except Exception:
            fid = str(id(frame))
        with self._frames_lock:
            if fid in self._frames:
                return
            self._frames[fid] = frame

        def on_destroyed(_sender: Any, _args: Any) -> None:
            with self._frames_lock:
                self._frames.pop(fid, None)

        def on_child_frame_created(_sender: Any, args: Any) -> None:
            try:
                self.register_frame(args.Frame)
            except Exception:
                pass

        try:
            frame.Destroyed += on_destroyed
        except Exception:
            pass
        try:
            # 递归监听子 Frame 创建（学习通章节测试为 3 层嵌套 iframe）
            frame.FrameCreated += on_child_frame_created
        except Exception:
            pass

    def set_current_url(self, url: str) -> None:
        if url:
            self._current_url = url

    def get_system_theme(self) -> str:
        return "dark" if is_windows_dark_mode() else "light"

    def is_available(self) -> bool:
        return self._ready.is_set() and self._chaoxing_wv is not None

    def _run_on_ui(self, fn: Any) -> None:
        if self._form is None or self._form.IsDisposed:
            return
        if self._form.InvokeRequired:
            self._form.BeginInvoke(self._action_type(fn))
        else:
            fn()

    def _run_string_task_on_ui(self, task_factory: Any, timeout: float = 15.0) -> Any:
        if not self._ready.wait(timeout=10.0):
            raise RuntimeError("Edge WebView2 尚未初始化完成")
        if self._form is None or self._form.IsDisposed:
            raise RuntimeError("主窗口已关闭")

        done = threading.Event()
        result_box: dict[str, Any] = {"value": None, "error": None}

        def start_task() -> None:
            try:
                task = task_factory()

                def on_continued(completed_task: Any) -> None:
                    try:
                        if completed_task.IsFaulted and completed_task.Exception is not None:
                            result_box["error"] = RuntimeError(str(completed_task.Exception))
                        elif completed_task.IsCanceled:
                            result_box["error"] = RuntimeError("WebView2 任务被取消")
                        else:
                            result_box["value"] = completed_task.Result
                    except Exception as ex:
                        result_box["error"] = ex
                    finally:
                        done.set()

                task.ContinueWith(self._task_str_action_type(on_continued), self._sync_scheduler)
            except Exception as ex:
                result_box["error"] = ex
                done.set()

        self._run_on_ui(start_task)
        if not done.wait(timeout=timeout):
            raise TimeoutError(f"WebView2 操作超时 ({timeout}s)")
        if result_box["error"] is not None:
            raise RuntimeError(str(result_box["error"]))
        return result_box["value"]

    def navigate(self, url: str) -> None:
        def _go() -> None:
            if self._chaoxing_wv and self._chaoxing_wv.CoreWebView2:
                self._chaoxing_wv.CoreWebView2.Navigate(url)

        self._run_on_ui(_go)

    def go_back(self) -> None:
        def _act() -> None:
            if self._chaoxing_wv and self._chaoxing_wv.CoreWebView2 and self._chaoxing_wv.CoreWebView2.CanGoBack:
                self._chaoxing_wv.CoreWebView2.GoBack()

        self._run_on_ui(_act)

    def go_forward(self) -> None:
        def _act() -> None:
            if self._chaoxing_wv and self._chaoxing_wv.CoreWebView2 and self._chaoxing_wv.CoreWebView2.CanGoForward:
                self._chaoxing_wv.CoreWebView2.GoForward()

        self._run_on_ui(_act)

    def reload(self) -> None:
        def _act() -> None:
            if self._chaoxing_wv and self._chaoxing_wv.CoreWebView2:
                self._chaoxing_wv.CoreWebView2.Reload()

        self._run_on_ui(_act)

    def get_url(self) -> str:
        return self._current_url

    def list_frames(self) -> list[FrameInfo]:
        frames: list[FrameInfo] = [
            FrameInfo(frame_id="main", name="mainFrame", url=self._current_url, is_main=True)
        ]
        with self._frames_lock:
            snapshot = list(self._frames.items())

        if snapshot and self._form is not None and not self._form.IsDisposed:
            done = threading.Event()
            box: list[FrameInfo] = []

            def _ui_collect() -> None:
                try:
                    for fid, fobj in snapshot:
                        try:
                            if hasattr(fobj, "IsDestroyed") and fobj.IsDestroyed():
                                continue
                            fname = str(getattr(fobj, "Name", "") or f"frame#{fid}")
                            box.append(FrameInfo(frame_id=fid, name=fname, url="", is_main=False))
                        except Exception:
                            continue
                finally:
                    done.set()

            self._run_on_ui(_ui_collect)
            done.wait(timeout=3.0)
            frames.extend(box)
        return frames

    def eval_js(self, script: str, frame_id: str | None = None, timeout: float = 15.0) -> Any:
        if not frame_id or frame_id == "main":
            return self._run_string_task_on_ui(
                lambda: self._chaoxing_wv.CoreWebView2.ExecuteScriptAsync(script),
                timeout=timeout,
            )

        with self._frames_lock:
            target_frame = self._frames.get(frame_id)
        if target_frame is None:
            raise RuntimeError(f"子 Frame 不存在或已销毁: {frame_id}")

        return self._run_string_task_on_ui(
            lambda: target_frame.ExecuteScriptAsync(script),
            timeout=timeout,
        )

    def capture_rect_png(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        vw: float = 0.0,
        vh: float = 0.0,
    ) -> bytes | None:
        """WYSIWYG visible-viewport capture + DPR-safe Bitmap crop + blank-image fallback."""
        if width < 10 or height < 10:
            return None
        # 截取当前屏幕真实可见像素（避免 CDP clip 在滚动页面下截偏/全白）
        raw = self._run_string_task_on_ui(
            lambda: self._chaoxing_wv.CoreWebView2.CallDevToolsProtocolMethodAsync(
                "Page.captureScreenshot", json.dumps({"format": "png"})
            ),
            timeout=15.0,
        )
        if not raw:
            return None
        obj = json.loads(raw)
        b64 = obj.get("data")
        if not b64:
            return None
        full_png = base64.b64decode(b64)

        try:
            from System.Drawing import Bitmap, Rectangle  # type: ignore
            from System.Drawing.Imaging import ImageFormat  # type: ignore
            from System.IO import MemoryStream  # type: ignore

            ms_in = MemoryStream(full_png)
            full_bmp = Bitmap(ms_in)
            img_w, img_h = int(full_bmp.Width), int(full_bmp.Height)

            # 自动根据真实截图宽度与视口 CSS 宽度换算精确缩放比例（适配 100%~200% DPI）
            scale_x = (img_w / vw) if vw and vw > 50 else 1.0
            scale_y = (img_h / vh) if vh and vh > 50 else scale_x

            cx = max(0, min(img_w - 20, int(x * scale_x)))
            cy = max(0, min(img_h - 20, int(y * scale_y)))
            cw = max(20, min(img_w - cx, int(width * scale_x)))
            ch = max(20, min(img_h - cy, int(height * scale_y)))

            cropped = full_bmp.Clone(Rectangle(cx, cy, cw, ch), full_bmp.PixelFormat)

            # 轻量检测裁剪图是否为纯白/纯色（采样网格像素），若几乎空白则自动回退整屏视口图
            def _looks_blank(bmp: Any) -> bool:
                bw, bh = int(bmp.Width), int(bmp.Height)
                step_x = max(1, bw // 24)
                step_y = max(1, bh // 18)
                first = bmp.GetPixel(0, 0)
                diff = 0
                for px in range(0, bw, step_x):
                    for py in range(0, bh, step_y):
                        p = bmp.GetPixel(px, py)
                        if abs(int(p.R) - int(first.R)) + abs(int(p.G) - int(first.G)) + abs(int(p.B) - int(first.B)) > 25:
                            diff += 1
                            if diff >= 8:
                                return False
                return True

            if _looks_blank(cropped):
                cropped.Dispose()
                full_bmp.Dispose()
                ms_in.Dispose()
                return full_png

            ms_out = MemoryStream()
            cropped.Save(ms_out, ImageFormat.Png)
            out_bytes = bytes(ms_out.ToArray())
            ms_out.Dispose()
            cropped.Dispose()
            full_bmp.Dispose()
            ms_in.Dispose()
            return out_bytes
        except Exception:
            return full_png

    def open_external_url(self, url: str) -> None:
        if url:
            webbrowser.open(url)

    def open_auth_url(self, url: str) -> None:
        if not url:
            return
        if self._auth_opener:
            self._run_on_ui(lambda: self._auth_opener(url))
        else:
            self.open_external_url(url)

    def close_auth_window(self) -> None:
        if self._auth_closer:
            self._run_on_ui(self._auth_closer)

    def get_system_theme_info(self) -> dict[str, Any]:
        return read_windows_theme_info()

    def refresh_appearance(self) -> None:
        if self._theme_refresher:
            self._run_on_ui(self._theme_refresher)

    def get_chaoxing_cookies(self, timeout: float = 10.0) -> list[dict[str, Any]]:
        """Extract all live Chaoxing/Cldisk cookies (domain-aware, including HttpOnly) via CDP."""
        if not self.is_available():
            return []
        done = threading.Event()
        holder: dict[str, Any] = {"cookies": []}

        def _start() -> None:
            try:
                core = self._chaoxing_wv.CoreWebView2
                task = core.CallDevToolsProtocolMethodAsync("Network.getAllCookies", "{}")

                def _on_done(t: Any) -> None:
                    try:
                        raw = str(t.Result or "{}")
                        payload = json.loads(raw)
                        entries: list[dict[str, Any]] = []
                        for c in payload.get("cookies") or []:
                            domain = str(c.get("domain") or "").lower()
                            if "chaoxing.com" in domain or "cldisk.com" in domain:
                                name = str(c.get("name") or "")
                                val = str(c.get("value") or "")
                                if name:
                                    entries.append(
                                        {
                                            "name": name,
                                            "value": val,
                                            "domain": domain,
                                            "path": str(c.get("path") or "/"),
                                            "secure": bool(c.get("secure")),
                                            "expires": c.get("expires"),
                                        }
                                    )
                        holder["cookies"] = entries
                    except Exception:
                        pass
                    finally:
                        done.set()

                task.ContinueWith(self._task_str_action_type(_on_done), self._sync_scheduler)
            except Exception:
                done.set()

        self._run_on_ui(_start)
        done.wait(timeout=timeout)
        return holder["cookies"]

    def open_map_picker(self) -> None:
        if self._map_picker_opener:
            self._run_on_ui(self._map_picker_opener)
        else:
            self.open_external_url("https://api.map.baidu.com/lbsapi/getpoint/index.html")

    def set_onboarding_fullscreen(self, active: bool) -> None:
        if self._onboarding_toggler:
            self._run_on_ui(lambda: self._onboarding_toggler(bool(active)))

    def get_muted(self) -> bool:
        return bool(self._muted)

    def set_muted(self, muted: bool) -> bool:
        want = bool(muted)
        self._muted = want
        done = threading.Event()

        def _apply() -> None:
            try:
                if self._chaoxing_wv is not None and self._chaoxing_wv.CoreWebView2 is not None:
                    # 直接在 Chromium 音频输出层静音（CoreWebView2.IsMuted），网页端 video.muted 仍为 false，无法被浏览器页面检测到
                    self._chaoxing_wv.CoreWebView2.IsMuted = want
            except Exception as ex:
                log.warning(f"设置 WebView2 软件层静音失败: {ex}")
            finally:
                done.set()

        if self._form is not None and not self._form.IsDisposed and self._action_type is not None:
            self._run_on_ui(_apply)
            done.wait(timeout=3.0)
        return self._muted

    def save_text_file(
        self,
        default_name: str,
        content: str,
        title: str = "导出调试日志",
    ) -> dict[str, Any] | None:
        if (
            self._file_saver is None
            or self._form is None
            or self._form.IsDisposed
            or self._action_type is None
        ):
            return None
        done = threading.Event()
        holder: dict[str, Any] = {"result": None, "error": None}

        def _invoke() -> None:
            try:
                holder["result"] = self._file_saver(default_name, content, title)
            except Exception as ex:
                holder["error"] = ex
            finally:
                done.set()

        self._run_on_ui(_invoke)
        if not done.wait(timeout=300.0):
            raise TimeoutError("等待保存文件对话框超时")
        if holder["error"] is not None:
            raise RuntimeError(str(holder["error"]))
        return holder["result"]


def _get_window_dpi_scale(hwnd: int = 0) -> float:
    """Return the active monitor DPI scale factor (e.g. 1.0, 1.25, 1.5, 1.75, 2.0)."""
    dpi = 96
    try:
        user32 = ctypes.windll.user32
        if hwnd:
            fn = getattr(user32, "GetDpiForWindow", None)
            if fn is not None:
                fn.argtypes = [ctypes.c_void_p]
                fn.restype = ctypes.c_uint
                val = int(fn(ctypes.c_void_p(hwnd)))
                if 72 <= val <= 480:
                    dpi = val
        if dpi == 96:
            fn_sys = getattr(user32, "GetDpiForSystem", None)
            if fn_sys is not None:
                fn_sys.restype = ctypes.c_uint
                val = int(fn_sys())
                if 72 <= val <= 480:
                    dpi = val
    except Exception:
        pass
    return max(1.0, min(3.5, float(dpi) / 96.0))


def launch_desktop_shell(
    bridge: WebView2Bridge,
    controller: PipelineController,
    ui_url: str,
    on_close: Any = None,
) -> None:
    """Create and run the Windows Forms dual-WebView2 window on a proper STA thread."""
    dpi_set = False
    try:
        # Prefer Per-Monitor Aware V2 (-4) so switching between external monitor & laptop screen updates DPI cleanly
        fn_ctx = getattr(ctypes.windll.user32, "SetProcessDpiAwarenessContext", None)
        if fn_ctx is not None:
            fn_ctx.argtypes = [ctypes.c_void_p]
            fn_ctx.restype = ctypes.c_int
            dpi_set = bool(fn_ctx(ctypes.c_void_p(-4)))
    except Exception:
        dpi_set = False
    if not dpi_set:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            dpi_set = True
        except Exception:
            pass
    if not dpi_set:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            dpi_set = True
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    lib_dir = _add_webview2_dll_path()

    import clr  # type: ignore

    clr.AddReference("System")
    clr.AddReference("System.Drawing")
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Threading")
    clr.AddReference(str(lib_dir / "Microsoft.Web.WebView2.Core.dll"))
    clr.AddReference(str(lib_dir / "Microsoft.Web.WebView2.WinForms.dll"))

    from Microsoft.Win32 import SystemEvents  # type: ignore
    from System import Action, Array, Boolean, Environment, Object, Single, String  # type: ignore
    from System.Drawing import (  # type: ignore
        Color,
        Font,
        Icon,
        Pen,
        Point,
        PointF,
        RectangleF,
        Size,
        SolidBrush,
        StringAlignment,
        StringFormat,
    )
    from System.Drawing.Drawing2D import (  # type: ignore
        CompositingMode,
        GraphicsPath,
        PixelOffsetMode,
        SmoothingMode,
    )
    from System.Drawing.Text import TextRenderingHint  # type: ignore
    from System.Reflection import BindingFlags  # type: ignore
    from System.Threading import ApartmentState, Thread as NetThread, ThreadStart  # type: ignore
    from System.Threading.Tasks import Task, TaskScheduler  # type: ignore
    from System.Windows.Forms import (  # type: ignore
        AnchorStyles,
        Application,
        BorderStyle,
        Button,
        ControlStyles,
        Cursors,
        DialogResult,
        DockStyle,
        FlatStyle,
        Form,
        FormWindowState,
        KeyEventArgs,
        Keys,
        Label,
        MessageBox,
        MessageBoxButtons,
        MessageBoxIcon,
        MouseButtons,
        Orientation,
        Panel,
        SaveFileDialog,
        Screen,
        SplitContainer,
        TextBox,
        TextFormatFlags,
        TextRenderer,
        Timer as WinFormsTimer,
    )
    from Microsoft.Web.WebView2.Core import (  # type: ignore
        CoreWebView2PermissionState,
        CoreWebView2PreferredColorScheme,
    )
    from Microsoft.Web.WebView2.WinForms import (  # type: ignore
        CoreWebView2CreationProperties,
        WebView2,
    )

    err_holder: list[BaseException] = []

    def make_creation_props() -> Any:
        props = CoreWebView2CreationProperties()
        props.UserDataFolder = str(PROFILE_DIR)
        props.Language = "zh-CN"
        props.AdditionalBrowserArguments = (
            "--lang=zh-CN "
            "--autoplay-policy=no-user-gesture-required "
            "--disable-background-timer-throttling "
            "--disable-renderer-backgrounding "
            "--disable-backgrounding-occluded-windows "
            "--disable-features=ElasticOverscroll,CalculateNativeWinOcclusion,IntensiveWakeUpThrottling"
        )
        return props

    def run_sta() -> None:
        try:
            Application.EnableVisualStyles()
            Application.SetCompatibleTextRenderingDefault(False)

            icon_path = NEO_ROOT / "launcher" / "app.ico"
            app_icon = None
            if icon_path.exists():
                try:
                    app_icon = Icon(str(icon_path))
                except Exception:
                    app_icon = None

            form = Form()
            form.Text = "超星学习通【破解版】"
            form.Size = Size(1440, 900)
            form.MinimumSize = Size(960, 620)
            form.WindowState = FormWindowState.Maximized
            if app_icon is not None:
                form.Icon = app_icon

            splitter = SplitContainer()
            splitter.Dock = DockStyle.Fill
            splitter.Orientation = Orientation.Vertical
            splitter.SplitterWidth = 6
            # 禁用 WinForms 旧式黑白虚线拖影，改为实时跟随鼠标平滑调整左右面板宽度
            splitter.IsSplitterFixed = True
            splitter_drag = {"active": False, "hover": False, "offset": 0}

            def enable_double_buffer(ctrl: Any, enabled: bool = True) -> None:
                try:
                    prop = ctrl.GetType().GetProperty(
                        "DoubleBuffered",
                        BindingFlags.Instance | BindingFlags.NonPublic,
                    )
                    if prop is not None:
                        prop.SetValue(ctrl, enabled, None)
                except Exception:
                    pass

            def configure_chrome_paint(ctrl: Any) -> None:
                # These controls paint their entire surface, including alpha, in
                # Paint. Suppress the separate GDI background erase: it can be
                # presented as a black rectangle before the glass paint arrives.
                styles = ControlStyles.Opaque | ControlStyles.AllPaintingInWmPaint | ControlStyles.ResizeRedraw
                setter = ctrl.GetType().GetMethod(
                    "SetStyle", BindingFlags.Instance | BindingFlags.NonPublic
                )
                setter.Invoke(ctrl, Array[Object]([styles, Boolean(True)]))

            def preserve_child_surfaces(ctrl: Any) -> None:
                # A native parent must not erase the HWND surfaces hosted below
                # it. Let WebView2 retain and composite its own valid content.
                def on_created(_s: Any = None, _e: Any = None) -> None:
                    user32 = ctypes.windll.user32
                    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
                    user32.GetWindowLongW.restype = ctypes.c_long
                    user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
                    hwnd = ctypes.c_void_p(ctrl.Handle.ToInt64())
                    style = user32.GetWindowLongW(hwnd, -16)
                    user32.SetWindowLongW(hwnd, -16, style | 0x02000000)  # WS_CLIPCHILDREN

                ctrl.HandleCreated += on_created
                if ctrl.IsHandleCreated:
                    on_created()

            for native_host in (form, splitter, splitter.Panel1, splitter.Panel2):
                preserve_child_surfaces(native_host)
            configure_chrome_paint(splitter)

            # --- Left pane: themed browser toolbar + Chaoxing WebView2 ---
            nav_panel = Panel()
            nav_panel.Dock = DockStyle.Top
            nav_panel.Height = 40
            configure_chrome_paint(nav_panel)
            enable_double_buffer(nav_panel)

            def paint_chrome(g: Any) -> None:
                g.CompositingMode = CompositingMode.SourceCopy
                g.Clear(Color.Transparent if nav_palette["mica"] else nav_palette["bg_bar"])
                g.CompositingMode = CompositingMode.SourceOver

            btn_font = Font("Microsoft YaHei UI", 9.0)

            def build_squircle_path(
                x: float, y: float, w: float, h: float, radius: float, n: float = 3.0, steps: int = 10
            ) -> Any:
                """Build an anti-aliased G2-continuous squircle corner path (Apple continuous curve n≈3.0)."""
                r = max(1.0, min(radius, w * 0.48, h * 0.48))
                exp = 2.0 / n
                pts: list[Any] = []
                # 4 corners clockwise: top-right, bottom-right, bottom-left, top-left
                corners = (
                    (x + w - r, y + r, -math.pi / 2.0, 0.0),
                    (x + w - r, y + h - r, 0.0, math.pi / 2.0),
                    (x + r, y + h - r, math.pi / 2.0, math.pi),
                    (x + r, y + r, math.pi, 1.5 * math.pi),
                )
                for cx, cy, a0, a1 in corners:
                    for i in range(steps + 1):
                        ang = a0 + (a1 - a0) * (i / steps)
                        c = math.cos(ang)
                        s = math.sin(ang)
                        px = cx + math.copysign(abs(c) ** exp, c) * r
                        py = cy + math.copysign(abs(s) ** exp, s) * r
                        pts.append(PointF(Single(px), Single(py)))
                path = GraphicsPath()
                path.AddPolygon(Array[PointF](pts))
                path.CloseFigure()
                return path

            nav_palette: dict[str, Any] = {
                "mica": False,
                "drag": False,
                "bg_bar": Color.FromArgb(255, 243, 243, 243),
                "bg_btn": Color.FromArgb(255, 255, 255, 255),
                "bg_btn_hover": Color.FromArgb(255, 232, 232, 232),
                "bg_btn_down": Color.FromArgb(255, 214, 214, 214),
                "bg_input": Color.FromArgb(255, 255, 255, 255),
                "border": Color.FromArgb(255, 214, 214, 214),
                "accent": Color.FromArgb(255, 0, 103, 192),
                "fg": Color.FromArgb(255, 26, 26, 26),
            }

            def on_nav_panel_paint(_s: Any, pe: Any) -> None:
                g = pe.Graphics
                paint_chrome(g)

            nav_panel.Paint += on_nav_panel_paint

            def make_nav_btn(text: str, x: int, w: int = 68) -> Any:
                b = Button()
                b.Text = text
                b.Font = btn_font
                b.Location = Point(x, 6)
                b.Size = Size(w, 28)
                b.FlatStyle = FlatStyle.Flat
                b.FlatAppearance.BorderSize = 0
                b.TabStop = False
                configure_chrome_paint(b)
                enable_double_buffer(b)
                btn_state = {"hover": False, "down": False}

                def on_enter(_s: Any, _e: Any) -> None:
                    btn_state["hover"] = True
                    b.Invalidate()

                def on_leave(_s: Any, _e: Any) -> None:
                    btn_state["hover"] = False
                    btn_state["down"] = False
                    b.Invalidate()

                def on_down(_s: Any, _e: Any) -> None:
                    btn_state["down"] = True
                    b.Invalidate()

                def on_up(_s: Any, _e: Any) -> None:
                    btn_state["down"] = False
                    b.Invalidate()

                def on_paint(_s: Any, pe: Any) -> None:
                    g = pe.Graphics
                    paint_chrome(g)
                    g.SmoothingMode = SmoothingMode.AntiAlias
                    g.PixelOffsetMode = PixelOffsetMode.HighQuality
                    g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit
                    fill_col = (
                        nav_palette["bg_btn_down"]
                        if btn_state["down"]
                        else (nav_palette["bg_btn_hover"] if btn_state["hover"] else nav_palette["bg_btn"])
                    )
                    path = build_squircle_path(0.5, 0.5, b.Width - 1.5, b.Height - 1.5, 11.5)
                    brush = SolidBrush(fill_col)
                    pen = Pen(nav_palette["border"], Single(1.0))
                    txt_brush = SolidBrush(nav_palette["fg"])
                    sf = StringFormat()
                    sf.Alignment = StringAlignment.Center
                    sf.LineAlignment = StringAlignment.Center
                    try:
                        g.FillPath(brush, path)
                        g.DrawPath(pen, path)
                        g.DrawString(
                            b.Text,
                            b.Font,
                            txt_brush,
                            RectangleF(Single(0.0), Single(0.0), Single(b.Width), Single(b.Height)),
                            sf,
                        )
                    finally:
                        sf.Dispose()
                        txt_brush.Dispose()
                        brush.Dispose()
                        pen.Dispose()
                        path.Dispose()

                b.MouseEnter += on_enter
                b.MouseLeave += on_leave
                b.MouseDown += on_down
                b.MouseUp += on_up
                b.Paint += on_paint
                return b

            btn_back = make_nav_btn("← 后退", 6)
            btn_reload = make_nav_btn("↻ 刷新", 78)
            btn_home = make_nav_btn("⌂ 首页", 150)

            url_wrap = Panel()
            url_wrap.Location = Point(224, 6)
            url_wrap.Size = Size(480, 28)
            configure_chrome_paint(url_wrap)
            enable_double_buffer(url_wrap)
            url_focus = {"focused": False}

            def on_url_wrap_paint(_s: Any, pe: Any) -> None:
                g = pe.Graphics
                paint_chrome(g)
                g.SmoothingMode = SmoothingMode.AntiAlias
                g.PixelOffsetMode = PixelOffsetMode.HighQuality
                path = build_squircle_path(0.5, 0.5, url_wrap.Width - 1.5, url_wrap.Height - 1.5, 11.5)
                brush = SolidBrush(nav_palette["bg_input"])
                pen_col = nav_palette["accent"] if url_focus["focused"] else nav_palette["border"]
                pen_w = Single(1.5 if url_focus["focused"] else 1.0)
                pen = Pen(pen_col, pen_w)
                try:
                    g.FillPath(brush, path)
                    g.DrawPath(pen, path)
                finally:
                    brush.Dispose()
                    pen.Dispose()
                    path.Dispose()

            url_wrap.Paint += on_url_wrap_paint
            url_wrap.Resize += lambda _s, _e: url_wrap.Invalidate()

            url_box = TextBox()
            url_box.Font = btn_font
            url_box.BorderStyle = getattr(BorderStyle, "None")
            url_box.Location = Point(10, 5)
            url_box.Size = Size(460, 18)
            url_box.Text = CHAOXING_HOME_URL

            def current_dpi_scale() -> float:
                hwnd = form.Handle.ToInt64() if form.IsHandleCreated else 0
                return _get_window_dpi_scale(hwnd)

            def px(logical_px: float, scale: float | None = None) -> int:
                sc = current_dpi_scale() if scale is None else scale
                return max(1, int(round(float(logical_px) * sc)))

            def sync_nav_layout(_s: Any = None, _e: Any = None, force_repaint: bool = False) -> None:
                try:
                    # Keep the editor and its rounded surround in the same pane
                    # layout, with valid pixels before exposing added width.
                    sc = current_dpi_scale()
                    pad_r = px(6, sc)
                    inner_pad = px(10, sc)
                    w = max(px(80, sc), nav_panel.ClientSize.Width - url_wrap.Left - pad_r)
                    bw = max(px(40, sc), w - inner_pad * 2)
                    resized = url_wrap.Width != w
                    # Prepare a growing layered editor while its parent still
                    # clips to the old width. Expose it only after its added
                    # pixels have been painted; shrink the parent first.
                    if w > url_wrap.Width and url_box.Width != bw:
                        url_box.Width = bw
                        url_box.Refresh()
                    if url_wrap.Width != w:
                        url_wrap.Width = w
                    if url_box.Width != bw:
                        url_box.Width = bw
                    box_y = max(2, (url_wrap.Height - url_box.PreferredHeight) // 2)
                    if url_box.Left != inner_pad or url_box.Top != box_y:
                        url_box.Location = Point(inner_pad, box_y)
                    if force_repaint or resized:
                        # Only flush the 40 px toolbar, never either WebView2.
                        # Include the layered editor so its newly exposed area
                        # is painted in this update rather than a later WM_PAINT.
                        nav_panel.Invalidate()
                        url_wrap.Invalidate(True)
                        nav_panel.Update()
                        # UpdateWindow on the parent doesn't flush WM_PAINT for
                        # child HWNDs. Finish the rounded plate before its native
                        # layered editor can be presented at the new width.
                        url_wrap.Update()
                        # A native EDIT can retain newly sized layered pixels
                        # even when its parent has no pending paint. Explicitly
                        # invalidate the editor itself before flushing it.
                        url_box.Refresh()
                except Exception:
                    pass

            nav_panel.Resize += sync_nav_layout

            def on_url_box_handle_created(_s: Any, _e: Any) -> None:
                if url_box.IsHandleCreated:
                    _make_child_opaque_layered(url_box.Handle.ToInt64())

            url_box.HandleCreated += on_url_box_handle_created

            def on_url_got_focus(_s: Any, _e: Any) -> None:
                url_focus["focused"] = True
                url_wrap.Invalidate()

            def on_url_lost_focus(_s: Any, _e: Any) -> None:
                url_focus["focused"] = False
                url_wrap.Invalidate()

            url_box.GotFocus += on_url_got_focus
            url_box.LostFocus += on_url_lost_focus
            url_wrap.Controls.Add(url_box)

            nav_panel.Controls.Add(btn_back)
            nav_panel.Controls.Add(btn_reload)
            nav_panel.Controls.Add(btn_home)
            nav_panel.Controls.Add(url_wrap)

            chaoxing_wv = WebView2()
            chaoxing_wv.Dock = DockStyle.Fill
            chaoxing_wv.CreationProperties = make_creation_props()

            lock_banner = Label()
            lock_banner.Dock = DockStyle.Top
            lock_banner.Height = 28
            lock_banner.Visible = False
            lock_banner.Text = "任务执行中，浏览器已锁定防误触（如需操作请先点击右侧「暂停当前任务」）"
            lock_banner.TextAlign = getattr(
                __import__("System.Drawing", fromlist=["ContentAlignment"]),
                "ContentAlignment",
            ).MiddleCenter
            lock_banner.Font = Font("Microsoft YaHei UI", Single(9.0))
            lock_banner.BackColor = Color.FromArgb(224, 240, 255)
            lock_banner.ForeColor = Color.FromArgb(16, 72, 140)

            splitter.Panel1.Controls.Add(chaoxing_wv)
            splitter.Panel1.Controls.Add(lock_banner)
            splitter.Panel1.Controls.Add(nav_panel)

            # --- Right pane: HTML Control Panel WebView2 ---
            ui_wv = WebView2()
            ui_wv.Dock = DockStyle.Fill
            ui_wv.CreationProperties = make_creation_props()
            splitter.Panel2.Controls.Add(ui_wv)

            enable_double_buffer(splitter)

            def on_splitter_paint(_s: Any, pe: Any) -> None:
                if splitter.Panel1Collapsed:
                    return
                g = pe.Graphics
                rect = splitter.SplitterRectangle
                brush = SolidBrush(Color.Transparent if nav_palette["mica"] else nav_palette["border"])
                if nav_palette["mica"]:
                    g.CompositingMode = CompositingMode.SourceCopy
                try:
                    g.FillRectangle(brush, rect)
                finally:
                    brush.Dispose()
                    g.CompositingMode = CompositingMode.SourceOver
                if splitter_drag["hover"] and not splitter_drag["active"]:
                    rect = splitter.SplitterRectangle
                    if rect.Width >= 2 and rect.Height > 40:
                        g.SmoothingMode = SmoothingMode.AntiAlias
                        bar_h = min(44.0, rect.Height * 0.22)
                        bar_x = float(rect.X) + (float(rect.Width) - 2.4) * 0.5
                        bar_y = float(rect.Y) + (float(rect.Height) - bar_h) * 0.5
                        col = nav_palette["accent"]
                        path = build_squircle_path(bar_x, bar_y, 2.4, bar_h, 1.2, n=2.0)
                        brush = SolidBrush(col)
                        try:
                            g.FillPath(brush, path)
                        finally:
                            brush.Dispose()
                            path.Dispose()

            window_resize = {"active": False}

            def notify_ui_drag() -> None:
                # Only pause background animation; retain the page's existing
                # material/compositor layers throughout either resize gesture.
                active = bool(splitter_drag["active"] or window_resize["active"])
                try:
                    if ui_wv is not None and ui_wv.CoreWebView2 is not None:
                        flag = "true" if active else "false"
                        ui_wv.CoreWebView2.ExecuteScriptAsync(
                            f"window.__neoSetDragging && window.__neoSetDragging({flag});"
                        )
                except Exception:
                    pass
                try:
                    event_bus.publish("window_drag", {"active": active})
                except Exception:
                    pass

            def on_splitter_mouse_down(_s: Any, e: Any) -> None:
                if (
                    e.Button == MouseButtons.Left
                    and not splitter.Panel1Collapsed
                    and splitter.SplitterRectangle.Contains(e.Location)
                ):
                    splitter_drag["active"] = True
                    splitter_drag["hover"] = False
                    splitter_drag["offset"] = int(e.X - splitter.SplitterDistance)
                    nav_palette["drag"] = True
                    splitter.Capture = True
                    splitter.Cursor = Cursors.VSplit
                    splitter.Invalidate()
                    notify_ui_drag()

            layout_state: dict[str, Any] = {
                "user_dragged": False,
                "last_dpi": 0.0,
                "applying": False,
            }

            def apply_dpi_chrome_layout() -> float:
                """Scale left browser toolbar, buttons, URL bar, lock banner & form min size to the active monitor DPI."""
                sc = current_dpi_scale()
                try:
                    nav_h = px(40, sc)
                    btn_w = px(68, sc)
                    btn_h = px(28, sc)
                    btn_y = max(2, (nav_h - btn_h) // 2)
                    pad_x = px(6, sc)
                    gap = px(4, sc)

                    if nav_panel.Height != nav_h:
                        nav_panel.Height = nav_h
                    for idx_b, b_ctrl in enumerate((btn_back, btn_reload, btn_home)):
                        bx = pad_x + idx_b * (btn_w + gap)
                        b_ctrl.Location = Point(bx, btn_y)
                        b_ctrl.Size = Size(btn_w, btn_h)

                    url_x = pad_x + 3 * (btn_w + gap) + px(2, sc)
                    url_wrap.Location = Point(url_x, btn_y)
                    url_wrap.Height = btn_h

                    lock_h = px(28, sc)
                    if lock_banner.Height != lock_h:
                        lock_banner.Height = lock_h

                    try:
                        wa = Screen.FromControl(form).WorkingArea
                        min_w = min(px(900, sc), max(640, int(wa.Width * 0.85)))
                        min_h = min(px(560, sc), max(460, int(wa.Height * 0.85)))
                        form.MinimumSize = Size(min_w, min_h)
                    except Exception:
                        pass

                    sync_nav_layout(force_repaint=True)
                except Exception as ex:
                    log.warning(f"应用 DPI 顶栏布局失败: {ex}")
                return sc

            def apply_adaptive_splitter_layout(force_auto: bool = False, saved_dist: int = 0) -> None:
                """Auto-size right HTML control panel to a comfortable logical CSS width across any DPI/laptop screen."""
                if form.IsDisposed or splitter.Panel1Collapsed or layout_state["applying"]:
                    return
                if form.WindowState == FormWindowState.Minimized:
                    return
                total_w = int(splitter.ClientSize.Width or form.ClientSize.Width or 0)
                if total_w < 300:
                    return
                layout_state["applying"] = True
                try:
                    sc = current_dpi_scale()
                    layout_state["last_dpi"] = sc
                    split_w = px(6, sc)
                    logical_w = total_w / sc

                    # Target 350~400 logical CSS px on the right panel (never cramped on 150%/175%/200% laptop screens)
                    # while keeping at least ~56% width for Chaoxing on narrow screens.
                    target_p2_logical = min(400.0, max(350.0, logical_w * 0.29))
                    if logical_w < 980.0:
                        target_p2_logical = min(target_p2_logical, max(310.0, logical_w * 0.42))
                    target_p2_px = px(target_p2_logical, sc)

                    p2_min = min(px(320, sc), max(120, int(total_w * 0.36)))
                    p1_min = min(px(420, sc), max(160, int(total_w - p2_min - split_w - 20)))
                    p2_min = min(p2_min, max(100, int(total_w - p1_min - split_w)))
                    max_dist = max(p1_min, int(total_w - p2_min - split_w))

                    if not force_auto and saved_dist > 0:
                        target_dist = max(p1_min, min(max_dist, int(saved_dist)))
                    elif not force_auto and layout_state["user_dragged"]:
                        target_dist = max(p1_min, min(max_dist, int(splitter.SplitterDistance)))
                    else:
                        target_dist = max(p1_min, min(max_dist, int(total_w - target_p2_px - split_w)))

                    # Reset min sizes first so WinForms SplitContainer never throws InvalidOperationException on DPI/width changes
                    splitter.Panel1MinSize = 25
                    splitter.Panel2MinSize = 25
                    if splitter.SplitterWidth != split_w:
                        splitter.SplitterWidth = split_w
                    splitter.SplitterDistance = target_dist
                    splitter.Panel1MinSize = p1_min
                    splitter.Panel2MinSize = p2_min
                    sync_nav_layout()
                except Exception as ex:
                    log.warning(f"自适应分栏布局调整失败: {ex}")
                finally:
                    layout_state["applying"] = False

            def on_splitter_mouse_move(_s: Any, e: Any) -> None:
                if splitter.Panel1Collapsed:
                    return
                if splitter_drag["active"]:
                    cur_x = _coalesce_mousemove_x(
                        splitter.Handle.ToInt64() if splitter.IsHandleCreated else 0,
                        int(e.X),
                    )
                    min_d = max(120, int(splitter.Panel1MinSize))
                    max_d = max(min_d, int(splitter.ClientSize.Width - splitter.Panel2MinSize - splitter.SplitterWidth))
                    target_d = max(min_d, min(max_d, int(cur_x - splitter_drag["offset"])))
                    if target_d != splitter.SplitterDistance:
                        layout_state["user_dragged"] = True
                        try:
                            splitter.SplitterDistance = target_d
                        except Exception:
                            pass
                    return
                in_bar = splitter.SplitterRectangle.Contains(e.Location)
                splitter.Cursor = Cursors.VSplit if in_bar else Cursors.Default
                if in_bar != splitter_drag["hover"]:
                    splitter_drag["hover"] = in_bar
                    splitter.Invalidate()

            def on_splitter_drag_end(_s: Any, _e: Any) -> None:
                if not splitter_drag["active"]:
                    return
                splitter_drag["active"] = False
                try:
                    splitter.Capture = False
                except Exception:
                    pass
                nav_palette["drag"] = False
                notify_ui_drag()
                sync_nav_layout(force_repaint=True)
                splitter.Invalidate()

            def on_splitter_mouse_leave(_s: Any, _e: Any) -> None:
                if not splitter_drag["active"]:
                    splitter.Cursor = Cursors.Default
                    if splitter_drag["hover"]:
                        splitter_drag["hover"] = False
                        splitter.Invalidate()

            splitter.Paint += on_splitter_paint
            splitter.MouseDown += on_splitter_mouse_down
            splitter.MouseMove += on_splitter_mouse_move
            splitter.MouseUp += on_splitter_drag_end
            splitter.MouseCaptureChanged += on_splitter_drag_end
            splitter.MouseLeave += on_splitter_mouse_leave

            def on_window_resize_begin(_s: Any, _e: Any) -> None:
                window_resize["active"] = True
                notify_ui_drag()

            def on_window_resize_end(_s: Any, _e: Any) -> None:
                window_resize["active"] = False
                notify_ui_drag()
                if not form.IsDisposed and not splitter.Panel1Collapsed:
                    cur_sc = current_dpi_scale()
                    if abs(cur_sc - layout_state["last_dpi"]) > 0.01:
                        layout_state["user_dragged"] = False
                        apply_dpi_chrome_layout()
                        apply_adaptive_splitter_layout(force_auto=True)
                    else:
                        apply_adaptive_splitter_layout(force_auto=not layout_state["user_dragged"])

            def on_form_size_changed(_s: Any, _e: Any) -> None:
                if form.IsDisposed or form.WindowState == FormWindowState.Minimized:
                    return
                if splitter.Panel1Collapsed or splitter_drag["active"] or window_resize["active"]:
                    return
                cur_sc = current_dpi_scale()
                if abs(cur_sc - layout_state["last_dpi"]) > 0.01:
                    layout_state["user_dragged"] = False
                    apply_dpi_chrome_layout()
                    apply_adaptive_splitter_layout(force_auto=True)
                else:
                    apply_adaptive_splitter_layout(force_auto=not layout_state["user_dragged"])

            def on_dpi_changed(_s: Any, _e: Any) -> None:
                if form.IsDisposed:
                    return
                layout_state["user_dragged"] = False
                apply_dpi_chrome_layout()
                if not splitter.Panel1Collapsed:
                    apply_adaptive_splitter_layout(force_auto=True)

            form.ResizeBegin += on_window_resize_begin
            form.ResizeEnd += on_window_resize_end
            form.SizeChanged += on_form_size_changed
            try:
                form.DpiChanged += on_dpi_changed
            except Exception:
                pass

            form.Controls.Add(splitter)

            auth_forms: list[Any] = []
            task_str_action = Action[Task[String]]
            initial_theme = read_windows_theme_info()
            theme_state: dict[str, Any] = {
                "dark": initial_theme["theme"] == "dark",
                "info": initial_theme,
                "sig": json.dumps(initial_theme, sort_keys=True),
            }

            def set_wv_color_scheme(wv: Any, is_dark: bool, transparent: bool = False) -> None:
                try:
                    if transparent:
                        wv.DefaultBackgroundColor = Color.Transparent
                    else:
                        wv.DefaultBackgroundColor = (
                            Color.FromArgb(255, 32, 32, 32) if is_dark else Color.FromArgb(255, 243, 243, 243)
                        )
                    if wv.CoreWebView2 and hasattr(wv.CoreWebView2, "Profile") and wv.CoreWebView2.Profile:
                        wv.CoreWebView2.Profile.PreferredColorScheme = (
                            CoreWebView2PreferredColorScheme.Dark
                            if is_dark
                            else CoreWebView2PreferredColorScheme.Light
                        )
                except Exception:
                    pass

            def apply_native_theme(theme_info: dict[str, Any], broadcast: bool = True) -> None:
                info = dict(theme_info)
                is_dark = info.get("theme") == "dark"
                want_mica = bool(info.get("transparent"))
                effective_mica = want_mica

                if form.IsHandleCreated:
                    dwm_ok = apply_dwm_window_backdrop(
                        form.Handle.ToInt64(), is_dark, want_mica, str(info.get("material") or "mica")
                    )
                    if want_mica and not dwm_ok:
                        effective_mica = False
                        info["transparent"] = False

                theme_state["dark"] = is_dark
                theme_state["info"] = info
                theme_state["sig"] = json.dumps(info, sort_keys=True)

                ar, ag, ab = _hex_to_rgb(str(info.get("primary") or ("#60cdff" if is_dark else "#005fb8")))
                accent_col = Color.FromArgb(255, ar, ag, ab)

                # Windows 11 Fluent Design 官方中性色板
                if is_dark:
                    bg_main = Color.FromArgb(255, 32, 32, 32)       # #202020 Win11 SolidBackgroundFillColorBase
                    bg_bar = Color.FromArgb(255, 32, 32, 32)        # #202020
                    bg_btn = Color.FromArgb(225, 48, 48, 48) if effective_mica else Color.FromArgb(255, 43, 43, 43)
                    bg_btn_hover = Color.FromArgb(240, 60, 60, 60) if effective_mica else Color.FromArgb(255, 56, 56, 56)
                    bg_btn_down = Color.FromArgb(245, 70, 70, 70) if effective_mica else Color.FromArgb(255, 62, 62, 62)
                    bg_input = Color.FromArgb(255, 43, 43, 43)      # #2b2b2b (与 url_box 完全一致的不透明底色)
                    border_col = Color.FromArgb(255, 68, 68, 68)    # #444444
                    fg_text = Color.FromArgb(255, 245, 245, 245)    # #f5f5f5
                else:
                    bg_main = Color.FromArgb(255, 243, 243, 243)    # #f3f3f3 Win11 SolidBackgroundFillColorBase
                    bg_bar = Color.FromArgb(255, 243, 243, 243)     # #f3f3f3
                    bg_btn = Color.FromArgb(235, 255, 255, 255) if effective_mica else Color.FromArgb(255, 255, 255, 255)
                    bg_btn_hover = Color.FromArgb(245, 246, 246, 246) if effective_mica else Color.FromArgb(255, 232, 232, 232)
                    bg_btn_down = Color.FromArgb(255, 230, 230, 230) if effective_mica else Color.FromArgb(255, 214, 214, 214)
                    bg_input = Color.FromArgb(255, 255, 255, 255)   # #ffffff (与 url_box 完全一致的不透明底色)
                    border_col = Color.FromArgb(255, 214, 214, 214) # #d6d6d6
                    fg_text = Color.FromArgb(255, 26, 26, 26)       # #1a1a1a

                # 当 Win11 DWM Mica 云母开启时，将主窗体、分隔条、顶部导航栏与右侧面板底色设为 Color.Black (DWM Alpha=0)，
                # 并由 GDI+ SourceCopy 清除圆角外缘为 Color.Transparent，使标题栏、左侧工具栏与右侧控制面板融为无缝 Mica 一体；
                # 地址栏 TextBox 通过 WS_EX_LAYERED(Alpha=255) 隔离 GDI 透明穿透，网页 WebView2 保持不透明。
                chrome_bg = Color.Black if effective_mica else bg_bar
                form.BackColor = Color.Black if effective_mica else bg_main
                form.ForeColor = fg_text
                splitter.BackColor = Color.Black if effective_mica else border_col
                splitter.Panel1.BackColor = Color.Black if effective_mica else bg_main
                splitter.Panel2.BackColor = Color.Black if effective_mica else bg_main
                nav_panel.BackColor = chrome_bg

                nav_palette["mica"] = effective_mica
                nav_palette["bg_bar"] = bg_bar
                nav_palette["bg_btn"] = bg_btn
                nav_palette["bg_btn_hover"] = bg_btn_hover
                nav_palette["bg_btn_down"] = bg_btn_down
                nav_palette["bg_input"] = bg_input
                nav_palette["border"] = border_col
                nav_palette["accent"] = accent_col
                nav_palette["fg"] = fg_text
                # Preserve alpha on native glass; buffered GDI BitBlt loses it.
                for chrome_control in (splitter, nav_panel, btn_back, btn_reload, btn_home, url_wrap):
                    enable_double_buffer(chrome_control, not effective_mica)

                nav_panel.Invalidate()
                for btn in (btn_back, btn_reload, btn_home):
                    btn.BackColor = chrome_bg
                    btn.ForeColor = fg_text
                    btn.Invalidate()

                url_wrap.BackColor = chrome_bg
                url_wrap.Invalidate()
                url_box.BackColor = bg_input
                url_box.ForeColor = fg_text
                if url_box.IsHandleCreated:
                    _make_child_opaque_layered(url_box.Handle.ToInt64())

                set_wv_color_scheme(chaoxing_wv, is_dark, transparent=False)
                set_wv_color_scheme(ui_wv, is_dark, transparent=effective_mica)

                for dlg in list(auth_forms):
                    try:
                        if not dlg.IsDisposed:
                            dlg.BackColor = bg_main
                            if dlg.IsHandleCreated:
                                apply_dwm_window_backdrop(dlg.Handle.ToInt64(), is_dark, False)
                            for ctrl in dlg.Controls:
                                if isinstance(ctrl, WebView2):
                                    set_wv_color_scheme(ctrl, is_dark, transparent=False)
                    except Exception:
                        pass

                if broadcast:
                    event_bus.publish("theme", info)

            apply_native_theme(initial_theme, broadcast=False)

            def sync_windows_theme_if_changed() -> None:
                if form.IsDisposed or splitter_drag["active"] or window_resize["active"]:
                    return
                new_info = read_windows_theme_info()
                new_sig = json.dumps(new_info, sort_keys=True)
                if new_sig != theme_state["sig"]:
                    apply_native_theme(new_info, broadcast=True)
                # 让 GDI 控件的透明边缘在系统材质上及时重绘。
                try:
                    nav_panel.Invalidate()
                except Exception:
                    pass

            def on_user_pref_changed(_sender: Any, _args: Any) -> None:
                try:
                    if form.IsHandleCreated and not form.IsDisposed:
                        form.BeginInvoke(Action(sync_windows_theme_if_changed))
                except Exception:
                    pass

            bridge._theme_refresher = sync_windows_theme_if_changed
            SystemEvents.UserPreferenceChanged += on_user_pref_changed

            # Windows 修改主题强调色 (AccentPalette) 或“透明效果”开关时，.NET UserPreferenceChanged 不总是触发，
            # 使用轻量 2.5 秒定时器监听注册表变化，实现不重启软件即可实时跟随 Windows 颜色与毛玻璃开关。
            theme_poll_timer = WinFormsTimer()
            theme_poll_timer.Interval = 2500
            theme_poll_timer.Tick += lambda _s, _e: sync_windows_theme_if_changed()
            theme_poll_timer.Start()

            def close_all_auth_dialogs() -> None:
                for dlg in list(auth_forms):
                    try:
                        if not dlg.IsDisposed:
                            dlg.Close()
                    except Exception:
                        pass
                auth_forms.clear()

            def open_auth_dialog(url: str) -> None:
                # Reuse or replace existing auth dialog cleanly
                close_all_auth_dialogs()
                dlg = Form()
                dlg.Text = "账号登录授权（登录完成后将自动检测并关闭）"
                dlg.Size = Size(960, 700)
                if app_icon is not None:
                    dlg.Icon = app_icon
                is_dark = theme_state["dark"]
                dlg.BackColor = Color.FromArgb(255, 32, 32, 32) if is_dark else Color.FromArgb(255, 243, 243, 243)

                wv = WebView2()
                wv.Dock = DockStyle.Fill
                wv.CreationProperties = make_creation_props()
                set_wv_color_scheme(wv, is_dark, transparent=False)
                dlg.Controls.Add(wv)
                auth_forms.append(dlg)

                def on_dlg_closed(_s: Any, _e: Any) -> None:
                    if dlg in auth_forms:
                        auth_forms.remove(dlg)

                def on_auth_wv_ready(_s: Any, e: Any) -> None:
                    if e.IsSuccess and wv.CoreWebView2:
                        set_wv_color_scheme(wv, theme_state["dark"], transparent=False)
                        wv.CoreWebView2.Navigate(url)

                def on_dlg_shown(_s: Any, _e: Any) -> None:
                    if dlg.IsHandleCreated:
                        apply_dwm_window_backdrop(dlg.Handle.ToInt64(), theme_state["dark"], False)
                    wv.EnsureCoreWebView2Async(None)

                dlg.FormClosed += on_dlg_closed
                wv.CoreWebView2InitializationCompleted += on_auth_wv_ready
                dlg.Shown += on_dlg_shown
                dlg.Show(form)

            map_forms: list[Any] = []

            def close_map_pickers() -> None:
                for md in list(map_forms):
                    try:
                        if not md.IsDisposed:
                            md.Close()
                    except Exception:
                        pass
                map_forms.clear()

            def open_map_picker_dialog() -> None:
                """Open built-in login-free Chinese map picker (zero developer account, auto BD-09 conversion)."""
                close_map_pickers()
                dlg = Form()
                dlg.Text = "高德地图选点（免登录 · 搜索学校/教学楼、查看我的位置或点击地图选点）"
                dlg.Size = Size(1020, 700)
                if app_icon is not None:
                    dlg.Icon = app_icon
                is_dark = theme_state["dark"]
                dlg.BackColor = Color.FromArgb(255, 32, 32, 32) if is_dark else Color.FromArgb(255, 243, 243, 243)

                wv = WebView2()
                wv.Dock = DockStyle.Fill
                wv.CreationProperties = make_creation_props()
                set_wv_color_scheme(wv, is_dark, transparent=False)
                dlg.Controls.Add(wv)
                map_forms.append(dlg)

                def on_web_msg(_s: Any, args: Any) -> None:
                    try:
                        raw = str(args.TryGetWebMessageAsString() or "").strip()
                        if raw == "close_map_picker" and not dlg.IsDisposed:
                            dlg.Close()
                    except Exception:
                        pass

                def on_map_permission(_s: Any, args: Any) -> None:
                    try:
                        uri = str(args.Uri or "").lower()
                        if uri.startswith("http://127.0.0.1") or uri.startswith("http://localhost"):
                            args.State = CoreWebView2PermissionState.Allow
                    except Exception:
                        pass

                def on_map_wv_ready(_s: Any, e: Any) -> None:
                    if not (e.IsSuccess and wv.CoreWebView2):
                        return
                    core = wv.CoreWebView2
                    core.Settings.IsStatusBarEnabled = False
                    set_wv_color_scheme(wv, theme_state["dark"], transparent=False)
                    core.PermissionRequested += on_map_permission
                    core.WebMessageReceived += on_web_msg
                    picker_url = ui_url.rstrip("/") + "/map-picker.html"
                    core.Navigate(picker_url)

                def on_map_shown(_s: Any, _e: Any) -> None:
                    if dlg.IsHandleCreated:
                        apply_dwm_window_backdrop(dlg.Handle.ToInt64(), theme_state["dark"], False)
                    wv.EnsureCoreWebView2Async(None)

                def on_map_closed(_s: Any, _e: Any) -> None:
                    if dlg in map_forms:
                        map_forms.remove(dlg)

                dlg.FormClosed += on_map_closed
                wv.CoreWebView2InitializationCompleted += on_map_wv_ready
                dlg.Shown += on_map_shown
                dlg.Show(form)

            def on_chaoxing_ready(_sender: Any, e: Any) -> None:
                if not e.IsSuccess:
                    ex = getattr(e, "InitializationException", "未知错误")
                    log.error(f"学习通 WebView2 初始化失败: {ex}")
                    MessageBox.Show(
                        f"初始化系统 Edge WebView2 失败，请确认已安装 Edge WebView2 Runtime。\n\n详情：{ex}",
                        "WebView2 初始化失败",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error,
                    )
                    return

                core = chaoxing_wv.CoreWebView2
                core.Settings.AreDefaultContextMenusEnabled = True
                core.Settings.IsStatusBarEnabled = False
                try:
                    core.IsMuted = bridge.get_muted()
                except Exception:
                    pass
                set_wv_color_scheme(chaoxing_wv, theme_state["dark"])

                def on_new_window(_s: Any, args: Any) -> None:
                    args.Handled = True
                    uri = str(args.Uri or "")
                    if uri:
                        core.Navigate(uri)

                def on_source_changed(_s: Any, _args: Any) -> None:
                    u = str(core.Source or "")
                    url_box.Text = u
                    bridge.set_current_url(u)
                    controller.on_url_changed(u)

                def on_nav_completed(_s: Any, args: Any) -> None:
                    if args.IsSuccess:
                        u = str(core.Source or "")
                        bridge.set_current_url(u)
                        controller.on_page_loaded(u)

                def on_frame_created(_s: Any, args: Any) -> None:
                    bridge.register_frame(args.Frame)

                core.NewWindowRequested += on_new_window
                core.SourceChanged += on_source_changed
                core.NavigationCompleted += on_nav_completed
                core.FrameCreated += on_frame_created

                sync_scheduler = TaskScheduler.FromCurrentSynchronizationContext()
                bridge.attach(
                    form,
                    chaoxing_wv,
                    Action,
                    task_str_action,
                    sync_scheduler,
                    open_auth_dialog,
                    close_all_auth_dialogs,
                    open_map_picker_dialog,
                )

                # 开启 Chromium 底层永久焦点仿真（即使窗口切至后台或最小化，内核仍视页面为前台聚焦状态）
                try:
                    core.CallDevToolsProtocolMethodAsync(
                        "Emulation.setFocusEmulationEnabled",
                        json.dumps({"enabled": True}),
                    )
                except Exception as cdp_ex:
                    log.warning(f"开启 WebView2 焦点仿真失败（将回退纯脚本保护）: {cdp_ex}")

                # 在首次导航前注册 document_start 注入脚本（覆盖主页面与所有嵌套 iframe，早于学习通任何脚本执行）
                def _after_init_script(_task: Any) -> None:
                    try:
                        if not form.IsDisposed and chaoxing_wv.CoreWebView2:
                            chaoxing_wv.CoreWebView2.Navigate(CHAOXING_HOME_URL)
                    except Exception as nav_ex:
                        log.error(f"初始导航失败: {nav_ex}")

                try:
                    init_task = core.AddScriptToExecuteOnDocumentCreatedAsync(build_always_foreground_init_js())
                    init_task.ContinueWith(task_str_action(_after_init_script), sync_scheduler)
                except Exception as init_ex:
                    log.warning(f"注册 document_start 前台保活脚本失败: {init_ex}")
                    core.Navigate(CHAOXING_HOME_URL)

                event_bus.emit_log("系统 Edge WebView2 内核已就绪（已启用底层永久前台伪装与防切窗暂停保护）。")

            def on_ui_ready(_sender: Any, e: Any) -> None:
                if not e.IsSuccess:
                    ex = getattr(e, "InitializationException", "未知错误")
                    log.error(f"HTML 控制面板 WebView2 初始化失败: {ex}")
                    return
                ui_wv.CoreWebView2.Settings.IsStatusBarEnabled = False

                def on_ui_permission(_s: Any, args: Any) -> None:
                    try:
                        uri = str(args.Uri or "").lower()
                        if uri.startswith("http://127.0.0.1") or uri.startswith("http://localhost"):
                            args.State = CoreWebView2PermissionState.Allow
                    except Exception:
                        pass

                ui_wv.CoreWebView2.PermissionRequested += on_ui_permission
                set_wv_color_scheme(
                    ui_wv,
                    theme_state["dark"],
                    transparent=bool(theme_state["info"].get("transparent")),
                )
                ui_wv.CoreWebView2.Navigate(ui_url)
                log.info(f"HTML 控制面板已加载: {ui_url}")

            chaoxing_wv.CoreWebView2InitializationCompleted += on_chaoxing_ready
            ui_wv.CoreWebView2InitializationCompleted += on_ui_ready

            onboarding_ui_state = {
                "fullscreen": False,
                "saved_distance": 0,
                "chaoxing_started": False,
            }

            def ensure_chaoxing_started() -> None:
                if onboarding_ui_state["chaoxing_started"]:
                    return
                onboarding_ui_state["chaoxing_started"] = True
                try:
                    chaoxing_wv.EnsureCoreWebView2Async(None)
                except Exception:
                    pass

            def set_onboarding_fullscreen(active: bool) -> None:
                want = bool(active)
                try:
                    if form.IsDisposed:
                        return
                    if want:
                        if not splitter.Panel1Collapsed and splitter.SplitterDistance > 0:
                            onboarding_ui_state["saved_distance"] = int(splitter.SplitterDistance)
                        onboarding_ui_state["fullscreen"] = True
                        splitter.Panel1Collapsed = True
                    else:
                        onboarding_ui_state["fullscreen"] = False
                        splitter.Panel1Collapsed = False
                        saved = onboarding_ui_state["saved_distance"]
                        apply_dpi_chrome_layout()
                        apply_adaptive_splitter_layout(
                            force_auto=(saved <= 0 or not layout_state["user_dragged"]),
                            saved_dist=saved,
                        )
                        ensure_chaoxing_started()
                except Exception as ob_ex:
                    log.warning(f"切换引导全屏布局失败: {ob_ex}")

            def save_text_file_dialog(default_name: str, content: str, title: str = "导出调试日志") -> dict[str, Any]:
                if form.IsDisposed:
                    return {"saved": False, "cancelled": True}
                dlg = SaveFileDialog()
                try:
                    dlg.Title = title or "导出调试日志"
                    dlg.FileName = default_name or "xxtcracked_debug.log"
                    dlg.DefaultExt = "log"
                    dlg.Filter = "调试日志 (*.log;*.txt)|*.log;*.txt|所有文件 (*.*)|*.*"
                    dlg.AddExtension = True
                    dlg.OverwritePrompt = True
                    try:
                        desktop_dir = str(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory) or "")
                        if desktop_dir and Path(desktop_dir).exists():
                            dlg.InitialDirectory = desktop_dir
                    except Exception:
                        pass
                    res = dlg.ShowDialog(form)
                    if res != DialogResult.OK or not str(dlg.FileName or "").strip():
                        return {"saved": False, "cancelled": True}
                    out_path = Path(str(dlg.FileName))
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text(content, encoding="utf-8")
                    return {"saved": True, "cancelled": False, "path": str(out_path)}
                finally:
                    try:
                        dlg.Dispose()
                    except Exception:
                        pass

            def on_shown(_s: Any, _e: Any) -> None:
                apply_native_theme(read_windows_theme_info(), broadcast=False)
                bridge.attach_shell_handlers(
                    form,
                    Action,
                    open_auth_dialog,
                    close_all_auth_dialogs,
                    open_map_picker_dialog,
                    set_onboarding_fullscreen,
                    save_text_file_dialog,
                )
                need_onboarding = not bool(load_config().get("onboarding_completed", False))
                layout_state["user_dragged"] = False
                apply_dpi_chrome_layout()
                if need_onboarding:
                    # 首次启动直接以窗口内全屏展示使用教程，零左侧网页闪烁
                    onboarding_ui_state["fullscreen"] = True
                    splitter.Panel1Collapsed = True
                else:
                    apply_adaptive_splitter_layout(force_auto=True)
                    ensure_chaoxing_started()
                ui_wv.EnsureCoreWebView2Async(None)

            btn_back.Click += lambda _s, _e: bridge.go_back()
            btn_reload.Click += lambda _s, _e: bridge.reload()
            btn_home.Click += lambda _s, _e: bridge.navigate(CHAOXING_HOME_URL)

            def on_url_keydown(_s: Any, e: KeyEventArgs) -> None:
                if e.KeyCode == Keys.Enter:
                    e.SuppressKeyPress = True
                    txt = str(url_box.Text or "").strip()
                    if txt:
                        if "://" not in txt:
                            txt = "https://" + txt
                        bridge.navigate(txt)

            url_box.KeyDown += on_url_keydown
            form.Shown += on_shown

            # Lock left-pane Chaoxing WebView2 while a task is actively running (and NOT paused)
            browser_lock_state = {"locked": False}

            def sync_browser_lock_state(_s: Any = None, _e: Any = None) -> None:
                if form.IsDisposed:
                    return
                try:
                    ts = controller.get_task_state()
                    should_lock = bool(ts.get("running")) and not bool(ts.get("paused"))
                    if should_lock != browser_lock_state["locked"]:
                        browser_lock_state["locked"] = should_lock
                        chaoxing_wv.Enabled = not should_lock
                        nav_panel.Enabled = not should_lock
                        lock_banner.Visible = should_lock
                except Exception:
                    pass

            browser_lock_timer = WinFormsTimer()
            browser_lock_timer.Interval = 180
            browser_lock_timer.Tick += sync_browser_lock_state
            browser_lock_timer.Start()

            def on_closing(_s: Any, _e: Any) -> None:
                try:
                    browser_lock_timer.Stop()
                    browser_lock_timer.Dispose()
                except Exception:
                    pass
                try:
                    theme_poll_timer.Stop()
                    theme_poll_timer.Dispose()
                except Exception:
                    pass
                try:
                    SystemEvents.UserPreferenceChanged -= on_user_pref_changed
                except Exception:
                    pass
                close_all_auth_dialogs()
                close_map_pickers()
                controller.stop_solve()
                if on_close:
                    try:
                        on_close()
                    except Exception:
                        pass

            form.FormClosing += on_closing
            Application.Run(form)
        except BaseException as exc:
            err_holder.append(exc)

    sta_thread = NetThread(ThreadStart(run_sta))
    sta_thread.SetApartmentState(ApartmentState.STA)
    sta_thread.Start()
    sta_thread.Join()

    if err_holder:
        raise err_holder[0]
