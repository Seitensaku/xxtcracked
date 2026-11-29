#!/usr/bin/env python3
"""Build-time helper: bundle Android-compatible ARM64 CLI runtimes into jniLibs/arm64-v8a/.

Why jniLibs/arm64-v8a/lib*.so?
1. Android 10–17 (targetSdk >= 29) SELinux W^X blocks ``execve()`` and ``mmap(PROT_EXEC)``
   inside writable app data directories (``filesDir/neo_runtime/tools/``).
2. Packaging ELF binaries and shared libraries under ``app/src/main/jniLibs/arm64-v8a/lib*.so``
   with ``useLegacyPackaging = true`` lets Android extract them to ``nativeLibraryDir``,
   where execution is officially permitted.
3. For Antigravity (``agy``), official upstream Linux ARM64 builds depend on GNU glibc and
   48-bit VA TCMalloc (crashing on Android's 39-bit VA kernels). This script fetches the
   VA39-patched ``agy.va39`` build (from ``wallentx/antigravity-cli-termux``) together with
   the minimal Android-patched Termux ``glibc`` loader & shared libraries, and writes
   ``assets/glibc_soname_map.json`` so ``mobile/android_cli_arm64.py`` recreates exact
   SONAME symlinks at runtime pointing into ``nativeLibraryDir``.
4. For Claude Code (``claude``), bundles ``linux-arm64-musl`` + Alpine's single-file musl
   dynamic loader (``libmusl_ld.so``).
5. For Codex CLI (``codex``), bundles the official static ``aarch64-unknown-linux-musl`` ELF.

Usage (from repo root or mobile/android/):
    python mobile/scripts/fetch_linux_arm64_clis.py --targets agy
    python mobile/scripts/fetch_linux_arm64_clis.py --targets agy claude codex
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import lzma
import re
import shutil
import struct
import tarfile
import tempfile
import urllib.request
import zlib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
JNILIBS_ARM64 = ROOT / "android" / "app" / "src" / "main" / "jniLibs" / "arm64-v8a"
ANDROID_ASSETS = ROOT / "android" / "app" / "src" / "main" / "assets"

AGY_TERMUX_LATEST_API = "https://api.github.com/repos/wallentx/antigravity-cli-termux/releases/latest"
AGY_UPSTREAM_MANIFEST = (
    "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_arm64.json"
)
TERMUX_GLIBC_MIRRORS = [
    "https://packages-cf.termux.dev/apt/termux-glibc",
    "https://packages.termux.dev/apt/termux-glibc",
    "https://grimler.se/termux/termux-glibc",
]
ALPINE_MUSL_INDEX = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/main/aarch64/APKINDEX.tar.gz"
ALPINE_MAIN_BASE = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/main/aarch64"
CLAUDE_BASE = "https://downloads.claude.ai/claude-code-releases"
CODEX_LATEST = "https://api.github.com/repos/openai/codex/releases/latest"

USER_AGENT = "xxtcracked-Builder/2.2"
_SSL_CONTEXT: Any = None
_PROGRESS_CALLBACK: Any = None
_PROGRESS_RANGE: tuple[int, int] = (0, 100)


def _emit_progress(percent: int, message: str) -> None:
    cb = _PROGRESS_CALLBACK
    if cb is not None:
        try:
            cb(int(percent), str(message))
        except Exception:
            pass


def _urlopen(req: urllib.request.Request, timeout: int = 60) -> Any:
    if _SSL_CONTEXT is not None:
        return urllib.request.urlopen(req, timeout=timeout, context=_SSL_CONTEXT)
    return urllib.request.urlopen(req, timeout=timeout)


def _fetch_bytes(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with _urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _fetch_text(url: str, timeout: int = 30) -> str:
    return _fetch_bytes(url, timeout=timeout).decode("utf-8", errors="replace")


def _download(url: str, dest: Path, algo: str | None = None) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    h = hashlib.new(algo) if algo else None
    downloaded = 0
    last_mb = -1
    last_cb_ts = 0.0
    p_start, p_end = _PROGRESS_RANGE
    with _urlopen(req, timeout=180) as resp, open(dest, "wb") as f:
        cl = resp.headers.get("Content-Length")
        total = int(cl) if (cl and cl.isdigit()) else 0
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            if h:
                h.update(chunk)
            downloaded += len(chunk)
            now_mb = downloaded / (1024 * 1024)
            cur_mb = downloaded // (5 * 1024 * 1024)
            if cur_mb != last_mb and downloaded > 0:
                last_mb = cur_mb
                if total > 0:
                    print(
                        f"    ... {now_mb:.1f} / {total / (1024 * 1024):.1f} MB",
                        flush=True,
                    )
                else:
                    print(f"    ... {now_mb:.1f} MB", flush=True)
            if _PROGRESS_CALLBACK is not None:
                import time as _t
                now_t = _t.monotonic()
                if now_t - last_cb_ts >= 0.2 or (total > 0 and downloaded >= total):
                    last_cb_ts = now_t
                    if total > 0:
                        ratio = min(1.0, downloaded / total)
                        pct = p_start + int((p_end - p_start) * ratio)
                        tot_mb = total / (1024 * 1024)
                        _emit_progress(pct, f"下载中 {now_mb:.1f} / {tot_mb:.1f} MB ({int(ratio * 100)}%)")
                    else:
                        _emit_progress(p_start, f"已下载 {now_mb:.1f} MB...")
    return h.hexdigest().lower() if h else ""


# ==================== Pure-Python ELF64 Inspector ====================

def parse_elf64_info(elf_path: Path) -> dict[str, Any]:
    """Read ELF64 PT_INTERP and DT_NEEDED entries using streaming seek (tiny RAM even on 200MB ELFs)."""
    with open(elf_path, "rb") as f:
        hdr = f.read(64)
        if len(hdr) < 64 or hdr[:4] != b"\x7fELF" or hdr[4] != 2 or hdr[5] != 1:
            return {"is_elf64": False, "interp": None, "needed": []}

        e_phoff = struct.unpack_from("<Q", hdr, 32)[0]
        e_phentsize, e_phnum = struct.unpack_from("<HH", hdr, 54)
        f.seek(e_phoff)
        ph_table = f.read(e_phentsize * e_phnum)

        loads: list[tuple[int, int, int]] = []  # (vaddr, filesz, offset)
        interp: str | None = None
        dyn_off = 0
        dyn_size = 0

        for i in range(e_phnum):
            off = i * e_phentsize
            if off + 56 > len(ph_table):
                break
            p_type, _p_flags, p_offset, p_vaddr, _p_paddr, p_filesz, _p_memsz, _p_align = struct.unpack_from(
                "<IIQQQQQQ", ph_table, off
            )
            if p_type == 1:  # PT_LOAD
                loads.append((p_vaddr, p_filesz, p_offset))
            elif p_type == 3 and 0 < p_filesz < 4096:  # PT_INTERP
                f.seek(p_offset)
                raw = f.read(p_filesz).split(b"\x00", 1)[0]
                interp = raw.decode("utf-8", errors="replace")
            elif p_type == 2:  # PT_DYNAMIC
                dyn_off = p_offset
                dyn_size = p_filesz

        def vaddr_to_offset(va: int) -> int | None:
            for lv, lfsz, loff in loads:
                if lv <= va < lv + lfsz:
                    return loff + (va - lv)
            return None

        needed_offsets: list[int] = []
        strtab_va: int | None = None
        strsz: int = 0
        if dyn_off and 0 < dyn_size < 4 * 1024 * 1024:
            f.seek(dyn_off)
            dyn_bytes = f.read(dyn_size)
            pos = 0
            while pos + 16 <= len(dyn_bytes):
                d_tag, d_val = struct.unpack_from("<qQ", dyn_bytes, pos)
                pos += 16
                if d_tag == 0:  # DT_NULL
                    break
                elif d_tag == 1:  # DT_NEEDED
                    needed_offsets.append(d_val)
                elif d_tag == 5:  # DT_STRTAB
                    strtab_va = d_val
                elif d_tag == 10:  # DT_STRSZ
                    strsz = int(d_val)

        needed: list[str] = []
        if strtab_va is not None and needed_offsets:
            strtab_off = vaddr_to_offset(strtab_va)
            if strtab_off is not None:
                read_len = strsz if (0 < strsz < 16 * 1024 * 1024) else (max(needed_offsets) + 512)
                f.seek(strtab_off)
                strtab_bytes = f.read(read_len)
                for noff in needed_offsets:
                    if 0 <= noff < len(strtab_bytes):
                        z = strtab_bytes.find(b"\x00", noff)
                        if z != -1:
                            needed.append(strtab_bytes[noff:z].decode("utf-8", errors="replace"))

    return {"is_elf64": True, "interp": interp, "needed": needed}


# ==================== Pure-Python .deb (ar + tar.xz/gz) Extractor ====================

def _extract_deb_data_tar(deb_bytes: bytes) -> tarfile.TarFile:
    """Open the ``data.tar.*`` payload inside a Debian ``.deb`` archive."""
    if not deb_bytes.startswith(b"!<arch>\n"):
        raise RuntimeError("Invalid .deb archive header")
    pos = 8
    while pos + 60 <= len(deb_bytes):
        header = deb_bytes[pos : pos + 60]
        name = header[:16].decode("ascii", errors="replace").strip().rstrip("/")
        size = int(header[48:58].decode("ascii", errors="replace").strip())
        data_start = pos + 60
        data_end = data_start + size
        member_data = deb_bytes[data_start:data_end]
        pos = data_end + (size % 2)

        if name.startswith("data.tar"):
            if name.endswith(".xz"):
                raw = lzma.decompress(member_data)
                return tarfile.open(fileobj=io.BytesIO(raw), mode="r:")
            if name.endswith(".gz"):
                raw = gzip.decompress(member_data)
                return tarfile.open(fileobj=io.BytesIO(raw), mode="r:")
            if name.endswith(".tar"):
                return tarfile.open(fileobj=io.BytesIO(member_data), mode="r:")
            raise RuntimeError(f"Unsupported .deb data compression: {name}")
    raise RuntimeError("No data.tar.* entry found in .deb")


def _parse_apt_packages(text: str) -> dict[str, dict[str, str]]:
    pkgs: dict[str, dict[str, str]] = {}
    for stanza in text.split("\n\n"):
        info: dict[str, str] = {}
        for line in stanza.splitlines():
            if ":" in line and not line.startswith((" ", "\t")):
                k, v = line.split(":", 1)
                info[k.strip()] = v.strip()
        name = info.get("Package")
        if name:
            pkgs[name] = info
    return pkgs


def _load_termux_glibc_index() -> tuple[str, dict[str, dict[str, str]]]:
    last_err: Exception | None = None
    for mirror in TERMUX_GLIBC_MIRRORS:
        for suffix, decomp in (
            ("dists/glibc/stable/binary-aarch64/Packages.xz", lzma.decompress),
            ("dists/glibc/stable/binary-aarch64/Packages.gz", gzip.decompress),
            ("dists/glibc/stable/binary-aarch64/Packages", lambda b: b),
        ):
            url = f"{mirror}/{suffix}"
            try:
                raw = _fetch_bytes(url, timeout=45)
                return mirror, _parse_apt_packages(decomp(raw).decode("utf-8", errors="replace"))
            except Exception as e:
                last_err = e
                continue
    raise RuntimeError(f"无法获取 Termux glibc 索引（所有镜像均失败）: {last_err}")


def _collect_libs_from_deb(deb_bytes: bytes) -> dict[str, bytes]:
    """Extract all ``.so*`` shared libraries from a .deb, resolving internal tar symlinks & hardlinks."""
    files: dict[str, bytes] = {}
    links: dict[str, str] = {}

    with _extract_deb_data_tar(deb_bytes) as tf:
        for m in tf.getmembers():
            bn = Path(m.name).name
            if not bn or ".so" not in bn:
                continue
            if m.isfile() and m.size > 0:
                f = tf.extractfile(m)
                if f is not None:
                    data = f.read()
                    # Skip GNU ld ASCII linker scripts (keep only real ELF binaries)
                    if data[:4] == b"\x7fELF":
                        files[bn] = data
            elif (m.issym() or m.islnk()) and m.linkname:
                links[bn] = Path(m.linkname).name

    # Resolve symlink/hardlink chains (e.g. libc.so.6 -> libc-2.38.so, ld-linux-aarch64.so.1 -> ld-2.38.so)
    resolved: dict[str, bytes] = dict(files)
    for link_name, target_name in links.items():
        cur = target_name
        seen: set[str] = {link_name}
        while cur in links and cur not in seen:
            seen.add(cur)
            cur = links[cur]
        if cur in files and link_name not in resolved:
            resolved[link_name] = files[cur]
    return resolved


def _safe_jni_so_name(soname: str) -> str:
    """Convert any Linux SONAME (e.g. libc.so.6) to Android-legal libglibc_*.so filename."""
    clean = re.sub(r"[^A-Za-z0-9_]", "_", soname)
    clean = re.sub(r"_+", "_", clean).strip("_")
    return f"libglibc_{clean}.so"


def _bundle_termux_glibc_for_elf(target_elf: Path) -> None:
    """Bundle Termux's Android-adapted glibc loader + exact DT_NEEDED libs into jniLibs."""
    info = parse_elf64_info(target_elf)
    needed_root = list(info.get("needed") or [])
    print(f"  [ELF] interp={info.get('interp')}, DT_NEEDED={needed_root}", flush=True)

    if not info.get("interp"):
        print("  [ELF] Binary is statically linked; no glibc runtime required.", flush=True)
        return

    print("  [glibc] Fetching Termux glibc package index ...", flush=True)
    _emit_progress(62, "正在获取 Termux glibc 运行库索引...")
    mirror, idx = _load_termux_glibc_index()

    # Determine which Termux glibc packages to download
    pkg_names = ["glibc"]
    if any(n.startswith(("libgcc_s", "libstdc++")) for n in needed_root):
        for cand in ("gcc-libs-glibc", "libgcc-glibc", "libstdc++-glibc"):
            if cand in idx:
                pkg_names.append(cand)

    lib_pool: dict[str, bytes] = {}
    for pi, pname in enumerate(pkg_names):
        pinfo = idx.get(pname)
        if not pinfo or not pinfo.get("Filename"):
            continue
        url = f"{mirror}/{pinfo['Filename']}"
        print(f"  [glibc] Downloading {pname} ({pinfo.get('Version', '')}) ...", flush=True)
        _emit_progress(66 + min(8, pi * 4), f"正在下载运行库 {pname}...")
        deb_bytes = _fetch_bytes(url, timeout=120)
        lib_pool.update(_collect_libs_from_deb(deb_bytes))

    # Locate GNU dynamic loader ld-linux-aarch64.so.1
    loader_name = "ld-linux-aarch64.so.1"
    if loader_name not in lib_pool:
        raise RuntimeError(f"Termux glibc 包中未找到 {loader_name}")

    ld_out = JNILIBS_ARM64 / "libagy_ld.so"
    ld_out.write_bytes(lib_pool[loader_name])
    print(f"  -> Saved {ld_out} ({ld_out.stat().st_size / 1024:.1f} KB)")

    # Always include core resolver/NSS libs alongside transitive DT_NEEDED closure
    want_queue = list(needed_root) + [
        "libc.so.6",
        "libm.so.6",
        "libdl.so.2",
        "libpthread.so.0",
        "librt.so.1",
        "libresolv.so.2",
        "libnss_dns.so.2",
        "libnss_files.so.2",
    ]
    packaged_map: dict[str, str] = {loader_name: ld_out.name}
    visited: set[str] = {loader_name}

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        while want_queue:
            soname = want_queue.pop(0)
            if not soname or soname in visited:
                continue
            visited.add(soname)
            blob = lib_pool.get(soname)
            if blob is None:
                print(f"  [glibc] Note: optional lib {soname} not found in pool (may be merged into libc.so.6)")
                continue

            jni_name = _safe_jni_so_name(soname)
            out_path = JNILIBS_ARM64 / jni_name
            out_path.write_bytes(blob)
            packaged_map[soname] = jni_name

            # Inspect transitive DT_NEEDED
            tmp_so = td_path / jni_name
            tmp_so.write_bytes(blob)
            sub_info = parse_elf64_info(tmp_so)
            for dep in sub_info.get("needed") or []:
                if dep not in visited:
                    want_queue.append(dep)

    ANDROID_ASSETS.mkdir(parents=True, exist_ok=True)
    map_file = ANDROID_ASSETS / "glibc_soname_map.json"
    map_file.write_text(json.dumps(packaged_map, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  -> Saved SONAME map ({len(packaged_map)} libs): {map_file}")


def _bundle_alpine_musl_loader() -> None:
    """Download Alpine Linux aarch64 single-file musl loader (~600 KB) for Claude Code musl build."""
    out_ld = JNILIBS_ARM64 / "libmusl_ld.so"
    if out_ld.is_file() and out_ld.stat().st_size > 100_000:
        print(f"  [musl] Using existing {out_ld}")
        return
    _emit_progress(78, "正在下载 Alpine musl 动态加载器...")
    print("  [musl] Fetching Alpine aarch64 musl dynamic loader ...")
    idx_raw = _fetch_bytes(ALPINE_MUSL_INDEX, timeout=45)
    musl_ver = ""
    rem_idx = idx_raw
    while rem_idx and not musl_ver:
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            tar_chunk = dec.decompress(rem_idx) + dec.flush()
        except Exception:
            break
        rem_idx = dec.unused_data
        if not tar_chunk:
            continue
        try:
            with tarfile.open(fileobj=io.BytesIO(tar_chunk), mode="r:") as tf:
                if "APKINDEX" not in tf.getnames():
                    continue
                idx_member = tf.extractfile("APKINDEX")
                if idx_member is None:
                    continue
                text = idx_member.read().decode("utf-8", errors="replace")
                for stanza in text.split("\n\n"):
                    kv = {}
                    for line in stanza.splitlines():
                        if ":" in line:
                            k, v = line.split(":", 1)
                            kv[k] = v
                    if kv.get("P") == "musl" and kv.get("V"):
                        musl_ver = kv["V"]
                        break
        except Exception:
            continue
    if not musl_ver:
        raise RuntimeError("Could not locate musl package in Alpine APKINDEX")
    apk_url = f"{ALPINE_MAIN_BASE}/musl-{musl_ver}.apk"
    print(f"  [musl] Downloading musl-{musl_ver}.apk ...")
    apk_bytes = _fetch_bytes(apk_url, timeout=60)
    # Alpine .apk is a concatenation of multiple gzip-compressed tar streams
    # (signature, control, data); iterate each stream via zlib unused_data.
    remaining = apk_bytes
    extracted_ld: bytes | None = None
    while remaining:
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            tar_chunk = dec.decompress(remaining) + dec.flush()
        except Exception:
            break
        remaining = dec.unused_data
        if not tar_chunk:
            continue
        try:
            with tarfile.open(fileobj=io.BytesIO(tar_chunk), mode="r:") as tf:
                for m in tf.getmembers():
                    if m.isfile() and m.name.endswith("ld-musl-aarch64.so.1"):
                        f = tf.extractfile(m)
                        if f is not None:
                            extracted_ld = f.read()
                            break
        except Exception:
            continue
        if extracted_ld is not None:
            break
    if extracted_ld is None:
        raise RuntimeError("ld-musl-aarch64.so.1 not found in Alpine musl .apk")
    out_ld.write_bytes(extracted_ld)
    print(f"  -> Saved {out_ld} ({out_ld.stat().st_size / 1024:.1f} KB)")


def _extract_primary(archive: Path, out_so: Path, target: str, preferred_names: set[str] | None = None) -> str:
    aux = ("exec-server", "app-server", "sandbox", "proxy", "runner", "code-mode")
    with tarfile.open(archive, "r:gz") as tf:
        members = [m for m in tf.getmembers() if m.isfile() and m.size > 0]
        print(
            f"  [{target}] Archive entries: "
            + ", ".join(f"{m.name} ({m.size / (1024 * 1024):.1f} MB)" for m in members),
            flush=True,
        )
        names = preferred_names or {target, f"{target}-aarch64-unknown-linux-musl"}
        picked = next((m for m in members if Path(m.name).name.lower() in names and m.size > 500_000), None)
        if picked is None:
            picked = next((m for m in members if Path(m.name).name.lower() in names), None)
        if picked is None:
            primary = [m for m in members if not any(w in Path(m.name).name.lower() for w in aux)]
            picked = max(primary or members, key=lambda m: m.size)
        src = tf.extractfile(picked)
        assert src is not None
        with src, open(out_so, "wb") as f:
            shutil.copyfileobj(src, f)
        return picked.name


def fetch_target(target: str) -> None:
    JNILIBS_ARM64.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / f"{target}.bin"

        if target == "agy":
            out_so = JNILIBS_ARM64 / "libagy_va39.so"
            print("[agy] Querying VA39 Android-patched release (wallentx/antigravity-cli-termux) ...")
            rel = json.loads(_fetch_text(AGY_TERMUX_LATEST_API))
            tag = rel.get("tag_name", "latest")
            asset = next(
                (
                    a
                    for a in rel.get("assets", [])
                    if "standalone" in (a.get("name") or "").lower()
                    and (a.get("name") or "").lower().endswith((".tar.gz", ".tgz"))
                ),
                None,
            )
            if asset and asset.get("browser_download_url"):
                print(f"[agy] Downloading {tag} ({asset['name']}) ...")
                _download(asset["browser_download_url"], tmp)
                picked_name = _extract_primary(
                    tmp,
                    out_so,
                    "agy",
                    preferred_names={"agy.va39", "agy-va39", "agy_va39"},
                )
                print(f"  -> Extracted {picked_name} -> {out_so} ({out_so.stat().st_size / (1024 * 1024):.1f} MB)")
            else:
                print("[agy] Standalone VA39 release asset not found; falling back to official upstream manifest ...")
                manifest = json.loads(_fetch_text(AGY_UPSTREAM_MANIFEST))
                print(f"[agy] Downloading v{manifest.get('version')} (linux_arm64) ...")
                sha = _download(manifest["url"], tmp, "sha512")
                if manifest.get("sha512") and sha != manifest["sha512"].lower():
                    raise RuntimeError("agy SHA512 mismatch")
                if manifest["url"].endswith((".tar.gz", ".tgz")):
                    _extract_primary(tmp, out_so, "agy")
                else:
                    shutil.copy2(tmp, out_so)
                print(f"  -> Saved {out_so} ({out_so.stat().st_size / (1024 * 1024):.1f} MB)")

            # Bundle Termux Android-compatible glibc dynamic loader + shared libraries
            _bundle_termux_glibc_for_elf(out_so)

        elif target == "claude":
            out_so = JNILIBS_ARM64 / "libclaude.so"
            ver = _fetch_text(f"{CLAUDE_BASE}/latest").strip()
            manifest = json.loads(_fetch_text(f"{CLAUDE_BASE}/{ver}/manifest.json"))
            info = manifest["platforms"]["linux-arm64-musl"]
            url = f"{CLAUDE_BASE}/{ver}/linux-arm64-musl/{info.get('binary', 'claude')}"
            print(f"[claude] Downloading v{ver} (linux-arm64-musl) ...")
            sha = _download(url, tmp, "sha256")
            if info.get("checksum") and sha != info["checksum"].lower():
                raise RuntimeError("claude SHA256 mismatch")
            shutil.copy2(tmp, out_so)
            print(f"  -> Saved {out_so} ({out_so.stat().st_size / (1024 * 1024):.1f} MB)")
            elf_info = parse_elf64_info(out_so)
            if elf_info.get("interp") and "musl" in elf_info["interp"]:
                _bundle_alpine_musl_loader()

        elif target == "codex":
            out_so = JNILIBS_ARM64 / "libcodex.so"
            rel = json.loads(_fetch_text(CODEX_LATEST))
            asset_name = "codex-aarch64-unknown-linux-musl.tar.gz"
            asset = next(a for a in rel["assets"] if a["name"] == asset_name)
            print(f"[codex] Downloading {rel.get('tag_name')} ({asset_name}) ...")
            _download(asset["browser_download_url"], tmp)
            _extract_primary(tmp, out_so, "codex")
            print(f"  -> Saved {out_so} ({out_so.stat().st_size / (1024 * 1024):.1f} MB)")
            elf_info = parse_elf64_info(out_so)
            if elf_info.get("interp") and "musl" in elf_info["interp"]:
                _bundle_alpine_musl_loader()
        else:
            raise ValueError(f"Unknown target: {target}")


def _is_target_bundled(target: str) -> bool:
    if target == "agy":
        return (
            (JNILIBS_ARM64 / "libagy_va39.so").is_file()
            and (JNILIBS_ARM64 / "libagy_ld.so").is_file()
            and (ANDROID_ASSETS / "glibc_soname_map.json").is_file()
        )
    if target == "claude":
        return (JNILIBS_ARM64 / "libclaude.so").is_file() and (JNILIBS_ARM64 / "libmusl_ld.so").is_file()
    if target == "codex":
        return (JNILIBS_ARM64 / "libcodex.so").is_file()
    return False


def _try_copy_from_app_cache(target: str, src_jni: Path, src_assets: Path) -> bool:
    """Reuse already-fetched CLI binaries from app/src/main/jniLibs if building a plugin module."""
    if src_jni.resolve() == JNILIBS_ARM64.resolve():
        return False
    if target == "agy":
        req = [src_jni / "libagy_va39.so", src_jni / "libagy_ld.so", src_assets / "glibc_soname_map.json"]
        if not all(p.is_file() for p in req):
            return False
        JNILIBS_ARM64.mkdir(parents=True, exist_ok=True)
        ANDROID_ASSETS.mkdir(parents=True, exist_ok=True)
        for p in src_jni.glob("libagy*.so"):
            shutil.copy2(p, JNILIBS_ARM64 / p.name)
        for p in src_jni.glob("libglibc_*.so"):
            shutil.copy2(p, JNILIBS_ARM64 / p.name)
        shutil.copy2(src_assets / "glibc_soname_map.json", ANDROID_ASSETS / "glibc_soname_map.json")
        print(f"[agy] Reused cached binaries from {src_jni} -> {JNILIBS_ARM64}", flush=True)
        return True
    if target == "claude":
        req = [src_jni / "libclaude.so", src_jni / "libmusl_ld.so"]
        if not all(p.is_file() for p in req):
            return False
        JNILIBS_ARM64.mkdir(parents=True, exist_ok=True)
        for p in req:
            shutil.copy2(p, JNILIBS_ARM64 / p.name)
        print(f"[claude] Reused cached binaries from {src_jni} -> {JNILIBS_ARM64}", flush=True)
        return True
    if target == "codex":
        req_bin = src_jni / "libcodex.so"
        if not req_bin.is_file():
            return False
        JNILIBS_ARM64.mkdir(parents=True, exist_ok=True)
        shutil.copy2(req_bin, JNILIBS_ARM64 / req_bin.name)
        elf_info = parse_elf64_info(JNILIBS_ARM64 / req_bin.name)
        if elf_info.get("interp") and "musl" in elf_info["interp"]:
            musl = src_jni / "libmusl_ld.so"
            if musl.is_file():
                shutil.copy2(musl, JNILIBS_ARM64 / musl.name)
            else:
                _bundle_alpine_musl_loader()
        print(f"[codex] Reused cached binary from {src_jni} -> {JNILIBS_ARM64}", flush=True)
        return True
    return False


def main() -> int:
    global JNILIBS_ARM64, ANDROID_ASSETS
    default_jni = JNILIBS_ARM64
    default_assets = ANDROID_ASSETS

    parser = argparse.ArgumentParser(description="Bundle Android-executable ARM64 CLIs into jniLibs/arm64-v8a/")
    parser.add_argument(
        "--targets",
        nargs="+",
        default=["agy", "claude", "codex"],
        choices=["agy", "claude", "codex"],
        help="CLIs to pre-bundle as W^X-executable jniLibs (default: agy claude codex)",
    )
    parser.add_argument(
        "--if-missing",
        action="store_true",
        help="Skip downloading targets whose bundled jniLibs are already present.",
    )
    parser.add_argument(
        "--out-jnilibs",
        default="",
        help="Custom output jniLibs/arm64-v8a directory (used by standalone plugin modules).",
    )
    parser.add_argument(
        "--out-assets",
        default="",
        help="Custom output assets directory (used by standalone plugin modules).",
    )
    args = parser.parse_args()
    if args.out_jnilibs:
        JNILIBS_ARM64 = Path(args.out_jnilibs).resolve()
    if args.out_assets:
        ANDROID_ASSETS = Path(args.out_assets).resolve()

    for t in args.targets:
        if args.if_missing and _is_target_bundled(t):
            print(f"[{t}] Already bundled in {JNILIBS_ARM64}, skipping download.", flush=True)
            continue
        if _try_copy_from_app_cache(t, default_jni, default_assets):
            continue
        fetch_target(t)
    print("\nDone! Ready to package Android APK.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
