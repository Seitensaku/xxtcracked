"""Android 10–17 / Linux-on-ARM64 CLI adapter (agy / claude / codex) + Direct Gemini API mode.

This module lives strictly inside ``mobile/`` and is patched into ``core.cli_manager``,
``core.ai_engine``, and ``core.server`` ONLY when running inside the Android shell.
It NEVER modifies ``core/`` or affects Windows behavior.

Why Android needs this adapter for Antigravity (``agy``), Claude Code, and Codex:
1. Android 10–17 (targetSdk >= 29) SELinux W^X strictly blocks ``execve()`` / ``mmap(PROT_EXEC)``
   inside writable app data directories (``filesDir/neo_runtime/tools/`` -> Errno 13).
   Only binaries packaged under ``jniLibs/arm64-v8a/lib*.so`` (extracted to ``nativeLibraryDir``)
   are permitted to execute.
2. Official upstream ``agy`` Linux ARM64 binary is dynamically linked against GNU ``glibc`` and
   uses 48-bit VA TCMalloc (crashing on Android's 39-bit VA kernels). Using
   ``mobile/scripts/fetch_linux_arm64_clis.py --targets agy`` bundles VA39-patched ``libagy_va39.so``
   + Android-adapted Termux ``glibc`` loader/libs into ``jniLibs/arm64-v8a/``.
3. At runtime, this adapter:
   - Materializes SONAME symlinks (``libc.so.6 -> <nativeLibraryDir>/libglibc_libc_so_6.so``)
     inside ``filesDir/neo_runtime/glibc_lib/`` (inode stays in executable ``nativeLibraryDir``!).
   - Builds a PEM CA bundle from Android's system CA store (``SSL_CERT_FILE``).
   - Runs a tiny local HTTP/HTTPS CONNECT proxy on ``127.0.0.1`` using Android's native Bionic
     DNS so ``agy``/``claude``/``codex`` never fail due to missing ``/etc/resolv.conf``.
   - Patches ``agy`` OAuth login to capture URLs cleanly without a desktop console window.
4. Zero-binary instant fallback for Antigravity (Gemini):
   - If the user enters a Google AI Studio Gemini API Key (``AIza...``) in Antigravity's
     "自定义路径" field (or ``GEMINI_API_KEY`` env), all status checks, model refreshes, and
     multimodal (text + screenshot) prompts route directly to Google's official Gemini REST API
     using pure Python stdlib!
"""

from __future__ import annotations

import base64
import json
import os
import platform
import re
import select
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

try:
    import pty  # type: ignore[import-not-found]
except Exception:
    pty = None  # type: ignore[assignment]

_NATIVE_LIB_DIR: Path | None = None
_ANDROID_HOME_DIR: Path | None = None
_RUNTIME_ROOT: Path | None = None
_GLIBC_LIB_DIR: Path | None = None
_GLIBC_SOURCE_LIB_DIR: Path | None = None
_CACERT_BUNDLE: Path | None = None
_PLUGIN_LIB_DIR_RESOLVER: Callable[[str], str] | None = None
_PLUGIN_ASSET_TEXT_RESOLVER: Callable[[str, str], str] | None = None


def set_android_plugin_resolver(
    lib_dir_fn: Callable[[str], str] | None,
    asset_text_fn: Callable[[str, str], str] | None = None,
) -> None:
    """Register live Kotlin PackageManager resolvers for standalone CLI plugin APKs."""
    global _PLUGIN_LIB_DIR_RESOLVER, _PLUGIN_ASSET_TEXT_RESOLVER
    _PLUGIN_LIB_DIR_RESOLVER = lib_dir_fn
    _PLUGIN_ASSET_TEXT_RESOLVER = asset_text_fn

_LOCAL_PROXY: "_AndroidLocalDnsProxy | None" = None
_LOCAL_PROXY_LOCK = threading.Lock()

_IMG_PROMPT_PATH_RE = re.compile(
    r"\[(?:请直接读取本地图片文件|请读取本地图片文件|请直接完整阅读本地题目截图作答|请结合附带图片)[^:\]]*:\s*([^\]]+)\]"
)
_FULL_ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def _open_android_pty(rows: int = 40, cols: int = 1024) -> tuple[int, int] | None:
    """Open a real Linux PTY on Android via /dev/ptmx + TIOCSPTLCK/TIOCGPTN.

    CPython's pty.openpty() falls back to scanning legacy BSD /dev/pty* and raises
    'out of pty devices' inside Android's sandbox. Direct /dev/ptmx ioctl works on
    Android untrusted_app (same mechanism Termux uses) and cleanly returns None to
    fall back to subprocess.PIPE if SELinux blocks ptmx on a given device.
    """
    try:
        import fcntl
        import struct

        master_fd = os.open("/dev/ptmx", os.O_RDWR | os.O_NOCTTY)
        try:
            tiocsptlck = 0x40045431
            tiocgptn = 0x80045430
            tiocswinsz = 0x5414
            fcntl.ioctl(master_fd, tiocsptlck, struct.pack("i", 0))
            pty_num = struct.unpack("i", fcntl.ioctl(master_fd, tiocgptn, struct.pack("i", 0)))[0]
            slave_fd = os.open(f"/dev/pts/{pty_num}", os.O_RDWR | os.O_NOCTTY)
            try:
                fcntl.ioctl(slave_fd, tiocswinsz, struct.pack("HHHH", rows, cols, 0, 0))
            except Exception:
                pass
            return master_fd, slave_fd
        except Exception:
            os.close(master_fd)
            raise
    except Exception:
        return None


# ==================== Local HTTP/HTTPS CONNECT Proxy (Native Android DNS Bridge) ====================

