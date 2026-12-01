"""Chaoxing (学习通) 6-mode sign-in engine (pure Python stdlib, adapted from HEDBS/chaoxing-sign).

Supports all 6 Chaoxing sign-in protocols:
1. 普通签到 (general)   : otherId == 0, ifphoto != 1
2. 拍照签到 (photo)     : otherId == 0, ifphoto == 1 (camera / local upload / Chaoxing Pan)
3. 二维码签到 (qrcode)  : otherId == 2 (enc from QR photo or screen-share)
4. 手势签到 (gesture)   : otherId == 3 (3x3 gesture sequence, checkSignCode -> stuSignajax)
5. 位置签到 (location)  : otherId == 4 (lat, lon, address)
6. 签到码签到 (code)    : otherId == 5 (4-digit code, checkSignCode -> stuSignajax)
"""

from __future__ import annotations

import concurrent.futures
import gzip
import http.client
import http.cookiejar
import json
import math
import mimetypes
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from typing import Any

from .paths import event_bus, log as _core_log

# 全局复用 SSLContext 与 HTTPS/HTTP Keep-Alive 连接池，避免 Android(Chaquopy) 每门课重复解析 CA 证书包与重复 TLS 握手
_SSL_CONTEXT = ssl.create_default_context()
_CONN_POOL_LOCK = threading.Lock()
_CONN_POOL: dict[tuple[str, str, int], list[tuple[http.client.HTTPConnection, float]]] = {}
_CONN_POOL_MAX_PER_HOST = 10
_CONN_POOL_IDLE_TTL_SEC = 45.0

# 课程列表短时缓存（按 uid 隔离，60 秒内重复点击「检测签到」跳过 backclazzdata 往返）
_COURSES_CACHE_LOCK = threading.Lock()
_COURSES_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
_COURSES_CACHE_TTL_SEC = 60.0


def _acquire_conn(scheme: str, host: str, port: int, timeout: float) -> tuple[http.client.HTTPConnection, bool]:
    """Pop an idle Keep-Alive connection from pool or create a fresh one."""
    key = (scheme, host, port)
    now = time.time()
    stale: list[http.client.HTTPConnection] = []
    reused: http.client.HTTPConnection | None = None
    with _CONN_POOL_LOCK:
        bucket = _CONN_POOL.get(key)
        if bucket:
            while bucket:
                c, ts = bucket.pop()
                if (now - ts) <= _CONN_POOL_IDLE_TTL_SEC and getattr(c, "sock", None) is not None:
                    reused = c
                    break
                stale.append(c)
    for sc in stale:
        try:
            sc.close()
        except Exception:
            pass
    if reused is not None:
        try:
            reused.timeout = timeout
            if reused.sock is not None:
                reused.sock.settimeout(timeout)
            return reused, True
        except Exception:
            try:
                reused.close()
            except Exception:
                pass
    if scheme == "https":
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(
            host, port, timeout=timeout, context=_SSL_CONTEXT
        )
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    return conn, False


def _release_conn(scheme: str, host: str, port: int, conn: http.client.HTTPConnection) -> None:
    """Return a healthy Keep-Alive connection to the pool or close it if full."""
    key = (scheme, host, port)
    now = time.time()
    with _CONN_POOL_LOCK:
        bucket = _CONN_POOL.setdefault(key, [])
        if len(bucket) < _CONN_POOL_MAX_PER_HOST:
            bucket.append((conn, now))
            return
    try:
        conn.close()
    except Exception:
        pass


def _decode_http_body(raw: bytes, content_encoding: str) -> bytes:
    enc = (content_encoding or "").lower()
    if "gzip" in enc:
        try:
            return gzip.decompress(raw)
        except Exception:
            return raw
    if "deflate" in enc:
        try:
            return zlib.decompress(raw)
        except Exception:
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
            except Exception:
                return raw
    return raw

BASE = "https://mobilelearn.chaoxing.com"
_DEFAULT_MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 15; Mobile; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/135.0.0.0 Mobile Safari/537.36"
)
_DEFAULT_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
)


def _get_mobile_ua() -> str:
    return (os.environ.get("XXTCRACKED_MOBILE_UA") or "").strip() or _DEFAULT_MOBILE_UA


def _get_desktop_ua() -> str:
    return (os.environ.get("XXTCRACKED_DESKTOP_UA") or "").strip() or _DEFAULT_DESKTOP_UA

SIGN_TYPE_LABELS = {
    "general": "普通签到",
    "photo": "拍照签到",
    "qrcode": "二维码签到",
    "gesture": "手势签到",
    "location": "位置签到",
    "code": "签到码签到",
}


def extract_enc_from_text(raw: str) -> str:
    """Extract Chaoxing QR `enc` token from either a full QR URL or raw enc string."""
    txt = (raw or "").strip()
    if not txt:
        return ""
    m = re.search(r"[?&]enc=([A-Za-z0-9_%-]+)", txt)
    if m:
        return urllib.parse.unquote(m.group(1)).strip()
    m2 = re.search(r"enc[=:]\s*([A-Za-z0-9_-]{8,})", txt, re.IGNORECASE)
    if m2:
        return m2.group(1).strip()
    if "://" not in txt and "&" not in txt and len(txt) >= 8:
        return txt
    return ""


def parse_lat_lon(coords: str) -> tuple[str, str]:
    """Parse 'lat,lon' string (auto-detecting China lat ~18..54, lon ~73..136 if reversed)."""
    raw = (coords or "").strip().replace("，", ",").replace(" ", "")
    parts = [p for p in raw.split(",") if p]
    if len(parts) < 2:
        raise ValueError("坐标格式无效，请填写「纬度,经度」（例如 34.817000,113.516000）")
    try:
        a = float(parts[0])
        b = float(parts[1])
    except ValueError as e:
        raise ValueError("坐标必须为有效数字（例如 34.817000,113.516000）") from e
    # 百度地图拾取坐标常显示为 经度,纬度 (如 113.516,34.817)；若首值 > 65 且次值 <= 65 则自动纠正为 纬度,经度
    if a > 65.0 and -65.0 <= b <= 65.0:
        a, b = b, a
    return f"{a:.6f}", f"{b:.6f}"


