"""Optional Acrylic material; Mica remains implemented by the desktop shell."""
from __future__ import annotations

import ctypes


class _DwmBlurBehind(ctypes.Structure):
    _fields_ = [
        ("dwFlags", ctypes.c_uint),
        ("fEnable", ctypes.c_int),
        ("hRgnBlur", ctypes.c_void_p),
        ("fTransitionOnMaximized", ctypes.c_int),
    ]


class _AccentPolicy(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint),
        ("AnimationId", ctypes.c_int),
    ]


class _WindowCompositionAttribData(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


def apply_acrylic_backdrop(hwnd: int, is_dark: bool, enabled: bool = True) -> bool:
    """Win10/11 acrylic (ACCENT_ENABLE_ACRYLICBLURBEHIND) —— 窗口边缘/工具栏的磨砂玻璃。

    比 Mica 更"糊"：Mica 只取桌面壁纸的平均色，Acrylic 是真的模糊背后内容。
    GradientColor 是 0xAABBGGRR（注意不是 RGBA）。
    """
    if not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        accent = _AccentPolicy()
        accent.AccentState = 4 if enabled else 0  # ACCENT_ENABLE_ACRYLICBLURBEHIND
        # Match ZenDesktop's ZenTranslucent native policy. Extra accent flags
        # change the backdrop blend, so reducing tint alpha alone isn't enough.
        accent.AccentFlags = 0
        accent.AnimationId = 0
        tint_r, tint_g, tint_b = (0x23, 0x23, 0x23) if is_dark else (0xF3, 0xF3, 0xF3)
        alpha = 0x3A  # ZenTranslucent: 23% tint in either system theme
        accent.GradientColor = (
            (alpha << 24) | (tint_b << 16) | (tint_g << 8) | tint_r
        ) & 0xFFFFFFFF

        data = _WindowCompositionAttribData()
        data.Attribute = 19  # WCA_ACCENT_POLICY
        data.SizeOfData = ctypes.sizeof(accent)
        data.Data = ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p)

        func = getattr(user32, "SetWindowCompositionAttribute", None)
        if func is None:
            return False
        func.restype = ctypes.c_int
        func.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WindowCompositionAttribData)]
        return bool(func(ctypes.c_void_p(hwnd), ctypes.byref(data)))
    except Exception:
        return False


def set_client_alpha(hwnd: int, enabled: bool) -> None:
    """Enable Acrylic client alpha; clear it when switching back to Mica."""
    dwmapi = ctypes.windll.dwmapi
    if not enabled:
        blur = _DwmBlurBehind(1, 0, None, 0)
        dwmapi.DwmEnableBlurBehindWindow(ctypes.c_void_p(hwnd), ctypes.byref(blur))
        return
    gdi = ctypes.windll.gdi32
    gdi.CreateRectRgn.argtypes = [ctypes.c_int] * 4
    gdi.CreateRectRgn.restype = ctypes.c_void_p
    gdi.DeleteObject.argtypes = [ctypes.c_void_p]
    region = gdi.CreateRectRgn(0, 0, -1, -1)
    try:
        blur = _DwmBlurBehind(3, 1, region, 0)
        dwmapi.DwmEnableBlurBehindWindow(ctypes.c_void_p(hwnd), ctypes.byref(blur))
    finally:
        if region:
            gdi.DeleteObject(region)
