"""macOS AppKit + WKWebView dual-pane desktop shell (Safari-style toolbar + macOS 26 Liquid Glass).

1:1 functional parity with desktop/webview2_shell.py while sharing 100% of core/ and web/:
- Native macOS window with FullSizeContentView unified Safari-style toolbar (traffic lights +
  SF Symbols navigation buttons + capsule address bar)
- Live sync with macOS Dark/Light appearance, system Accent Color, Reduce Transparency, and
  Reduce Motion accessibility preferences
- Selectable native NSVisualEffectView material (mapped to existing ui_material config) composited
  behind the transparent right-side HTML control panel WKWebView
- Left pane : Chaoxing WKWebView (persistent cookies, cross-origin nested iframe registry via
  WKFrameInfo, native WKWebView snapshot + Quartz crop, software-level mute, App Nap inhibition)
- Right pane: Shared responsive HTML/CSS/JS control frontend served by core.server
- Native OAuth popup window, built-in map picker window, NSSavePanel log exporter, onboarding
  fullscreen layout toggle, and task-running browser lock overlay
"""

from __future__ import annotations

import json
import threading
import webbrowser
from pathlib import Path
from typing import Any

from core.bridge import BrowserBridge, CHAOXING_HOME_URL, FrameInfo, PipelineController
from core.config import load_config
from core.paths import NEO_ROOT, event_bus, log
from core.scripts import build_always_foreground_init_js


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02x}{max(0, min(255, int(g))):02x}{max(0, min(255, int(b))):02x}"


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = (hex_color or "").strip().lstrip("#")
    if len(h) == 6:
        try:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        except ValueError:
            pass
    return 0, 122, 255


def _mix_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], ratio: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, float(ratio)))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _contrast_text_for_rgb(r: int, g: int, b: int) -> str:
    def _lin(ch: int) -> float:
        s = ch / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    lum = 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.722 * _lin(b)
    return "#000000" if lum > 0.32 else "#ffffff"


def is_macos_dark_mode() -> bool:
    try:
        from AppKit import NSApp, NSAppearanceNameDarkAqua, NSUserDefaults  # type: ignore

        if NSApp is not None:
            app_appearance = NSApp.effectiveAppearance()
            if app_appearance is not None:
                best = app_appearance.bestMatchFromAppearancesWithNames_(
                    ["NSAppearanceNameAqua", NSAppearanceNameDarkAqua]
                )
                if best is not None:
                    return "Dark" in str(best)
        style = NSUserDefaults.standardUserDefaults().stringForKey_("AppleInterfaceStyle")
        return str(style or "").lower() == "dark"
    except Exception:
        return False


def is_macos_transparency_enabled() -> bool:
    try:
        from AppKit import NSWorkspace  # type: ignore

        return not bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency())
    except Exception:
        return True


def is_macos_animations_enabled() -> bool:
    try:
        from AppKit import NSWorkspace  # type: ignore

        return not bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    except Exception:
        return True


def read_macos_accent_rgb() -> tuple[int, int, int]:
    """Read live macOS system Accent Color via NSColor.controlAccentColor()."""
    try:
        from AppKit import NSColor, NSColorSpace  # type: ignore

        col = NSColor.controlAccentColor()
        if col is not None:
            srgb = col.colorUsingColorSpace_(NSColorSpace.sRGBColorSpace())
            if srgb is not None:
                r = int(round(float(srgb.redComponent()) * 255.0))
                g = int(round(float(srgb.greenComponent()) * 255.0))
                b = int(round(float(srgb.blueComponent()) * 255.0))
                return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))
    except Exception:
        pass
    return (0, 122, 255)  # Apple System Blue fallback


def read_macos_theme_info() -> dict[str, Any]:
    """Assemble full macOS theme payload matching the exact schema expected by web/app.js."""
    is_dark = is_macos_dark_mode()
    can_glass = is_macos_transparency_enabled()
    base_rgb = read_macos_accent_rgb()

    pal = {
        "light3": _rgb_to_hex(*_mix_rgb(base_rgb, (255, 255, 255), 0.72)),
        "light2": _rgb_to_hex(*_mix_rgb(base_rgb, (255, 255, 255), 0.32)),
        "light1": _rgb_to_hex(*_mix_rgb(base_rgb, (255, 255, 255), 0.14)),
        "base": _rgb_to_hex(*base_rgb),
        "dark1": _rgb_to_hex(*_mix_rgb(base_rgb, (0, 0, 0), 0.12)),
        "dark2": _rgb_to_hex(*_mix_rgb(base_rgb, (0, 0, 0), 0.24)),
        "dark3": _rgb_to_hex(*_mix_rgb(base_rgb, (0, 0, 0), 0.42)),
    }

    if is_dark:
        primary_hex = pal["light1"]
        hover_hex = pal["light2"]
        text_accent_hex = pal["light2"]
    else:
        primary_hex = pal["base"]
        hover_hex = pal["dark1"]
        text_accent_hex = pal["dark1"]

    pr, pg, pb = _hex_to_rgb(primary_hex)
    on_primary = _contrast_text_for_rgb(pr, pg, pb)
    return {
        "platform": "macos",
        "theme": "dark" if is_dark else "light",
        "material": load_config().get("ui_material", "mica"),
        "transparent": can_glass,
        "animations": is_macos_animations_enabled(),
        "accent": pal["base"],
        "primary": primary_hex,
        "primary_hover": hover_hex,
        "text_accent": text_accent_hex,
        "on_primary": on_primary,
        "primary_rgb": f"{pr}, {pg}, {pb}",
        "palette": pal,
    }


def _objc_to_python(val: Any) -> Any:
    """Recursively convert Foundation/ObjC values returned by WKWebView into JSON-serializable Python types."""
    if val is None:
        return None
    if isinstance(val, (bool, int, float, str)):
        return val
    try:
        from Foundation import NSArray, NSDictionary, NSNull, NSNumber, NSString  # type: ignore

        if isinstance(val, NSNull):
            return None
        if isinstance(val, NSString):
            return str(val)
        if isinstance(val, NSNumber):
            obj_type = getattr(val, "objCType", lambda: b"")()
            if obj_type in (b"c", b"B"):
                return bool(val.boolValue())
            iv = int(val.longLongValue())
            fv = float(val.doubleValue())
            return iv if float(iv) == fv else fv
        if isinstance(val, NSDictionary):
            return {str(k): _objc_to_python(val[k]) for k in val.allKeys()}
        if isinstance(val, NSArray):
            return [_objc_to_python(item) for item in val]
    except Exception:
        pass
    if isinstance(val, dict):
        return {str(k): _objc_to_python(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_objc_to_python(v) for v in val]
    return str(val)


def _cgimage_to_png_bytes(cg_image: Any) -> bytes | None:
    """Encode a Quartz CGImageRef to PNG bytes using ImageIO (zero Pillow dependency)."""
    try:
        import Quartz  # type: ignore
        from Foundation import NSMutableData  # type: ignore

        data = NSMutableData.data()
        dest = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
        if dest is None:
            return None
        Quartz.CGImageDestinationAddImage(dest, cg_image, None)
        if not Quartz.CGImageDestinationFinalize(dest):
            return None
        return bytes(data)
    except Exception:
        return None


def _cgimage_looks_blank(cg_image: Any) -> bool:
    """Fast grid-sample check to detect blank/solid-color cropped snapshots (mirrors Windows logic)."""
    try:
        import Quartz  # type: ignore

        bw = int(Quartz.CGImageGetWidth(cg_image))
        bh = int(Quartz.CGImageGetHeight(cg_image))
        if bw < 4 or bh < 4:
            return True
        sw, sh = min(24, bw), min(18, bh)
        cs = Quartz.CGColorSpaceCreateDeviceRGB()
        buf = bytearray(sw * sh * 4)
        ctx = Quartz.CGBitmapContextCreate(
            buf,
            sw,
            sh,
            8,
            sw * 4,
            cs,
            Quartz.kCGImageAlphaPremultipliedLast | Quartz.kCGBitmapByteOrder32Big,
        )
        if ctx is None:
            return False
        Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, sw, sh), cg_image)
        r0, g0, b0 = buf[0], buf[1], buf[2]
        diff = 0
        for i in range(0, len(buf), 4):
            if abs(buf[i] - r0) + abs(buf[i + 1] - g0) + abs(buf[i + 2] - b0) > 25:
                diff += 1
                if diff >= 8:
                    return False
        return True
    except Exception:
        return False