_X_PI = math.pi * 3000.0 / 180.0
_BD_MCBAND = (12890594.86, 8362377.87, 5591021.0, 3481989.83, 1678043.12, 0.0)
_BD_MC2LL = (
    (1.410526172116255e-8, 0.00000898305509648872, -1.9939833816331, 200.9824383106796, -187.2403703815547, 91.6087516669843, -23.38765649603339, 2.57121317296198, -0.03801003308653, 17337981.2),
    (-7.435856389565537e-9, 0.000008983055097726239, -0.78625201886289, 96.32687599759846, -1.85204757529826, -59.36935905485877, 47.40033549296737, -16.50741931063887, 2.28786674699375, 10260144.86),
    (-3.030883460898826e-8, 0.00000898305509983578, 0.30071316287616, 59.74293618442277, 7.357984074871, -25.38371002664745, 13.45380521110908, -3.29883767235584, 0.32710905363475, 6856817.37),
    (-1.981981304930552e-8, 0.000008983055099779535, 0.03278182852591, 40.31678527705744, 0.65659298677277, -4.44255534477492, 0.85341911805263, 0.12923347998204, -0.04625736007561, 4482777.06),
    (3.09191371068437e-9, 0.000008983055096812155, 0.00006995724062, 23.10934304144901, -0.00023663490511, -0.6321817810242, -0.00663494467273, 0.03430082397953, -0.00466043876332, 2555164.4),
    (2.890871144776878e-9, 0.000008983055095805407, -3.068298e-8, 7.47137025468032, -0.00000353937994, -0.02145144861037, -0.00001234426596, 0.00010322952773, -0.00000323890364, 826088.5),
)


def bd09mc_to_bd09ll(mx: float, my: float) -> tuple[float, float]:
    """Convert Baidu Mercator (BD-09MC meters) to Baidu BD-09 (lat, lon)."""
    ax, ay = abs(mx), abs(my)
    c = _BD_MC2LL[-1]
    for i, b in enumerate(_BD_MCBAND):
        if ay >= b:
            c = _BD_MC2LL[i]
            break
    lon = c[0] + c[1] * ax
    t = ay / c[9]
    lat = (
        c[2]
        + c[3] * t
        + c[4] * (t**2)
        + c[5] * (t**3)
        + c[6] * (t**4)
        + c[7] * (t**5)
        + c[8] * (t**6)
    )
    return (lat if my >= 0 else -lat), (lon if mx >= 0 else -lon)


def bd09_to_gcj02(bd_lat: float, bd_lon: float) -> tuple[float, float]:
    """Convert Baidu BD-09 (lat, lon) to GCJ-02 (lat, lon) for Amap tiles."""
    x = bd_lon - 0.0065
    y = bd_lat - 0.006
    z = math.hypot(x, y) - 0.00002 * math.sin(y * _X_PI)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * _X_PI)
    return z * math.sin(theta), z * math.cos(theta)


def gcj02_to_bd09(gcj_lat: float, gcj_lon: float) -> tuple[float, float]:
    """Convert GCJ-02 (lat, lon) from Amap tiles to Baidu BD-09 (lat, lon) for Chaoxing."""
    z = math.hypot(gcj_lon, gcj_lat) + 0.00002 * math.sin(gcj_lat * _X_PI)
    theta = math.atan2(gcj_lat, gcj_lon) + 0.000003 * math.cos(gcj_lon * _X_PI)
    return z * math.sin(theta) + 0.006, z * math.cos(theta) + 0.0065


def _out_of_china(lat: float, lon: float) -> bool:
    return lon < 72.004 or lon > 137.8347 or lat < 0.8293 or lat > 55.8271


def _transform_lat(x: float, y: float) -> float:
    pi = math.pi
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * pi) + 20.0 * math.sin(2.0 * x * pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * pi) + 40.0 * math.sin(y / 3.0 * pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * pi) + 320.0 * math.sin(y * pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lon(x: float, y: float) -> float:
    pi = math.pi
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * pi) + 20.0 * math.sin(2.0 * x * pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * pi) + 40.0 * math.sin(x / 3.0 * pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * pi) + 300.0 * math.sin(x / 30.0 * pi)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(wgs_lat: float, wgs_lon: float) -> tuple[float, float]:
    """Convert WGS-84 (lat, lon) to GCJ-02 (lat, lon) for Amap tiles in China."""
    if _out_of_china(wgs_lat, wgs_lon):
        return wgs_lat, wgs_lon
    a = 6378245.0
    ee = 0.00669342162296594323
    d_lat = _transform_lat(wgs_lon - 105.0, wgs_lat - 35.0)
    d_lon = _transform_lon(wgs_lon - 105.0, wgs_lat - 35.0)
    rad_lat = wgs_lat / 180.0 * math.pi
    magic = math.sin(rad_lat)
    magic = 1.0 - ee * magic * magic
    sqrt_magic = math.sqrt(magic)
    d_lat = (d_lat * 180.0) / ((a * (1.0 - ee)) / (magic * sqrt_magic) * math.pi)
    d_lon = (d_lon * 180.0) / (a / sqrt_magic * math.cos(rad_lat) * math.pi)
    return wgs_lat + d_lat, wgs_lon + d_lon


def _build_locate_result(
    lat: float,
    lon: float,
    coordsys: str,
    label: str,
    source: str,
    accuracy: str = "approximate",
) -> dict[str, Any]:
    cs = (coordsys or "WGS84").upper()
    if "BD" in cs:
        bd_lat, bd_lon = lat, lon
        gcj_lat, gcj_lon = bd09_to_gcj02(bd_lat, bd_lon)
    elif "GCJ" in cs:
        gcj_lat, gcj_lon = lat, lon
        bd_lat, bd_lon = gcj02_to_bd09(gcj_lat, gcj_lon)
    else:
        gcj_lat, gcj_lon = wgs84_to_gcj02(lat, lon)
        bd_lat, bd_lon = gcj02_to_bd09(gcj_lat, gcj_lon)
    return {
        "ok": True,
        "gcj_lat": round(gcj_lat, 6),
        "gcj_lon": round(gcj_lon, 6),
        "bd_lat": round(bd_lat, 6),
        "bd_lon": round(bd_lon, 6),
        "label": label or "当前网络位置",
        "source": source,
        "accuracy": accuracy,
    }