class _AndroidLocalDnsProxy:
    """Tiny stdlib HTTP/HTTPS CONNECT proxy on 127.0.0.1.

    glibc/Go binaries on Android lack ``/etc/resolv.conf`` and fail DNS lookups.
    Routing them through ``HTTPS_PROXY=http://127.0.0.1:<port>`` delegates all DNS
    resolution and TCP connections to Python's Android Bionic ``netd`` stack.
    """

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(64)
        self.port: int = int(self._sock.getsockname()[1])
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._accept_loop, name="AndroidCliDnsProxy", daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                client, _ = self._sock.accept()
                threading.Thread(target=self._handle_client, args=(client,), daemon=True).start()
            except OSError:
                break

    @staticmethod
    def _pipe(a: socket.socket, b: socket.socket) -> None:
        try:
            a.setblocking(False)
            b.setblocking(False)
            while True:
                rlist, _, xlist = select.select([a, b], [], [a, b], 60.0)
                if xlist or not rlist:
                    break
                for src in rlist:
                    dst = b if src is a else a
                    data = src.recv(32768)
                    if not data:
                        return
                    dst.setblocking(True)
                    dst.sendall(data)
                    dst.setblocking(False)
        except Exception:
            pass

    def _handle_client(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            client.settimeout(15.0)
            req = b""
            while b"\r\n\r\n" not in req and len(req) < 65536:
                chunk = client.recv(4096)
                if not chunk:
                    return
                req += chunk
            head, rest = req.split(b"\r\n\r\n", 1)
            lines = head.decode("iso-8859-1", errors="replace").split("\r\n")
            if not lines:
                return
            parts = lines[0].split()
            if len(parts) < 2:
                return
            method, target = parts[0].upper(), parts[1]

            if method == "CONNECT":
                if ":" in target:
                    host, port_s = target.rsplit(":", 1)
                    port = int(port_s)
                else:
                    host, port = target, 443
                host = host.strip("[]")
                upstream = socket.create_connection((host, port), timeout=15.0)
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if rest:
                    upstream.sendall(rest)
                self._pipe(client, upstream)
            else:
                parsed = urllib.parse.urlsplit(target)
                host = parsed.hostname or ""
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
                if not host:
                    client.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                    return
                path = parsed.path or "/"
                if parsed.query:
                    path = f"{path}?{parsed.query}"
                new_first = f"{method} {path} HTTP/1.1"
                fwd_lines = [new_first] + [
                    ln for ln in lines[1:] if not ln.lower().startswith("proxy-connection:")
                ]
                upstream = socket.create_connection((host, port), timeout=15.0)
                upstream.sendall(("\r\n".join(fwd_lines) + "\r\n\r\n").encode("iso-8859-1") + rest)
                self._pipe(client, upstream)
        except Exception:
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            except Exception:
                pass
        finally:
            for s in (upstream, client):
                if s is not None:
                    try:
                        s.close()
                    except Exception:
                        pass


def _ensure_local_proxy_url() -> str:
    global _LOCAL_PROXY
    with _LOCAL_PROXY_LOCK:
        if _LOCAL_PROXY is None:
            _LOCAL_PROXY = _AndroidLocalDnsProxy()
        return _LOCAL_PROXY.url


# ==================== Android Environment, CA Bundle & glibc Symlink Setup ====================

def _ensure_android_cacert_bundle(runtime_root: Path) -> Path | None:
    """Build a standard PEM CA bundle from Android's system trust store."""
    global _CACERT_BUNDLE
    out_pem = runtime_root / "cacert.pem"
    try:
        if out_pem.is_file() and out_pem.stat().st_size > 40_000:
            _CACERT_BUNDLE = out_pem
            return out_pem
        cert_dirs = [
            Path("/apex/com.android.conscrypt/cacerts"),
            Path("/system/etc/security/cacerts"),
        ]
        blocks: list[str] = []
        seen_names: set[str] = set()
        for cdir in cert_dirs:
            if not cdir.is_dir():
                continue
            for f in sorted(cdir.iterdir()):
                if not f.is_file() or f.name in seen_names:
                    continue
                seen_names.add(f.name)
                try:
                    txt = f.read_text(encoding="utf-8", errors="ignore")
                    start = txt.find("-----BEGIN CERTIFICATE-----")
                    end = txt.rfind("-----END CERTIFICATE-----")
                    if start != -1 and end != -1 and end > start:
                        blocks.append(txt[start : end + len("-----END CERTIFICATE-----")].strip())
                except Exception:
                    continue
        if blocks:
            out_pem.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
            _CACERT_BUNDLE = out_pem
            return out_pem
    except Exception:
        pass
    return None


def _materialize_glibc_symlinks(runtime_root: Path, native_lib_dir: Path | None) -> Path | None:
    """Create SONAME symlinks in runtime_root/glibc_lib/ pointing into executable nativeLibraryDir."""
    global _GLIBC_LIB_DIR, _GLIBC_SOURCE_LIB_DIR
    if not native_lib_dir or not native_lib_dir.is_dir():
        return None

    lib_dir = runtime_root / "glibc_lib"
    lib_dir.mkdir(parents=True, exist_ok=True)

    mapping: dict[str, str] = {}
    # 1. Prefer glibc_soname_map.json from the installed agy plugin APK assets if available
    if _PLUGIN_ASSET_TEXT_RESOLVER is not None:
        try:
            plugin_map_txt = str(_PLUGIN_ASSET_TEXT_RESOLVER("agy", "glibc_soname_map.json") or "").strip()
            if plugin_map_txt:
                loaded = json.loads(plugin_map_txt)
                if isinstance(loaded, dict):
                    mapping = {str(k): str(v) for k, v in loaded.items()}
        except Exception:
            pass
    # 2. Fall back to main app runtime_root/glibc_soname_map.json
    if not mapping:
        map_file = runtime_root / "glibc_soname_map.json"
        if map_file.is_file():
            try:
                loaded = json.loads(map_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(loaded, dict):
                    mapping = {str(k): str(v) for k, v in loaded.items()}
            except Exception:
                pass

    # 3. Auto-discover fallback if map file wasn't synced yet
    if not mapping:
        known_defaults = {
            "ld-linux-aarch64.so.1": "libagy_ld.so",
            "libc.so.6": "libglibc_libc_so_6.so",
            "libm.so.6": "libglibc_libm_so_6.so",
            "libdl.so.2": "libglibc_libdl_so_2.so",
            "libpthread.so.0": "libglibc_libpthread_so_0.so",
            "librt.so.1": "libglibc_librt_so_1.so",
            "libresolv.so.2": "libglibc_libresolv_so_2.so",
            "libnss_dns.so.2": "libglibc_libnss_dns_so_2.so",
            "libnss_files.so.2": "libglibc_libnss_files_so_2.so",
            "libgcc_s.so.1": "libglibc_libgcc_s_so_1.so",
            "libstdc++.so.6": "libglibc_libstdc___so_6.so",
        }
        for soname, jni_name in known_defaults.items():
            if (native_lib_dir / jni_name).is_file():
                mapping[soname] = jni_name

    linked_any = False
    for soname, jni_name in mapping.items():
        target_so = native_lib_dir / jni_name
        if not target_so.is_file():
            continue
        link_path = lib_dir / soname
        try:
            if link_path.is_symlink():
                if os.readlink(link_path) == str(target_so):
                    linked_any = True
                    continue
                link_path.unlink()
            elif link_path.exists():
                link_path.unlink()
            os.symlink(str(target_so), str(link_path))
            linked_any = True
        except OSError:
            continue

    if linked_any:
        _GLIBC_LIB_DIR = lib_dir
        _GLIBC_SOURCE_LIB_DIR = native_lib_dir
        return lib_dir
    return None


def configure_android_cli_env(
    native_lib_dir: str | None = None,
    home_dir: str | None = None,
    runtime_root: str | None = None,
) -> None:
    """Register Android nativeLibraryDir, writable HOME, CA bundle, and glibc symlinks."""
    global _NATIVE_LIB_DIR, _ANDROID_HOME_DIR, _RUNTIME_ROOT
    if native_lib_dir:
        p = Path(native_lib_dir)
        if p.exists():
            _NATIVE_LIB_DIR = p
    if home_dir:
        hp = Path(home_dir)
        hp.mkdir(parents=True, exist_ok=True)
        _ANDROID_HOME_DIR = hp
        os.environ["HOME"] = str(hp)
        os.environ.setdefault("XDG_CONFIG_HOME", str(hp / ".config"))
        os.environ.setdefault("XDG_DATA_HOME", str(hp / ".local" / "share"))
        os.environ.setdefault("XDG_CACHE_HOME", str(hp / ".cache"))
        os.environ.setdefault("TMPDIR", str(hp / "tmp"))
        (hp / "tmp").mkdir(parents=True, exist_ok=True)

    root = Path(runtime_root) if runtime_root else (Path(home_dir).parent if home_dir else None)
    if root and root.exists():
        _RUNTIME_ROOT = root
        _ensure_android_cacert_bundle(root)
        _materialize_glibc_symlinks(root, _NATIVE_LIB_DIR)


def _build_android_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Sanitize env for foreign ARM64 glibc/musl CLIs running inside Android sandbox."""
    env = os.environ.copy()
    # Never leak Android Bionic / Termux LD_PRELOAD or LD_LIBRARY_PATH into glibc/musl binaries
    for bad in ("LD_PRELOAD", "LD_LIBRARY_PATH", "DBUS_SESSION_BUS_ADDRESS"):
        env.pop(bad, None)

    if _ANDROID_HOME_DIR:
        env["HOME"] = str(_ANDROID_HOME_DIR)
        env["XDG_CONFIG_HOME"] = str(_ANDROID_HOME_DIR / ".config")
        env["XDG_DATA_HOME"] = str(_ANDROID_HOME_DIR / ".local" / "share")
        env["XDG_CACHE_HOME"] = str(_ANDROID_HOME_DIR / ".cache")
        env["TMPDIR"] = str(_ANDROID_HOME_DIR / "tmp")

    if _CACERT_BUNDLE and _CACERT_BUNDLE.is_file():
        env["SSL_CERT_FILE"] = str(_CACERT_BUNDLE)
        env["NODE_EXTRA_CA_CERTS"] = str(_CACERT_BUNDLE)
    if Path("/apex/com.android.conscrypt/cacerts").is_dir():
        env.setdefault("SSL_CERT_DIR", "/apex/com.android.conscrypt/cacerts")

    # Route outbound HTTPS/HTTP through our Bionic-backed local CONNECT proxy unless user already set one
    if not env.get("HTTPS_PROXY") and not env.get("https_proxy"):
        proxy_url = _ensure_local_proxy_url()
        env["HTTPS_PROXY"] = proxy_url
        env["HTTP_PROXY"] = proxy_url
        env["https_proxy"] = proxy_url
        env["http_proxy"] = proxy_url
        env["NO_PROXY"] = "127.0.0.1,localhost,::1"
        env["no_proxy"] = "127.0.0.1,localhost,::1"

    env.setdefault("GODEBUG", "netdns=go")
    env.setdefault("NO_COLOR", "1")
    env.setdefault("SHELL", "/system/bin/sh")
    env.setdefault("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")
    cur_path = env.get("PATH") or ""
    if "/system/bin" not in cur_path.split(":"):
        env["PATH"] = f"{cur_path}:/system/bin" if cur_path else "/system/bin:/system/xbin"
    if extra:
        env.update(extra)
    return env


def _elf_needs_musl_loader(bin_path: str) -> bool:
    """Inspect ELF64 PT_INTERP to detect whether a binary requires ld-musl-aarch64.so.1."""
    try:
        import struct

        with open(bin_path, "rb") as f:
            hdr = f.read(64)
            if len(hdr) < 64 or hdr[:4] != b"\x7fELF" or hdr[4] != 2 or hdr[5] != 1:
                return False
            e_phoff = struct.unpack_from("<Q", hdr, 32)[0]
            e_phentsize, e_phnum = struct.unpack_from("<HH", hdr, 54)
            f.seek(e_phoff)
            ph_data = f.read(e_phentsize * e_phnum)
            for i in range(e_phnum):
                off = i * e_phentsize
                if off + 56 > len(ph_data):
                    break
                p_type, _flags, p_offset, _va, _pa, p_filesz = struct.unpack_from("<IIQQQQ", ph_data, off)
                if p_type == 3 and 0 < p_filesz < 256:  # PT_INTERP
                    f.seek(p_offset)
                    interp = f.read(p_filesz).split(b"\x00", 1)[0].decode("utf-8", errors="ignore").lower()
                    return "musl" in interp
    except Exception:
        pass
    return False


def _is_arm64_linux() -> bool:
    mach = (platform.machine() or "").lower()
    return any(k in mach for k in ("aarch64", "arm64", "armv8"))


def _get_native_lib_search_dirs(target: str) -> list[Path]:
    """Return executable nativeLibraryDir candidates: standalone plugin APK first, then main APK."""
    dirs: list[Path] = []
    if _PLUGIN_LIB_DIR_RESOLVER is not None:
        try:
            plugin_dir_s = str(_PLUGIN_LIB_DIR_RESOLVER(target) or "").strip()
            if plugin_dir_s:
                p = Path(plugin_dir_s)
                if p.is_dir():
                    dirs.append(p)
        except Exception:
            pass
    if _NATIVE_LIB_DIR and _NATIVE_LIB_DIR.is_dir() and _NATIVE_LIB_DIR not in dirs:
        dirs.append(_NATIVE_LIB_DIR)
    return dirs


def find_android_native_lib_cli(target: str) -> str | None:
    """Locate W^X-executable CLI in installed plugin APK or main APK nativeLibraryDir."""
    target = (target or "").strip().lower()
    if not target:
        return None
    for lib_dir in _get_native_lib_search_dirs(target):
        if target == "agy":
            candidates = [
                lib_dir / "libagy_va39.so",
                lib_dir / "libagy.so",
                lib_dir / "libcli_agy.so",
            ]
        else:
            candidates = [
                lib_dir / f"lib{target}.so",
                lib_dir / f"libcli_{target}.so",
            ]
        for cand in candidates:
            if cand.is_file():
                return str(cand)
    return None


def _wrap_android_cli_cmd(target: str, bin_path: str, args: list[str]) -> list[str]:
    """Wrap packaged ARM64 ELF binaries (main APK or plugin APK) with their glibc/musl loader."""
    target = (target or "").strip().lower()
    bp = Path(bin_path)
    lib_dir = bp.parent

    if lib_dir.is_dir():
        if target == "agy":
            ld_so = lib_dir / "libagy_ld.so"
            if ld_so.is_file():
                if _RUNTIME_ROOT and (
                    _GLIBC_LIB_DIR is None
                    or not _GLIBC_LIB_DIR.is_dir()
                    or _GLIBC_SOURCE_LIB_DIR != lib_dir
                ):
                    _materialize_glibc_symlinks(_RUNTIME_ROOT, lib_dir)
                if _GLIBC_LIB_DIR and _GLIBC_LIB_DIR.is_dir():
                    return [str(ld_so), "--library-path", str(_GLIBC_LIB_DIR), bin_path, *args]
                return [str(ld_so), "--library-path", str(lib_dir), bin_path, *args]

        if target in ("claude", "codex"):
            musl_ld = lib_dir / "libmusl_ld.so"
            if musl_ld.is_file() and _elf_needs_musl_loader(bin_path):
                return [str(musl_ld), bin_path, *args]

    return [bin_path, *args]


def find_termux_or_linux_cli(target: str) -> str | None:
    """Locate Linux-on-ARM CLI packaged in nativeLibraryDir or installed in Termux/PATH."""
    target = (target or "").strip().lower()
    if not target:
        return None

    # 1. Bundled W^X-safe nativeLibraryDir binary first (always executable on Android 10-17)
    native_bin = find_android_native_lib_cli(target)
    if native_bin:
        return native_bin

    # 2. Standard PATH
    in_path = shutil.which(target)
    if in_path:
        return in_path

    # 3. Common Linux-on-ARM & Termux directories
    candidates: list[Path] = [
        Path("/data/data/com.termux/files/usr/bin") / target,
        Path("/data/data/com.termux/files/home/.local/bin") / target,
        Path.home() / ".local" / "bin" / target,
        Path("/usr/local/bin") / target,
    ]
    if _ANDROID_HOME_DIR:
        candidates.insert(0, _ANDROID_HOME_DIR / ".local" / "bin" / target)

    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue
    return None


# ==================== Direct Google Gemini REST API Mode (Zero-Binary Instant Fallback) ====================

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"


def _extract_direct_gemini_api_key(config: dict[str, Any]) -> str:
    """Detect if the user supplied a Google AI Studio Gemini API Key (AIza...) for Antigravity."""
    raw_path = (config.get("agy_path") or "").strip()
    if raw_path.startswith("AIza") and len(raw_path) >= 25:
        return raw_path
    env_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if env_key.startswith("AIza") and len(env_key) >= 25:
        return env_key
    return ""


def _resolve_gemini_rest_model(agy_model: str, api_key: str) -> str:
    """Map config agy_model to a valid Google Gemini REST API model name."""
    m = (agy_model or "").strip()
    if m.startswith("models/"):
        m = m[len("models/") :]
    # Strip trailing effort suffix if present (e.g. gemini-2.5-pro-high -> gemini-2.5-pro)
    for suf in ("-xhigh", "-high", "-medium", "-low", "-max", "-ultra"):
        if m.lower().endswith(suf):
            m = m[: -len(suf)]
            break
    # Standard Gemini API model IDs start with gemini-2 / gemini-1.5 / gemini-3 / learnlm / gemma
    if m and re.match(r"^(gemini-[123]\.|gemini-exp|gemini-flash|gemini-pro|gemma-)", m, re.IGNORECASE):
        return m
    # Default to fast multimodal Gemini 2.5 Flash
    return "gemini-2.5-flash"


def _gemini_rest_list_models(api_key: str, timeout: int = 15) -> list[tuple[str, str]]:
    url = f"{GEMINI_API_BASE}/models?key={urllib.parse.quote(api_key)}"
    req = urllib.request.Request(url, headers={"User-Agent": "xxtcracked-Android/2.2"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    items: list[tuple[str, str]] = []
    for m in data.get("models") or []:
        if not isinstance(m, dict):
            continue
        methods = m.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        mid = str(m.get("name") or "").replace("models/", "").strip()
        disp = str(m.get("displayName") or mid).strip()
        if mid and "embedding" not in mid.lower() and "aqa" not in mid.lower():
            items.append((mid, disp))
    # Prefer newest gemini-2.5 / gemini-3 models first
    items.sort(key=lambda x: (0 if "2.5" in x[0] or "3." in x[0] else 1, x[0]))
    return items


def _gemini_rest_generate(
    api_key: str,
    prompt: str,
    config: dict[str, Any],
    images: list[str] | None = None,
    timeout: int = 180,
) -> str:
    model = _resolve_gemini_rest_model(config.get("agy_model", ""), api_key)
    effort = (config.get("agy_effort") or "").strip().lower()

    # Collect image paths from both explicit `images` arg and core/ai_engine prompt annotations
    img_paths: list[Path] = []
    seen_imgs: set[str] = set()
    for p_str in list(images or []) + [m.strip() for m in _IMG_PROMPT_PATH_RE.findall(prompt or "")]:
        if not p_str:
            continue
        p = Path(p_str.strip().strip("\"'"))
        key = str(p)
        if key not in seen_imgs and p.is_file():
            seen_imgs.add(key)
            img_paths.append(p)

    parts: list[dict[str, Any]] = [{"text": prompt}]
    for ip in img_paths:
        try:
            ext = ip.suffix.lower()
            mime = "image/jpeg" if ext in (".jpg", ".jpeg") else ("image/webp" if ext == ".webp" else "image/png")
            b64 = base64.b64encode(ip.read_bytes()).decode("ascii")
            parts.append({"inline_data": {"mime_type": mime, "data": b64}})
        except Exception:
            continue

    gen_cfg: dict[str, Any] = {"temperature": 0.1}
    budget_map = {"low": 1024, "medium": 4096, "high": 8192, "xhigh": 16384, "max": 24576}
    if effort in budget_map and ("2.5" in model or "thinking" in model or "3." in model):
        gen_cfg["thinkingConfig"] = {"thinkingBudget": budget_map[effort]}

    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gen_cfg,
    }
    url = f"{GEMINI_API_BASE}/models/{urllib.parse.quote(model)}:generateContent?key={urllib.parse.quote(api_key)}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "xxtcracked-Android/2.2"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Gemini API 请求失败 (HTTP {e.code}): {err_body[:300]}") from e

    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini API 未返回候选结果: {json.dumps(data, ensure_ascii=False)[:240]}")
    out_parts = ((candidates[0].get("content") or {}).get("parts") or [])
    texts = [str(p.get("text") or "") for p in out_parts if isinstance(p, dict) and p.get("text") and not p.get("thought")]
    if not texts:
        texts = [str(p.get("text") or "") for p in out_parts if isinstance(p, dict) and p.get("text")]
    result = "\n".join(texts).strip()
    if not result:
        raise RuntimeError("Gemini API 返回文本为空")
    return result


# ==================== Actionable Android W^X / Binary Hint Formatter ====================

def _format_android_wx_hint(target: str, bin_path: str, exc: BaseException) -> str:
    if target == "agy":
        return (
            "Android 10–17 安全机制禁止直接运行数据目录内的程序（需打包进 APK 原生库且打 VA39 补丁）。"
            "两种解决方式：① 在电脑终端运行 `python mobile/scripts/fetch_linux_arm64_clis.py --targets agy` 后重新编译安装；"
            "② 立即免编译可用：将调用来源切为【自定义路径】并填入 Google Gemini API Key（AIza...）。"
        )
    return (
        f"Android 10–17 禁止直接执行数据目录文件 ({Path(bin_path).name})："
        f"请在电脑终端运行 `python mobile/scripts/fetch_linux_arm64_clis.py --targets {target}` 并重新编译安装 APK。"
    )


# ==================== Runtime Monkeypatch Installer ====================

def install_android_cli_patch() -> None:
    """Runtime-patch core.cli_manager (and core.ai_engine / core.server) on Android ONLY.

    Must be called BEFORE importing core.bridge / core.server (also safely updates
    already-imported modules). Leaves core/ completely untouched on disk.
    """
    import core.cli_manager as cm
    from core.config import (
        pick_random_agy_gemini_model,
        rotate_agy_gemini_model_after_call,
        set_cached_agy_models,
        split_agy_model_id,
    )
    from core.paths import IMG_DIR, TOOLS_DIR, event_bus

    if getattr(cm, "_android_arm64_patched", False):
        return

    orig_find_system = cm.find_system_cli_binary
    orig_get_portable = cm.get_portable_cli_path
    orig_check_cli_status = cm.check_cli_status

    def _android_get_portable_cli_path(target: str) -> Path:
        native_bin = find_android_native_lib_cli(target)
        if native_bin:
            return Path(native_bin)
        return orig_get_portable(target)

    def _android_find_system_cli_binary(target: str) -> str | None:
        found = find_termux_or_linux_cli(target)
        if found:
            return found
        return orig_find_system(target)

    def _android_run_cli_hidden(
        cmd_list: list[str],
        stdin_text: str | None = None,
        timeout: int = 180,
        should_stop: Callable[[], bool] | None = None,
        cwd: str | None = None,
    ) -> str:
        env = _build_android_subprocess_env()
        proc = subprocess.Popen(
            cmd_list,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=cwd,
            env=env,
        )
        out_holder: list[str] = ["", ""]
        err_holder: list[BaseException | None] = [None]

        def _comm() -> None:
            try:
                so, se = proc.communicate(input=stdin_text)
                out_holder[0] = so or ""
                out_holder[1] = se or ""
            except BaseException as exc:
                err_holder[0] = exc

        t = threading.Thread(target=_comm, daemon=True)
        t.start()
        deadline = time.time() + max(1, int(timeout))

        while t.is_alive():
            if should_stop and should_stop():
                try:
                    proc.terminate()
                except Exception:
                    pass
                t.join(timeout=1.0)
                if t.is_alive():
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    t.join(timeout=0.5)
                raise RuntimeError("用户已中止推理任务")
            if time.time() >= deadline:
                try:
                    proc.terminate()
                except Exception:
                    pass
                t.join(timeout=1.0)
                if t.is_alive():
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    t.join(timeout=0.5)
                raise subprocess.TimeoutExpired(cmd_list, timeout)
            t.join(timeout=0.2)

        if err_holder[0] is not None:
            raise err_holder[0]

        stdout = out_holder[0].strip()
        stderr = out_holder[1].strip()
        rc = proc.returncode if proc.returncode is not None else -1
        if rc != 0 and not stdout:
            raise RuntimeError(f"CLI 执行失败 (退出码 {rc}): {stderr or '无错误详情'}")
        if not stdout:
            raise RuntimeError(f"CLI 无输出 (退出码 {rc}): {stderr}")
        return stdout

    def _android_invoke_cli_prompt(
        target: str,
        prompt: str,
        config: dict[str, Any],
        images: list[str] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> str:
        target = (target or "").strip().lower()
        if target not in cm.CLI_DISPLAY_NAMES:
            raise ValueError(f"不支持的 CLI 目标: {target}")

        # Instant direct Gemini REST API path when user supplies an AIza... key
        if target == "agy":
            api_key = _extract_direct_gemini_api_key(config)
            if api_key:
                try:
                    return _gemini_rest_generate(api_key, prompt, config, images=images)
                finally:
                    if not (should_stop and should_stop()):
                        rotate_agy_gemini_model_after_call(config)

        disp = cm.CLI_DISPLAY_NAMES[target]
        bin_path = cm.resolve_cli_binary(
            config.get(f"{target}_path", target),
            disp,
            source=config.get(f"{target}_source", "auto"),
            target_hint=target,
        )

        try:
            if target == "agy":
                agy_model = (config.get("agy_model") or "").strip()
                agy_effort = (config.get("agy_effort") or "").strip().lower()
                if not agy_model:
                    agy_model, picked_eff = pick_random_agy_gemini_model(preferred_effort=agy_effort)
                    config["agy_model"] = agy_model
                    if picked_eff:
                        agy_effort = picked_eff
                        config["agy_effort"] = picked_eff
                args = ["--disable-slash-commands"]
                if agy_model:
                    args.extend(["--model", agy_model])
                _, _, embedded_effort = split_agy_model_id(agy_model)
                if agy_effort and agy_effort != embedded_effort:
                    args.extend(["--effort", agy_effort])
                args.extend(["-p", prompt, "--output-format", "json"])
                eff_for_timeout = agy_effort or embedded_effort
                timeout_sec = 240 if eff_for_timeout in ("high", "xhigh", "max") else 180
                IMG_DIR.mkdir(parents=True, exist_ok=True)
                cmd = _wrap_android_cli_cmd("agy", bin_path, args)
                try:
                    raw = _android_run_cli_hidden(cmd, timeout=timeout_sec, should_stop=should_stop, cwd=str(IMG_DIR))
                finally:
                    if not (should_stop and should_stop()):
                        rotate_agy_gemini_model_after_call(config)
                try:
                    env_obj = json.loads(raw)
                    return env_obj.get("response", raw) if isinstance(env_obj, dict) else raw
                except json.JSONDecodeError:
                    return raw

            if target == "claude":
                claude_model = (config.get("claude_model") or "").strip()
                claude_effort = (config.get("claude_effort") or "").strip().lower()
                args = []
                if claude_model:
                    args.extend(["--model", claude_model])
                if claude_effort:
                    args.extend(["--effort", claude_effort])
                args.extend(["-p", "--output-format", "json"])
                timeout_sec = 240 if claude_effort in ("high", "max") else 180
                IMG_DIR.mkdir(parents=True, exist_ok=True)
                cmd = _wrap_android_cli_cmd("claude", bin_path, args)
                raw = _android_run_cli_hidden(
                    cmd, stdin_text=prompt, timeout=timeout_sec, should_stop=should_stop, cwd=str(IMG_DIR)
                )
                try:
                    env_obj = json.loads(raw)
                    if isinstance(env_obj, dict):
                        if env_obj.get("is_error"):
                            raise RuntimeError(f"Claude Code 返回错误: {env_obj.get('result', raw)}")
                        return env_obj.get("result", raw)
                    return raw
                except json.JSONDecodeError:
                    return raw

            if target == "codex":
                codex_model = (config.get("codex_model") or "").strip()
                codex_effort = (config.get("codex_effort") or "").strip().lower()
                args = ["exec", "--skip-git-repo-check", "--ephemeral", "--color", "never"]
                if codex_model:
                    args.extend(["--model", codex_model])
                if codex_effort:
                    args.extend(["-c", f'model_reasoning_effort="{codex_effort}"'])
                for img in images or []:
                    if img and Path(img).exists():
                        args.extend(["-i", str(img)])
                args.append("-")
                timeout_sec = 240 if codex_effort in ("high", "xhigh", "max", "ultra") else 180
                IMG_DIR.mkdir(parents=True, exist_ok=True)
                cmd = _wrap_android_cli_cmd("codex", bin_path, args)
                return _android_run_cli_hidden(
                    cmd, stdin_text=prompt, timeout=timeout_sec, should_stop=should_stop, cwd=str(IMG_DIR)
                )
        except PermissionError as exc:
            raise RuntimeError(_format_android_wx_hint(target, bin_path, exc)) from exc

        raise ValueError(f"未知 CLI 目标: {target}")

    def _android_check_cli_status(
        target: str,
        config: dict[str, Any],
        timeout_sec: int = cm.CLI_STATUS_TIMEOUT_SEC,
    ) -> dict[str, Any]:
        target = (target or "").strip().lower()
        disp = cm.CLI_DISPLAY_NAMES.get(target, target)
        source_pref = (config.get(f"{target}_source") or "auto").strip().lower()

        # Instant direct Gemini REST API check when user provides AIza... key
        if target == "agy":
            api_key = _extract_direct_gemini_api_key(config)
            if api_key:
                try:
                    models = _gemini_rest_list_models(api_key, timeout=min(12, timeout_sec))
                    return {
                        "target": "agy",
                        "installed": True,
                        "ok": True,
                        "timed_out": False,
                        "portable": bool(find_android_native_lib_cli("agy")),
                        "system_available": False,
                        "source_used": "custom",
                        "path": "Gemini REST API (AIza...)",
                        "message": f"[Gemini API 直连] 已连接（{len(models)} 个可用模型）",
                    }
                except urllib.error.HTTPError as e:
                    return {
                        "target": "agy",
                        "installed": True,
                        "ok": False,
                        "timed_out": False,
                        "portable": bool(find_android_native_lib_cli("agy")),
                        "system_available": False,
                        "source_used": "custom",
                        "path": "Gemini REST API",
                        "message": f"[Gemini API 直连] API Key 无效或无权限 (HTTP {e.code})",
                    }
                except Exception as e:
                    return {
                        "target": "agy",
                        "installed": True,
                        "ok": False,
                        "timed_out": False,
                        "portable": bool(find_android_native_lib_cli("agy")),
                        "system_available": False,
                        "source_used": "custom",
                        "path": "Gemini REST API",
                        "message": f"[Gemini API 直连] 连接失败（请检查网络/代理）：{str(e)[:60]}",
                    }

        portable_path = _android_get_portable_cli_path(target)
        portable_exists = portable_path.exists()
        system_path = _android_find_system_cli_binary(target)
        native_bin = find_android_native_lib_cli(target)

        try:
            bin_path = cm.resolve_cli_binary(
                config.get(f"{target}_path", target),
                disp,
                source=source_pref,
                target_hint=target,
            )
        except FileNotFoundError:
            msg = f"未安装 {disp} 插件，请点击下方「下载插件」安装后再使用。"
            return {
                "target": target,
                "installed": False,
                "ok": False,
                "timed_out": False,
                "portable": portable_exists,
                "system_available": bool(system_path),
                "source_used": "",
                "path": "",
                "message": msg,
            }

        is_native = bool(native_bin and Path(bin_path) == Path(native_bin))
        if source_pref == "custom":
            src_tag, source_used = "[自定义路径]", "custom"
        elif is_native:
            src_tag, source_used = "[APK原生库]", "portable"
        elif portable_exists and Path(bin_path) == portable_path:
            src_tag, source_used = "[软件内置]", "portable"
        else:
            src_tag, source_used = "[系统已装]", "system"

        env = _build_android_subprocess_env()
        timed_out = False
        try:
            if target == "agy":
                cmd = _wrap_android_cli_cmd("agy", bin_path, ["models"])
                res = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                    env=env,
                )
                lines = [
                    ln.strip()
                    for ln in (res.stdout or "").splitlines()
                    if ln.strip() and not ln.strip().lower().startswith("fetching")
                ]
                if res.returncode == 0 and lines:
                    ok, msg = True, f"{src_tag} 已登录授权（{len(lines)} 个可用档位）"
                else:
                    err = cm.ANSI_ESCAPE_RE.sub("", (res.stderr or res.stdout or "")).strip()
                    event_bus.emit_log(
                        f"[agy状态诊断] rc={res.returncode} cmd={cmd[:4]} out={err[:200]}",
                        level="warning",
                    )
                    ok, msg = False, f"{src_tag} 未登录：{err[:80] or '请点击登录授权'}"

            elif target == "claude":
                cmd = _wrap_android_cli_cmd("claude", bin_path, ["auth", "status"])
                res = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                    env=env,
                )
                out = cm.ANSI_ESCAPE_RE.sub("", (res.stdout or "")).strip()
                err = cm.ANSI_ESCAPE_RE.sub("", (res.stderr or "")).strip()
                ok, msg = False, ""
                try:
                    data = json.loads(out)
                    if isinstance(data, dict):
                        ok = bool(data.get("loggedIn") or data.get("authenticated"))
                        account = data.get("email") or data.get("authMethod") or ""
                        msg = (
                            f"{src_tag} 已登录授权（{account}）"
                            if (ok and account)
                            else (f"{src_tag} 已登录授权" if ok else f"{src_tag} 未登录，请点击登录授权")
                        )
                except json.JSONDecodeError:
                    low = (out + " " + err).lower()
                    if res.returncode == 0 and ("logged in" in low or "authenticated" in low) and "not logged" not in low:
                        ok, msg = True, f"{src_tag} 已登录授权"
                    else:
                        msg = f"{src_tag} {(out or err or '未登录，请点击登录授权')[:70]}"

            elif target == "codex":
                cmd = _wrap_android_cli_cmd("codex", bin_path, ["login", "status"])
                res = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                    env=env,
                )
                out = cm.ANSI_ESCAPE_RE.sub("", (res.stdout or "")).strip()
                err = cm.ANSI_ESCAPE_RE.sub("", (res.stderr or "")).strip()
                combined = (out + " " + err).strip()
                low = combined.lower()
                if res.returncode == 0 and ("logged in" in low or "authenticated" in low) and "not logged" not in low:
                    ok, msg = True, f"{src_tag} 已登录授权"
                else:
                    auth_file = (_ANDROID_HOME_DIR or Path.home()) / ".codex" / "auth.json"
                    if auth_file.exists() and auth_file.stat().st_size > 10:
                        ok, msg = True, f"{src_tag} 已登录授权（检测到本地账号凭据）"
                    else:
                        ok, msg = False, f"{src_tag} {combined[:70] or '未登录，请点击登录授权'}"
            else:
                return orig_check_cli_status(target, config, timeout_sec=timeout_sec)
        except subprocess.TimeoutExpired:
            timed_out = True
            ok, msg = False, f"{src_tag} 检测超时，请检查网络后重新检测"
        except PermissionError as exc:
            ok, msg = False, f"{src_tag} {_format_android_wx_hint(target, bin_path, exc)}"
        except FileNotFoundError as exc:
            ok, msg = False, f"{src_tag} 缺少动态链接库（请用 fetch_linux_arm64_clis.py 重新打包 jniLibs）：{str(exc)[:60]}"
        except Exception as exc:
            ok, msg = False, f"{src_tag} 检测失败: {str(exc)[:80]}"

        if not timed_out:
            cm.record_cli_auth_state(target, ok, msg)

        return {
            "target": target,
            "installed": True,
            "ok": ok,
            "timed_out": timed_out,
            "portable": portable_exists,
            "system_available": bool(system_path),
            "source_used": source_used,
            "path": bin_path,
            "message": msg,
        }

    orig_get_local_cli_auth_hint = cm.get_local_cli_auth_hint

    def _android_get_local_cli_auth_hint(
        target: str,
        config: dict[str, Any] | None = None,
        home_dir: Path | None = None,
    ) -> dict[str, Any]:
        target_l = (target or "").strip().lower()
        if target_l == "agy" and _extract_direct_gemini_api_key(config or {}):
            return {"logged_in": True, "message": "[Gemini API 直连] 已配置 API Key"}
        return orig_get_local_cli_auth_hint(target_l, config, home_dir=home_dir or _ANDROID_HOME_DIR or Path.home())

    def _android_uninstall_portable_cli(target: str) -> tuple[bool, str]:
        """Only remove writable filesDir/tools/<target>, never touch read-only nativeLibraryDir."""
        target = (target or "").strip().lower()
        writable_dir = TOOLS_DIR / target
        try:
            cm.cli_installer.cancel(target)
        except Exception:
            pass
        try:
            if cm.cli_auth_manager._target == target:
                cm.cli_auth_manager.stop()
        except Exception:
            pass

        removed_writable = False
        if writable_dir.exists():
            shutil.rmtree(writable_dir, ignore_errors=True)
            removed_writable = not writable_dir.exists()

        native_bin = find_android_native_lib_cli(target)
        if native_bin and removed_writable:
            return True, f"已清理数据目录旧缓存（APK 原生库 {Path(native_bin).name} 随安装包只读保留）。"
        if native_bin:
            return True, f"{target} 已预置在 APK 原生库中（{Path(native_bin).name}），无需手动卸载。"
        if removed_writable:
            msg = f"已卸载数据目录内的 {target} 文件: {writable_dir}"
            event_bus.emit_log(msg)
            return True, msg
        return True, "未找到数据目录内的内置 CLI 文件，无需卸载。"

    class AndroidCLIAuthSessionManager(cm.CLIAuthSessionManager):
        """Android-adapted OAuth session manager supporting glibc-wrapped agy & direct Gemini API Key."""

        def start_oauth(
            self,
            target: str,
            config: dict[str, Any],
            open_url_cb: Callable[[str], None] | None = None,
            close_window_cb: Callable[[], None] | None = None,
        ) -> tuple[bool, str]:
            target_l = (target or "").strip().lower()
            if target_l == "agy" and _extract_direct_gemini_api_key(config):
                st = _android_check_cli_status("agy", config, timeout_sec=12)
                if st.get("ok"):
                    self._emit("agy", "authorized", st.get("message", "Gemini API 已连接"), status=st)
                    return True, st.get("message", "Gemini API 已连接")
                return False, st.get("message", "Gemini API Key 验证失败")
            return super().start_oauth(target, config, open_url_cb=open_url_cb, close_window_cb=close_window_cb)

        def _clear_cli_auth_credentials(self, target: str, bin_path: str) -> None:
            """Clear saved OAuth credentials in Android sandbox HOME so switch-account forces fresh login."""
            home = _ANDROID_HOME_DIR or Path.home()
            env = _build_android_subprocess_env()
            logout_cmds: list[list[str]] = []
            dirs_to_clear: list[Path] = []
            files_to_clear: list[Path] = []

            if target == "agy":
                logout_cmds = [
                    _wrap_android_cli_cmd("agy", bin_path, ["auth", "logout"]),
                    _wrap_android_cli_cmd("agy", bin_path, ["logout"]),
                ]
                dirs_to_clear = [
                    home / ".gemini",
                    home / ".agy",
                    home / ".antigravity",
                    home / ".antigravity-cli",
                    home / ".config" / "agy",
                    home / ".config" / "antigravity",
                    home / ".config" / "antigravity-cli",
                    home / ".config" / "gemini",
                    home / ".config" / "google-antigravity",
                    home / ".local" / "share" / "agy",
                    home / ".local" / "share" / "antigravity",
                    home / ".local" / "share" / "antigravity-cli",
                    home / ".local" / "share" / "gemini",
                    home / ".local" / "state" / "agy",
                    home / ".local" / "state" / "antigravity",
                    home / ".local" / "state" / "antigravity-cli",
                    home / ".local" / "state" / "gemini",
                    home / ".cache" / "agy",
                    home / ".cache" / "antigravity",
                    home / ".cache" / "antigravity-cli",
                    home / ".cache" / "gemini",
                ]
                # Also sweep any other agy/antigravity/gemini/google dot-entries inside Android's isolated HOME
                for base_dir in (home, home / ".config", home / ".local" / "share", home / ".local" / "state", home / ".cache"):
                    if not base_dir.is_dir():
                        continue
                    try:
                        for entry in base_dir.iterdir():
                            low_n = entry.name.lower()
                            if any(k in low_n for k in ("agy", "antigravity", "gemini", "gcloud")) and entry not in dirs_to_clear:
                                dirs_to_clear.append(entry)
                    except OSError:
                        pass
            elif target == "claude":
                logout_cmds = [_wrap_android_cli_cmd("claude", bin_path, ["auth", "logout"])]
                files_to_clear = [home / ".claude" / ".credentials.json"]
            elif target == "codex":
                logout_cmds = [_wrap_android_cli_cmd("codex", bin_path, ["logout"])]
                files_to_clear = [home / ".codex" / "auth.json"]

            for lcmd in logout_cmds:
                try:
                    subprocess.run(
                        lcmd,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        timeout=6,
                        env=env,
                    )
                except Exception:
                    pass

            removed_paths: list[str] = []
            for d in dirs_to_clear:
                try:
                    if d.is_dir():
                        shutil.rmtree(d, ignore_errors=True)
                        removed_paths.append(str(d))
                    elif d.is_file():
                        d.unlink(missing_ok=True)
                        removed_paths.append(str(d))
                except Exception:
                    pass
            for f in files_to_clear:
                try:
                    if f.is_file():
                        f.unlink(missing_ok=True)
                        removed_paths.append(str(f))
                except Exception:
                    pass
            if removed_paths:
                event_bus.emit_log(f"[{target}切换账号] 已清理本地凭据路径: {', '.join(removed_paths[:6])}")
            cm.record_cli_auth_state(target, False, "")

        def _run_oauth_flow(
            self,
            sid: int,
            target: str,
            bin_path: str,
            config: dict[str, Any],
            open_url_cb: Callable[[str], None] | None,
        ) -> None:
            force_reauth = bool(config.get("_force_reauth"))
            if force_reauth:
                self._emit(target, "stage", "正在退出当前账号并准备跳转浏览器重新授权...")
                event_bus.emit_log(f"[{target}切换账号] 正在清理旧授权凭据并重新启动浏览器登录流程...")
                self._clear_cli_auth_credentials(target, bin_path)

            if target == "agy":
                self._run_android_agy_oauth(sid, bin_path, config, open_url_cb, force_reauth=force_reauth)
                return

            browser_echo = "/system/bin/echo" if Path("/system/bin/echo").is_file() else "none"
            if target == "claude":
                cmd = _wrap_android_cli_cmd("claude", bin_path, ["auth", "login"])
                self._emit("claude", "stage", "正在启动 Claude Code 登录引导，即将自动拉起手机默认浏览器...")
            elif target == "codex":
                cmd = _wrap_android_cli_cmd("codex", bin_path, ["login"])
                self._emit("codex", "stage", "正在启动 ChatGPT (Codex) 登录引导，即将自动拉起手机默认浏览器...")
            else:
                cmd = _wrap_android_cli_cmd(target, bin_path, [])
            self._worker_android(
                sid,
                target,
                cmd,
                config,
                open_url_cb,
                extra_env={
                    "DISPLAY": ":0",
                    "BROWSER": browser_echo,
                },
                strip_env=("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "NO_BROWSER"),
                force_reauth=force_reauth,
            )

        def _run_android_agy_oauth(
            self,
            sid: int,
            bin_path: str,
            config: dict[str, Any],
            open_url_cb: Callable[[str], None] | None,
            force_reauth: bool = False,
        ) -> None:
            """Launch agy with no arguments and DISPLAY=:0 so it uses automatic localhost OAuth callback."""
            cmd = _wrap_android_cli_cmd("agy", bin_path, [])
            self._emit("agy", "stage", "正在启动 Antigravity (agy) 登录引导，即将自动拉起手机默认浏览器...")
            browser_echo = "/system/bin/echo" if Path("/system/bin/echo").is_file() else "none"
            self._worker_android(
                sid,
                "agy",
                cmd,
                config,
                open_url_cb,
                extra_env={
                    # Tell agy a local browser is available so it spins up http://localhost:<port>
                    # automatic loopback callback instead of requiring manual code copy-paste.
                    "DISPLAY": ":0",
                    "BROWSER": browser_echo,
                },
                strip_env=("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "NO_BROWSER"),
                force_reauth=force_reauth,
            )

        def _worker_android(
            self,
            sid: int,
            target: str,
            cmd: list[str],
            config: dict[str, Any],
            open_url_cb: Callable[[str], None] | None,
            extra_env: dict[str, str] | None = None,
            strip_env: tuple[str, ...] = (),
            allow_fallback: bool = False,
            force_reauth: bool = False,
        ) -> bool:
            seen_urls: set[str] = set()
            opened_browser = False
            poll_started = False
            master_fd: int | None = None
            slave_fd: int | None = None
            logged_lines = 0

            def _start_post_browser_poll() -> None:
                nonlocal poll_started
                if poll_started:
                    return
                poll_started = True
                threading.Thread(
                    target=self._poll_authorization,
                    args=(sid, target, config, 4.0),
                    daemon=True,
                ).start()
            try:
                pty_pair = _open_android_pty(rows=40, cols=1024) if target in ("agy", "claude", "codex") else None
                if pty_pair is not None:
                    master_fd, slave_fd = pty_pair

                env = _build_android_subprocess_env(
                    {
                        "NO_COLOR": "1",
                        "TERM": "xterm-256color" if master_fd is not None else "dumb",
                        "COLUMNS": "1024",
                        "BROWSER": "none",
                        **(extra_env or {}),
                    }
                )
                for k in strip_env:
                    env.pop(k, None)
                self._emit(target, "stage", "正在获取登录授权地址...")
                event_bus.emit_log(
                    f"[{target}登录] 启动方式={'PTY' if master_fd is not None else 'PIPE'} BROWSER={env.get('BROWSER')}"
                )

                if master_fd is not None and slave_fd is not None:
                    proc = subprocess.Popen(
                        cmd,
                        stdin=slave_fd,
                        stdout=slave_fd,
                        stderr=slave_fd,
                        close_fds=True,
                        start_new_session=True,
                        env=env,
                    )
                    os.close(slave_fd)
                    slave_fd = None
                else:
                    proc = subprocess.Popen(
                        cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                        env=env,
                    )

                with self._lock:
                    if sid != self._session_id or self._stop_flag:
                        proc.terminate()
                        return False
                    self._proc = proc
                    self._master_fd = master_fd

                def _is_complete_oauth_url(u: str) -> bool:
                    low = u.lower()
                    if "accounts.google.com" in low and "oauth2" in low:
                        return (
                            "client_id=" in low
                            and "redirect_uri=" in low
                            and "response_type=" in low
                            and ("scope=" in low or "state=" in low)
                        )
                    if "auth.openai.com/oauth" in low:
                        return "client_id=" in low and "redirect_uri=" in low
                    if "claude.ai/oauth" in low or "anthropic.com/oauth" in low:
                        q = urllib.parse.urlsplit(u).query
                        if "client_id=" in low:
                            return "redirect_uri=" in low
                        return len(q) >= 16
                    return any(
                        k in low
                        for k in ("accounts.google.com", "claude.ai", "anthropic.com", "auth.openai.com", "openai.com", "oauth", "login", "auth", "authorize", "signin")
                    )

                def _try_open_url(u: str) -> bool:
                    nonlocal opened_browser
                    u = u.rstrip(".,;:)\"'│┃║ ")
                    if u in seen_urls:
                        return True
                    if target in ("agy", "claude", "codex") and not _is_complete_oauth_url(u):
                        return False
                    seen_urls.add(u)
                    open_target_url = u
                    if (
                        force_reauth
                        and target == "agy"
                        and "accounts.google.com" in u.lower()
                        and "prompt=" not in u.lower()
                    ):
                        open_target_url = f"{u}{'&' if '?' in u else '?'}prompt=select_account"
                    parsed_q = urllib.parse.parse_qs(urllib.parse.urlsplit(open_target_url).query)
                    redir = (parsed_q.get("redirect_uri") or [""])[0]
                    is_loopback = redir.startswith(("http://localhost", "http://127.0.0.1"))
                    event_bus.emit_log(
                        f"[{target}登录] 捕获完整授权链接 (len={len(open_target_url)}, loopback={is_loopback}, redirect={redir[:60]})"
                    )
                    hint_msg = (
                        "已拉起手机默认浏览器，完成账号授权后将自动回传生效；若页面给出授权码，复制后切回软件也会自动识别提交。"
                        if is_loopback
                        else "已拉起手机默认浏览器进行账号登录；若页面给出授权码，复制后切回软件将自动识别提交。"
                    )
                    self._emit(target, "url", hint_msg, url=open_target_url)
                    if not opened_browser and open_url_cb:
                        opened_browser = True
                        try:
                            open_url_cb(open_target_url)
                        except Exception:
                            pass
                    # Only start polling for new-account authorization AFTER the browser OAuth URL is captured/launched
                    _start_post_browser_poll()
                    return True

                def _extract_wrapped_urls(full_text: str) -> None:
                    """Reassemble OAuth URLs even if TUI wrapped them across multiple boxed lines."""
                    clean = _FULL_ANSI_RE.sub("", full_text).replace("\r", "\n")
                    # First check single unwrapped lines (e.g. from BROWSER=/system/bin/echo)
                    for raw_ln in clean.splitlines():
                        ln = raw_ln.strip()
                        if not ln:
                            continue
                        for m in cm.URL_EXTRACT_RE.findall(ln):
                            _try_open_url(m)
                    if opened_browser:
                        return
                    # Fallback: join wrapped lines after stripping TUI box borders (│ ┃ ║) & spaces
                    lines = [re.sub(r"^[│┃║\s]+|[│┃║\s]+$", "", ln) for ln in clean.splitlines()]
                    for idx, ln in enumerate(lines):
                        pos = ln.find("https://")
                        if pos == -1:
                            pos = ln.find("http://")
                        if pos == -1:
                            continue
                        joined = ln[pos:].split()[0]
                        # Append up to 12 subsequent lines that look like wrapped query continuation
                        for nxt in lines[idx + 1 : idx + 13]:
                            seg = nxt.strip()
                            if not seg or " " in seg and not seg.startswith(("&", "%", "http")):
                                break
                            # Stop if line looks like English prose / UI prompt rather than URL fragment
                            if re.match(r"^(press|enter|paste|waiting|open|or |tip:|note:)", seg, re.IGNORECASE):
                                break
                            token = seg.split()[0]
                            if not re.match(r"^[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+$", token):
                                break
                            joined += token
                        if _try_open_url(joined):
                            return

                def _scan_text(raw_text: str, emit_line: bool = True) -> None:
                    nonlocal logged_lines
                    clean = _FULL_ANSI_RE.sub("", raw_text).replace("\r", "\n")
                    for part in clean.splitlines():
                        line = part.strip()
                        if not line:
                            continue
                        if emit_line:
                            self._emit(target, "output", line)
                            if logged_lines < 40:
                                logged_lines += 1
                                event_bus.emit_log(f"[{target}登录输出] {line[:220]}")
                        for m in cm.URL_EXTRACT_RE.findall(line):
                            _try_open_url(m)

                if master_fd is not None:
                    buf = ""
                    all_seen_text = ""
                    screen_since_step = ""
                    auto_steps = 0
                    done_attempts = 0
                    repl_logout_sent = False
                    last_auto_ts = 0.0
                    last_data_ts = time.time()
                    start_ts = time.time()
                    while True:
                        with self._lock:
                            if sid != self._session_id or self._stop_flag:
                                break
                        r, _, _ = select.select([master_fd], [], [], 0.25)
                        if r:
                            try:
                                chunk = os.read(master_fd, 8192)
                            except OSError:
                                break
                            if not chunk:
                                break
                            last_data_ts = time.time()
                            decoded = chunk.decode("utf-8", errors="replace")
                            buf += decoded
                            all_seen_text += decoded
                            screen_since_step += decoded
                            if "\n" in buf or "\r" in buf:
                                parts = re.split(r"[\r\n]+", buf)
                                for ln in parts[:-1]:
                                    _scan_text(ln, emit_line=True)
                                buf = parts[-1]
                                if not opened_browser:
                                    _extract_wrapped_urls(all_seen_text[-4096:])
                        else:
                            now_ts = time.time()
                            if buf.strip() and (now_ts - last_data_ts) >= 0.4:
                                _scan_text(buf, emit_line=True)
                                buf = ""
                                if not opened_browser:
                                    _extract_wrapped_urls(all_seen_text[-4096:])

                            # Auto-advance multi-step first-run TUI wizards (e.g. agy Welcome -> Terms [Previous]/[Done] -> Google Sign-in,
                            # or claude theme/login-method selector) until the OAuth URL is printed.
                            min_initial_wait = 1.4 if auto_steps == 0 else 0.0
                            if (
                                target in ("agy", "claude")
                                and not seen_urls
                                and auto_steps < 10
                                and (now_ts - start_ts) >= min_initial_wait
                                and (now_ts - last_data_ts) >= 0.85
                                and (now_ts - last_auto_ts) >= 1.25
                                and all_seen_text.strip()
                            ):
                                recent_clean = _FULL_ANSI_RE.sub("", (screen_since_step or all_seen_text)[-2400:]).lower()
                                full_tail = _FULL_ANSI_RE.sub("", all_seen_text[-2400:]).lower()
                                probe_text = recent_clean if recent_clean.strip() else full_tail

                                def _write_pty_keys(seq: list[tuple[bytes, float]], desc: str) -> None:
                                    nonlocal auto_steps, last_auto_ts, screen_since_step
                                    auto_steps += 1
                                    last_auto_ts = time.time()
                                    screen_since_step = ""
                                    event_bus.emit_log(f"[{target}登录] 自动推进引导页 (#{auto_steps}): {desc}")
                                    try:
                                        for payload, delay_s in seq:
                                            os.write(master_fd, payload)
                                            if delay_s > 0:
                                                time.sleep(delay_s)
                                    except OSError:
                                        pass

                                if target == "agy":
                                    is_logged_in_repl = (
                                        ("gemini" in probe_text and ("auto ·" in probe_text or "· high" in probe_text or "· low" in probe_text or "· medium" in probe_text))
                                        and "[done]" not in probe_text
                                        and "[next]" not in probe_text
                                    )
                                    is_terms_done = (
                                        "[done]" in probe_text
                                        or "antigravity.google/terms" in probe_text
                                        or "privacy policy" in probe_text
                                    )
                                    is_prev_next = "[previous]" in probe_text and "[next]" in probe_text
                                    is_generic_prompt = any(
                                        k in probe_text
                                        for k in (
                                            "sign in",
                                            "google",
                                            "login",
                                            "authenticate",
                                            "continue",
                                            "enter",
                                            "[next]",
                                            "welcome",
                                            "get started",
                                            "accept",
                                            "agree",
                                            "theme",
                                        )
                                    )
                                    if is_logged_in_repl:
                                        if force_reauth and not repl_logout_sent:
                                            repl_logout_sent = True
                                            _write_pty_keys(
                                                [(b"/logout", 0.12), (b"\r", 0.0)],
                                                "检测到已进入对话界面，发送 /logout 触发重新登录",
                                            )
                                        else:
                                            event_bus.emit_log("[agy登录] 检测到 agy 已直接进入已登录会话，正在确认授权状态...")
                                            st_now = _android_check_cli_status("agy", config, timeout_sec=10)
                                            if st_now.get("ok"):
                                                self._finish_authorized(sid, "agy", st_now)
                                                return True
                                    elif is_terms_done:
                                        # On Terms screen, focus starts on the checkbox above [Previous] [Done]:
                                        # Down -> Right -> Enter selects [Done] cleanly in one step!
                                        if done_attempts == 0:
                                            _write_pty_keys(
                                                [(b"\x1b[B", 0.12), (b"\x1b[C", 0.12), (b"\r", 0.0)],
                                                "条款确认页 -> 下移选中 [Done] 并回车",
                                            )
                                        elif done_attempts == 1:
                                            _write_pty_keys(
                                                [(b"\x1b[C", 0.12), (b"\r", 0.0)],
                                                "条款确认页重试 -> 选中 [Done] 并回车",
                                            )
                                        elif done_attempts == 2:
                                            _write_pty_keys(
                                                [(b"\t", 0.12), (b"\x1b[C", 0.12), (b"\r", 0.0)],
                                                "条款确认页重试 -> Tab 切至 [Done] 回车",
                                            )
                                        else:
                                            _write_pty_keys(
                                                [(b" ", 0.15), (b"\x1b[B", 0.12), (b"\x1b[C", 0.12), (b"\r", 0.0)],
                                                "条款确认页重试 -> 勾选同意并确认 [Done]",
                                            )
                                        done_attempts += 1
                                    elif is_prev_next:
                                        _write_pty_keys([(b"\x1b[C", 0.12), (b"\r", 0.0)], "选中 [Next] 并回车")
                                    elif is_generic_prompt:
                                        _write_pty_keys([(b"\r", 0.0)], "发送确认键 (Enter)")
                                elif target == "claude":
                                    if any(
                                        k in probe_text
                                        for k in (
                                            "dark mode",
                                            "text style",
                                            "select login method",
                                            "claude account",
                                            "press enter",
                                            "continue",
                                        )
                                    ):
                                        _write_pty_keys([(b"\r", 0.0)], "发送确认键 (Enter)")
                            if proc.poll() is not None:
                                break
                    if buf.strip():
                        _scan_text(buf, emit_line=True)
                    if not opened_browser:
                        _extract_wrapped_urls(all_seen_text[-4096:])
                elif proc.stdout:
                    all_pipe = ""
                    for raw_line in iter(proc.stdout.readline, ""):
                        with self._lock:
                            if sid != self._session_id or self._stop_flag:
                                break
                        all_pipe += raw_line
                        _scan_text(raw_line, emit_line=True)
                        if not opened_browser:
                            _extract_wrapped_urls(all_pipe[-4096:])

                rc = proc.wait()
                with self._lock:
                    if sid != self._session_id or self._stop_flag:
                        return bool(seen_urls)

                if allow_fallback and rc != 0 and not seen_urls:
                    return False

                st = _android_check_cli_status(target, config, timeout_sec=cm.CLI_STATUS_TIMEOUT_SEC)
                if st.get("ok"):
                    self._finish_authorized(sid, target, st)
                else:
                    self._emit(
                        target,
                        "finished",
                        f"授权流程已结束（退出码 {rc}），当前状态：{st.get('message', '未授权')}",
                        returncode=rc,
                        status=st,
                    )
                return bool(seen_urls)
            except PermissionError as exc:
                self._emit(target, "finished", _format_android_wx_hint(target, cmd[-1], exc), returncode=-1)
                return True
            except Exception as exc:
                if allow_fallback and not seen_urls:
                    return False
                self._emit(target, "finished", f"启动登录流程失败：{exc}", returncode=-1)
                return bool(seen_urls)
            finally:
                for fd in (master_fd, slave_fd):
                    if fd is not None:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                with self._lock:
                    self._master_fd = None

        def send_stdin(self, text: str) -> tuple[bool, str]:
            clean_val = (text or "").strip()
            with self._lock:
                mfd = getattr(self, "_master_fd", None)
                proc = self._proc

            # If the user pasted a localhost OAuth callback URL, deliver it directly to agy's local callback server too
            if clean_val.startswith(("http://localhost:", "http://127.0.0.1:")):
                try:
                    req = urllib.request.Request(clean_val, headers={"User-Agent": "xxtcracked-Android/2.2"})
                    with urllib.request.urlopen(req, timeout=8) as resp:
                        resp.read(256)
                    event_bus.emit_log("[CLI授权] 已将回调链接直接转发至本地授权端口")
                    return True, "已提交回调链接，正在验证授权状态..."
                except Exception as cb_err:
                    event_bus.emit_log(f"[CLI授权] 本地回调转发未命中，改由终端输入发送: {cb_err}", level="warning")

            if mfd is not None and proc and proc.poll() is None:
                try:
                    if clean_val:
                        os.write(mfd, clean_val.encode("utf-8"))
                        time.sleep(0.08)
                    os.write(mfd, b"\r")
                    event_bus.emit_log(f"[CLI授权] 已向登录终端发送授权输入 ({len(clean_val)} 字符)")
                    return True, "已提交授权代码，正在等待校验..."
                except Exception as e:
                    return False, str(e)
            if proc and proc.poll() is None and proc.stdin:
                try:
                    proc.stdin.write(clean_val + "\n")
                    proc.stdin.flush()
                    event_bus.emit_log(f"[CLI授权] 已向管道进程发送授权输入 ({len(clean_val)} 字符)")
                    return True, "已提交授权代码，正在等待校验..."
                except Exception as e:
                    return False, str(e)
            return False, "当前没有正在运行的授权进程，请先点击「登录授权」"

    class AndroidLinuxArm64CLIInstaller:
        """Android-aware CLI installer that respects Android 10–17 SELinux W^X rules."""

        def __init__(self) -> None:
            self._lock = threading.Lock()
            self._cancel_flags: dict[str, bool] = {}
            self._running: dict[str, bool] = {}
            self._states: dict[str, dict[str, Any]] = {}

        def is_running(self, target: str) -> bool:
            with self._lock:
                return self._running.get(target, False)

        def get_states(self) -> dict[str, dict[str, Any]]:
            with self._lock:
                return {k: dict(v) for k, v in self._states.items()}

        def cancel(self, target: str) -> None:
            with self._lock:
                self._cancel_flags[target] = True

        def _emit(
            self,
            target: str,
            stage: str,
            percent: int,
            message: str,
            done: bool = False,
            ok: bool = False,
        ) -> None:
            payload = {
                "target": target,
                "stage": stage,
                "percent": percent,
                "message": message,
                "done": done,
                "ok": ok,
                "running": not done,
            }
            with self._lock:
                self._states[target] = dict(payload)
            event_bus.publish("cli_install", payload)

        def start_install(self, target: str) -> tuple[bool, str]:
            target = (target or "").strip().lower()
            if target not in cm.CLI_DISPLAY_NAMES:
                return False, f"不支持的下载目标: {target}"

            bundled = find_android_native_lib_cli(target)
            if bundled:
                if target == "agy" and _NATIVE_LIB_DIR and not (_NATIVE_LIB_DIR / "libagy_ld.so").is_file():
                    msg = (
                        f"已找到 {Path(bundled).name}，但缺少 glibc 加载器 (libagy_ld.so)。"
                        "请在电脑运行 `python mobile/scripts/fetch_linux_arm64_clis.py --targets agy` 后重新编译 APK。"
                    )
                    self._emit(target, "error", 0, msg, done=True, ok=False)
                    return False, msg
                msg = f"{cm.CLI_DISPLAY_NAMES[target]} 已预置在 APK 原生可执行库中（{Path(bundled).name}），可直接使用。"
                self._emit(target, "done", 100, msg, done=True, ok=True)
                return True, msg

            # Android 10-17 W^X forbids executing runtime-downloaded binaries inside filesDir!
            if target == "agy":
                msg = (
                    "Android 10–17 禁止直接执行应用内下载的程序（SELinux W^X），且官方 agy 需要 VA39 + glibc 适配。\n"
                    "【方式一（完整账号登录）】在电脑运行 `python mobile/scripts/fetch_linux_arm64_clis.py --targets agy` 后重新编译安装 APK；\n"
                    "【方式二（免编译即用）】将上方调用来源改为「自定义路径」，填入 Google Gemini API Key（AIza...）并保存。"
                )
            else:
                msg = (
                    f"Android 10–17 禁止直接执行应用内下载的二进制（SELinux W^X）。\n"
                    f"请在电脑终端运行 `python mobile/scripts/fetch_linux_arm64_clis.py --targets {target}` 后重新编译安装 APK。"
                )
            event_bus.emit_log(msg, level="warning")
            self._emit(target, "error", 0, msg, done=True, ok=False)
            return False, msg

    # Apply non-invasive runtime monkeypatch inside Android process only
    cm.get_portable_cli_path = _android_get_portable_cli_path  # type: ignore[assignment]
    cm.find_system_cli_binary = _android_find_system_cli_binary  # type: ignore[assignment]
    cm.run_cli_hidden = _android_run_cli_hidden  # type: ignore[assignment]
    cm.invoke_cli_prompt = _android_invoke_cli_prompt  # type: ignore[assignment]
    cm.check_cli_status = _android_check_cli_status  # type: ignore[assignment]
    cm.get_local_cli_auth_hint = _android_get_local_cli_auth_hint  # type: ignore[assignment]
    cm.uninstall_portable_cli = _android_uninstall_portable_cli  # type: ignore[assignment]
    cm.cli_installer = AndroidLinuxArm64CLIInstaller()  # type: ignore[assignment]
    cm.cli_auth_manager = AndroidCLIAuthSessionManager()  # type: ignore[assignment]
    cm._android_arm64_patched = True  # type: ignore[attr-defined]

    # Patch core.ai_engine.fetch_available_models so agy models work with both glibc wrapper & Gemini REST API
    import core.ai_engine as ae

    orig_fetch_models = ae.fetch_available_models

    def _android_fetch_available_models(target: str, config: dict[str, Any]) -> list[Any]:
        target_l = (target or "").strip().lower()
        if target_l == "agy":
            api_key = _extract_direct_gemini_api_key(config)
            if api_key:
                items = _gemini_rest_list_models(api_key, timeout=15)
                if not items:
                    raise RuntimeError("Gemini API 未返回可用模型，请检查 API Key 权限。")
                return items
            bin_path = cm.resolve_cli_binary(
                config.get("agy_path", "agy"),
                "Antigravity (Gemini)",
                source=config.get("agy_source", "auto"),
                target_hint="agy",
            )
            cmd = _wrap_android_cli_cmd("agy", bin_path, ["models"])
            try:
                result = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    env=_build_android_subprocess_env(),
                )
            except PermissionError as exc:
                raise RuntimeError(_format_android_wx_hint("agy", bin_path, exc)) from exc
            output = (result.stdout or "").strip()
            if result.returncode != 0 and not output:
                raise RuntimeError((result.stderr or "").strip() or f"agy models 退出码 {result.returncode}")
            items = []
            for line in output.splitlines():
                line = line.strip()
                if not line or line.lower().startswith("fetching"):
                    continue
                if "\t" in line:
                    mid, label = line.split("\t", 1)
                else:
                    parts = line.split(None, 1)
                    mid = parts[0]
                    label = parts[1] if len(parts) > 1 else mid
                mid, label = mid.strip(), label.strip()
                if mid:
                    items.append((mid, label))
            if not items:
                raise RuntimeError("未解析到可用 agy 模型，请确认已登录 agy。")
            set_cached_agy_models(items)
            return items
        return orig_fetch_models(target, config)

    ae.invoke_cli_prompt = _android_invoke_cli_prompt  # type: ignore[assignment]
    ae.fetch_available_models = _android_fetch_available_models  # type: ignore[assignment]

    # Also update already-bound references inside core.server if imported earlier
    try:
        import sys

        srv = sys.modules.get("core.server")
        if srv is not None:
            srv.get_portable_cli_path = _android_get_portable_cli_path  # type: ignore[attr-defined]
            srv.check_cli_status = _android_check_cli_status  # type: ignore[attr-defined]
            srv.get_local_cli_auth_hint = _android_get_local_cli_auth_hint  # type: ignore[attr-defined]
            srv.invoke_cli_prompt = _android_invoke_cli_prompt  # type: ignore[attr-defined]
            srv.uninstall_portable_cli = _android_uninstall_portable_cli  # type: ignore[attr-defined]
            srv.cli_installer = cm.cli_installer  # type: ignore[attr-defined]
            srv.cli_auth_manager = cm.cli_auth_manager  # type: ignore[attr-defined]
            srv.fetch_available_models = _android_fetch_available_models  # type: ignore[attr-defined]
    except Exception:
        pass