def build_macos_hig_dock_icon(logo_path: Path, size: int = 1024) -> bytes | None:
    """Render logo.png into an Apple macOS HIG-compliant icon (82.4% inner squircle + ~10% transparent padding)."""
    try:
        import Quartz  # type: ignore
        from Foundation import NSData  # type: ignore

        raw = logo_path.read_bytes()
        ns_data = NSData.dataWithBytes_length_(raw, len(raw))
        src = Quartz.CGImageSourceCreateWithData(ns_data, None)
        if src is None:
            return None
        cg_logo = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
        if cg_logo is None:
            return None

        cs = Quartz.CGColorSpaceCreateDeviceRGB()
        ctx = Quartz.CGBitmapContextCreate(
            None,
            size,
            size,
            8,
            size * 4,
            cs,
            Quartz.kCGImageAlphaPremultipliedLast | Quartz.kCGBitmapByteOrder32Big,
        )
        if ctx is None:
            return None

        # Apple macOS HIG: 824x824 artboard centered inside 1024x1024 canvas (~9.8% margin each side)
        inner = round(size * 0.805)
        offset = (size - inner) / 2.0
        radius = round(inner * 0.225)
        rect = Quartz.CGRectMake(offset, offset, inner, inner)

        # Subtle Apple Dock drop shadow
        Quartz.CGContextSaveGState(ctx)
        Quartz.CGContextSetShadowWithColor(
            ctx,
            Quartz.CGSizeMake(0.0, -size * 0.012),
            size * 0.022,
            Quartz.CGColorCreateGenericRGB(0.0, 0.0, 0.0, 0.30),
        )
        path = Quartz.CGPathCreateWithRoundedRect(rect, radius, radius, None)
        Quartz.CGContextAddPath(ctx, path)
        Quartz.CGContextSetRGBFillColor(ctx, 0.0, 0.0, 0.0, 1.0)
        Quartz.CGContextFillPath(ctx)
        Quartz.CGContextRestoreGState(ctx)

        # Clip to rounded rect and draw logo crisply
        Quartz.CGContextSaveGState(ctx)
        Quartz.CGContextAddPath(ctx, path)
        Quartz.CGContextClip(ctx)
        Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationHigh)
        Quartz.CGContextDrawImage(ctx, rect, cg_logo)
        Quartz.CGContextRestoreGState(ctx)

        out_img = Quartz.CGBitmapContextCreateImage(ctx)
        return _cgimage_to_png_bytes(out_img) if out_img is not None else None
    except Exception:
        return None


def stitch_pngs_vertically_quartz(png_slices: list[bytes]) -> bytes | None:
    """Stitch multiple PNG byte slices vertically using macOS Quartz/CoreGraphics."""
    valid = [p for p in (png_slices or []) if p]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]
    try:
        import Quartz  # type: ignore
        from Foundation import NSData  # type: ignore

        cg_imgs = []
        for raw in valid:
            ns_data = NSData.dataWithBytes_length_(raw, len(raw))
            src = Quartz.CGImageSourceCreateWithData(ns_data, None)
            if src is None:
                continue
            cg = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
            if cg is not None and Quartz.CGImageGetWidth(cg) > 0 and Quartz.CGImageGetHeight(cg) > 0:
                cg_imgs.append(cg)
        if not cg_imgs:
            return valid[0]

        max_w = max(int(Quartz.CGImageGetWidth(im)) for im in cg_imgs)
        total_h = sum(int(Quartz.CGImageGetHeight(im)) for im in cg_imgs)
        scale = min(1.0, 4800.0 / max(1, total_h))
        out_w = max(1, int(round(max_w * scale)))
        out_h = max(1, int(round(total_h * scale)))

        cs = Quartz.CGColorSpaceCreateDeviceRGB()
        ctx = Quartz.CGBitmapContextCreate(
            None,
            out_w,
            out_h,
            8,
            out_w * 4,
            cs,
            Quartz.kCGImageAlphaPremultipliedLast | Quartz.kCGBitmapByteOrder32Big,
        )
        if ctx is None:
            return valid[0]

        Quartz.CGContextSetRGBFillColor(ctx, 1.0, 1.0, 1.0, 1.0)
        Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, out_w, out_h))
        Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationHigh)

        cur_top = 0.0
        for im in cg_imgs:
            dw = max(1.0, float(Quartz.CGImageGetWidth(im)) * scale)
            dh = max(1.0, float(Quartz.CGImageGetHeight(im)) * scale)
            y = float(out_h) - cur_top - dh
            Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0.0, y, dw, dh), im)
            cur_top += dh

        stitched = Quartz.CGBitmapContextCreateImage(ctx)
        if stitched is None:
            return valid[0]
        return _cgimage_to_png_bytes(stitched) or valid[0]
    except Exception:
        return valid[0]


_FRAME_REGISTRY_INIT_JS = r"""
(function () {
  if (window.__neoFrameRegInstalled) return;
  window.__neoFrameRegInstalled = true;
  var fid = "f_" + Math.random().toString(36).slice(2) + "_" + Date.now().toString(36);
  window.__neoFrameId = fid;
  function post(eventName) {
    try {
      if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.neoFrame) {
        window.webkit.messageHandlers.neoFrame.postMessage({
          event: eventName,
          frameId: fid,
          name: String(window.name || ""),
          url: String(location.href || ""),
          isMain: window.top === window
        });
      }
    } catch (e) {}
  }
  post("register");
  window.addEventListener("DOMContentLoaded", function () { post("register"); }, { once: true });
  window.addEventListener("pagehide", function () { post("unregister"); });
  window.addEventListener("unload", function () { post("unregister"); });
})();
"""