def locate_current_position() -> dict[str, Any]:
    """Resolve current approximate position via login-free China-accessible IP geolocation endpoints."""
    headers = {"User-Agent": _get_desktop_ua(), "Accept-Encoding": "identity"}

    # 1. 百度智能云公开 IP 区县级定位接口（国内直连、HTTPS、免 Key）
    try:
        req = urllib.request.Request(
            "https://qifu-api.baidubce.com/ip/local/geo/v1/district",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        d = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(d, dict) and d.get("lat") and d.get("lng"):
            lat = float(d["lat"])
            lon = float(d["lng"])
            parts = [str(d.get(k) or "").strip() for k in ("prov", "city", "district")]
            label = "".join(p for p in parts if p)
            if not label:
                label = str(d.get("country") or "当前网络位置").strip()
            return _build_locate_result(
                lat,
                lon,
                str(payload.get("coordsys") or "WGS84"),
                label,
                source="baidu_ip",
            )
    except Exception:
        pass

    # 2. ip-api.com（中文地名 + WGS-84 坐标）
    try:
        req = urllib.request.Request("http://ip-api.com/json/?lang=zh-CN", headers=headers)
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        if isinstance(payload, dict) and payload.get("status") == "success":
            lat = float(payload["lat"])
            lon = float(payload["lon"])
            parts = [str(payload.get(k) or "").strip() for k in ("regionName", "city")]
            label = "".join(p for p in parts if p)
            return _build_locate_result(lat, lon, "WGS84", label, source="ip_api")
    except Exception:
        pass

    # 3. ipwho.is（HTTPS 备用）
    try:
        req = urllib.request.Request("https://ipwho.is/", headers=headers)
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        if isinstance(payload, dict) and payload.get("success") is True:
            lat = float(payload["latitude"])
            lon = float(payload["longitude"])
            parts = [str(payload.get(k) or "").strip() for k in ("region", "city")]
            label = " ".join(p for p in parts if p)
            return _build_locate_result(lat, lon, "WGS84", label, source="ipwho")
    except Exception:
        pass

    # 4. 太平洋国内 IP 归属地 -> 百度地名检索回退
    try:
        req = urllib.request.Request(
            "https://whois.pconline.com.cn/ipJson.jsp?json=true",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            raw = resp.read().decode("gbk", errors="replace")
        payload = json.loads(raw)
        if isinstance(payload, dict):
            q = f"{payload.get('pro') or ''}{payload.get('city') or ''}".strip()
            if q:
                places = search_chinese_places(q)
                if places:
                    p0 = places[0]
                    return {
                        "ok": True,
                        "gcj_lat": p0["gcj_lat"],
                        "gcj_lon": p0["gcj_lon"],
                        "bd_lat": p0["bd_lat"],
                        "bd_lon": p0["bd_lon"],
                        "label": q,
                        "source": "pconline_ip",
                        "accuracy": "approximate",
                    }
    except Exception:
        pass

    return {"ok": False, "error": "无法通过网络获取当前位置，请检查网络连接或手动搜索地点"}


def search_chinese_places(query: str) -> list[dict[str, Any]]:
    """Search Chinese POIs/campuses/buildings via Baidu public web map (zero login, zero API key)."""
    q = (query or "").strip()
    if not q:
        return []
    url = (
        "https://map.baidu.com/?newmap=1&reqflag=pcmap&biz=1&from=webmap"
        "&da_par=direct&pcevaname=pc4.1&qt=s&da_src=searchBox.button"
        f"&wd={urllib.parse.quote(q)}&c=1&pn=0&rn=10"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _get_desktop_ua(),
            "Referer": "https://map.baidu.com/",
            "Accept-Encoding": "identity",
        },
    )
    with urllib.request.urlopen(req, timeout=12.0) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))

    items = data.get("content")
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for it in items[:10]:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        raw_x = it.get("x")
        raw_y = it.get("y")
        if raw_x is None or raw_y is None:
            continue
        try:
            mx = float(raw_x) / 100.0
            my = float(raw_y) / 100.0
            bd_lat, bd_lon = bd09mc_to_bd09ll(mx, my)
            gcj_lat, gcj_lon = bd09_to_gcj02(bd_lat, bd_lon)
        except (TypeError, ValueError):
            continue
        addr = str(it.get("addr") or "").strip()
        out.append(
            {
                "name": name,
                "addr": addr,
                "bd_lat": round(bd_lat, 6),
                "bd_lon": round(bd_lon, 6),
                "gcj_lat": round(gcj_lat, 6),
                "gcj_lon": round(gcj_lon, 6),
            }
        )
    return out


