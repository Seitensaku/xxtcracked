"""Native input helpers for responsive live splitter dragging."""
from __future__ import annotations

import ctypes


class _Win32Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _Win32Msg(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", ctypes.c_uint),
        ("pt", _Win32Point),
    ]


def _coalesce_mousemove_x(hwnd: int, fallback_x: int) -> int:
    """Drain queued WM_MOUSEMOVE messages for hwnd and return the latest client X coordinate.

    Prevents high-polling-rate mice (125Hz-1000Hz) from backlogging the UI message loop
    during live splitter dragging.
    """
    if not hwnd:
        return fallback_x
    latest_x = fallback_x
    try:
        user32 = ctypes.windll.user32
        peek = user32.PeekMessageW
        peek.argtypes = [
            ctypes.POINTER(_Win32Msg),
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        peek.restype = ctypes.c_int
        wm_mousemove = 0x0200
        pm_remove = 0x0001
        msg = _Win32Msg()
        hwnd_ptr = ctypes.c_void_p(hwnd)
        while peek(ctypes.byref(msg), hwnd_ptr, wm_mousemove, wm_mousemove, pm_remove):
            latest_x = ctypes.c_short(msg.lParam & 0xFFFF).value
    except Exception:
        pass
    return latest_x
