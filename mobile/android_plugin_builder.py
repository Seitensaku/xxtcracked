"""On-device upstream CLI plugin staging helper for Android (zero self-hosted server).

Downloads official Linux ARM64 CLI binaries & minimal glibc/musl loaders directly from their
authoritative upstream releases (Antigravity VA39 + Termux glibc, Anthropic Claude Code + Alpine
musl, OpenAI Codex) into a temporary staging folder, ready for Kotlin ``AndroidApkPluginPacker``
to package into a tiny headless APK template and sign with Google ``apksig`` (v2/v3).
"""

from __future__ import annotations

import json
import shutil
import ssl
import threading
from pathlib import Path
from typing import Any

_BUILD_LOCK = threading.Lock()


def _normalize_ver(raw: str) -> str:
    s = (raw or "").strip()
    if s.startswith(("v", "V")) and len(s) > 1 and s[1].isdigit():
        s = s[1:]
    return s


def get_latest_cli_version(target: str) -> str:
    """Query the authoritative upstream latest version string for agy / claude / codex."""
    target_l = (target or "").strip().lower()
    if target_l not in ("agy", "claude", "codex"):
        raise ValueError(f"不支持的插件目标: {target}")

    import fetch_linux_arm64_clis as fetcher

    old_ssl = fetcher._SSL_CONTEXT
    try:
        fetcher._SSL_CONTEXT = _build_android_ssl_context()
        if target_l == "agy":
            try:
                rel = json.loads(fetcher._fetch_text(fetcher.AGY_TERMUX_LATEST_API, timeout=20))
                tag = _normalize_ver(str(rel.get("tag_name") or ""))
                if tag:
                    return tag
            except Exception:
                pass
            manifest = json.loads(fetcher._fetch_text(fetcher.AGY_UPSTREAM_MANIFEST, timeout=20))
            return _normalize_ver(str(manifest.get("version") or ""))
        if target_l == "claude":
            return _normalize_ver(fetcher._fetch_text(f"{fetcher.CLAUDE_BASE}/latest", timeout=20))
        if target_l == "codex":
            rel = json.loads(fetcher._fetch_text(fetcher.CODEX_LATEST, timeout=20))
            return _normalize_ver(str(rel.get("tag_name") or ""))
    finally:
        fetcher._SSL_CONTEXT = old_ssl
    return ""


def _build_android_ssl_context() -> ssl.SSLContext | None:
    """Use Android's system CA bundle built by android_cli_arm64 so urllib HTTPS always succeeds."""
    try:
        import android_cli_arm64 as aca

        ca = getattr(aca, "_CACERT_BUNDLE", None)
        if ca and Path(ca).is_file():
            return ssl.create_default_context(cafile=str(ca))
    except Exception:
        pass
    try:
        return ssl.create_default_context()
    except Exception:
        return None


def stage_cli_plugin_files(target: str, stage_root: str, progress_host: Any = None) -> str:
    """Download & extract official ARM64 CLI files into ``stage_root/{jniLibs/arm64-v8a,assets}``.

    ``progress_host`` may be a Kotlin object exposing ``onProgress(percent: Int, message: String)``.
    Returns the absolute path of ``stage_root`` on success, or raises RuntimeError on failure.
    """
    target_l = (target or "").strip().lower()
    if target_l not in ("agy", "claude", "codex"):
        raise ValueError(f"不支持的插件目标: {target}")

    def emit(pct: int, msg: str) -> None:
        if progress_host is not None:
            try:
                progress_host.onProgress(int(pct), str(msg))
            except Exception:
                pass

    root = Path(stage_root).resolve()
    jni_dir = root / "jniLibs" / "arm64-v8a"
    assets_dir = root / "assets"

    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    jni_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)

    import fetch_linux_arm64_clis as fetcher

    disp_map = {
        "agy": "Antigravity (agy)",
        "claude": "Claude Code",
        "codex": "Codex (ChatGPT)",
    }
    disp = disp_map.get(target_l, target_l)

    with _BUILD_LOCK:
        old_jni = fetcher.JNILIBS_ARM64
        old_assets = fetcher.ANDROID_ASSETS
        old_ssl = fetcher._SSL_CONTEXT
        old_cb = fetcher._PROGRESS_CALLBACK
        old_range = fetcher._PROGRESS_RANGE
        try:
            fetcher.JNILIBS_ARM64 = jni_dir
            fetcher.ANDROID_ASSETS = assets_dir
            fetcher._SSL_CONTEXT = _build_android_ssl_context()
            fetcher._PROGRESS_CALLBACK = emit

            if target_l == "agy":
                emit(3, f"正在查询 {disp} 最新官方版本...")
                fetcher._PROGRESS_RANGE = (8, 58)
            elif target_l == "claude":
                emit(3, f"正在查询 {disp} 官方版本清单...")
                fetcher._PROGRESS_RANGE = (8, 76)
            else:
                emit(3, f"正在查询 {disp} 官方发布...")
                fetcher._PROGRESS_RANGE = (8, 78)

            fetcher.fetch_target(target_l)

            # Stamp upstream version into plugin assets so CliPluginManager can compare versions on update checks
            try:
                ver_str = get_latest_cli_version(target_l)
                if ver_str:
                    (assets_dir / "plugin_cli_version.txt").write_text(ver_str, encoding="utf-8")
            except Exception:
                pass

            if target_l == "agy":
                emit(78, "核心与 glibc 运行库已就绪，准备封装插件...")
            elif target_l == "claude":
                emit(80, "Claude Code 与 musl 加载器已就绪，准备封装插件...")
            else:
                emit(82, "Codex 核心已就绪，准备封装插件...")

            so_files = list(jni_dir.glob("*.so"))
            if not so_files:
                raise RuntimeError(f"未能提取到 {disp} 的可执行文件")
            return str(root)
        finally:
            fetcher.JNILIBS_ARM64 = old_jni
            fetcher.ANDROID_ASSETS = old_assets
            fetcher._SSL_CONTEXT = old_ssl
            fetcher._PROGRESS_CALLBACK = old_cb
            fetcher._PROGRESS_RANGE = old_range