class ChaoxingSignClient:
    """Pure-stdlib Chaoxing sign-in client backed by domain-aware WebView2 session cookies."""

    def __init__(self, cookies: list[dict[str, Any]] | dict[str, str]) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.cookies: dict[str, str] = {}

        if isinstance(cookies, dict):
            entries = [
                {"name": str(k), "value": str(v), "domain": ".chaoxing.com", "path": "/", "secure": False}
                for k, v in cookies.items()
                if k and v is not None
            ]
        else:
            entries = list(cookies or [])

        for c in entries:
            name = str(c.get("name") or "")
            val = str(c.get("value") or "")
            domain = str(c.get("domain") or ".chaoxing.com").lower()
            path = str(c.get("path") or "/")
            if not name:
                continue
            # Keep broad .chaoxing.com credentials in flat lookup for uid/fid/vc3
            if name not in self.cookies or domain in (".chaoxing.com", "chaoxing.com"):
                self.cookies[name] = val
            dom_specified = domain.startswith(".")
            ck = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=val,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=True,
                domain_initial_dot=dom_specified,
                path=path,
                path_specified=True,
                secure=bool(c.get("secure")),
                expires=None,
                discard=True,
                comment=None,
                comment_url=None,
                rest={},
                rfc2109=False,
            )
            self.jar.set_cookie(ck)

        self._jar_lock = threading.Lock()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=_SSL_CONTEXT),
            urllib.request.HTTPCookieProcessor(self.jar),
        )
        self._uid = (
            self.cookies.get("_uid")
            or self.cookies.get("UID")
            or self.cookies.get("uid")
            or ""
        )
        self.fid = self.cookies.get("fid") or "-1"
        self.name = ""
        self._last_sign_trace: dict[str, Any] = {}

    def is_logged_in(self) -> bool:
        return bool(self._uid and (self.cookies.get("vc3") or self.cookies.get("_d")))

    def _request(
        self,
        url: str,
        method: str = "GET",
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 15.0,
        desktop_ua: bool = False,
    ) -> str:
        cur_url = url
        cur_method = (method or "GET").upper()
        cur_data = data

        for _hop in range(6):
            parsed = urllib.parse.urlsplit(cur_url)
            scheme = (parsed.scheme or "https").lower()
            host = parsed.hostname or ""
            port = parsed.port or (443 if scheme == "https" else 80)
            path_q = parsed.path or "/"
            if parsed.query:
                path_q = f"{path_q}?{parsed.query}"

            req_headers: dict[str, str] = {
                "User-Agent": _get_desktop_ua() if desktop_ua else _get_mobile_ua(),
                "Accept-Encoding": "gzip, deflate",
                "Connection": "keep-alive",
            }
            if headers:
                req_headers.update(headers)

            # Attach domain/path-scoped cookies thread-safely
            dummy_req = urllib.request.Request(cur_url, data=cur_data, headers=req_headers, method=cur_method)
            with self._jar_lock:
                self.jar.add_cookie_header(dummy_req)
            final_headers = dict(dummy_req.header_items())
            if cur_data is not None and "Content-Length" not in final_headers and "Content-length" not in final_headers:
                final_headers["Content-Length"] = str(len(cur_data))

            # Try pooled Keep-Alive connection; retry once with a fresh socket if server closed an idle one
            resp_status = 0
            resp_headers = None
            raw = b""
            last_err: Exception | None = None
            for attempt in range(2):
                conn, was_reused = _acquire_conn(scheme, host, port, timeout)
                try:
                    conn.request(cur_method, path_q, body=cur_data, headers=final_headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    resp_status = resp.status
                    resp_headers = resp.headers
                    should_close = bool(getattr(resp, "will_close", False)) or (
                        (resp_headers.get("Connection") or "").lower() == "close"
                    )
                    if should_close:
                        try:
                            conn.close()
                        except Exception:
                            pass
                    else:
                        _release_conn(scheme, host, port, conn)
                    last_err = None
                    break
                except (
                    http.client.RemoteDisconnected,
                    http.client.BadStatusLine,
                    http.client.CannotSendRequest,
                    ConnectionResetError,
                    BrokenPipeError,
                    OSError,
                ) as exc:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    last_err = exc
                    if was_reused and attempt == 0:
                        continue
                    raise

            if last_err is not None:
                raise last_err

            # Persist any Set-Cookie headers back into CookieJar
            if resp_headers is not None:
                try:
                    class _FakeResp:
                        def __init__(self, hdrs: Any) -> None:
                            self._hdrs = hdrs
                        def info(self) -> Any:
                            return self._hdrs
                    with self._jar_lock:
                        self.jar.extract_cookies(_FakeResp(resp_headers), dummy_req)  # type: ignore[arg-type]
                except Exception:
                    pass

            # Follow HTTP redirects (301/302/303/307/308)
            if resp_status in (301, 302, 303, 307, 308) and resp_headers is not None:
                loc = (resp_headers.get("Location") or "").strip()
                if loc:
                    cur_url = urllib.parse.urljoin(cur_url, loc)
                    if resp_status in (301, 302, 303) and cur_method == "POST":
                        cur_method = "GET"
                        cur_data = None
                    continue

            enc = resp_headers.get("Content-Encoding", "") if resp_headers is not None else ""
            decoded = _decode_http_body(raw, enc).decode("utf-8", errors="replace")
            if resp_status >= 400:
                raise RuntimeError(f"学习通接口 HTTP {resp_status}: {decoded[:160]}")
            return decoded

        raise RuntimeError("学习通接口重定向次数过多")

    def ensure_name(self) -> str:
        if self.name:
            return self.name
        try:
            html = self._request("https://passport2.chaoxing.com/mooc/accountManage", timeout=10.0)
            m = re.search(r'class="fr colorBlue"[^>]*>\s*([^<\s]+)\s*</p>', html)
            if m:
                self.name = m.group(1).strip()
        except Exception:
            pass
        return self.name

    def get_courses(self, use_cache: bool = True) -> list[dict[str, str]]:
        """Fetch all student courses from backclazzdata JSON API (with short 60s per-uid cache)."""
        uid_key = self._uid or ""
        if use_cache and uid_key:
            now = time.time()
            with _COURSES_CACHE_LOCK:
                hit = _COURSES_CACHE.get(uid_key)
                if hit and (now - hit[0]) <= _COURSES_CACHE_TTL_SEC and hit[1]:
                    return list(hit[1])

        raw = self._request("https://mooc1-api.chaoxing.com/mycourse/backclazzdata?rss=1", timeout=15.0)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise RuntimeError("课程列表获取失败，请在账号和 AI 设置中登录账号。") from e

        if data.get("result") == 0 and not data.get("channelList"):
            raise RuntimeError(str(data.get("msg") or "学习通登录态已失效，请在账号和 AI 设置中重新登录账号。"))

        courses: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for ch in data.get("channelList") or []:
            content = ch.get("content") or {}
            cid = str(content.get("id") or "")
            if not cid:
                continue
            chatid = str(content.get("chatid") or "")
            cls_name = str(content.get("name") or "")
            course_obj = content.get("course") or {}
            for c in course_obj.get("data") or []:
                course_id = str(c.get("id") or "")
                if not course_id:
                    continue
                key = (course_id, cid)
                if key in seen:
                    continue
                seen.add(key)
                courses.append(
                    {
                        "courseId": course_id,
                        "classId": cid,
                        "chatid": chatid,
                        "courseName": str(c.get("name") or "未命名课程"),
                        "className": cls_name,
                    }
                )
        if uid_key and courses:
            with _COURSES_CACHE_LOCK:
                _COURSES_CACHE[uid_key] = (time.time(), list(courses))
        return courses

    def get_active_detail(self, active_id: str) -> dict[str, Any]:
        """Query getPPTActiveInfo to inspect photo flag and location requirement (ifopenAddress/range/coords)."""
        try:
            raw = self._request(f"{BASE}/v2/apis/active/getPPTActiveInfo?activeId={active_id}", timeout=10.0)
            data = json.loads(raw)
            d = data.get("data") or {}
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def check_course_activities(self, course: dict[str, str]) -> list[dict[str, Any]]:
        """Check active sign-ins (status==1, otherId in 0..5, within 2 hours) for a single course."""
        course_id = course["courseId"]
        class_id = course["classId"]
        url = (
            f"{BASE}/v2/apis/active/student/activelist?fid=0&courseId={course_id}"
            f"&classId={class_id}&_={int(time.time() * 1000)}"
        )
        try:
            raw = self._request(url, timeout=10.0)
            data = json.loads(raw)
        except Exception:
            return []

        lst = (data.get("data") or {}).get("activeList") or []
        found: list[dict[str, Any]] = []
        now = time.time()
        for a in lst[:8]:
            if a.get("status") != 1:
                continue
            try:
                other_id = int(a.get("otherId", -1))
            except (TypeError, ValueError):
                continue
            if not (0 <= other_id <= 5) or other_id == 1:
                continue
            start_ms = a.get("startTime") or 0
            if start_ms and (now - start_ms / 1000.0) > 7200:
                continue

            active_id = str(a.get("id") or "")
            if not active_id:
                continue

            detail = self.get_active_detail(active_id)
            raw_name = str(a.get("nameOne") or detail.get("name") or "").strip()
            is_face_sign = (
                str(detail.get("ifface") or "").strip() == "1"
                or str(detail.get("ifFaceDetection") or "").strip() == "1"
                or str(detail.get("isFace") or "").strip() == "1"
                or str(detail.get("faceDetection") or "").strip() == "1"
                or detail.get("ifface") is True
                or detail.get("ifFaceDetection") is True
                or ("人脸" in raw_name)
                or ("扫脸" in raw_name)
                or ("刷脸" in raw_name)
            )
            is_photo_sign = (
                detail.get("ifphoto") == 1
                or str(detail.get("ifphoto") or "").strip() == "1"
                or detail.get("ifphoto") is True
            )
            if other_id == 0:
                sign_type = "photo" if (is_photo_sign or is_face_sign) else "general"
            elif other_id == 2:
                sign_type = "qrcode"
            elif other_id == 3:
                sign_type = "gesture"
            elif other_id == 4:
                sign_type = "location"
            elif other_id == 5:
                sign_type = "code"
            else:
                sign_type = "general"

            loc_text = str(detail.get("locationText") or "").strip()
            loc_lat = str(detail.get("locationLatitude") or "").strip()
            loc_lon = str(detail.get("locationLongitude") or "").strip()
            try:
                loc_range = int(float(detail.get("locationRange") or 0))
            except (TypeError, ValueError):
                loc_range = 0
            ifopen_addr = detail.get("ifopenAddress")
            require_location = (
                other_id == 4
                or str(ifopen_addr) == "1"
                or ifopen_addr is True
            )

            try:
                number_count = int(detail.get("numberCount") or 0)
            except (TypeError, ValueError):
                number_count = 0

            base_label = "扫脸签到" if (sign_type == "photo" and is_face_sign) else SIGN_TYPE_LABELS.get(sign_type, "签到")
            display_label = f"{base_label} · 需位置" if (require_location and sign_type in ("gesture", "code", "qrcode")) else base_label
            if is_face_sign and sign_type != "photo":
                display_label = f"{display_label} · 需扫脸"

            # Note: in Chaoxing activelist, userStatus == 1 means "active/ongoing", NOT "signed"!
            # Only treat server status as signed when explicit signed text or boolean is present.
            status_texts = f"{a.get('nameTwo') or ''} {a.get('nameThree') or ''} {a.get('nameFour') or ''}"
            is_signed = (
                (a.get("isSigned") is True)
                or (detail.get("isSigned") is True)
                or ("已签" in status_texts and "未签" not in status_texts)
            )

            found.append(
                {
                    "activeId": active_id,
                    "name": str(a.get("nameOne") or base_label),
                    "otherId": other_id,
                    "signType": sign_type,
                    "signTypeLabel": display_label,
                    "isFace": bool(is_face_sign),
                    "signed": bool(is_signed),
                    "numberCount": number_count,
                    "requireLocation": bool(require_location),
                    "teacherLocation": {
                        "text": loc_text,
                        "lat": loc_lat if loc_lat not in ("", "-1", "None") else "",
                        "lon": loc_lon if loc_lon not in ("", "-1", "None") else "",
                        "range": loc_range,
                    },
                    "courseId": course_id,
                    "classId": class_id,
                    "courseName": course.get("courseName") or "",
                    "className": course.get("className") or "",
                    "startTime": start_ms,
                }
            )
        return found

    def detect_all_active_signs(self) -> dict[str, Any]:
        """Scan all courses concurrently and return all active sign-in activities."""
        if not self.is_logged_in():
            raise RuntimeError("请在账号和 AI 设置中登录账号后再检测签到。")
        courses = self.get_courses()
        if not courses:
            return {"courses_count": 0, "activities": []}

        activities: list[dict[str, Any]] = []
        workers = min(10, max(1, len(courses)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(self.check_course_activities, c) for c in courses]
            for fut in concurrent.futures.as_completed(futs):
                try:
                    items = fut.result()
                    if items:
                        activities.extend(items)
                except Exception:
                    pass

        activities.sort(key=lambda x: x.get("startTime") or 0, reverse=True)
        return {"courses_count": len(courses), "activities": activities}

    @staticmethod
    def _compact_snippet(raw: str, limit: int = 160) -> str:
        s = re.sub(r"\s+", " ", (raw or "").strip())
        if len(s) > limit:
            return s[:limit] + "..."
        return s

    @staticmethod
    def _extract_html_title_and_flags(body: str) -> tuple[str, list[str]]:
        if not body:
            return "", []
        m_title = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
        title = re.sub(r"\s+", " ", m_title.group(1)).strip()[:60] if m_title else ""
        low = body.lower()
        flags: list[str] = []
        for marker, tag in (
            ("签到环境异常", "env_err"),
            ("验证码", "captcha"),
            ("captcha", "captcha_en"),
            ("validate", "has_validate"),
            ("antispider", "antispider"),
            ("9010", "code_9010"),
            ("passport2.chaoxing.com", "login_redir"),
            ("请在学习通", "app_only_hint"),
            ("chaoxingstudy", "cx_app_hint"),
            ("devicecode", "device_code"),
        ):
            if marker in low and tag not in flags:
                flags.append(tag)
        return title, flags

    def _emit_sign_failure_diag(self, raw_msg: str) -> None:
        """Emit concise diagnostic trace when sign-in fails so root cause can be pinpointed immediately."""
        tr = self._last_sign_trace or {}
        auth_keys = [k for k in ("UID", "_uid", "vc3", "uf", "_d", "fid", "DSSTASH_LOG") if self.cookies.get(k)]
        ua_short = _get_mobile_ua()[:72]
        parts = [
            f"mode={tr.get('mode', '?')}",
            f"aid={tr.get('active_id', '')}",
            f"cid={tr.get('course_id', '')}",
            f"clid={tr.get('class_id', '')}",
            f"fid={self.fid}",
            f"cookies={','.join(auth_keys) or 'none'}",
            f"preSign(len={tr.get('pre_len', -1)},title={tr.get('pre_title', '')!r},flags={tr.get('pre_flags', [])})",
            f"analysis(len={tr.get('ana_len', -1)},code_hit={tr.get('ana_code_hit', False)},code_len={tr.get('ana_code_len', 0)},snip={tr.get('ana_snip', '')!r})",
            f"analysis2(called={tr.get('ana2_called', False)},resp={tr.get('ana2_resp', '')!r})",
            f"stuSign_raw={self._compact_snippet(raw_msg, 120)!r}",
            f"ua={ua_short!r}",
        ]
        line = "[签到诊断] " + " | ".join(parts)
        try:
            _core_log.warning(line)
        except Exception:
            pass
        try:
            event_bus.emit_log(line, level="warning")
        except Exception:
            pass

    def pre_sign(self, active_id: str, course_id: str, class_id: str) -> None:
        """Simulate Chaoxing mobile app opening the sign-in page (preSign + analysis + analysis2)."""
        self.ensure_name()
        tr: dict[str, Any] = {
            "active_id": active_id,
            "course_id": course_id,
            "class_id": class_id,
            "pre_len": -1,
            "pre_title": "",
            "pre_flags": [],
            "ana_len": -1,
            "ana_code_hit": False,
            "ana_code_len": 0,
            "ana_snip": "",
            "ana2_called": False,
            "ana2_resp": "",
        }
        self._last_sign_trace = tr

        pre_body = self._request(
            f"{BASE}/newsign/preSign?courseId={course_id}&classId={class_id}"
            f"&activePrimaryId={active_id}&general=1&sys=1&ls=1&appType=15&&tid=&uid={self._uid}&ut=s",
            timeout=10.0,
        )
        pre_title, pre_flags = self._extract_html_title_and_flags(pre_body)
        tr["pre_len"] = len(pre_body or "")
        tr["pre_title"] = pre_title
        tr["pre_flags"] = pre_flags

        r = self._request(
            f"{BASE}/pptSign/analysis?vs=1&DB_STRATEGY=RANDOM&aid={active_id}",
            timeout=10.0,
        )
        tr["ana_len"] = len(r or "")
        tr["ana_snip"] = self._compact_snippet(r, 140)
        m = re.search(r"code='\+'([^']*)", r)
        if m:
            tr["ana_code_hit"] = True
            tr["ana_code_len"] = len(m.group(1) or "")
            tr["ana2_called"] = True
            ana2_body = self._request(
                f"{BASE}/pptSign/analysis2?DB_STRATEGY=RANDOM&code={m.group(1)}",
                timeout=10.0,
            )
            tr["ana2_resp"] = self._compact_snippet(ana2_body, 100)
        time.sleep(0.4)

    def _interpret_sign_resp(self, raw_msg: str, mode: str = "") -> tuple[bool, str]:
        if mode:
            self._last_sign_trace["mode"] = mode
        msg = (raw_msg or "").strip()
        if msg in ("success", "success2"):
            return True, "签到成功！"
        if "已签到" in msg or "您已签到过了" in msg:
            return True, msg
        self._emit_sign_failure_diag(msg)
        if "errorLocation" in msg:
            return False, f"位置校验未通过（{msg}）：当前所选坐标可能超出老师设置的签到范围，请在地图选点中微调坐标后重试。"
        if "photoAuthError" in msg:
            return (
                False,
                f"拍照签到被学习通服务端拦截（{msg}）：学习通已强制校验手机 App 原生相机签名凭证，电脑/网页端无法代签拍照，请使用手机学习通 App 完成本次拍照签到。",
            )
        return False, msg or "签到返回为空"

    def sign_general(self, active_id: str, course_id: str, class_id: str) -> tuple[bool, str]:
        self.pre_sign(active_id, course_id, class_id)
        name_q = urllib.parse.quote(self.ensure_name())
        url = (
            f"{BASE}/pptSign/stuSignajax?activeId={active_id}&uid={self._uid}&clientip="
            f"&latitude=-1&longitude=-1&appType=15&fid={self.fid}&name={name_q}"
        )
        return self._interpret_sign_resp(self._request(url), mode="general")

    def sign_with_code(
        self,
        active_id: str,
        course_id: str,
        class_id: str,
        sign_code: str,
        lat: str = "",
        lon: str = "",
        address: str = "",
    ) -> dict[str, Any]:
        """Gesture (otherId=3) or 4-8 digit sign code (otherId=5): checkSignCode first, then stuSignajax (with optional location)."""
        code = (sign_code or "").strip()
        if not code:
            return {"ok": False, "code_invalid": True, "message": "请输入有效的签到码或手势"}

        self.pre_sign(active_id, course_id, class_id)
        check_raw = self._request(
            f"{BASE}/widget/sign/pcStuSignController/checkSignCode"
            f"?activeId={active_id}&signCode={urllib.parse.quote(code)}"
        )
        try:
            d = json.loads(check_raw)
        except json.JSONDecodeError:
            return {"ok": False, "code_invalid": False, "message": f"校验接口异常: {check_raw[:120]}"}

        if d.get("result") != 1:
            err = str(d.get("errorMsg") or d.get("msg") or "手势或签到码不正确")
            return {"ok": False, "code_invalid": True, "message": err}

        time.sleep(0.2)
        name_q = urllib.parse.quote(self.ensure_name())
        code_q = urllib.parse.quote(code)
        if lat and lon:
            loc_obj = {
                "result": "1",
                "address": address or "教室",
                "latitude": float(lat),
                "longitude": float(lon),
                "altitude": 100.0,
            }
            loc_q = urllib.parse.quote(json.dumps(loc_obj, ensure_ascii=False))
            url = (
                f"{BASE}/pptSign/stuSignajax?activeId={active_id}&courseId={course_id}&uid={self._uid}&clientip="
                f"&latitude={lat}&longitude={lon}&appType=15&fid={self.fid}"
                f"&name={name_q}&signCode={code_q}&deviceCode=&location={loc_q}"
            )
        else:
            url = (
                f"{BASE}/pptSign/stuSignajax?activeId={active_id}&courseId={course_id}&uid={self._uid}&clientip="
                f"&latitude=&longitude=&appType=15&fid={self.fid}&name={name_q}&signCode={code_q}&deviceCode=&location="
            )
        ok, msg = self._interpret_sign_resp(self._request(url), mode="code_or_gesture")
        return {"ok": ok, "code_invalid": False, "message": msg}

    def sign_location(
        self, active_id: str, course_id: str, class_id: str, lat: str, lon: str, address: str
    ) -> tuple[bool, str]:
        self.pre_sign(active_id, course_id, class_id)
        name_q = urllib.parse.quote(self.ensure_name())
        addr_q = urllib.parse.quote(address or "教室")
        url = (
            f"{BASE}/pptSign/stuSignajax?name={name_q}&address={addr_q}"
            f"&activeId={active_id}&uid={self._uid}&clientip=&latitude={lat}&longitude={lon}"
            f"&fid={self.fid}&appType=15&ifTiJiao=1"
        )
        return self._interpret_sign_resp(self._request(url), mode="location")

    @staticmethod
    def _find_target_photo_in_payload(payload: Any) -> tuple[str | None, str]:
        """Search Chaoxing Pan JSON response for 0.jpg / 0.png / 0.jpeg and return (objectId, filename)."""
        candidates: list[dict[str, Any]] = []
        if isinstance(payload, dict):
            for key in ("list", "files", "data"):
                val = payload.get(key)
                if isinstance(val, list):
                    candidates.extend(x for x in val if isinstance(x, dict))
                elif isinstance(val, dict):
                    for subk in ("list", "files", "data"):
                        subv = val.get(subk)
                        if isinstance(subv, list):
                            candidates.extend(x for x in subv if isinstance(x, dict))
        elif isinstance(payload, list):
            candidates.extend(x for x in payload if isinstance(x, dict))

        for item in candidates:
            fname = str(item.get("name") or item.get("fileName") or item.get("filename") or "").strip()
            oid = str(item.get("objectId") or item.get("objectid") or item.get("object_id") or "").strip()
            if fname.lower() in ("0.jpg", "0.png", "0.jpeg") and oid:
                return oid, fname
        return None, ""

    def _get_pan_token(self) -> str:
        try:
            tok_raw = self._request(
                "https://pan-yz.chaoxing.com/api/token/uservalid",
                headers={"Referer": "https://pan-yz.chaoxing.com/"},
                timeout=12.0,
                desktop_ua=True,
            )
            tok_data = json.loads(tok_raw)
            return str(tok_data.get("_token") or "")
        except Exception:
            return ""

    def get_pan_object_id(self, bridge: Any = None) -> tuple[str | None, str]:
        """Locate 0.jpg / 0.png in Chaoxing Pan root directory using modern & classic APIs."""
        pan_headers = {
            "Referer": "https://pan-yz.chaoxing.com/",
            "Origin": "https://pan-yz.chaoxing.com",
            "X-Requested-With": "XMLHttpRequest",
        }
        token = self._get_pan_token()
        found_any_list = False

        # 策略 1：新版超星云盘 _token JSON 接口（getMyDirAndFiles / opt/listres）
        if token and self._uid:
            api_urls = [
                f"https://pan-yz.chaoxing.com/api/getMyDirAndFiles?puid={self._uid}&page=1&size=100&fldid=&showCollect=1&_token={urllib.parse.quote(token)}",
                f"https://pan-yz.chaoxing.com/opt/listres?puid={self._uid}&shareid=0&parentId=&page=1&size=100&_token={urllib.parse.quote(token)}",
            ]
            for url in api_urls:
                try:
                    raw = self._request(url, headers=pan_headers, timeout=12.0, desktop_ua=True)
                    data = json.loads(raw)
                    if isinstance(data, dict) and (data.get("list") is not None or data.get("data") is not None):
                        found_any_list = True
                    oid, fname = self._find_target_photo_in_payload(data)
                    if oid:
                        return oid, f"已找到云盘图片 {fname}"
                except Exception:
                    continue

        # 策略 2：经典超星云盘首页提取 enc / _rootdir 后调用 /opt/listres
        try:
            html = self._request(
                "https://pan-yz.chaoxing.com/",
                headers={"Referer": "https://i.chaoxing.com/"},
                timeout=15.0,
                desktop_ua=True,
            )
            m_enc = re.search(r"""(?:var\s+)?enc\s*[:=]\s*['"]([^'"]{8,})['"]""", html)
            m_root = re.search(r"""(?:var\s+)?_?rootdir\s*[:=]\s*['"]([^'"]+)['"]""", html, re.IGNORECASE)
            if m_enc and m_root:
                enc_val = m_enc.group(1)
                root_val = m_root.group(1)
                for puid_val in ("0", self._uid or "0"):
                    params = f"puid={puid_val}&shareid=0&parentId={root_val}&page=1&size=100&enc={enc_val}"
                    try:
                        raw = self._request(
                            f"https://pan-yz.chaoxing.com/opt/listres?{params}",
                            method="POST",
                            data=params.encode("utf-8"),
                            headers={**pan_headers, "Content-Type": "application/x-www-form-urlencoded"},
                            timeout=15.0,
                            desktop_ua=True,
                        )
                        data = json.loads(raw)
                        if isinstance(data, dict) and data.get("list") is not None:
                            found_any_list = True
                        oid, fname = self._find_target_photo_in_payload(data)
                        if oid:
                            return oid, f"已找到云盘图片 {fname}"
                    except Exception:
                        continue
        except Exception:
            pass

        # 策略 3：如果左侧内置浏览器正停留在 pan-yz.chaoxing.com，使用同步 XHR / 页面变量直接复用实时登录态
        if bridge is not None:
            try:
                cur_url = str(bridge.get_url() or "").lower()
                if "pan-yz.chaoxing.com" in cur_url:
                    js_probe = r"""
                    (() => {
                      const pick = (obj) => {
                        if (!obj) return null;
                        const lists = [];
                        if (Array.isArray(obj)) lists.push(obj);
                        if (Array.isArray(obj.list)) lists.push(obj.list);
                        if (Array.isArray(obj.files)) lists.push(obj.files);
                        if (Array.isArray(obj.data)) lists.push(obj.data);
                        if (obj.data && Array.isArray(obj.data.list)) lists.push(obj.data.list);
                        if (obj.data && Array.isArray(obj.data.files)) lists.push(obj.data.files);
                        for (const arr of lists) {
                          for (const it of arr) {
                            if (!it || typeof it !== 'object') continue;
                            const n = String(it.name || it.fileName || it.filename || '').trim();
                            const oid = String(it.objectId || it.objectid || it.object_id || '').trim();
                            if (/^0\.(jpg|png|jpeg)$/i.test(n) && oid) return { ok: true, objectId: oid, name: n };
                          }
                        }
                        return null;
                      };
                      const syncJson = (method, url, body) => {
                        try {
                          const x = new XMLHttpRequest();
                          x.open(method, url, false);
                          x.withCredentials = true;
                          if (body) x.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded');
                          x.send(body || null);
                          if (x.status >= 200 && x.status < 300) return JSON.parse(x.responseText);
                        } catch (_) {}
                        return null;
                      };
                      const tj = syncJson('GET', '/api/token/uservalid');
                      const tk = tj && tj._token ? tj._token : '';
                      const mUid = document.cookie.match(/(?:^|;\s*)(?:_uid|UID)=([^;]+)/);
                      const uid = mUid ? mUid[1] : '';
                      if (tk && uid) {
                        for (const u of [
                          '/api/getMyDirAndFiles?puid=' + encodeURIComponent(uid) + '&page=1&size=100&fldid=&showCollect=1&_token=' + encodeURIComponent(tk),
                          '/opt/listres?puid=' + encodeURIComponent(uid) + '&shareid=0&parentId=&page=1&size=100&_token=' + encodeURIComponent(tk)
                        ]) {
                          const hit = pick(syncJson('GET', u));
                          if (hit) return hit;
                        }
                      }
                      if (window.enc && window._rootdir) {
                        const p = 'puid=0&shareid=0&parentId=' + encodeURIComponent(window._rootdir) + '&page=1&size=100&enc=' + encodeURIComponent(window.enc);
                        const hit = pick(syncJson('POST', '/opt/listres?' + p, p));
                        if (hit) return hit;
                      }
                      // Also check if page HTML/scripts or Vue root exposes objectId next to 0.jpg/0.png
                      try {
                        const rows = document.querySelectorAll('[objectid],[data-objectid],[data-id]');
                        for (const el of rows) {
                          const txt = (el.textContent || '').trim();
                          if (/\b0\.(jpg|png|jpeg)\b/i.test(txt)) {
                            const oid = el.getAttribute('objectid') || el.getAttribute('data-objectid') || el.getAttribute('data-id') || '';
                            if (oid.length >= 16) return { ok: true, objectId: oid, name: '0.jpg' };
                          }
                        }
                      } catch (_) {}
                      return { ok: false };
                    })()
                    """
                    res = bridge.eval_js(js_probe, timeout=12.0)
                    if isinstance(res, dict) and res.get("ok") and res.get("objectId"):
                        return str(res["objectId"]), f"已找到云盘图片 {res.get('name', '0.jpg')}"
            except Exception:
                pass

        if found_any_list:
            return None, "已连接超星云盘，但根目录未找到 0.jpg 或 0.png，请确认文件名完全一致。"
        return None, "未能访问超星云盘（请确认左侧已登录学习通，并点击「打开超星云盘」刷新后再试）。"

    def upload_image_to_pan(self, img_bytes: bytes, filename: str = "sign.jpg") -> str:
        """Upload local/camera image directly to Chaoxing Pan and return its objectId."""
        if not img_bytes:
            raise ValueError("图片数据为空")
        token = self._get_pan_token()
        if not token:
            raise RuntimeError("未获取到超星云盘上传 _token，请确认左侧学习通已登录。")

        boundary = f"----ChaoxingSignBoundary{uuid.uuid4().hex}"
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename or "sign.jpg")
        mime = mimetypes.guess_type(safe_name)[0] or "image/jpeg"

        parts: list[bytes] = []
        for field_name, field_val in (("puid", self._uid), ("_token", token)):
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{field_name}"\r\n\r\n'
                    f"{field_val}\r\n"
                ).encode("utf-8")
            )
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
                f"Content-Type: {mime}\r\n\r\n"
            ).encode("utf-8")
            + img_bytes
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)

        up_url = f"https://pan-yz.chaoxing.com/upload?_token={urllib.parse.quote(token)}"
        up_raw = self._request(
            up_url,
            method="POST",
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Referer": "https://pan-yz.chaoxing.com/",
                "Origin": "https://pan-yz.chaoxing.com",
            },
            timeout=25.0,
            desktop_ua=True,
        )
        try:
            up_data = json.loads(up_raw)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"图片上传响应异常: {up_raw[:150]}") from e

        oid = str(up_data.get("objectId") or "")
        if not oid:
            raise RuntimeError(f"图片上传未返回 objectId: {up_data}")
        return oid

    def sign_photo_with_object_id(
        self, active_id: str, course_id: str, class_id: str, object_id: str
    ) -> tuple[bool, str]:
        self.pre_sign(active_id, course_id, class_id)
        name_q = urllib.parse.quote(self.ensure_name())
        url = (
            f"{BASE}/pptSign/stuSignajax?activeId={active_id}&uid={self._uid}&clientip="
            f"&useragent=&latitude=-1&longitude=-1&appType=15&fid={self.fid}"
            f"&objectId={urllib.parse.quote(object_id)}&name={name_q}"
        )
        return self._interpret_sign_resp(self._request(url), mode="photo")

    def sign_photo_from_pan(
        self, active_id: str, course_id: str, class_id: str, bridge: Any = None
    ) -> tuple[bool, str]:
        oid, info = self.get_pan_object_id(bridge=bridge)
        if not oid:
            return False, info
        return self.sign_photo_with_object_id(active_id, course_id, class_id, oid)

    def sign_photo_from_bytes(
        self, active_id: str, course_id: str, class_id: str, img_bytes: bytes, filename: str = "sign.jpg"
    ) -> tuple[bool, str]:
        oid = self.upload_image_to_pan(img_bytes, filename)
        return self.sign_photo_with_object_id(active_id, course_id, class_id, oid)

    def sign_qrcode(
        self,
        active_id: str,
        course_id: str,
        class_id: str,
        enc_or_url: str,
        lat: str = "",
        lon: str = "",
        address: str = "",
        skip_pre_sign: bool = False,
    ) -> tuple[bool, str]:
        enc = extract_enc_from_text(enc_or_url)
        if not enc:
            return False, "未能从二维码中解析出有效的学习通 enc 参数"
        if not skip_pre_sign:
            self.pre_sign(active_id, course_id, class_id)
        name_q = urllib.parse.quote(self.ensure_name())
        if lat and lon:
            loc_obj = {
                "result": "1",
                "address": address or "教室",
                "latitude": float(lat),
                "longitude": float(lon),
                "altitude": 100.0,
            }
            loc_q = urllib.parse.quote(json.dumps(loc_obj, ensure_ascii=False))
            url = (
                f"{BASE}/pptSign/stuSignajax?enc={urllib.parse.quote(enc)}&name={name_q}"
                f"&activeId={active_id}&courseId={course_id}&uid={self._uid}&clientip=&location={loc_q}"
                f"&latitude={lat}&longitude={lon}&fid={self.fid}&appType=15&deviceCode="
            )
        else:
            url = (
                f"{BASE}/pptSign/stuSignajax?enc={urllib.parse.quote(enc)}&name={name_q}"
                f"&activeId={active_id}&courseId={course_id}&uid={self._uid}&clientip="
                f"&latitude=-1&longitude=-1&fid={self.fid}&appType=15&deviceCode="
            )
        return self._interpret_sign_resp(self._request(url), mode="qrcode")