class MacWKWebViewBridge(BrowserBridge):
    """Implements BrowserBridge against the left-pane macOS WKWebView control."""

    platform_name = "macos_wkwebview"

    def __init__(self) -> None:
        self._window: Any = None
        self._chaoxing_wv: Any = None
        self._dispatcher: Any = None
        self._ready = threading.Event()
        self._frames_lock = threading.Lock()
        self._frames: dict[str, dict[str, Any]] = {}
        self._current_url: str = CHAOXING_HOME_URL
        self._auth_opener: Any = None
        self._auth_closer: Any = None
        self._map_picker_opener: Any = None
        self._onboarding_toggler: Any = None
        self._file_saver: Any = None
        self._theme_refresher: Any = None
        self._muted: bool = bool(load_config().get("browser_muted", True))

    def attach_shell_handlers(
        self,
        window: Any,
        dispatcher: Any,
        auth_opener: Any,
        auth_closer: Any,
        map_picker_opener: Any,
        onboarding_toggler: Any,
        file_saver: Any = None,
    ) -> None:
        self._window = window
        self._dispatcher = dispatcher
        self._auth_opener = auth_opener
        self._auth_closer = auth_closer
        self._map_picker_opener = map_picker_opener
        self._onboarding_toggler = onboarding_toggler
        self._file_saver = file_saver

    def attach_webview(self, chaoxing_wv: Any) -> None:
        self._chaoxing_wv = chaoxing_wv
        self._ready.set()

    def register_frame(self, fid: str, frame_info: Any, name: str = "", url: str = "") -> None:
        if not fid or frame_info is None:
            return
        with self._frames_lock:
            self._frames[fid] = {
                "frame": frame_info,
                "name": name or f"frame#{fid[:8]}",
                "url": url or "",
            }

    def unregister_frame(self, fid: str) -> None:
        if not fid:
            return
        with self._frames_lock:
            self._frames.pop(fid, None)

    def clear_subframes(self) -> None:
        with self._frames_lock:
            self._frames.clear()

    def set_current_url(self, url: str) -> None:
        if url:
            self._current_url = url

    def get_system_theme(self) -> str:
        return "dark" if is_macos_dark_mode() else "light"

    def get_system_theme_info(self) -> dict[str, Any]:
        return read_macos_theme_info()

    def refresh_appearance(self) -> None:
        if self._theme_refresher:
            self._run_on_main(self._theme_refresher)

    def is_available(self) -> bool:
        return self._ready.is_set() and self._chaoxing_wv is not None

    def _run_on_main(self, fn: Any) -> None:
        if self._dispatcher is None:
            return
        self._dispatcher.run(fn)

    def navigate(self, url: str) -> None:
        def _go() -> None:
            if self._chaoxing_wv is None or not url:
                return
            from Foundation import NSURL, NSURLRequest  # type: ignore

            ns_url = NSURL.URLWithString_(url)
            if ns_url is not None:
                self._chaoxing_wv.loadRequest_(NSURLRequest.requestWithURL_(ns_url))

        self._run_on_main(_go)

    def go_back(self) -> None:
        def _act() -> None:
            if self._chaoxing_wv is not None and self._chaoxing_wv.canGoBack():
                self._chaoxing_wv.goBack()

        self._run_on_main(_act)

    def go_forward(self) -> None:
        def _act() -> None:
            if self._chaoxing_wv is not None and self._chaoxing_wv.canGoForward():
                self._chaoxing_wv.goForward()

        self._run_on_main(_act)

    def reload(self) -> None:
        def _act() -> None:
            if self._chaoxing_wv is not None:
                self._chaoxing_wv.reload()

        self._run_on_main(_act)

    def get_url(self) -> str:
        return self._current_url

    def list_frames(self) -> list[FrameInfo]:
        frames: list[FrameInfo] = [
            FrameInfo(frame_id="main", name="mainFrame", url=self._current_url, is_main=True)
        ]
        with self._frames_lock:
            for fid, entry in list(self._frames.items()):
                frames.append(
                    FrameInfo(
                        frame_id=fid,
                        name=str(entry.get("name") or f"frame#{fid[:8]}"),
                        url=str(entry.get("url") or ""),
                        is_main=False,
                    )
                )
        return frames

    def eval_js(self, script: str, frame_id: str | None = None, timeout: float = 15.0) -> Any:
        if not self._ready.wait(timeout=10.0):
            raise RuntimeError("WKWebView 尚未初始化完成")
        if self._chaoxing_wv is None:
            raise RuntimeError("主窗口已关闭")

        target_frame = None
        if frame_id and frame_id != "main":
            with self._frames_lock:
                entry = self._frames.get(frame_id)
                target_frame = entry["frame"] if entry else None
            if target_frame is None:
                raise RuntimeError(f"子 Frame 不存在或已销毁: {frame_id}")

        done = threading.Event()
        box: dict[str, Any] = {"value": None, "error": None}

        def _invoke() -> None:
            try:
                from WebKit import WKContentWorld  # type: ignore

                def _on_complete(result: Any, error: Any) -> None:
                    try:
                        if error is not None:
                            err_str = str(error)
                            if frame_id and frame_id != "main" and ("WKErrorDomain" in err_str or "frame" in err_str.lower()):
                                self.unregister_frame(frame_id)
                            box["error"] = RuntimeError(err_str)
                        else:
                            py_val = _objc_to_python(result)
                            box["value"] = json.dumps(py_val, ensure_ascii=False)
                    except Exception as ex:
                        box["error"] = ex
                    finally:
                        done.set()

                if target_frame is not None and hasattr(
                    self._chaoxing_wv, "evaluateJavaScript_inFrame_inContentWorld_completionHandler_"
                ):
                    self._chaoxing_wv.evaluateJavaScript_inFrame_inContentWorld_completionHandler_(
                        script,
                        target_frame,
                        WKContentWorld.pageWorld(),
                        _on_complete,
                    )
                else:
                    self._chaoxing_wv.evaluateJavaScript_completionHandler_(script, _on_complete)
            except Exception as ex:
                box["error"] = ex
                done.set()

        self._run_on_main(_invoke)
        if not done.wait(timeout=timeout):
            raise TimeoutError(f"WKWebView JS 执行超时 ({timeout}s)")
        if box["error"] is not None:
            raise RuntimeError(str(box["error"]))
        return box["value"]

    def capture_rect_png(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        vw: float = 0.0,
        vh: float = 0.0,
    ) -> bytes | None:
        if width < 10 or height < 10:
            return None
        if not self._ready.wait(timeout=10.0) or self._chaoxing_wv is None:
            return None

        done = threading.Event()
        holder: dict[str, Any] = {"bytes": None}

        def _snap() -> None:
            try:
                import Quartz  # type: ignore
                from WebKit import WKSnapshotConfiguration  # type: ignore

                cfg = WKSnapshotConfiguration.alloc().init()
                bounds = self._chaoxing_wv.bounds()
                cfg.setRect_(bounds)

                def _on_snap(ns_image: Any, error: Any) -> None:
                    try:
                        if error is not None or ns_image is None:
                            return
                        cg_full = ns_image.CGImageForProposedRect_context_hints_(None, None, None)
                        if isinstance(cg_full, tuple):
                            cg_full = cg_full[0]
                        if cg_full is None:
                            return
                        img_w = int(Quartz.CGImageGetWidth(cg_full))
                        img_h = int(Quartz.CGImageGetHeight(cg_full))
                        if img_w <= 0 or img_h <= 0:
                            return

                        full_png = _cgimage_to_png_bytes(cg_full)
                        scale_x = (img_w / vw) if vw and vw > 50 else (img_w / max(1.0, float(bounds.size.width)))
                        scale_y = (img_h / vh) if vh and vh > 50 else scale_x

                        cx = max(0, min(img_w - 20, int(x * scale_x)))
                        cy = max(0, min(img_h - 20, int(y * scale_y)))
                        cw = max(20, min(img_w - cx, int(width * scale_x)))
                        ch = max(20, min(img_h - cy, int(height * scale_y)))

                        cg_crop = Quartz.CGImageCreateWithImageInRect(
                            cg_full, Quartz.CGRectMake(cx, cy, cw, ch)
                        )
                        if cg_crop is None or _cgimage_looks_blank(cg_crop):
                            holder["bytes"] = full_png
                            return
                        holder["bytes"] = _cgimage_to_png_bytes(cg_crop) or full_png
                    except Exception as ex:
                        log.warning(f"WKWebView 截图裁剪失败: {ex}")
                    finally:
                        done.set()

                self._chaoxing_wv.takeSnapshotWithConfiguration_completionHandler_(cfg, _on_snap)
            except Exception as ex:
                log.warning(f"WKWebView 截图调用失败: {ex}")
                done.set()

        self._run_on_main(_snap)
        done.wait(timeout=15.0)
        return holder["bytes"]

    def stitch_pngs_vertically(self, png_slices: list[bytes]) -> bytes | None:
        return stitch_pngs_vertically_quartz(png_slices)

    def open_external_url(self, url: str) -> None:
        if url:
            webbrowser.open(url)

    def open_auth_url(self, url: str) -> None:
        if not url:
            return
        if self._auth_opener:
            self._run_on_main(lambda: self._auth_opener(url))
        else:
            self.open_external_url(url)

    def close_auth_window(self) -> None:
        if self._auth_closer:
            self._run_on_main(self._auth_closer)

    def get_chaoxing_cookies(self, timeout: float = 10.0) -> list[dict[str, Any]]:
        if not self.is_available():
            return []
        done = threading.Event()
        holder: dict[str, Any] = {"cookies": []}

        def _fetch() -> None:
            try:
                store = self._chaoxing_wv.configuration().websiteDataStore().httpCookieStore()

                def _on_cookies(cookies: Any) -> None:
                    try:
                        entries: list[dict[str, Any]] = []
                        for c in cookies or []:
                            domain = str(c.domain() or "").lower()
                            if "chaoxing.com" in domain or "cldisk.com" in domain:
                                name = str(c.name() or "")
                                val = str(c.value() or "")
                                if name:
                                    exp_date = c.expiresDate()
                                    exp_ts = float(exp_date.timeIntervalSince1970()) if exp_date is not None else None
                                    entries.append(
                                        {
                                            "name": name,
                                            "value": val,
                                            "domain": domain,
                                            "path": str(c.path() or "/"),
                                            "secure": bool(c.isSecure()),
                                            "expires": exp_ts,
                                        }
                                    )
                        holder["cookies"] = entries
                    except Exception:
                        pass
                    finally:
                        done.set()

                store.getAllCookies_(_on_cookies)
            except Exception:
                done.set()

        self._run_on_main(_fetch)
        done.wait(timeout=timeout)
        return holder["cookies"]

    def open_map_picker(self) -> None:
        if self._map_picker_opener:
            self._run_on_main(self._map_picker_opener)
        else:
            self.open_external_url("https://api.map.baidu.com/lbsapi/getpoint/index.html")

    def set_onboarding_fullscreen(self, active: bool) -> None:
        if self._onboarding_toggler:
            self._run_on_main(lambda: self._onboarding_toggler(bool(active)))

    def get_muted(self) -> bool:
        return bool(self._muted)

    def set_muted(self, muted: bool) -> bool:
        want = bool(muted)
        self._muted = want
        done = threading.Event()

        def _apply() -> None:
            try:
                if self._chaoxing_wv is not None:
                    if hasattr(self._chaoxing_wv, "_setPageMuted_"):
                        self._chaoxing_wv._setPageMuted_(1 if want else 0)
            except Exception as ex:
                log.warning(f"设置 WKWebView 软件层静音失败: {ex}")
            finally:
                done.set()

        if self._dispatcher is not None:
            self._run_on_main(_apply)
            done.wait(timeout=3.0)
        return self._muted

    def save_text_file(
        self,
        default_name: str,
        content: str,
        title: str = "导出调试日志",
    ) -> dict[str, Any] | None:
        if self._file_saver is None or self._dispatcher is None:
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

        self._run_on_main(_invoke)
        if not done.wait(timeout=300.0):
            raise TimeoutError("等待保存文件对话框超时")
        if holder["error"] is not None:
            raise RuntimeError(str(holder["error"]))
        return holder["result"]


