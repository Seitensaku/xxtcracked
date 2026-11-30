"""Wallpaper Engine library discovery (pure stdlib, Windows-first, safe elsewhere).

Scans Steam's workshop content folder for Wallpaper Engine projects (appid 431960)
and the user's local WE projects, parses each ``project.json`` and exposes a small,
fenced API used by ``core/server.py``:

- :func:`scan`            -> ``{"items": [...], "we": {...}}`` (cached 60 s)
- :func:`get_item`        -> one item by id (from cache)
- :func:`preview_file`    -> absolute preview image path (or None)
- :func:`item_file`       -> fenced absolute path for ``<id>/<relative>`` (or None)

Nothing here imports third-party code; the module degrades to an empty list on
macOS / Android / Linux where Wallpaper Engine does not exist.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

WE_APP_ID = "431960"
CACHE_TTL_SEC = 60.0
HEAVY_PACKAGE_MB = 120.0

_VIDEO_EXT = {".mp4", ".webm", ".mkv", ".mov", ".avi"}
_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
_PKG_NAMES = ("scene.pkg", "gifscene.pkg", "scene.json")

_KIND_LABELS = {
    "scene": "场景",
    "video": "视频",
    "web": "网页",
    "image": "图片",
    "application": "应用",
    "other": "其他",
}

_cache_lock = threading.Lock()
_cache: dict[str, Any] = {"ts": 0.0, "items": [], "by_id": {}, "we": {}, "error": ""}


# --------------------------------------------------------------------------- #
# Steam discovery
# --------------------------------------------------------------------------- #
def _vdf_strings(text: str, key: str) -> list[str]:
    """Pull ``"key" "value"`` pairs out of a small Valve VDF snippet."""
    pattern = re.compile(r'"' + re.escape(key) + r'"\s+"([^"]+)"', re.IGNORECASE)
    return [m.group(1).replace("\\\\", "\\") for m in pattern.finditer(text)]


def _steam_roots() -> list[Path]:
    """Candidate Steam roots: registry hint first, then the usual install paths."""
    roots: list[Path] = []
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            for name in ("SteamPath", "SteamExe"):
                try:
                    raw = str(winreg.QueryValueEx(key, name)[0] or "").strip()
                except OSError:
                    continue
                if not raw:
                    continue
                p = Path(raw.replace("/", "\\"))
                roots.append(p.parent if p.name.lower() == "steam.exe" else p)
    except Exception:
        pass

    for drive in ("C", "D", "E", "F", "G"):
        for tail in ("Steam", "Program Files (x86)\\Steam", "Program Files\\Steam", "SteamLibrary"):
            roots.append(Path(f"{drive}:\\{tail}"))

    seen: set[str] = set()
    out: list[Path] = []
    for r in roots:
        key = os.path.normcase(str(r))
        if key in seen:
            continue
        seen.add(key)
        if (r / "steamapps").is_dir():
            out.append(r)
    return out


def _library_roots() -> list[Path]:
    """All Steam libraries, expanding ``libraryfolders.vdf``."""
    roots: list[Path] = []
    for steam in _steam_roots():
        roots.append(steam)
        vdf = steam / "steamapps" / "libraryfolders.vdf"
        if not vdf.exists():
            continue
        try:
            text = vdf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for raw in _vdf_strings(text, "path"):
            if raw:
                roots.append(Path(raw))

    seen: set[str] = set()
    out: list[Path] = []
    for r in roots:
        key = os.path.normcase(str(r))
        if key in seen:
            continue
        seen.add(key)
        if (r / "steamapps").is_dir():
            out.append(r)
    return out


def _find_we_root() -> Path | None:
    """The Wallpaper Engine install folder itself (for config.json + local projects)."""
    for lib in _library_roots():
        candidate = lib / "steamapps" / "common" / "wallpaper_engine"
        if (candidate / "wallpaper32.exe").exists() or (candidate / "config.json").exists():
            return candidate
    return None


# --------------------------------------------------------------------------- #
# project.json parsing
# --------------------------------------------------------------------------- #
def _guess_type(project: dict[str, Any], entry: str) -> str:
    raw = str(project.get("type") or "").strip().lower()
    if raw in ("scene", "video", "web", "application"):
        return raw
    ext = Path(entry).suffix.lower() if entry else ""
    if ext in _VIDEO_EXT:
        return "video"
    if ext in _IMAGE_EXT:
        return "image"
    if ext in (".html", ".htm"):
        return "web"
    if ext == ".pkg" or Path(entry).name.lower() in _PKG_NAMES:
        return "scene"
    return "other"


def _entry_file(project: dict[str, Any], folder: Path) -> str:
    """Best-effort entry file inside the wallpaper folder."""
    declared = str(project.get("file") or "").strip()
    if declared and (folder / declared).exists():
        return declared
    for name in _PKG_NAMES:
        if (folder / name).exists():
            return name
    for pattern in ("*.mp4", "*.webm", "*.html", "*.jpg", "*.png", "*.gif"):
        hits = sorted(folder.glob(pattern))
        if hits:
            return hits[0].name
    return declared


def _preview_name(project: dict[str, Any], folder: Path) -> str:
    declared = str(project.get("preview") or "").strip()
    if declared and (folder / declared).exists():
        return declared
    for name in ("preview.jpg", "preview.png", "preview.gif", "preview.webp"):
        if (folder / name).exists():
            return name
    return ""


def _make_item(project: dict[str, Any], folder: Path, source: str, item_id: str) -> dict[str, Any] | None:
    if not isinstance(project, dict):
        return None
    title = str(project.get("title") or folder.name).strip() or folder.name
    entry = _entry_file(project, folder)
    kind = _guess_type(project, entry)
    if kind in ("application",):
        return None

    entry_path = folder / entry if entry else None
    size_bytes = 0
    try:
        if entry_path is not None and entry_path.is_file():
            size_bytes = entry_path.stat().st_size
    except OSError:
        size_bytes = 0

    size_mb = round(size_bytes / (1024 * 1024), 1)
    preview = _preview_name(project, folder)

    return {
        "id": item_id,
        "title": title,
        "type": kind,
        "kindLabel": _KIND_LABELS.get(kind, "其他"),
        "entry": entry,
        "folder": folder.name,
        "dir": str(folder),
        "preview": preview,
        "hasPreview": bool(preview),
        "sizeMB": size_mb,
        "heavy": size_mb >= HEAVY_PACKAGE_MB,
        "source": source,
        "current": False,
        "currentRank": 99,
    }


def _scan_folder(folder: Path, source: str, item_id: str) -> dict[str, Any] | None:
    manifest = folder / "project.json"
    if not manifest.is_file():
        return None
    try:
        project = json.loads(manifest.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return None
    return _make_item(project, folder, source, item_id)


def _current_desktop_files(we_root: Path | None) -> dict[str, int]:
    """Absolute paths currently assigned to a monitor by WE -> monitor order rank."""
    if we_root is None:
        return {}
    cfg = we_root / "config.json"
    if not cfg.is_file():
        return {}
    try:
        data = json.loads(cfg.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}

    files: dict[str, int] = {}

    def find_selected(node: Any, depth: int = 0) -> Any:
        """WE nests its user section under the Windows account name: search for it."""
        if depth > 6:
            return None
        if isinstance(node, dict):
            if isinstance(node.get("selectedwallpapers"), dict):
                return node.get("selectedwallpapers")
            for val in node.values():
                hit = find_selected(val, depth + 1)
                if hit is not None:
                    return hit
        return None

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, val in node.items():
                if key.lower() == "file" and isinstance(val, str) and val.strip():
                    try:
                        norm = os.path.normcase(os.path.abspath(val.strip().replace("/", "\\")))
                    except (OSError, ValueError):
                        continue
                    files.setdefault(norm, len(files))
                else:
                    walk(val)
        elif isinstance(node, list):
            for val in node:
                walk(val)

    try:
        walk(find_selected(data))
    except Exception:
        pass
    return files


def _scan_uncached() -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    we_root = _find_we_root()
    current_files = _current_desktop_files(we_root)

    for lib in _library_roots():
        workshop = lib / "steamapps" / "workshop" / "content" / WE_APP_ID
        if not workshop.is_dir():
            continue
        try:
            folders = sorted((p for p in workshop.iterdir() if p.is_dir()), key=lambda p: p.name)
        except OSError:
            continue
        for folder in folders:
            item = _scan_folder(folder, "workshop", folder.name)
            if item:
                items.append(item)

    local_root = (we_root / "projects" / "myprojects") if we_root else None
    if local_root is not None and local_root.is_dir():
        try:
            folders = sorted((p for p in local_root.iterdir() if p.is_dir()), key=lambda p: p.name.lower())
        except OSError:
            folders = []
        for folder in folders:
            item = _scan_folder(folder, "local", "local-" + folder.name)
            if item:
                items.append(item)

    # Mark the wallpaper(s) currently on the desktop (rank = monitor order in WE config).
    for item in items:
        entry = Path(item["dir"]) / item["entry"] if item["entry"] else None
        if entry is None:
            continue
        norm = os.path.normcase(os.path.abspath(str(entry)))
        if norm in current_files:
            item["current"] = True
            item["currentRank"] = current_files[norm]

    # Current first (primary monitor first), then scene before video, then title.
    type_order = {"scene": 0, "video": 1, "web": 2, "image": 3, "other": 4}
    items.sort(
        key=lambda it: (
            0 if it.get("current") else 1,
            int(it.get("currentRank", 99)),
            type_order.get(it["type"], 9),
            it["title"].lower(),
        )
    )

    we_meta = {
        "installed": bool(we_root),
        "root": str(we_root) if we_root else "",
        "initialized": bool(we_root and (we_root / "config.json").is_file()),
        "count": len(items),
        "sceneCount": sum(1 for it in items if it["type"] == "scene"),
        "videoCount": sum(1 for it in items if it["type"] == "video"),
    }
    return {"items": items, "we": we_meta, "error": ""}


def scan(force: bool = False) -> dict[str, Any]:
    """Return ``{"items", "we", "scannedAt", "error"}``, cached for ``CACHE_TTL_SEC``."""
    now = time.time()
    with _cache_lock:
        fresh = (now - float(_cache.get("ts") or 0)) < CACHE_TTL_SEC
        if fresh and not force and _cache.get("items") is not None:
            return {
                "items": list(_cache["items"]),
                "we": dict(_cache.get("we") or {}),
                "scannedAt": _cache.get("ts") or 0,
                "error": _cache.get("error") or "",
            }

    # Scan outside the lock (disk I/O), then publish atomically.
    try:
        result = _scan_uncached()
    except Exception as exc:  # never let a broken library kill the API
        result = {"items": [], "we": {"installed": False}, "error": str(exc)}

    by_id = {item["id"]: item for item in result["items"]}
    with _cache_lock:
        _cache.update(
            {
                "ts": time.time(),
                "items": result["items"],
                "by_id": by_id,
                "we": result["we"],
                "error": result.get("error") or "",
            }
        )
        return {
            "items": list(_cache["items"]),
            "we": dict(_cache["we"]),
            "scannedAt": _cache["ts"],
            "error": _cache["error"],
        }


def get_item(item_id: str) -> dict[str, Any] | None:
    """Look one wallpaper up (scanning on first use)."""
    key = (item_id or "").strip()
    if not key:
        return None
    scan()
    with _cache_lock:
        return dict(_cache["by_id"].get(key) or {}) or None


def _item_dir(item_id: str) -> Path | None:
    item = get_item(item_id)
    if not item:
        return None
    folder = Path(str(item.get("dir") or ""))
    if not folder.is_dir():
        return None
    return folder


def item_file(item_id: str, relative: str) -> Path | None:
    """Fenced path resolution: ``<wallpaper folder>/<relative>`` or None if outside."""
    folder = _item_dir(item_id)
    if folder is None:
        return None
    rel = (relative or "").replace("\\", "/").lstrip("/")
    if not rel or ".." in rel.split("/"):
        return None
    try:
        target = (folder / rel).resolve()
        base = folder.resolve()
    except OSError:
        return None
    if target == base or not str(target).startswith(str(base) + os.sep):
        return None
    return target if target.is_file() else None


CUSTOM_DIR_NAME = "wallpaper_custom"
CUSTOM_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}


def custom_dir() -> Path:
    """用户自己上传的背景图存放目录（data/wallpaper_custom）。"""
    from .paths import DATA_DIR

    folder = DATA_DIR / CUSTOM_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def custom_file(name: str) -> Path | None:
    """按文件名取一张自定义图（防目录穿越）。"""
    raw = (name or "").strip()
    if not raw or "/" in raw or "\\" in raw or raw.startswith("."):
        return None
    try:
        base = custom_dir().resolve()
        path = (base / raw).resolve()
    except OSError:
        return None
    if not str(path).startswith(str(base) + os.sep) or not path.is_file():
        return None
    return path


def save_custom(payload: bytes, name: str) -> Path | None:
    """保存用户上传的图片；只保留最新一张（旧图删除，免得堆积）。"""
    ext = Path(name or "").suffix.lower()
    if ext not in CUSTOM_EXTS or not payload or len(payload) > 30 * 1024 * 1024:
        return None
    folder = custom_dir()
    target = folder / f"custom_{uuid.uuid4().hex}{ext}"
    try:
        target.write_bytes(payload)
    except OSError:
        return None
    for old in folder.glob("custom_*"):
        if old.name != target.name:
            try:
                old.unlink()
            except OSError:
                pass
    return target


def current_preview() -> Path | None:
    """当前真正在用的那张图（给原生工具栏磨砂用；自定义图与 WE 预览通用）。"""
    try:
        from .config import load_config

        cfg = load_config()
    except Exception:
        return None
    if str(cfg.get("wallpaper_source") or "we") == "custom":
        return custom_file(str(cfg.get("wallpaper_custom") or ""))
    return preview_file(str(cfg.get("wallpaper_id") or ""))


def current_summary() -> dict[str, Any]:
    """前端挂载用的“当前背景”摘要（WE 或自定义图统一成一份结构）。"""
    try:
        from .config import load_config

        cfg = load_config()
    except Exception:
        return {}
    if str(cfg.get("wallpaper_source") or "we") == "custom":
        path = custom_file(str(cfg.get("wallpaper_custom") or ""))
        if not path:
            return {}
        return {
            "id": "custom",
            "source": "custom",
            "title": "我的图片",
            "kindLabel": "自定义图片",
            "type": "image",
            "entry": path.name,
            "url": f"/api/wallpaper/custom/{path.name}",
            "hasPreview": True,
            "previewUrl": f"/api/wallpaper/custom/{path.name}",
        }
    summary = public_summary(str(cfg.get("wallpaper_id") or ""))
    if summary:
        summary["source"] = "we"
    return summary

def preview_file(item_id: str) -> Path | None:
    item = get_item(item_id)
    if not item or not item.get("hasPreview"):
        return None
    folder = Path(str(item.get("dir") or ""))
    name = str(item.get("preview") or "")
    if not name:
        return None
    try:
        path = (folder / name).resolve()
        base = folder.resolve()
    except OSError:
        return None
    if not str(path).startswith(str(base) + os.sep) or not path.is_file():
        return None
    return path


def public_summary(item_id: str) -> dict[str, Any]:
    """The subset the frontend needs to mount a wallpaper (no absolute paths)."""
    item = get_item(item_id)
    if not item:
        return {}
    return {
        "id": item["id"],
        "title": item["title"],
        "type": item["type"],
        "kindLabel": item["kindLabel"],
        "entry": item["entry"],
        "sizeMB": item["sizeMB"],
        "hasPreview": item["hasPreview"],
        "heavy": item["heavy"],
        "source": item["source"],
    }