def launch_macos_shell(
    bridge: MacWKWebViewBridge,
    controller: PipelineController,
    ui_url: str,
    on_close: Any = None,
) -> None:
    """Create and run the native macOS AppKit dual-WKWebView window."""
    import Quartz  # type: ignore  # Ensure CGColorRef bridge is registered for CALayer
    import objc  # type: ignore
    from AppKit import (  # type: ignore
        NSActivityLatencyCritical,
        NSActivityUserInitiatedAllowingIdleSystemSleep,
        NSApplication,
        NSApplicationActivationPolicyRegular,
        NSBackingStoreBuffered,
        NSBezelStyleAccessoryBarAction,
        NSButton,
        NSColor,
        NSDistributedNotificationCenter,
        NSFont,
        NSFontWeightMedium,
        NSImage,
        NSImageSymbolConfiguration,
        NSImageView,
        NSMenu,
        NSMenuItem,
        NSModalResponseOK,
        NSObject,
        NSProcessInfo,
        NSSavePanel,
        NSScreen,
        NSSplitView,
        NSSplitViewDividerStyleThin,
        NSTextAlignmentCenter,
        NSTextField,
        NSTimer,
        NSTrackingActiveInKeyWindow,
        NSTrackingArea,
        NSTrackingInVisibleRect,
        NSTrackingMouseEnteredAndExited,
        NSView,
        NSViewHeightSizable,
        NSViewMaxXMargin,
        NSViewMinYMargin,
        NSViewWidthSizable,
        NSVisualEffectBlendingModeBehindWindow,
        NSVisualEffectMaterialHUDWindow,
        NSVisualEffectMaterialSidebar,
        NSVisualEffectMaterialUnderWindowBackground,
        NSVisualEffectStateActive,
        NSVisualEffectView,
        NSWindow,
        NSWindowCollectionBehaviorFullScreenPrimary,
        NSWindowStyleMaskClosable,
        NSWindowStyleMaskFullSizeContentView,
        NSWindowStyleMaskMiniaturizable,
        NSWindowStyleMaskResizable,
        NSWindowStyleMaskTitled,
        NSWindowTitleHidden,
        NSWorkspace,
        NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification,
    )
    from Foundation import (  # type: ignore
        NSMakeRect,
        NSMakeSize,
        NSThread,
        NSURL,
        NSURLRequest,
    )
    from WebKit import (  # type: ignore
        WKAudiovisualMediaTypeNone,
        WKUserContentController,
        WKUserScript,
        WKUserScriptInjectionTimeAtDocumentStart,
        WKWebView,
        WKWebViewConfiguration,
        WKWebsiteDataStore,
    )

    class _MainDispatcher(NSObject):
        def init(self):
            self = objc.super(_MainDispatcher, self).init()
            if self is None:
                return None
            self._lock = threading.Lock()
            self._queue: list[Any] = []
            return self

        @objc.python_method
        def run(self, fn: Any) -> None:
            if NSThread.isMainThread():
                fn()
                return
            with self._lock:
                self._queue.append(fn)
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "drainQueue:", None, False
            )

        def drainQueue_(self, _sender: Any) -> None:
            while True:
                with self._lock:
                    if not self._queue:
                        break
                    fn = self._queue.pop(0)
                try:
                    fn()
                except Exception as ex:
                    log.warning(f"主线程回调异常: {ex}")

    class _LockShieldView(NSView):
        def hitTest_(self, point: Any) -> Any:
            if self.isHidden():
                return None
            return self if self.mouse_inRect_(point, self.bounds()) else None

    class _SafariTitlebarView(NSView):
        """Unified Safari-style titlebar supporting native drag-to-move and double-click to Zoom/Minimize."""

        def mouseDownCanMoveWindow(self) -> bool:
            return True

        def mouseDown_(self, event: Any) -> None:
            win = self.window()
            if win is not None and event.clickCount() == 1:
                win.performWindowDragWithEvent_(event)
                return
            objc.super(_SafariTitlebarView, self).mouseDown_(event)

        def mouseUp_(self, event: Any) -> None:
            if event.clickCount() == 2:
                win = self.window()
                if win is not None:
                    from AppKit import NSUserDefaults  # type: ignore

                    action = str(
                        NSUserDefaults.standardUserDefaults().stringForKey_("AppleActionOnDoubleClick") or "Maximize"
                    )
                    if action == "Minimize":
                        win.performMiniaturize_(None)
                    elif action != "None":
                        win.performZoom_(None)
                    return
            objc.super(_SafariTitlebarView, self).mouseUp_(event)

    class _SafariNavButton(NSButton):
        """macOS Safari-style toolbar icon button with native rounded hover highlight."""

        def initWithFrame_(self, frame: Any):
            self = objc.super(_SafariNavButton, self).initWithFrame_(frame)
            if self is None:
                return None
            self._hovered = False
            self._is_dark = False
            self.setBezelStyle_(NSBezelStyleAccessoryBarAction)
            self.setBordered_(False)
            self.setWantsLayer_(True)
            if self.layer() is not None:
                self.layer().setCornerRadius_(7.0)
            ta = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                self.bounds(),
                NSTrackingMouseEnteredAndExited | NSTrackingActiveInKeyWindow | NSTrackingInVisibleRect,
                self,
                None,
            )
            self.addTrackingArea_(ta)
            return self

        @objc.python_method
        def applyHoverTheme(self, is_dark: bool) -> None:
            self._is_dark = bool(is_dark)
            self._syncVisual()

        @objc.python_method
        def _syncVisual(self) -> None:
            if self.layer() is not None:
                if self._hovered and self.isEnabled():
                    bg = (
                        NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.11)
                        if self._is_dark
                        else NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.065)
                    )
                    self.layer().setBackgroundColor_(bg.CGColor())
                else:
                    self.layer().setBackgroundColor_(NSColor.clearColor().CGColor())
            self.setContentTintColor_(NSColor.labelColor() if self._hovered else NSColor.secondaryLabelColor())

        def mouseEntered_(self, _ev: Any) -> None:
            self._hovered = True
            self._syncVisual()

        def mouseExited_(self, _ev: Any) -> None:
            self._hovered = False
            self._syncVisual()

    class _SafariUrlField(NSTextField):
        def initWithFrame_(self, frame: Any):
            self = objc.super(_SafariUrlField, self).initWithFrame_(frame)
            if self is None:
                return None
            self.setBordered_(False)
            self.setDrawsBackground_(False)
            self.setFocusRingType_(1)
            self.setFont_(NSFont.systemFontOfSize_(12.5))
            self.setLineBreakMode_(4)
            self.setUsesSingleLineMode_(True)
            cell = self.cell()
            if cell is not None:
                cell.setScrollable_(True)
                cell.setWraps_(False)
            return self

    class _UrlPillView(NSView):
        def initWithFrame_(self, frame: Any):
            self = objc.super(_UrlPillView, self).initWithFrame_(frame)
            if self is None:
                return None
            self.setWantsLayer_(True)
            return self

    class _ChaoxingFrameHandler(NSObject):
        def initWithBridge_(self, br: MacWKWebViewBridge):
            self = objc.super(_ChaoxingFrameHandler, self).init()
            if self is None:
                return None
            self._bridge = br
            return self

        def userContentController_didReceiveScriptMessage_(self, _ucc: Any, message: Any) -> None:
            try:
                body = _objc_to_python(message.body())
                if not isinstance(body, dict):
                    return
                if body.get("isMain"):
                    return
                ev = str(body.get("event") or "")
                fid = str(body.get("frameId") or "")
                if ev == "unregister":
                    self._bridge.unregister_frame(fid)
                elif ev == "register" and fid:
                    self._bridge.register_frame(
                        fid,
                        message.frameInfo(),
                        name=str(body.get("name") or ""),
                        url=str(body.get("url") or ""),
                    )
            except Exception:
                pass

    class _MapPickerMsgHandler(NSObject):
        def initWithCallback_(self, cb: Any):
            self = objc.super(_MapPickerMsgHandler, self).init()
            if self is None:
                return None
            self._cb = cb
            return self

        def userContentController_didReceiveScriptMessage_(self, _ucc: Any, message: Any) -> None:
            try:
                raw = str(_objc_to_python(message.body()) or "").strip()
                if raw == "close_map_picker" and self._cb:
                    self._cb()
            except Exception:
                pass

    class _ChaoxingNavDelegate(NSObject):
        def initWithCallbacks_(self, cbs: dict[str, Any]):
            self = objc.super(_ChaoxingNavDelegate, self).init()
            if self is None:
                return None
            self._cbs = cbs
            return self

        def webView_didStartProvisionalNavigation_(self, wv: Any, _nav: Any) -> None:
            bridge.clear_subframes()
            u = str(wv.URL().absoluteString() if wv.URL() else "")
            if u and self._cbs.get("on_url"):
                self._cbs["on_url"](u)

        def webView_didReceiveServerRedirectForProvisionalNavigation_(self, wv: Any, _nav: Any) -> None:
            u = str(wv.URL().absoluteString() if wv.URL() else "")
            if u and self._cbs.get("on_url"):
                self._cbs["on_url"](u)

        def webView_didCommitNavigation_(self, wv: Any, _nav: Any) -> None:
            u = str(wv.URL().absoluteString() if wv.URL() else "")
            if u and self._cbs.get("on_url"):
                self._cbs["on_url"](u)

        def webView_didFinishNavigation_(self, wv: Any, _nav: Any) -> None:
            u = str(wv.URL().absoluteString() if wv.URL() else "")
            if u:
                if self._cbs.get("on_url"):
                    self._cbs["on_url"](u)
                if self._cbs.get("on_loaded"):
                    self._cbs["on_loaded"](u)

        def webView_didFailProvisionalNavigation_withError_(self, wv: Any, _nav: Any, error: Any) -> None:
            try:
                code = int(error.code()) if error is not None and hasattr(error, "code") else 0
                if code == -999:  # NSURLErrorCancelled (normal during redirect)
                    return
                log.warning(f"WKWebView 页面加载失败 (code={code}): {error}")
            except Exception:
                pass

        def webView_didFailNavigation_withError_(self, wv: Any, _nav: Any, error: Any) -> None:
            try:
                code = int(error.code()) if error is not None and hasattr(error, "code") else 0
                if code == -999:
                    return
                log.warning(f"WKWebView 导航中断 (code={code}): {error}")
            except Exception:
                pass

        def webViewWebContentProcessDidTerminate_(self, wv: Any) -> None:
            log.warning("WKWebView 渲染进程意外退出，正在自动重载页面...")
            try:
                wv.reload()
            except Exception:
                pass

        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(
            self, wv: Any, _cfg: Any, nav_action: Any, _features: Any
        ) -> Any:
            try:
                req = nav_action.request()
                if req is not None and req.URL() is not None:
                    wv.loadRequest_(req)
            except Exception:
                pass
            return None

        def webView_runJavaScriptAlertPanelWithMessage_initiatedByFrame_completionHandler_(
            self, _wv: Any, message: Any, _frame: Any, completion: Any
        ) -> None:
            try:
                log.info(f"[网页提示] {message}")
            finally:
                completion()

        def webView_runJavaScriptConfirmPanelWithMessage_initiatedByFrame_completionHandler_(
            self, _wv: Any, _message: Any, _frame: Any, completion: Any
        ) -> None:
            completion(True)

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)

    logo_path = NEO_ROOT / "web" / "logo.png"
    if logo_path.exists():
        try:
            hig_png = build_macos_hig_dock_icon(logo_path, size=512)
            if hig_png:
                from Foundation import NSData  # type: ignore

                icon_img = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(hig_png, len(hig_png)))
            else:
                icon_img = NSImage.alloc().initWithContentsOfFile_(str(logo_path))
            if icon_img is not None:
                app.setApplicationIconImage_(icon_img)
        except Exception:
            pass

    app_nap_token = None
    try:
        app_nap_token = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            NSActivityUserInitiatedAllowingIdleSystemSleep | NSActivityLatencyCritical,
            "Keep Chaoxing auto-runner and timers active in background",
        )
    except Exception:
        pass

    dispatcher = _MainDispatcher.alloc().init()

    def build_main_menu() -> None:
        menubar = NSMenu.alloc().init()

        app_menu_item = NSMenuItem.alloc().init()
        menubar.addItem_(app_menu_item)
        app_menu = NSMenu.alloc().initWithTitle_("超星学习通【破解版】")
        app_menu.addItemWithTitle_action_keyEquivalent_("隐藏超星学习通【破解版】", "hide:", "h")
        app_menu.addItemWithTitle_action_keyEquivalent_("退出超星学习通【破解版】", "terminate:", "q")
        app_menu_item.setSubmenu_(app_menu)

        edit_menu_item = NSMenuItem.alloc().init()
        menubar.addItem_(edit_menu_item)
        edit_menu = NSMenu.alloc().initWithTitle_("编辑")
        edit_menu.addItemWithTitle_action_keyEquivalent_("撤销", "undo:", "z")
        edit_menu.addItemWithTitle_action_keyEquivalent_("重做", "redo:", "Z")
        edit_menu.addItem_(NSMenuItem.separatorItem())
        edit_menu.addItemWithTitle_action_keyEquivalent_("剪切", "cut:", "x")
        edit_menu.addItemWithTitle_action_keyEquivalent_("拷贝", "copy:", "c")
        edit_menu.addItemWithTitle_action_keyEquivalent_("粘贴", "paste:", "v")
        edit_menu.addItemWithTitle_action_keyEquivalent_("全选", "selectAll:", "a")
        edit_menu_item.setSubmenu_(edit_menu)

        win_menu_item = NSMenuItem.alloc().init()
        menubar.addItem_(win_menu_item)
        win_menu = NSMenu.alloc().initWithTitle_("窗口")
        win_menu.addItemWithTitle_action_keyEquivalent_("最小化", "performMiniaturize:", "m")
        win_menu.addItemWithTitle_action_keyEquivalent_("缩放", "performZoom:", "")
        win_menu.addItemWithTitle_action_keyEquivalent_("关闭窗口", "performClose:", "w")
        win_menu_item.setSubmenu_(win_menu)

        app.setMainMenu_(menubar)

    build_main_menu()

    screen = NSScreen.mainScreen()
    vis = screen.visibleFrame() if screen is not None else NSMakeRect(0, 0, 1440, 900)
    win_w = min(max(1180.0, vis.size.width * 0.88), vis.size.width)
    win_h = min(max(760.0, vis.size.height * 0.90), vis.size.height)
    win_x = vis.origin.x + (vis.size.width - win_w) * 0.5
    win_y = vis.origin.y + (vis.size.height - win_h) * 0.5

    style_mask = (
        NSWindowStyleMaskTitled
        | NSWindowStyleMaskClosable
        | NSWindowStyleMaskMiniaturizable
        | NSWindowStyleMaskResizable
        | NSWindowStyleMaskFullSizeContentView
    )
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(win_x, win_y, win_w, win_h),
        style_mask,
        NSBackingStoreBuffered,
        False,
    )
    window.setTitle_("超星学习通【破解版】")
    window.setTitleVisibility_(NSWindowTitleHidden)
    window.setTitlebarAppearsTransparent_(True)
    window.setMinSize_(NSMakeSize(960.0, 620.0))
    window.setCollectionBehavior_(NSWindowCollectionBehaviorFullScreenPrimary)

    root_vev = NSVisualEffectView.alloc().initWithFrame_(window.contentView().bounds())
    root_vev.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
    root_vev.setBlendingMode_(NSVisualEffectBlendingModeBehindWindow)
    root_vev.setState_(NSVisualEffectStateActive)
    root_vev.setMaterial_(NSVisualEffectMaterialUnderWindowBackground)
    window.setContentView_(root_vev)

    onboarding_state: dict[str, Any] = {
        "fullscreen": False,
        "saved_divider": max(520.0, win_w - 420.0),
    }

    class _CleanSplitView(NSSplitView):
        def dividerThickness(self) -> float:
            if onboarding_state["fullscreen"]:
                return 0.0
            return 1.0

    split_view = _CleanSplitView.alloc().initWithFrame_(root_vev.bounds())
    split_view.setVertical_(True)
    split_view.setDividerStyle_(NSSplitViewDividerStyleThin)
    split_view.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
    root_vev.addSubview_(split_view)

    # --- Left pane: Safari-style unified top bar + lock banner + Chaoxing WKWebView ---
    TOOLBAR_H = 44.0
    LOCK_BANNER_H = 28.0
    TRAFFIC_LIGHT_INSET = 78.0

    left_pane = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, win_w - 420.0, win_h))
    left_pane.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)

    toolbar_view = _SafariTitlebarView.alloc().initWithFrame_(
        NSMakeRect(0, win_h - TOOLBAR_H, win_w - 420.0, TOOLBAR_H)
    )
    toolbar_view.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
    toolbar_view.setWantsLayer_(True)

    toolbar_divider = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, win_w - 420.0, 1.0))
    toolbar_divider.setAutoresizingMask_(NSViewWidthSizable)
    toolbar_divider.setWantsLayer_(True)
    toolbar_view.addSubview_(toolbar_divider)

    def make_sf_button(symbol_name: str, fallback_title: str, x: float, tooltip: str) -> Any:
        btn = _SafariNavButton.alloc().initWithFrame_(NSMakeRect(x, 8.0, 30.0, 28.0))
        btn.setToolTip_(tooltip)
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol_name, tooltip)
        if img is not None:
            try:
                cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(13.5, NSFontWeightMedium)
                img = img.imageWithSymbolConfiguration_(cfg) or img
            except Exception:
                pass
            btn.setImage_(img)
            btn.setTitle_("")
        else:
            btn.setTitle_(fallback_title)
        btn.setAutoresizingMask_(NSViewMaxXMargin)
        return btn

    btn_back = make_sf_button("chevron.left", "←", TRAFFIC_LIGHT_INSET, "后退")
    btn_reload = make_sf_button("arrow.clockwise", "↻", TRAFFIC_LIGHT_INSET + 34.0, "刷新")
    btn_home = make_sf_button("house", "⌂", TRAFFIC_LIGHT_INSET + 68.0, "学习通首页")

    url_pill_x = TRAFFIC_LIGHT_INSET + 108.0
    url_pill_w = max(160.0, (win_w - 420.0) - url_pill_x - 14.0)
    url_pill = _UrlPillView.alloc().initWithFrame_(NSMakeRect(url_pill_x, 8.0, url_pill_w, 28.0))
    url_pill.setAutoresizingMask_(NSViewWidthSizable)
    if url_pill.layer() is not None:
        url_pill.layer().setCornerRadius_(8.5)
        url_pill.layer().setBorderWidth_(0.5)

    url_icon = NSImageView.alloc().initWithFrame_(NSMakeRect(9.0, 7.0, 14.0, 14.0))
    globe_img = NSImage.imageWithSystemSymbolName_accessibilityDescription_("globe", "网址")
    if globe_img is not None:
        try:
            gcfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(11.5, NSFontWeightMedium)
            globe_img = globe_img.imageWithSymbolConfiguration_(gcfg) or globe_img
        except Exception:
            pass
        url_icon.setImage_(globe_img)
    url_icon.setContentTintColor_(NSColor.tertiaryLabelColor())
    url_pill.addSubview_(url_icon)

    url_field = _SafariUrlField.alloc().initWithFrame_(NSMakeRect(28.0, 4.0, max(60.0, url_pill_w - 38.0), 20.0))
    url_field.setAutoresizingMask_(NSViewWidthSizable)
    url_field.setStringValue_(CHAOXING_HOME_URL)
    url_field.setPlaceholderString_("输入网址并按回车访问...")
    url_pill.addSubview_(url_field)

    toolbar_view.addSubview_(btn_back)
    toolbar_view.addSubview_(btn_reload)
    toolbar_view.addSubview_(btn_home)
    toolbar_view.addSubview_(url_pill)

    lock_banner = NSView.alloc().initWithFrame_(
        NSMakeRect(0, win_h - TOOLBAR_H - LOCK_BANNER_H, win_w - 420.0, LOCK_BANNER_H)
    )
    lock_banner.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
    lock_banner.setWantsLayer_(True)
    lock_banner.setHidden_(True)

    lock_label = NSTextField.labelWithString_(
        "任务执行中，浏览器已锁定防误触（如需操作请先点击右侧「暂停当前任务」）"
    )
    lock_label.setFrame_(NSMakeRect(8.0, 4.0, max(200.0, (win_w - 420.0) - 16.0), 20.0))
    lock_label.setAutoresizingMask_(NSViewWidthSizable)
    lock_label.setAlignment_(NSTextAlignmentCenter)
    lock_label.setFont_(NSFont.systemFontOfSize_(11.5))
    lock_banner.addSubview_(lock_label)

    chaoxing_host = NSView.alloc().initWithFrame_(
        NSMakeRect(0, 0, win_w - 420.0, win_h - TOOLBAR_H)
    )
    chaoxing_host.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)

    lock_shield = _LockShieldView.alloc().initWithFrame_(chaoxing_host.bounds())
    lock_shield.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
    lock_shield.setHidden_(True)

    left_pane.addSubview_(chaoxing_host)
    left_pane.addSubview_(lock_banner)
    left_pane.addSubview_(toolbar_view)
    left_pane.addSubview_(lock_shield)

    # --- Right pane: HTML Control Panel WKWebView (transparent over NSVisualEffectView) ---
    right_pane = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 420.0, win_h))
    right_pane.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)

    ui_cfg = WKWebViewConfiguration.alloc().init()
    ui_cfg.setWebsiteDataStore_(WKWebsiteDataStore.defaultDataStore())
    ui_cfg.setMediaTypesRequiringUserActionForPlayback_(WKAudiovisualMediaTypeNone)
    ui_wv = WKWebView.alloc().initWithFrame_configuration_(right_pane.bounds(), ui_cfg)
    ui_wv.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
    try:
        ui_wv.setValue_forKey_(False, "drawsBackground")
    except Exception:
        pass
    right_pane.addSubview_(ui_wv)

    split_view.addSubview_(left_pane)
    split_view.addSubview_(right_pane)

    shared_store = WKWebsiteDataStore.defaultDataStore()

    chaoxing_state: dict[str, Any] = {
        "started": False,
        "wv": None,
        "nav_delegate": None,
        "frame_handler": None,
    }
    drag_state: dict[str, Any] = {"split": False, "window": False}
    lock_state: dict[str, Any] = {"locked": False}
    auth_windows: list[Any] = []
    map_windows: list[Any] = []
    map_handlers: list[Any] = []

    def layout_left_pane() -> None:
        b = left_pane.bounds()
        lw, lh = float(b.size.width), float(b.size.height)
        toolbar_view.setFrame_(NSMakeRect(0.0, lh - TOOLBAR_H, lw, TOOLBAR_H))
        toolbar_divider.setFrame_(NSMakeRect(0.0, 0.0, lw, 1.0))
        pill_w = max(120.0, lw - url_pill_x - 14.0)
        url_pill.setFrame_(NSMakeRect(url_pill_x, 8.0, pill_w, 28.0))
        url_field.setFrame_(NSMakeRect(28.0, 4.0, max(60.0, pill_w - 38.0), 20.0))

        top_used = TOOLBAR_H + (LOCK_BANNER_H if lock_state["locked"] else 0.0)
        lock_banner.setFrame_(NSMakeRect(0.0, lh - TOOLBAR_H - LOCK_BANNER_H, lw, LOCK_BANNER_H))
        lock_label.setFrame_(NSMakeRect(8.0, 4.0, max(120.0, lw - 16.0), 20.0))
        chaoxing_host.setFrame_(NSMakeRect(0.0, 0.0, lw, max(100.0, lh - top_used)))
        lock_shield.setFrame_(NSMakeRect(0.0, 0.0, lw, lh))
        if chaoxing_state["wv"] is not None:
            chaoxing_state["wv"].setFrame_(chaoxing_host.bounds())

    def layout_right_pane() -> None:
        ui_wv.setFrame_(right_pane.bounds())

    def sync_mac_fullscreen_attr(active: bool) -> None:
        val = "on" if active else "off"
        try:
            ui_wv.evaluateJavaScript_completionHandler_(
                f'document.documentElement.dataset.macFullscreen = "{val}";', None
            )
        except Exception:
            pass

    def notify_ui_drag() -> None:
        active = bool(drag_state["split"] or drag_state["window"])
        try:
            flag = "true" if active else "false"
            ui_wv.evaluateJavaScript_completionHandler_(
                f"window.__neoSetDragging && window.__neoSetDragging({flag});", None
            )
        except Exception:
            pass
        try:
            event_bus.publish("window_drag", {"active": active})
        except Exception:
            pass

    def ensure_chaoxing_started() -> None:
        if chaoxing_state["started"]:
            return
        chaoxing_state["started"] = True

        cfg = WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(shared_store)
        cfg.setMediaTypesRequiringUserActionForPlayback_(WKAudiovisualMediaTypeNone)
        ucc = WKUserContentController.alloc().init()

        fg_script = WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
            build_always_foreground_init_js(),
            WKUserScriptInjectionTimeAtDocumentStart,
            False,
        )
        ucc.addUserScript_(fg_script)

        reg_script = WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
            _FRAME_REGISTRY_INIT_JS,
            WKUserScriptInjectionTimeAtDocumentStart,
            False,
        )
        ucc.addUserScript_(reg_script)

        frame_handler = _ChaoxingFrameHandler.alloc().initWithBridge_(bridge)
        ucc.addScriptMessageHandler_name_(frame_handler, "neoFrame")
        cfg.setUserContentController_(ucc)

        wv = WKWebView.alloc().initWithFrame_configuration_(chaoxing_host.bounds(), cfg)
        wv.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        try:
            wv.setCustomUserAgent_(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.3 Safari/605.1.15"
            )
        except Exception:
            pass

        def _on_url(u: str) -> None:
            try:
                url_field.setStringValue_(u)
            except Exception:
                pass
            bridge.set_current_url(u)
            controller.on_url_changed(u)

        def _on_loaded(u: str) -> None:
            bridge.set_current_url(u)
            controller.on_page_loaded(u)

        nav_del = _ChaoxingNavDelegate.alloc().initWithCallbacks_(
            {"on_url": _on_url, "on_loaded": _on_loaded}
        )
        wv.setNavigationDelegate_(nav_del)
        wv.setUIDelegate_(nav_del)

        chaoxing_host.addSubview_(wv)
        chaoxing_state["wv"] = wv
        chaoxing_state["nav_delegate"] = nav_del
        chaoxing_state["frame_handler"] = frame_handler

        bridge.attach_webview(wv)
        try:
            if hasattr(wv, "_setPageMuted_"):
                wv._setPageMuted_(1 if bridge.get_muted() else 0)
        except Exception:
            pass

        ns_url = NSURL.URLWithString_(CHAOXING_HOME_URL)
        if ns_url is not None:
            wv.loadRequest_(NSURLRequest.requestWithURL_(ns_url))
        event_bus.emit_log("macOS 原生 WKWebView 内核已就绪（已启用永久前台伪装、跨域多层 iframe 追踪与 App Nap 抑制）。")

    initial_theme = read_macos_theme_info()
    theme_state: dict[str, Any] = {
        "dark": initial_theme["theme"] == "dark",
        "info": initial_theme,
        "sig": json.dumps(initial_theme, sort_keys=True),
    }

    def apply_native_theme(theme_info: dict[str, Any], broadcast: bool = True) -> None:
        info = dict(theme_info)
        is_dark = info.get("theme") == "dark"
        can_glass = bool(info.get("transparent"))
        material = str(info.get("material") or "mica")

        theme_state["dark"] = is_dark
        theme_state["info"] = info
        theme_state["sig"] = json.dumps(info, sort_keys=True)

        if can_glass:
            root_vev.setState_(NSVisualEffectStateActive)
            if material == "acrylic":
                root_vev.setMaterial_(NSVisualEffectMaterialHUDWindow)
            else:
                root_vev.setMaterial_(NSVisualEffectMaterialSidebar if is_dark else NSVisualEffectMaterialUnderWindowBackground)
            try:
                ui_wv.setValue_forKey_(False, "drawsBackground")
            except Exception:
                pass
        else:
            solid = (
                NSColor.colorWithSRGBRed_green_blue_alpha_(0.118, 0.118, 0.125, 1.0)
                if is_dark
                else NSColor.colorWithSRGBRed_green_blue_alpha_(0.953, 0.957, 0.969, 1.0)
            )
            window.setBackgroundColor_(solid)

        if toolbar_divider.layer() is not None:
            div_col = (
                NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.06)
                if is_dark
                else NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.06)
            )
            toolbar_divider.layer().setBackgroundColor_(div_col.CGColor())

        if url_pill.layer() is not None:
            pill_bg = (
                NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.075 if can_glass else 0.10)
                if is_dark
                else NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.048 if can_glass else 0.06)
            )
            pill_border = (
                NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.08)
                if is_dark
                else NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.075)
            )
            url_pill.layer().setBackgroundColor_(pill_bg.CGColor())
            url_pill.layer().setBorderColor_(pill_border.CGColor())

        url_field.setTextColor_(NSColor.labelColor())
        url_icon.setContentTintColor_(NSColor.tertiaryLabelColor())
        for b in (btn_back, btn_reload, btn_home):
            b.applyHoverTheme(is_dark)

        if lock_banner.layer() is not None:
            lb_bg = (
                NSColor.colorWithSRGBRed_green_blue_alpha_(0.04, 0.52, 1.0, 0.22)
                if is_dark
                else NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.48, 1.0, 0.14)
            )
            lock_banner.layer().setBackgroundColor_(lb_bg.CGColor())
        lock_label.setTextColor_(
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.60, 0.84, 1.0, 1.0)
            if is_dark
            else NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.34, 0.72, 1.0)
        )

        if broadcast:
            event_bus.publish("theme", info)

    def sync_macos_theme_if_changed() -> None:
        if drag_state["split"] or drag_state["window"]:
            return
        new_info = read_macos_theme_info()
        new_sig = json.dumps(new_info, sort_keys=True)
        if new_sig != theme_state["sig"]:
            apply_native_theme(new_info, broadcast=True)

    bridge._theme_refresher = sync_macos_theme_if_changed

    def set_onboarding_fullscreen(active: bool) -> None:
        want = bool(active)
        try:
            if want:
                if not left_pane.isHidden():
                    cur_w = float(left_pane.frame().size.width)
                    if cur_w >= 420.0:
                        onboarding_state["saved_divider"] = cur_w
                onboarding_state["fullscreen"] = True
                left_pane.setHidden_(True)
                split_view.adjustSubviews()
                layout_right_pane()
                sync_mac_fullscreen_attr(True)
            else:
                onboarding_state["fullscreen"] = False
                left_pane.setHidden_(False)
                total_w = max(960.0, float(split_view.bounds().size.width))
                saved = float(onboarding_state["saved_divider"])
                target = saved if 420.0 <= saved <= max(480.0, total_w - 340.0) else max(480.0, total_w - 420.0)
                split_view.adjustSubviews()
                split_view.setPosition_ofDividerAtIndex_(target, 0)
                layout_left_pane()
                layout_right_pane()
                sync_mac_fullscreen_attr(False)
                ensure_chaoxing_started()
        except Exception as ex:
            log.warning(f"切换 macOS 引导全屏布局失败: {ex}")

    def close_all_auth_windows() -> None:
        for w in list(auth_windows):
            try:
                w.close()
            except Exception:
                pass
        auth_windows.clear()

    def open_auth_window(url: str) -> None:
        close_all_auth_windows()
        dlg = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 960.0, 700.0),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable,
            NSBackingStoreBuffered,
            False,
        )
        dlg.setTitle_("账号登录授权（登录完成后将自动检测并关闭）")
        dlg.center()
        dlg.setReleasedWhenClosed_(False)

        cfg = WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(shared_store)
        wv = WKWebView.alloc().initWithFrame_configuration_(dlg.contentView().bounds(), cfg)
        wv.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        dlg.setContentView_(wv)
        auth_windows.append(dlg)

        ns_url = NSURL.URLWithString_(url)
        if ns_url is not None:
            wv.loadRequest_(NSURLRequest.requestWithURL_(ns_url))
        dlg.makeKeyAndOrderFront_(None)

    def close_all_map_windows() -> None:
        for w in list(map_windows):
            try:
                w.close()
            except Exception:
                pass
        map_windows.clear()
        map_handlers.clear()

    def open_map_picker_window() -> None:
        close_all_map_windows()
        dlg = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 1020.0, 700.0),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable,
            NSBackingStoreBuffered,
            False,
        )
        dlg.setTitle_("高德地图选点（免登录 · 搜索学校/教学楼、查看我的位置或点击地图选点）")
        dlg.center()
        dlg.setReleasedWhenClosed_(False)

        cfg = WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(shared_store)
        ucc = WKUserContentController.alloc().init()
        handler = _MapPickerMsgHandler.alloc().initWithCallback_(close_all_map_windows)
        ucc.addScriptMessageHandler_name_(handler, "neo")
        cfg.setUserContentController_(ucc)
        map_handlers.append(handler)

        wv = WKWebView.alloc().initWithFrame_configuration_(dlg.contentView().bounds(), cfg)
        wv.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        dlg.setContentView_(wv)
        map_windows.append(dlg)

        picker_url = ui_url.rstrip("/") + "/map-picker.html"
        ns_url = NSURL.URLWithString_(picker_url)
        if ns_url is not None:
            wv.loadRequest_(NSURLRequest.requestWithURL_(ns_url))
        dlg.makeKeyAndOrderFront_(None)

    def save_text_file_panel(default_name: str, content: str, title: str = "导出调试日志") -> dict[str, Any]:
        panel = NSSavePanel.savePanel()
        panel.setTitle_(title or "导出调试日志")
        panel.setNameFieldStringValue_(default_name or "xxtcracked_debug.log")
        panel.setCanCreateDirectories_(True)
        desktop_dir = Path.home() / "Desktop"
        if desktop_dir.is_dir():
            panel.setDirectoryURL_(NSURL.fileURLWithPath_(str(desktop_dir)))
        res = panel.runModal()
        if res != NSModalResponseOK or panel.URL() is None:
            return {"saved": False, "cancelled": True}
        out_path = Path(str(panel.URL().path()))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        return {"saved": True, "cancelled": False, "path": str(out_path)}

    class _ShellController(NSObject):
        def onBack_(self, _sender: Any) -> None:
            bridge.go_back()

        def onReload_(self, _sender: Any) -> None:
            bridge.reload()

        def onHome_(self, _sender: Any) -> None:
            bridge.navigate(CHAOXING_HOME_URL)

        def onUrlSubmit_(self, sender: Any) -> None:
            txt = str(sender.stringValue() or "").strip()
            if txt:
                if "://" not in txt:
                    txt = "https://" + txt
                bridge.navigate(txt)

        def onThemeNotify_(self, _notif: Any) -> None:
            sync_macos_theme_if_changed()

        def onPollTick_(self, _timer: Any) -> None:
            try:
                ts = controller.get_task_state()
                should_lock = bool(ts.get("running")) and not bool(ts.get("paused"))
                if should_lock != lock_state["locked"]:
                    lock_state["locked"] = should_lock
                    lock_banner.setHidden_(not should_lock)
                    lock_shield.setHidden_(not should_lock)
                    for ctrl in (btn_back, btn_reload, btn_home, url_field):
                        ctrl.setEnabled_(not should_lock)
                    layout_left_pane()
            except Exception:
                pass

        def onThemePollTick_(self, _timer: Any) -> None:
            sync_macos_theme_if_changed()

        def splitView_constrainMinCoordinate_ofSubviewAt_(self, _sv: Any, _proposed: float, idx: int) -> float:
            return 420.0 if idx == 0 else 0.0

        def splitView_constrainMaxCoordinate_ofSubviewAt_(self, sv: Any, _proposed: float, idx: int) -> float:
            if idx == 0:
                return max(420.0, float(sv.bounds().size.width) - 340.0)
            return float(sv.bounds().size.width)

        def splitView_canCollapseSubview_(self, _sv: Any, subview: Any) -> bool:
            return subview is left_pane and onboarding_state["fullscreen"]

        def splitView_shouldHideDividerAtIndex_(self, _sv: Any, _idx: int) -> bool:
            return bool(onboarding_state["fullscreen"])

        def splitViewWillResizeSubviews_(self, _notif: Any) -> None:
            if not drag_state["split"]:
                drag_state["split"] = True
                notify_ui_drag()

        def splitViewDidResizeSubviews_(self, _notif: Any) -> None:
            layout_left_pane()
            layout_right_pane()
            if drag_state["split"]:
                drag_state["split"] = False
                notify_ui_drag()

        def webView_didFinishNavigation_(self, _wv: Any, _nav: Any) -> None:
            sync_mac_fullscreen_attr(bool(onboarding_state["fullscreen"]))

        def windowWillStartLiveResize_(self, _notif: Any) -> None:
            drag_state["window"] = True
            notify_ui_drag()

        def windowDidEndLiveResize_(self, _notif: Any) -> None:
            drag_state["window"] = False
            notify_ui_drag()
            layout_left_pane()
            layout_right_pane()

        def windowDidResize_(self, _notif: Any) -> None:
            layout_left_pane()
            layout_right_pane()

        def windowWillClose_(self, _notif: Any) -> None:
            try:
                lock_timer.invalidate()
                theme_timer.invalidate()
            except Exception:
                pass
            try:
                NSDistributedNotificationCenter.defaultCenter().removeObserver_(self)
                NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(self)
            except Exception:
                pass
            if app_nap_token is not None:
                try:
                    NSProcessInfo.processInfo().endActivity_(app_nap_token)
                except Exception:
                    pass
            close_all_auth_windows()
            close_all_map_windows()
            controller.stop_solve()
            if on_close:
                try:
                    on_close()
                except Exception:
                    pass
            app.terminate_(None)

    shell_ctrl = _ShellController.alloc().init()
    btn_back.setTarget_(shell_ctrl)
    btn_back.setAction_("onBack:")
    btn_reload.setTarget_(shell_ctrl)
    btn_reload.setAction_("onReload:")
    btn_home.setTarget_(shell_ctrl)
    btn_home.setAction_("onHome:")
    url_field.setTarget_(shell_ctrl)
    url_field.setAction_("onUrlSubmit:")

    split_view.setDelegate_(shell_ctrl)
    window.setDelegate_(shell_ctrl)
    ui_wv.setNavigationDelegate_(shell_ctrl)

    dnc = NSDistributedNotificationCenter.defaultCenter()
    dnc.addObserver_selector_name_object_(
        shell_ctrl, "onThemeNotify:", "AppleInterfaceThemeChangedNotification", None
    )
    dnc.addObserver_selector_name_object_(
        shell_ctrl, "onThemeNotify:", "AppleColorPreferencesChangedNotification", None
    )
    NSWorkspace.sharedWorkspace().notificationCenter().addObserver_selector_name_object_(
        shell_ctrl,
        "onThemeNotify:",
        NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification,
        None,
    )

    lock_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        0.18, shell_ctrl, "onPollTick:", None, True
    )
    theme_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        2.5, shell_ctrl, "onThemePollTick:", None, True
    )

    bridge.attach_shell_handlers(
        window=window,
        dispatcher=dispatcher,
        auth_opener=open_auth_window,
        auth_closer=close_all_auth_windows,
        map_picker_opener=open_map_picker_window,
        onboarding_toggler=set_onboarding_fullscreen,
        file_saver=save_text_file_panel,
    )

    apply_native_theme(initial_theme, broadcast=False)
    window.makeKeyAndOrderFront_(None)
    window.makeFirstResponder_(None)

    need_onboarding = not bool(load_config().get("onboarding_completed", False))
    if need_onboarding:
        onboarding_state["fullscreen"] = True
        left_pane.setHidden_(True)
        split_view.adjustSubviews()
        layout_right_pane()
    else:
        total_w = max(960.0, float(split_view.bounds().size.width))
        target_div = max(520.0, total_w - 420.0)
        onboarding_state["saved_divider"] = target_div
        split_view.adjustSubviews()
        split_view.setPosition_ofDividerAtIndex_(target_div, 0)
        layout_left_pane()
        layout_right_pane()
        ensure_chaoxing_started()

    ui_ns_url = NSURL.URLWithString_(ui_url)
    if ui_ns_url is not None:
        ui_wv.loadRequest_(NSURLRequest.requestWithURL_(ui_ns_url))
    log.info(f"macOS HTML 控制面板已加载: {ui_url}")

    app.activateIgnoringOtherApps_(True)
    app.run()
