"""Android mobile Study Workspace V2 data scraper (pure Python stdlib).

Uses live multi-domain cookies from Android WebView's CookieManager so the single
persistent ChaoxingWebView can keep playing chapter videos undisturbed while the
native Compose UI browses Courses, Global Homeworks, Inbox, and Course Details.

Design guarantees:
- Zero modifications to ``core/`` or ``web/`` (100% safe for Windows desktop).
- Pure Python stdlib (urllib, http.cookiejar, html.parser, re, json, concurrent.futures).
- Multi-strategy resilient parsers for both Chaoxing mooc2-ans (体验新版) & mooc1-api.
"""

from __future__ import annotations

import concurrent.futures
import gzip
import html as html_lib
import http.client
import http.cookiejar
import json
import logging
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from html.parser import HTMLParser
from typing import Any

_study_log = logging.getLogger("StudyV2")


def _slog(msg: str, *args: Any, level: str = "info") -> None:
    """Write StudyV2 diagnostics to Python full runtime log & logcat (never pollutes in-app AI console)."""
    try:
        if level == "warning":
            _study_log.warning(msg, *args)
        elif level == "error":
            _study_log.error(msg, *args)
        else:
            _study_log.info(msg, *args)
    except Exception:
        pass

_DEFAULT_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
)
_DEFAULT_MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 15; Mobile; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/135.0.0.0 Mobile Safari/537.36"
)


def _get_desktop_ua() -> str:
    return (os.environ.get("XXTCRACKED_DESKTOP_UA") or "").strip() or _DEFAULT_DESKTOP_UA


def _get_mobile_ua() -> str:
    return (os.environ.get("XXTCRACKED_MOBILE_UA") or "").strip() or _DEFAULT_MOBILE_UA

# In-memory short-TTL caches (keyed by uid + courseId + classId) to avoid hammering Chaoxing
_TOKEN_CACHE_LOCK = threading.Lock()
_COURSE_TOKENS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_COURSE_PROGRESS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_TOKEN_CACHE_TTL_SEC = 900.0
_PROGRESS_CACHE_TTL_SEC = 900.0

# Global polite pacing & 9010 anti-spider circuit breaker
_REQUEST_PACE_LOCK = threading.Lock()
_LAST_HTML_REQUEST_TS = 0.0
_RATE_LIMIT_UNTIL_TS = 0.0

# Process-wide HTTPS/HTTP Keep-Alive connection pool (reused across per-course Chaquopy calls!)
_SSL_CONTEXT = ssl.create_default_context()
_CONN_POOL_LOCK = threading.Lock()
_CONN_POOL: dict[tuple[str, str, int], list[tuple[http.client.HTTPConnection, float]]] = {}
_CONN_POOL_MAX_PER_HOST = 4
_CONN_POOL_IDLE_TTL_SEC = 40.0


def _acquire_conn(scheme: str, host: str, port: int, timeout: float) -> tuple[http.client.HTTPConnection, bool]:
    """Pop an idle Keep-Alive connection or create a new one. Returns (conn, was_reused)."""
    key = (scheme, host, port)
    now = time.time()
    stale: list[http.client.HTTPConnection] = []
    reused_conn: http.client.HTTPConnection | None = None
    with _CONN_POOL_LOCK:
        bucket = _CONN_POOL.get(key)
        if bucket:
            while bucket:
                c, ts = bucket.pop()
                if (now - ts) <= _CONN_POOL_IDLE_TTL_SEC and getattr(c, "sock", None) is not None:
                    reused_conn = c
                    break
                stale.append(c)
    for sc in stale:
        try:
            sc.close()
        except Exception:
            pass
    if reused_conn is not None:
        try:
            reused_conn.timeout = timeout
            if reused_conn.sock is not None:
                reused_conn.sock.settimeout(timeout)
            return reused_conn, True
        except Exception:
            try:
                reused_conn.close()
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
    if getattr(conn, "sock", None) is None:
        return
    key = (scheme, host, port)
    now = time.time()
    evicted: http.client.HTTPConnection | None = None
    with _CONN_POOL_LOCK:
        bucket = _CONN_POOL.setdefault(key, [])
        if len(bucket) >= _CONN_POOL_MAX_PER_HOST:
            evicted = bucket.pop(0)[0]
        bucket.append((conn, now))
    if evicted is not None:
        try:
            evicted.close()
        except Exception:
            pass


def _discard_conn(conn: http.client.HTTPConnection | None) -> None:
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        pass


def _decompress_body(raw: bytes, content_encoding: str) -> tuple[bytes, str]:
    """Transparently decompress gzip/deflate HTTP responses. Returns (body_bytes, encoding_tag)."""
    if not raw:
        return raw, ""
    ce = (content_encoding or "").lower()
    if "gzip" in ce or raw[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(raw), "gzip"
        except Exception:
            return raw, ""
    if "deflate" in ce:
        try:
            return zlib.decompress(raw), "deflate"
        except Exception:
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS), "deflate"
            except Exception:
                return raw, ""
    return raw, ""


def _is_transient_conn_error(exc: BaseException) -> bool:
    if isinstance(
        exc,
        (
            http.client.RemoteDisconnected,
            http.client.BadStatusLine,
            http.client.IncompleteRead,
            ConnectionResetError,
            ConnectionAbortedError,
            BrokenPipeError,
            ssl.SSLEOFError,
        ),
    ):
        return True
    msg = str(exc).lower()
    return any(
        k in msg
        for k in (
            "unexpected_eof_while_reading",
            "eof occurred in violation of protocol",
            "remote end closed connection",
            "connection reset by peer",
            "broken pipe",
        )
    )


class _HeaderAdapter:
    """Minimal adapter so http.cookiejar.CookieJar.extract_cookies() works with http.client.HTTPResponse."""

    def __init__(self, headers: Any) -> None:
        self._headers = headers

    def info(self) -> Any:
        return self._headers


def _is_rate_limited_now() -> bool:
    return time.time() < _RATE_LIMIT_UNTIL_TS


def _mark_rate_limited(cooldown_sec: float = 90.0) -> None:
    global _RATE_LIMIT_UNTIL_TS
    _RATE_LIMIT_UNTIL_TS = max(_RATE_LIMIT_UNTIL_TS, time.time() + cooldown_sec)
    _slog("Triggered Chaoxing 9010/captcha protection; pausing background fetches for %ds", int(cooldown_sec), level="warning")


def clear_rate_limit_cooldown() -> None:
    global _RATE_LIMIT_UNTIL_TS
    _RATE_LIMIT_UNTIL_TS = 0.0


def _looks_like_captcha_or_9010(body: str, final_url: str = "") -> bool:
    if not body:
        return False
    low_u = (final_url or "").lower()
    if "antispider" in low_u or "verify" in low_u and "chaoxing" in low_u:
        return True
    head = body[:4000]
    return any(
        marker in head
        for marker in (
            "【9010】",
            "操作异常，请输入图片中的验证码",
            "请输入图片中的验证码",
            "访问过于频繁",
            "antispider",
        )
    )


def _polite_pace(min_interval_sec: float = 0.45) -> None:
    """Serialize heavy HTML fetches with gentle human-like pacing so Chaoxing won't trigger 9010."""
    global _LAST_HTML_REQUEST_TS
    with _REQUEST_PACE_LOCK:
        now = time.time()
        wait = (_LAST_HTML_REQUEST_TS + min_interval_sec) - now
        if wait > 0:
            time.sleep(wait)
        _LAST_HTML_REQUEST_TS = time.time()


def _extract_hidden_input(html_body: str, field_names: tuple[str, ...]) -> str:
    """Extract value from <input ...> regardless of attribute order, plus JS var/query fallbacks."""
    # 1. Attribute-order-independent <input> tag scan
    for m in re.finditer(r"<input\b[^>]*>", html_body, re.I):
        tag = m.group(0)
        for fname in field_names:
            if re.search(rf'(?:id|name)\s*=\s*["\']{re.escape(fname)}["\']', tag, re.I):
                mv = re.search(r'value\s*=\s*["\']([^"\']+)["\']', tag, re.I)
                if mv and mv.group(1).strip():
                    return html_lib.unescape(mv.group(1)).strip()
    # 2. JS assignment / object literal
    for fname in field_names:
        mjs = re.search(
            rf'(?:var|let|const|["\'])?\b{re.escape(fname)}["\']?\s*[:=]\s*["\']([0-9a-zA-Z_-]{{16,96}})["\']',
            html_body,
        )
        if mjs and mjs.group(1).strip():
            return html_lib.unescape(mjs.group(1)).strip()
    # 3. Query param inside embedded links/scripts
    for fname in field_names:
        mq = re.search(rf'[?&]{re.escape(fname)}=([0-9a-zA-Z_-]{{16,96}})', html_body)
        if mq and mq.group(1).strip():
            return html_lib.unescape(mq.group(1)).strip()
    return ""


def _resolve_to_old_url(
    html_body: str,
    course_id: str,
    chap_id: str,
    class_id: str,
    cpi: str,
    study_enc: str,
    openc: str,
) -> str:
    """Build an authentic Chaoxing studentstudy URL with valid enc & openc tokens."""
    # Prefer exact studentstudy query params if present in toOld() script block
    extra_enc = study_enc
    extra_openc = openc
    m_toold = re.search(r"function\s+toOld\s*\([^)]*\)\s*\{(.*?)\n\s*\}", html_body, re.S)
    toold_body = m_toold.group(1) if m_toold else ""
    if toold_body:
        if not extra_enc:
            m_e = re.search(r'enc\s*=\s*["\']?([0-9a-fA-F]{16,64})', toold_body)
            if m_e:
                extra_enc = m_e.group(1)
        if not extra_openc:
            m_o = re.search(r'openc\s*=\s*["\']?([0-9a-fA-F]{16,64})', toold_body)
            if m_o:
                extra_openc = m_o.group(1)

    params = [
        f"chapterId={urllib.parse.quote(chap_id)}",
        f"courseId={urllib.parse.quote(course_id)}",
        f"clazzid={urllib.parse.quote(class_id)}",
        f"cpi={urllib.parse.quote(cpi)}",
    ]
    if extra_enc:
        params.append(f"enc={urllib.parse.quote(extra_enc)}")
    params.append("mooc2=1")
    if extra_openc:
        params.append(f"openc={urllib.parse.quote(extra_openc)}")
    return "https://mooc1.chaoxing.com/mycourse/studentstudy?" + "&".join(params)


def _clean_text(s: str | None) -> str:
    if not s:
        return ""
    txt = html_lib.unescape(str(s))
    txt = re.sub(r"<script\b[^>]*>.*?</script>", " ", txt, flags=re.S | re.I)
    txt = re.sub(r"<style\b[^>]*>.*?</style>", " ", txt, flags=re.S | re.I)
    txt = re.sub(r"<script\b[^>]*>.*$", " ", txt, flags=re.S | re.I)
    txt = re.sub(r"<style\b[^>]*>.*$", " ", txt, flags=re.S | re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    return txt.strip()


def _abs_url(base: str, href: str | None) -> str:
    h = (href or "").strip()
    if not h or h.startswith("javascript:") or h.startswith("#"):
        return ""
    if h.startswith("//"):
        return "https:" + h
    return urllib.parse.urljoin(base, html_lib.unescape(h))


def _https_url(url: str | None) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("http://"):
        return "https://" + u[len("http://"):]
    return u


def _parse_remaining_seconds(text: str) -> int:
    """Parse Chinese/numeric remaining time text into seconds for urgency sorting.

    Returns a large sentinel (10**12) when no countdown/deadline is present.
    """
    t = (text or "").strip()
    if not t:
        return 10**12

    # Pattern 1: "剩余 X 天 Y 小时 Z 分" / "还有 X 小时 Y 分钟"
    if any(k in t for k in ("剩余", "还有", "距截止", "仅剩")):
        days = hours = mins = secs = 0
        matched = False
        m_d = re.search(r"(\d+)\s*天", t)
        if m_d:
            days = int(m_d.group(1))
            matched = True
        m_h = re.search(r"(\d+)\s*(?:小时|时)", t)
        if m_h:
            hours = int(m_h.group(1))
            matched = True
        m_m = re.search(r"(\d+)\s*(?:分钟|分)", t)
        if m_m:
            mins = int(m_m.group(1))
            matched = True
        m_s = re.search(r"(\d+)\s*秒", t)
        if m_s:
            secs = int(m_s.group(1))
            matched = True
        if matched:
            return days * 86400 + hours * 3600 + mins * 60 + secs

    # Pattern 2: Explicit deadline timestamp "2026-11-30 23:59" or "11-30 23:59"
    m_full = re.search(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?", t)
    if m_full:
        try:
            yr, mo, dy = int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))
            hr = int(m_full.group(4) or 23)
            mn = int(m_full.group(5) or 59)
            ts = time.mktime((yr, mo, dy, hr, mn, 0, 0, 0, -1))
            diff = int(ts - time.time())
            return max(0, diff)
        except Exception:
            pass

    m_short = re.search(r"(\d{1,2})[-/月](\d{1,2})日?(?:\s+(\d{1,2}):(\d{2}))?", t)
    if m_short:
        try:
            now_tm = time.localtime()
            mo, dy = int(m_short.group(1)), int(m_short.group(2))
            hr = int(m_short.group(3) or 23)
            mn = int(m_short.group(4) or 59)
            yr = now_tm.tm_year
            ts = time.mktime((yr, mo, dy, hr, mn, 0, 0, 0, -1))
            diff = int(ts - time.time())
            if diff < -86400 * 180:
                ts = time.mktime((yr + 1, mo, dy, hr, mn, 0, 0, 0, -1))
                diff = int(ts - time.time())
            return max(0, diff)
        except Exception:
            pass

    return 10**12


def _classify_homework_status(status_text: str, full_text: str = "") -> tuple[int, str]:
    """Classify homework into the 4 user-specified priority groups:

    0 = 未完成 (todo / unsubmitted / in-progress)
    1 = 打回 (returned / redo)
    2 = 待批阅 (submitted, waiting for grading)
    3 = 已完成 (completed / graded / expired)
    """
    st = (status_text or "").strip()
    ft = (full_text or "").strip()
    combined = f"{st} {ft}"

    # 1. 打回 (explicit returned / redo status)
    if any(k in st for k in ("打回", "退回", "重做", "重新提交", "待重做")):
        return 1, st or "已打回"
    if any(k in combined for k in ("被打回", "已打回", "打回重做")):
        return 1, st or "已打回"

    # 2. 待批阅
    if any(k in st for k in ("待批阅", "待评阅", "等待批阅", "批阅中", "已提交")):
        return 2, st or "待批阅"

    # 0. 未完成
    if any(k in st for k in ("未交", "未提交", "待做", "待完成", "未完成", "去完成", "继续作答", "进行中", "暂存")):
        return 0, st or "未完成"

    # 3. 已完成 / 已过期 / 分数
    if any(k in st for k in ("已完成", "已批阅", "已评阅", "已过期", "已截止", "已结束", "已互评")):
        return 3, st or "已完成"
    if re.search(r"\d+(?:\.\d+)?\s*分", st):
        return 3, st

    # Fallback check on full text
    if any(k in combined for k in ("待批阅", "待评阅")):
        return 2, st or "待批阅"
    if any(k in combined for k in ("未交", "未提交", "待完成", "剩余")):
        return 0, st or "未完成"
    if any(k in combined for k in ("已完成", "已过期", "已截止", "已结束")):
        return 3, st or "已完成"

    return 0, st or "未完成"


def _sort_homeworks(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort homeworks strictly by:
    0: 未完成 (shortest remaining time first)
    1: 打回 (shortest remaining time first)
    2: 待批阅
    3: 已完成
    """
    return sorted(
        items,
        key=lambda x: (
            int(x.get("statusGroup", 3)),
            int(x.get("remainingSeconds", 10**12)),
            str(x.get("title") or ""),
        ),
    )


class ChaoxingStudyClient:
    """Cookie-authenticated HTTP client for Chaoxing Study V2 native screens."""

    def __init__(self, cookies: list[dict[str, Any]]) -> None:
        self._jar = http.cookiejar.CookieJar()
        self._cookie_map: dict[str, str] = {}
        for c in cookies or []:
            name = str(c.get("name") or "").strip()
            value = str(c.get("value") or "").strip()
            if not name:
                continue
            self._cookie_map[name] = value
            raw_domain = str(c.get("domain") or ".chaoxing.com").strip()
            # Ensure core session cookies propagate across all *.chaoxing.com subdomains
            domains = {raw_domain}
            if raw_domain.endswith("chaoxing.com"):
                domains.add(".chaoxing.com")
            for dom in domains:
                ck = http.cookiejar.Cookie(
                    version=0,
                    name=name,
                    value=value,
                    port=None,
                    port_specified=False,
                    domain=dom,
                    domain_specified=True,
                    domain_initial_dot=dom.startswith("."),
                    path=str(c.get("path") or "/"),
                    path_specified=True,
                    secure=bool(c.get("secure", False)),
                    expires=None,
                    discard=True,
                    comment=None,
                    comment_url=None,
                    rest={},
                    rfc2109=False,
                )
                self._jar.set_cookie(ck)

        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._jar))
        self.uid = self._cookie_map.get("_uid") or self._cookie_map.get("UID") or ""

    def is_logged_in(self) -> bool:
        return bool(self.uid and (self._cookie_map.get("vc3") or self._cookie_map.get("uf") or self._cookie_map.get("_d")))

    def _send_via_keepalive(
        self,
        url: str,
        *,
        method: str,
        body_bytes: bytes | None,
        base_headers: dict[str, str],
        timeout: float,
    ) -> tuple[str, int, Any, bytes]:
        """Execute HTTP/HTTPS request using pooled Keep-Alive connections with redirects & EOF retry."""
        cur_url = url
        cur_method = method.upper()
        cur_body = body_bytes
        cur_headers = dict(base_headers)

        for _hop in range(8):
            parsed = urllib.parse.urlsplit(cur_url)
            scheme = (parsed.scheme or "https").lower()
            host = parsed.hostname or ""
            if not host:
                raise ValueError(f"Invalid URL: {cur_url}")
            port = parsed.port or (443 if scheme == "https" else 80)
            path_q = parsed.path or "/"
            if parsed.query:
                path_q = f"{path_q}?{parsed.query}"

            # Build a urllib.request.Request solely for accurate CookieJar domain/path matching
            cookie_req = urllib.request.Request(cur_url, method=cur_method)
            self._jar.add_cookie_header(cookie_req)
            send_headers = dict(cur_headers)
            send_headers["Connection"] = "keep-alive"
            cookie_val = cookie_req.get_header("Cookie")
            if cookie_val:
                send_headers["Cookie"] = cookie_val
            else:
                send_headers.pop("Cookie", None)
            if cur_body is not None:
                send_headers["Content-Length"] = str(len(cur_body))
            else:
                send_headers.pop("Content-Length", None)

            max_attempts = 2
            last_exc: Exception | None = None
            status = 0
            resp_headers: Any = None
            raw = b""

            for attempt in range(max_attempts):
                conn, was_reused = _acquire_conn(scheme, host, port, timeout)
                try:
                    conn.request(cur_method, path_q, body=cur_body, headers=send_headers)
                    resp = conn.getresponse()
                    status = int(resp.status)
                    resp_headers = resp.headers
                    raw = resp.read()
                    conn_hdr = (resp_headers.get("Connection") or "").lower()
                    if resp.will_close or "close" in conn_hdr:
                        _discard_conn(conn)
                    else:
                        _release_conn(scheme, host, port, conn)
                    last_exc = None
                    break
                except Exception as exc:
                    _discard_conn(conn)
                    last_exc = exc
                    can_retry = (
                        attempt + 1 < max_attempts
                        and _is_transient_conn_error(exc)
                        and (was_reused or cur_method == "GET")
                    )
                    if can_retry:
                        if not was_reused:
                            time.sleep(0.20)
                        continue
                    raise

            if last_exc is not None:
                raise last_exc

            # Persist any Set-Cookie headers across redirect hops
            try:
                self._jar.extract_cookies(_HeaderAdapter(resp_headers), cookie_req)
            except Exception:
                pass

            if status in (301, 302, 303, 307, 308):
                loc = (resp_headers.get("Location") or "").strip()
                if loc:
                    next_url = urllib.parse.urljoin(cur_url, loc)
                    if status in (301, 302, 303) and cur_method != "GET":
                        cur_method = "GET"
                        cur_body = None
                        cur_headers.pop("Content-Type", None)
                        cur_headers.pop("Content-Length", None)
                    cur_url = next_url
                    continue

            return cur_url, status, resp_headers, raw

        raise RuntimeError(f"请求重定向次数过多: {url[:140]}")

    def _request(
        self,
        url: str,
        *,
        method: str = "GET",
        data: bytes | dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        mobile: bool = False,
        timeout: float = 12.0,
    ) -> tuple[str, str]:
        """Return (final_url, decoded_body) with gzip/deflate, Keep-Alive pooling, and transient EOF retry."""
        req_headers = {
            "User-Agent": _get_mobile_ua() if mobile else _get_desktop_ua(),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate",
            "Referer": "https://i.chaoxing.com/",
        }
        if headers:
            req_headers.update(headers)
        body_bytes: bytes | None = None
        if isinstance(data, dict):
            body_bytes = urllib.parse.urlencode(data).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
        elif isinstance(data, bytes):
            body_bytes = data

        # Use urllib opener only when an explicit HTTP(S) proxy is configured; otherwise use fast Keep-Alive pool
        proxies = urllib.request.getproxies()
        scheme = (urllib.parse.urlsplit(url).scheme or "https").lower()
        use_keepalive = scheme in ("http", "https") and not (proxies.get(scheme) or proxies.get("all"))

        t0 = time.time()
        try:
            if use_keepalive:
                final_url, status, resp_headers, wire_raw = self._send_via_keepalive(
                    url,
                    method=method,
                    body_bytes=body_bytes,
                    base_headers=req_headers,
                    timeout=timeout,
                )
                plain_raw, enc_tag = _decompress_body(wire_raw, resp_headers.get("Content-Encoding", ""))
                decoded = plain_raw.decode("utf-8", errors="replace")
                if status >= 400:
                    _slog("HTTP %s %s -> ERROR %d (%s)", method, url[:140], status, decoded[:120], level="warning")
                    raise RuntimeError(f"学习通接口 HTTP {status}: {decoded[:160]}")
            else:
                req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=method)
                last_err: Exception | None = None
                final_url = url
                wire_raw = b""
                ce_hdr = ""
                for attempt in range(2 if method.upper() == "GET" else 1):
                    try:
                        with self._opener.open(req, timeout=timeout) as resp:
                            final_url = resp.geturl() or url
                            wire_raw = resp.read()
                            ce_hdr = resp.headers.get("Content-Encoding", "") if resp.headers else ""
                        last_err = None
                        break
                    except urllib.error.HTTPError:
                        raise
                    except Exception as exc:
                        last_err = exc
                        if attempt == 0 and method.upper() == "GET" and _is_transient_conn_error(exc):
                            time.sleep(0.20)
                            continue
                        raise
                if last_err is not None:
                    raise last_err
                plain_raw, enc_tag = _decompress_body(wire_raw, ce_hdr)
                decoded = plain_raw.decode("utf-8", errors="replace")

            dt_ms = int((time.time() - t0) * 1000)
            is_9010 = _looks_like_captcha_or_9010(decoded, final_url)
            if is_9010:
                _mark_rate_limited(90.0)
            size_info = (
                f"{len(wire_raw)}->{len(plain_raw)} bytes, {enc_tag}"
                if enc_tag and len(wire_raw) != len(plain_raw)
                else f"{len(plain_raw)} bytes"
            )
            _slog(
                "HTTP %s %s -> %s (%s, %dms%s)",
                method,
                url[:140],
                final_url[:140] if final_url != url else "same",
                size_info,
                dt_ms,
                ", CAPTCHA/9010!" if is_9010 else "",
                level="warning" if is_9010 else "info",
            )
            return final_url, decoded
        except urllib.error.HTTPError as e:
            body = ""
            try:
                if e.fp:
                    err_raw = e.fp.read()
                    err_ce = e.headers.get("Content-Encoding", "") if e.headers else ""
                    err_plain, _ = _decompress_body(err_raw, err_ce)
                    body = err_plain.decode("utf-8", errors="replace")
            except Exception:
                pass
            _slog("HTTP %s %s -> ERROR %d (%s)", method, url[:140], e.code, body[:120], level="warning")
            raise RuntimeError(f"学习通接口 HTTP {e.code}: {body[:160]}") from e
        except RuntimeError:
            raise
        except Exception as e:
            _slog("HTTP %s %s -> EXCEPTION %s", method, url[:140], e, level="warning")
            raise

    # =========================================================================
    # 1. Courses (我学的课 + 未结束的课 + 封面 + 老师 + 体验新版任务点进度)
    # =========================================================================

    def _fetch_courses_from_mooc2(self) -> list[dict[str, Any]]:
        """Fetch student courses via mooc2-ans courselistdata (courseType=1 = 我学的课)."""
        url = "https://mooc2-ans.chaoxing.com/mooc2-ans/visit/courselistdata"
        _, body = self._request(
            url,
            method="POST",
            data={
                "courseType": "1",
                "courseFolderId": "0",
                "query": "",
                "pageHeader": "0",
                "single": "0",
                "superstarClass": "0",
            },
            headers={
                "Referer": "https://mooc2-ans.chaoxing.com/mooc2-ans/visit/interaction",
                "X-Requested-With": "XMLHttpRequest",
            },
            timeout=14.0,
        )
        if "passport2.chaoxing.com" in body and "fanyalogin" in body:
            return []

        courses: list[dict[str, Any]] = []
        # Split on course <li> cards
        li_blocks = re.findall(r"<li\b[^>]*class=[\"'][^\"']*\bcourse\b[^\"']*[\"'][^>]*>.*?</li>", body, re.S | re.I)
        for blk in li_blocks:
            # Filter out ended / closed courses
            if re.search(r"已结束|已结课|课程已结束|not-open-tip", blk):
                continue

            m_cid = re.search(r'courseId=["\']?(\d+)', blk, re.I) or re.search(r"courseid=(\d+)", blk, re.I)
            m_clid = re.search(r'clazzId=["\']?(\d+)', blk, re.I) or re.search(r"clazzid=(\d+)", blk, re.I)
            m_cpi = re.search(r"cpi=(\d+)", blk, re.I)
            if not m_cid or not m_clid:
                continue
            course_id = m_cid.group(1)
            class_id = m_clid.group(1)
            cpi = m_cpi.group(1) if m_cpi else ""

            m_href = re.search(r'href=["\']([^"\']*(?:stucoursemiddle|studentcourse|mycourse/stu)[^"\']*)["\']', blk, re.I)
            course_url = _abs_url("https://mooc2-ans.chaoxing.com/", m_href.group(1)) if m_href else ""

            m_img = re.search(r"<img\b[^>]*src=[\"']([^\"']+)[\"']", blk, re.I)
            cover_url = _https_url(_abs_url("https://mooc2-ans.chaoxing.com/", m_img.group(1))) if m_img else ""

            # Course title
            m_name = (
                re.search(r'class=["\'][^"\']*course-name[^"\']*["\'][^>]*title=["\']([^"\']+)["\']', blk, re.I)
                or re.search(r'class=["\'][^"\']*course-name[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
                or re.search(r'class=["\']color1["\'][^>]*title=["\']([^"\']+)["\']', blk, re.I)
            )
            name = _clean_text(m_name.group(1)) if m_name else ""
            if not name:
                continue

            # Teacher & school (line2 paragraphs inside course-info)
            line2_matches = re.findall(r'<p\b[^>]*class=["\'][^"\']*line2[^"\']*["\'][^>]*>(.*?)</p>', blk, re.S | re.I)
            teacher = ""
            school = ""
            class_name = ""
            for p_raw in line2_matches:
                p_txt = _clean_text(p_raw)
                if not p_txt:
                    continue
                if any(k in p_txt for k in ("开课时间", "课程已", "状态")):
                    continue
                if not school and any(k in p_txt for k in ("大学", "学院", "学校", "中学", "中心")):
                    school = p_txt
                elif not teacher:
                    teacher = p_txt
                elif not class_name:
                    class_name = p_txt

            # Sometimes teacher is in <p class="line2" title="..."> without school
            if not teacher and school:
                teacher = ""
            m_teacher_title = re.search(r'<p\b[^>]*class=["\'][^"\']*line2[^"\']*["\'][^>]*title=["\']([^"\']+)["\']', blk, re.I)
            if not teacher and m_teacher_title:
                teacher = _clean_text(m_teacher_title.group(1))

            courses.append(
                {
                    "courseId": course_id,
                    "classId": class_id,
                    "cpi": cpi,
                    "name": name,
                    "teacher": teacher,
                    "school": school,
                    "className": class_name,
                    "coverUrl": cover_url,
                    "courseUrl": course_url,
                }
            )
        return courses

    def _fetch_courses_from_backclazz(self) -> list[dict[str, Any]]:
        """Fetch student courses via mooc1-api backclazzdata JSON (clean metadata & state)."""
        url = "https://mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1&mcode="
        _, raw = self._request(url, mobile=True, timeout=14.0)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []

        if data.get("result") == 0 and not data.get("channelList"):
            return []

        courses: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for ch in data.get("channelList") or []:
            cata = str(ch.get("cataName") or "")
            if cata and cata != "课程":
                continue
            content = ch.get("content") or {}
            # roletype: 1=teacher, 3=student (keep student courses only)
            roletype = content.get("roletype")
            if roletype is not None and str(roletype) not in ("3", "0", ""):
                continue
            # state: 0=active, 1=ended/archived
            state = content.get("state")
            if state is not None and str(state) != "0":
                continue
            if str(content.get("isdelete") or "0") == "1":
                continue

            cid = str(content.get("id") or "")
            if not cid:
                continue
            cpi = str(ch.get("cpi") or content.get("cpi") or "")
            class_name = _clean_text(content.get("name"))
            course_obj = content.get("course") or {}
            for c in course_obj.get("data") or []:
                course_id = str(c.get("id") or "")
                if not course_id:
                    continue
                if str(c.get("isstart") or "1") == "0" and str(c.get("state") or "0") == "1":
                    continue
                key = (course_id, cid)
                if key in seen:
                    continue
                seen.add(key)
                name = _clean_text(c.get("name")) or "未命名课程"
                teacher = _clean_text(c.get("teacherfactor"))
                school = _clean_text(c.get("schools"))
                cover_url = _https_url(c.get("imageurl"))
                course_url = (
                    f"https://mooc1.chaoxing.com/visit/stucoursemiddle"
                    f"?courseid={course_id}&clazzid={cid}&cpi={cpi}&ismooc2=1&v=2"
                )
                courses.append(
                    {
                        "courseId": course_id,
                        "classId": cid,
                        "cpi": cpi,
                        "name": name,
                        "teacher": teacher,
                        "school": school,
                        "className": class_name,
                        "coverUrl": cover_url,
                        "courseUrl": course_url,
                    }
                )
        return courses

    def fetch_courses(self) -> dict[str, Any]:
        """Return active student courses (我学的课 + 未结束的课) merging mooc2 & backclazzdata."""
        if not self.is_logged_in():
            return {"ok": False, "loggedIn": False, "error": "尚未登录学习通账号", "courses": []}

        mooc2_list: list[dict[str, Any]] = []
        back_list: list[dict[str, Any]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(self._safe_call, self._fetch_courses_from_mooc2, [])
            f2 = pool.submit(self._safe_call, self._fetch_courses_from_backclazz, [])
            mooc2_list = f1.result()
            back_list = f2.result()

        back_by_key = {(c["courseId"], c["classId"]): c for c in back_list}
        merged: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()

        # Prefer mooc2 order (matches 体验新版 "我学的课"), enrich missing teacher/cover/cpi from backclazzdata
        for c in mooc2_list:
            key = (c["courseId"], c["classId"])
            if key in seen:
                continue
            seen.add(key)
            b = back_by_key.get(key)
            merged.append(
                {
                    "courseId": c["courseId"],
                    "classId": c["classId"],
                    "cpi": c.get("cpi") or (b.get("cpi") if b else "") or "",
                    "name": c.get("name") or (b.get("name") if b else "未命名课程"),
                    "teacher": (b.get("teacher") if b and b.get("teacher") else "") or c.get("teacher") or "",
                    "school": (b.get("school") if b and b.get("school") else "") or c.get("school") or "",
                    "className": (b.get("className") if b and b.get("className") else "") or c.get("className") or "",
                    "coverUrl": c.get("coverUrl") or (b.get("coverUrl") if b else "") or "",
                    "courseUrl": c.get("courseUrl") or (b.get("courseUrl") if b else "") or "",
                    "completedTasks": 0,
                    "unfinishedTasks": 0,
                    "totalTasks": 0,
                    "progressLoaded": False,
                    "firstUnfinishedChapterUrl": "",
                }
            )

        # If mooc2 returned empty (e.g. school custom portal), fall back to backclazzdata
        if not merged:
            for b in back_list:
                key = (b["courseId"], b["classId"])
                if key in seen:
                    continue
                seen.add(key)
                merged.append(
                    {
                        **b,
                        "completedTasks": 0,
                        "unfinishedTasks": 0,
                        "totalTasks": 0,
                        "progressLoaded": False,
                        "firstUnfinishedChapterUrl": "",
                    }
                )

        return {"ok": True, "loggedIn": True, "courses": merged}

    def _resolve_course_tokens(
        self,
        course_id: str,
        class_id: str,
        cpi: str,
        course_url: str = "",
    ) -> dict[str, Any]:
        """Follow stucoursemiddle / mycourse/stu to get server-signed enc/oldenc/openc/workEnc/examEnc & tab URLs."""
        # Key cache by uid as well so switching Chaoxing accounts never reuses stale enc tokens!
        cache_key = f"{self.uid}_{course_id}_{class_id}_{cpi}"
        now = time.time()
        with _TOKEN_CACHE_LOCK:
            cached = _COURSE_TOKENS_CACHE.get(cache_key)
            if cached and (now - cached[0]) < _TOKEN_CACHE_TTL_SEC:
                return dict(cached[1])

        if _is_rate_limited_now():
            return {
                "finalUrl": "",
                "cpi": cpi,
                "oldenc": "",
                "enc": "",
                "openc": "",
                "workEnc": "",
                "examEnc": "",
                "navUrls": {},
                "rateLimited": True,
            }

        target = course_url.strip() if course_url else (
            f"https://mooc1.chaoxing.com/visit/stucoursemiddle"
            f"?courseid={course_id}&clazzid={class_id}&cpi={cpi}&ismooc2=1&v=2"
        )
        final_url, body = self._request(target, timeout=14.0)
        if _looks_like_captcha_or_9010(body, final_url):
            return {
                "finalUrl": final_url,
                "cpi": cpi,
                "oldenc": "",
                "enc": "",
                "openc": "",
                "workEnc": "",
                "examEnc": "",
                "navUrls": {},
                "rateLimited": True,
            }

        parsed_q = urllib.parse.parse_qs(urllib.parse.urlparse(final_url).query)
        oldenc = _extract_hidden_input(body, ("oldenc", "oldEnc"))
        enc = (
            (parsed_q.get("enc") or [""])[0]
            or _extract_hidden_input(body, ("enc", "courseEnc", "clazzEnc"))
            or oldenc
        )
        openc = (
            (parsed_q.get("openc") or [""])[0]
            or _extract_hidden_input(body, ("openc",))
        )
        work_enc = _extract_hidden_input(body, ("workEnc", "workenc"))
        exam_enc = _extract_hidden_input(body, ("examEnc", "examenc"))
        cpi_resolved = (
            cpi
            or (parsed_q.get("cpi") or [""])[0]
            or _extract_hidden_input(body, ("cpi",))
        )

        # Extract mooc2 nav tab URLs from data-url / href attributes
        nav_urls: dict[str, str] = {}
        for m in re.finditer(
            r'<(?:a|li)\b[^>]*(?:data-url|href)=["\']([^"\']+)["\'][^>]*>(.*?)</(?:a|li)>',
            body,
            re.S | re.I,
        ):
            raw_u = _abs_url(final_url, m.group(1))
            label = _clean_text(m.group(2))
            if not raw_u or not label:
                continue
            for key, kw in (
                ("chapter", "章节"),
                ("work", "作业"),
                ("exam", "考试"),
                ("task", "任务"),
                ("notice", "通知"),
                ("statistics", "统计"),
            ):
                if kw in label and key not in nav_urls:
                    nav_urls[key] = raw_u

        # Also check explicit data-url="...work/list..." / "...exam-list..." / "...studentcourse..."
        for m in re.finditer(r'data-url=["\']([^"\']+)["\']', body, re.I):
            u = _abs_url(final_url, m.group(1))
            low = u.lower()
            if "studentcourse" in low and "chapter" not in nav_urls:
                nav_urls["chapter"] = u
            elif "/work/" in low and "work" not in nav_urls:
                nav_urls["work"] = u
            elif "/exam" in low and "exam" not in nav_urls:
                nav_urls["exam"] = u
            elif "notice" in low and "notice" not in nav_urls:
                nav_urls["notice"] = u

        # Chaoxing mycourse/stu puts bare base paths in data-url (e.g. https://mooc1.chaoxing.com/mooc2/work/list)
        # and appends courseId/classId/cpi/ut/enc/stuenc/t via contentLoader.js.
        # Build complete signed URLs here so both HTTP scraping and WebView opening succeed!
        ts_ms = str(int(time.time() * 1000))

        def _append_params(base_url: str, extra: dict[str, str]) -> str:
            if not base_url:
                return ""
            p = urllib.parse.urlparse(base_url)
            q = urllib.parse.parse_qs(p.query, keep_blank_values=True)
            existing_lower = {k.lower() for k in q.keys()}
            pairs = list(urllib.parse.parse_qsl(p.query, keep_blank_values=True))
            for k, v in extra.items():
                if v and k.lower() not in existing_lower:
                    pairs.append((k, v))
                    existing_lower.add(k.lower())
            return urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(pairs)))

        if "work" in nav_urls:
            nav_urls["work"] = _append_params(
                nav_urls["work"],
                {
                    "courseId": course_id,
                    "classId": class_id,
                    "cpi": cpi_resolved,
                    "ut": "s",
                    "enc": work_enc or enc,
                    "t": ts_ms,
                    "stuenc": enc,
                },
            )
        if "exam" in nav_urls:
            nav_urls["exam"] = _append_params(
                nav_urls["exam"],
                {
                    "courseId": course_id,
                    "classId": class_id,
                    "cpi": cpi_resolved,
                    "ut": "s",
                    "enc": exam_enc or enc,
                    "openc": openc,
                    "t": ts_ms,
                    "stuenc": enc,
                },
            )
        if "chapter" in nav_urls:
            nav_urls["chapter"] = _append_params(
                nav_urls["chapter"],
                {
                    "courseid": course_id,
                    "clazzid": class_id,
                    "cpi": cpi_resolved,
                    "ut": "s",
                    "enc": enc,
                    "t": ts_ms,
                },
            )
        for extra_key in ("notice", "statistics"):
            if extra_key in nav_urls:
                nav_urls[extra_key] = _append_params(
                    nav_urls[extra_key],
                    {
                        "courseid": course_id,
                        "clazzid": class_id,
                        "cpi": cpi_resolved,
                        "ut": "s",
                        "enc": enc,
                        "openc": openc,
                        "mooc2": "1",
                        "t": ts_ms,
                    },
                )

        _slog(
            "resolve_tokens course=%s enc=%d oldenc=%d workEnc=%d examEnc=%d openc=%d navKeys=%s",
            course_id,
            len(enc),
            len(oldenc),
            len(work_enc),
            len(exam_enc),
            len(openc),
            ",".join(sorted(nav_urls.keys())),
        )

        info = {
            "finalUrl": final_url,
            "cpi": cpi_resolved,
            "oldenc": oldenc,
            "enc": enc,
            "openc": openc,
            "workEnc": work_enc,
            "examEnc": exam_enc,
            "navUrls": nav_urls,
        }
        with _TOKEN_CACHE_LOCK:
            _COURSE_TOKENS_CACHE[cache_key] = (now, dict(info))
        return info

    def _parse_mooc2_chapters_html(
        self,
        body: str,
        course_id: str,
        class_id: str,
        cpi: str,
        study_enc: str = "",
        openc: str = "",
    ) -> dict[str, Any]:
        """Parse mooc2-ans/mycourse/studentcourse HTML for task-point counts & full chapter tree."""
        chapters: list[dict[str, Any]] = []
        completed_tasks = 0
        unfinished_tasks = 0
        total_tasks = 0

        # Extract authentic oldenc/enc/openc directly from studentcourse HTML (highest priority!)
        page_oldenc = _extract_hidden_input(body, ("oldenc", "oldEnc"))
        page_enc = _extract_hidden_input(body, ("enc",))
        page_openc = _extract_hidden_input(body, ("openc",))
        effective_enc = page_oldenc or page_enc or study_enc
        effective_openc = page_openc or openc
        _slog(
            "parse_chapters course=%s oldenc=%d enc=%d openc=%d",
            course_id,
            len(page_oldenc),
            len(effective_enc),
            len(effective_openc),
        )
        m_toold_dbg = re.search(r"function\s+toOld\s*\([^)]*\)\s*\{[^}]{1,400}\}", body, re.S)
        if m_toold_dbg:
            _slog("toOld=%s", _clean_text(m_toold_dbg.group(0))[:260])

        # 1. Try top summary text from 体验新版 header (strip HTML tags first so <span>12</span>/<span>34</span> matches!)
        plain_body = _clean_text(body)
        m_ratio = (
            re.search(r"已完成(?:任务点)?\s*[：:]?\s*(\d+)\s*/\s*(\d+)", plain_body)
            or re.search(r"任务点(?:完成进度|进度)?\s*[：:]?\s*(\d+)\s*/\s*(\d+)", plain_body)
            or re.search(r"已完成\s*(\d+)\s*个任务点[^0-9]{0,10}共\s*(\d+)", plain_body)
        )
        if m_ratio:
            completed_tasks = int(m_ratio.group(1))
            total_tasks = int(m_ratio.group(2))
            unfinished_tasks = max(0, total_tasks - completed_tasks)

        # 2. Extract every chapter node (mooc2-ans uses .chapter_item or toOld(courseId, chapterId, clazzId))
        item_blocks = re.findall(
            r'<div\b[^>]*class=["\'][^"\']*chapter_item[^"\']*["\'][^>]*>.*?</div>\s*</div>|<div\b[^>]*onclick=["\'][^"\']*toOld\([^"\']+\)[^"\']*["\'][^>]*>.*?</div>',
            body,
            re.S | re.I,
        )

        seen_ids: set[str] = set()
        node_unfinished_sum = 0
        node_completed_markers = 0

        starts = [m.start() for m in re.finditer(r'<div\b[^>]*class=["\'][^"\']*chapter_item[^"\']*["\']', body, re.I)]
        slices: list[str] = []
        if starts:
            for i, pos in enumerate(starts):
                end = starts[i + 1] if i + 1 < len(starts) else min(len(body), pos + 3000)
                slices.append(body[pos:end])
        else:
            slices = item_blocks

        for blk in slices:
            m_to = re.search(r"toOld\s*\(\s*['\"]?(\d+)['\"]?\s*,\s*['\"]?(\d+)['\"]?\s*,\s*['\"]?(\d+)['\"]?", blk)
            m_attr = re.search(r'(?:chapterid|data-chapterid|knowledgeid)=["\']?(\d+)', blk, re.I)
            chap_id = m_to.group(2) if m_to else (m_attr.group(1) if m_attr else "")
            if not chap_id or chap_id in seen_ids:
                continue
            seen_ids.add(chap_id)

            # Label / index (e.g., 5.7.4)
            m_lbl = re.search(r'class=["\'][^"\']*(?:catalog_sbar|chapter_num)[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
            label = _clean_text(m_lbl.group(1)) if m_lbl else ""

            # Prefer explicit catalog_title / posCatalog_name / title attribute before catalog_name
            m_title = (
                re.search(r'class=["\'][^"\']*(?:catalog_title|posCatalog_name)[^"\']*["\'][^>]*title=["\']([^"\']+)["\']', blk, re.I)
                or re.search(r'class=["\'][^"\']*(?:catalog_title|posCatalog_name)[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
                or re.search(r'class=["\'][^"\']*catalog_name[^"\']*["\'][^>]*title=["\']([^"\']+)["\']', blk, re.I)
                or re.search(r'<a\b[^>]*title=["\']([^"\']+)["\']', blk, re.I)
            )
            title = _clean_text(m_title.group(1)) if m_title else ""
            if not title or re.fullmatch(r"\d+\s*个待完成任务点|已完成", title):
                cleaned = re.sub(
                    r'<(?:span|em|i)\b[^>]*class=["\'][^"\']*(?:catalog_sbar|catalog_points|orange|icon_|roundpoint)[^"\']*["\'][^>]*>.*?</(?:span|em|i)>',
                    '',
                    blk,
                    flags=re.S | re.I,
                )
                title = _clean_text(cleaned)

            # Remove trailing Chaoxing badge text ("2个待完成任务点", "已完成") and any leaked inline JS
            title = re.sub(r"\s*\d+\s*个待完成任务点.*$", "", title).strip()
            title = re.sub(r"\s*待完成任务点.*$", "", title).strip()
            title = re.sub(r"\s*已完成.*$", "", title).strip()
            title = re.sub(r"\s*\b(?:var|let|const|function)\b.*$", "", title).strip()
            if label and title == label:
                title = ""
            elif label and title.startswith(label):
                stripped = title[len(label):].strip(" .、:-")
                if stripped:
                    title = stripped
            if not title:
                title = f"章节 {chap_id}"
            title = title[:60]

            # Unfinished count detection (strictly requires explicit count > 0, matching core/scripts.py!):
            # Chaoxing renders yellow circle "0" or empty catalog_points_yi on sections with 0 task points
            # (e.g. "学习目标"), so NEVER guess 1 when count is 0 or absent!
            unfinished_cnt = 0
            found_explicit_zero = False
            # 1. Authoritative hidden <input class="jobUnfinishCount" value="N"> (or knowledgeJobCount)
            for inp_m in re.finditer(r"<input\b[^>]*>", blk, re.I):
                tag = inp_m.group(0)
                if re.search(r'(?:class|id|name)\s*=\s*["\'][^"\']*(?:jobUnfinishCount|knowledgeJobCount)[^"\']*["\']', tag, re.I):
                    mv = re.search(r'value\s*=\s*["\'](\d+)["\']', tag, re.I)
                    if mv:
                        val = int(mv.group(1))
                        if val > 0:
                            unfinished_cnt = val
                        else:
                            found_explicit_zero = True
                        break
            # 2. Explicit text "N个待完成任务点" (only if N > 0)
            if unfinished_cnt == 0 and not found_explicit_zero:
                m_pending_txt = re.search(r"(\d+)\s*个待完成任务点", blk)
                if m_pending_txt:
                    val = int(m_pending_txt.group(1))
                    if val > 0:
                        unfinished_cnt = val
                    else:
                        found_explicit_zero = True
            # 3. Visible orange/yellow badge counter (STRICTLY > 0, excluding "0"!)
            if unfinished_cnt == 0 and not found_explicit_zero:
                for badge_pat in (
                    r'class=["\'][^"\']*catalog_points_yi[^"\']*["\'][^>]*>\s*(\d+)\s*<',
                    r'class=["\'][^"\']*(?:orangeNew|roundpointStudent[^"\']*orange01)[^"\']*["\'][^>]*>\s*(\d+)\s*<',
                    r'<em\b[^>]*class=["\'][^"\']*orange[^"\']*["\'][^>]*>\s*(\d+)\s*</em>',
                ):
                    m_yi = re.search(badge_pat, blk, re.I)
                    if m_yi:
                        val = int(m_yi.group(1))
                        if val > 0:
                            unfinished_cnt = val
                        break

            is_completed = bool(
                unfinished_cnt == 0
                and re.search(r"icon_Completed|catalog_points_er|roundpointStudent[^\"']*green|jobFinishText|已完成|ans-job-finished", blk, re.I)
            )
            if unfinished_cnt > 0:
                node_unfinished_sum += unfinished_cnt
            elif is_completed:
                node_completed_markers += 1

            layer = min(3, max(1, label.count(".") + 1)) if label else 1
            # Check if card already contains a direct studentstudy href with enc
            m_direct = re.search(r'href=["\']([^"\']*studentstudy[^"\']*)["\']', blk, re.I)
            if m_direct and "enc=" in m_direct.group(1):
                study_url = _abs_url("https://mooc1.chaoxing.com/", m_direct.group(1))
            else:
                study_url = _resolve_to_old_url(
                    body,
                    course_id=course_id,
                    chap_id=chap_id,
                    class_id=class_id,
                    cpi=cpi,
                    study_enc=effective_enc,
                    openc=effective_openc,
                )

            chapters.append(
                {
                    "chapterId": chap_id,
                    "label": label,
                    "title": title,
                    "layer": layer,
                    "unfinishedCount": unfinished_cnt,
                    "completed": is_completed,
                    "studyUrl": study_url,
                }
            )

        if total_tasks == 0 and (node_unfinished_sum > 0 or node_completed_markers > 0):
            unfinished_tasks = node_unfinished_sum
            completed_tasks = node_completed_markers
            total_tasks = completed_tasks + unfinished_tasks
        elif total_tasks > 0 and unfinished_tasks == 0 and node_unfinished_sum > 0:
            unfinished_tasks = node_unfinished_sum
            if completed_tasks + unfinished_tasks > total_tasks:
                total_tasks = completed_tasks + unfinished_tasks

        def _fmt_ch_title(c: dict[str, Any]) -> str:
            lbl = str(c.get("label") or "").strip()
            ttl = str(c.get("title") or "").strip()
            if not lbl:
                return ttl
            if not ttl or ttl == lbl:
                return lbl
            if ttl.startswith(lbl):
                return ttl
            return f"{lbl} {ttl}"

        first_unfinished_url = ""
        first_unfinished_title = ""
        for ch in chapters:
            if ch["unfinishedCount"] > 0:
                first_unfinished_url = ch["studyUrl"]
                first_unfinished_title = _fmt_ch_title(ch)
                break
        first_url = chapters[0]["studyUrl"] if chapters else ""

        return {
            "completedTasks": completed_tasks,
            "unfinishedTasks": unfinished_tasks,
            "totalTasks": total_tasks,
            "chapters": chapters,
            "firstUnfinishedChapterUrl": first_unfinished_url,
            "firstUnfinishedChapterTitle": first_unfinished_title,
            "firstChapterUrl": first_url,
        }

    def fetch_single_course_progress(
        self,
        course_id: str,
        class_id: str,
        cpi: str,
        course_url: str = "",
        *,
        allow_fallback_api: bool = True,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """Fetch mooc2-ans task-point progress & first unfinished chapter with polite pacing & 9010 circuit breaker."""
        cache_key = f"{self.uid}_{course_id}_{class_id}"
        if use_cache:
            with _TOKEN_CACHE_LOCK:
                cached = _COURSE_PROGRESS_CACHE.get(cache_key)
                if cached and (time.time() - cached[0]) < _PROGRESS_CACHE_TTL_SEC:
                    return dict(cached[1])

        if _is_rate_limited_now():
            return {
                "courseId": course_id,
                "classId": class_id,
                "completedTasks": 0,
                "unfinishedTasks": 0,
                "totalTasks": 0,
                "progressLoaded": False,
                "rateLimited": True,
                "firstUnfinishedChapterUrl": "",
                "firstUnfinishedChapterTitle": "",
                "firstChapterUrl": "",
                "chapters": [],
            }

        openc = ""
        enc = ""
        oldenc = ""
        # Check if we already cached tokens from stucoursemiddle; otherwise try studentcourse directly first
        # (1 request per course instead of 2-4 requests, dramatically reducing 9010 risk!)
        tok_key = f"{self.uid}_{course_id}_{class_id}_{cpi}"
        with _TOKEN_CACHE_LOCK:
            tok_cached = _COURSE_TOKENS_CACHE.get(tok_key)
        if tok_cached and (time.time() - tok_cached[0]) < _TOKEN_CACHE_TTL_SEC:
            tokens = tok_cached[1]
            openc = tokens.get("openc") or ""
            oldenc = tokens.get("oldenc") or ""
            enc = tokens.get("enc") or ""
            cpi = tokens.get("cpi") or cpi

        chapter_page_url = (
            f"https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse"
            f"?courseid={course_id}&clazzid={class_id}&cpi={cpi}&ut=s&t={int(time.time() * 1000)}"
        )
        if enc:
            chapter_page_url += f"&enc={urllib.parse.quote(enc)}"

        parsed: dict[str, Any] = {
            "completedTasks": 0,
            "unfinishedTasks": 0,
            "totalTasks": 0,
            "chapters": [],
            "firstUnfinishedChapterUrl": "",
            "firstUnfinishedChapterTitle": "",
            "firstChapterUrl": "",
        }
        rate_limited = False
        try:
            _polite_pace(0.50)
            final_u, body = self._request(
                chapter_page_url,
                headers={"Referer": "https://mooc2-ans.chaoxing.com/"},
                timeout=12.0,
            )
            if _looks_like_captcha_or_9010(body, final_u):
                _mark_rate_limited(90.0)
                rate_limited = True
            else:
                parsed = self._parse_mooc2_chapters_html(
                    body,
                    course_id,
                    class_id,
                    cpi,
                    study_enc=(oldenc or enc),
                    openc=openc,
                )
        except Exception:
            pass

        # Fallback: lightweight JSON API only when NOT rate-limited and HTML didn't yield task counts
        if not rate_limited and allow_fallback_api and parsed["totalTasks"] == 0 and class_id and not _is_rate_limited_now():
            try:
                _polite_pace(0.40)
                gas_url = (
                    f"https://mooc1-api.chaoxing.com/gas/clazz?id={class_id}"
                    f"&fields=id,course.fields(id,name,jobcount,knowledge.fields(id,name,jobcount,layer,label,status))"
                    f"&view=json"
                )
                final_g, g_raw = self._request(gas_url, mobile=True, timeout=10.0)
                if _looks_like_captcha_or_9010(g_raw, final_g):
                    _mark_rate_limited(90.0)
                    rate_limited = True
                else:
                    g_data = json.loads(g_raw)
                    d_list = g_data.get("data") or []
                    if d_list:
                        course_info = ((d_list[0].get("course") or {}).get("data") or [{}])[0]
                        total_jobs = int(course_info.get("jobcount") or 0)
                        k_list = ((course_info.get("knowledge") or {}).get("data") or [])
                        unfin_map: dict[str, int] = {}
                        try:
                            _polite_pace(0.35)
                            j_url = (
                                f"https://mooc1-api.chaoxing.com/job/myjobsnodesmap"
                                f"?clazzId={class_id}&courseId={course_id}&cpi={cpi}"
                            )
                            final_j, j_raw = self._request(j_url, mobile=True, timeout=8.0)
                            if not _looks_like_captcha_or_9010(j_raw, final_j):
                                j_obj = json.loads(j_raw)
                                if isinstance(j_obj, dict):
                                    for k_id, v in j_obj.items():
                                        if isinstance(v, dict):
                                            unfin_map[str(k_id)] = int(v.get("unfinishcount") or 0)
                        except Exception:
                            pass

                        unfin_total = sum(unfin_map.values())
                        if total_jobs > 0:
                            parsed["totalTasks"] = total_jobs
                            parsed["unfinishedTasks"] = min(total_jobs, unfin_total)
                            parsed["completedTasks"] = max(0, total_jobs - parsed["unfinishedTasks"])

                        if not parsed["chapters"] and k_list:
                            k_sorted = sorted(k_list, key=lambda x: (int(x.get("indexOrder") or 0), str(x.get("label") or "")))
                            study_enc = oldenc or enc
                            for k in k_sorted:
                                kid = str(k.get("id") or "")
                                if not kid:
                                    continue
                                u_cnt = unfin_map.get(kid, 0)
                                k_jobs = int(k.get("jobcount") or 0)
                                s_url = _resolve_to_old_url(
                                    "",
                                    course_id=course_id,
                                    chap_id=kid,
                                    class_id=class_id,
                                    cpi=cpi,
                                    study_enc=study_enc,
                                    openc=openc,
                                )
                                k_lbl = str(k.get("label") or "").strip()
                                k_ttl = _clean_text(k.get("name"))
                                parsed["chapters"].append(
                                    {
                                        "chapterId": kid,
                                        "label": k_lbl,
                                        "title": k_ttl,
                                        "layer": int(k.get("layer") or 1),
                                        "unfinishedCount": u_cnt,
                                        "completed": (k_jobs > 0 and u_cnt == 0),
                                        "studyUrl": s_url,
                                    }
                                )
                                if u_cnt > 0 and not parsed["firstUnfinishedChapterUrl"]:
                                    parsed["firstUnfinishedChapterUrl"] = s_url
                                    parsed["firstUnfinishedChapterTitle"] = (
                                        k_ttl if (not k_lbl or k_ttl.startswith(k_lbl)) else f"{k_lbl} {k_ttl}"
                                    )
                            if parsed["chapters"] and not parsed["firstChapterUrl"]:
                                parsed["firstChapterUrl"] = parsed["chapters"][0]["studyUrl"]
            except Exception:
                pass

        result = {
            "courseId": course_id,
            "classId": class_id,
            "completedTasks": parsed["completedTasks"],
            "unfinishedTasks": parsed["unfinishedTasks"],
            "totalTasks": parsed["totalTasks"],
            "progressLoaded": not rate_limited,
            "rateLimited": rate_limited,
            "firstUnfinishedChapterUrl": parsed["firstUnfinishedChapterUrl"],
            "firstUnfinishedChapterTitle": parsed["firstUnfinishedChapterTitle"],
            "firstChapterUrl": parsed["firstChapterUrl"],
            "chapters": parsed["chapters"],
        }
        if not rate_limited and (parsed["chapters"] or parsed["totalTasks"] > 0):
            with _TOKEN_CACHE_LOCK:
                _COURSE_PROGRESS_CACHE[cache_key] = (time.time(), dict(result))
        return result

    def fetch_courses_progress_batch(self, courses: list[dict[str, Any]]) -> dict[str, Any]:
        """Sequentially and politely fetch 体验新版 task-point progress to avoid Chaoxing 9010 rate limits."""
        if not self.is_logged_in():
            return {"ok": False, "loggedIn": False, "progress": [], "rateLimited": False}

        # Manual batch refresh clears any expired/previous cooldown
        clear_rate_limit_cooldown()

        results: list[dict[str, Any]] = []
        hit_rate_limit = False
        for c in courses:
            cid = str(c.get("courseId") or "")
            clid = str(c.get("classId") or "")
            if not cid or not clid:
                continue
            if _is_rate_limited_now():
                hit_rate_limit = True
                break
            try:
                p = self.fetch_single_course_progress(
                    cid,
                    clid,
                    str(c.get("cpi") or ""),
                    str(c.get("courseUrl") or ""),
                    allow_fallback_api=False,  # Keep batch to 1 gentle request per course!
                    use_cache=True,
                )
                if p.get("rateLimited"):
                    hit_rate_limit = True
                    break
                p_summary = {k: v for k, v in p.items() if k != "chapters"}
                results.append(p_summary)
            except Exception:
                continue
        return {"ok": True, "progress": results, "rateLimited": hit_rate_limit}

    # =========================================================================
    # 2. Global Homeworks (我的作业 — 未完成剩余时间最短 -> 打回 -> 待批阅 -> 已完成)
    # =========================================================================

    def _parse_homework_list_html(
        self,
        body: str,
        base_url: str,
        default_course_name: str = "",
        course_id: str = "",
        class_id: str = "",
    ) -> list[dict[str, Any]]:
        """Parse both mooc1-api/work/stu-work & mooc2/work/list HTML cards."""
        items: list[dict[str, Any]] = []
        seen_urls: set[str] = set()

        # Find <li> blocks containing work links/data/onclick attributes
        li_blocks = re.findall(r"<li\b[^>]*>.*?</li>", body, re.S | re.I)
        for blk in li_blocks:
            # Extract link from data="..." / data-url="..." / <a href="..."> / onclick="..."
            m_data = re.search(r'<li\b[^>]*\b(?:data|data-url)=["\']([^"\']+)["\']', blk, re.I)
            m_href = re.search(r'href=["\']([^"\']*(?:work|homework)[^"\']*)["\']', blk, re.I)
            m_onclick = re.search(r'onclick=["\'][^"\']*?(https?://[^"\'\s)]+|/[^"\'\s)]*(?:work|homework)[^"\'\s)]*)', blk, re.I)
            raw_url = (
                (m_data.group(1) if m_data else "")
                or (m_href.group(1) if m_href else "")
                or (m_onclick.group(1) if m_onclick else "")
            )
            work_url = _abs_url(base_url, raw_url)
            if not work_url:
                continue
            # Filter out non-homework nav items
            low_u = work_url.lower()
            if not any(k in low_u for k in ("dohomework", "dowork", "workid=", "workanswerid=", "/work/", "task-list", "selectworkquestionyiya")):
                continue
            if "work/list" in low_u or "all-task" in low_u or "stu-work" in low_u:
                continue
            if work_url in seen_urls:
                continue
            seen_urls.add(work_url)

            # Title
            m_title = (
                re.search(r'class=["\'][^"\']*(?:overHidden2|mark_name|workName|titTxt)[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
                or re.search(r"<p\b[^>]*>(.*?)</p>", blk, re.S | re.I)
                or re.search(r"<h[234]\b[^>]*>(.*?)</h[234]>", blk, re.S | re.I)
            )
            title = _clean_text(m_title.group(1)) if m_title else ""
            if not title:
                continue

            # Status
            m_status = (
                re.search(r'class=["\'][^"\']*(?:status|fl\s+status|work_status)[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
                or re.search(r"<span\b[^>]*class=[\"'][^\"']*(?:color|tag|badge)[^\"']*[\"'][^>]*>(.*?)</span>", blk, re.S | re.I)
            )
            raw_status = _clean_text(m_status.group(1)) if m_status else ""

            # Course name
            course_name = default_course_name
            if not course_name:
                m_cname = re.search(r'class=["\'][^"\']*(?:courseName|fromCourse|subName)[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
                if m_cname:
                    course_name = _clean_text(m_cname.group(1))
                else:
                    spans = [_clean_text(s) for s in re.findall(r"<span\b[^>]*>(.*?)</span>", blk, re.S | re.I)]
                    for sp in spans:
                        if sp and sp != raw_status and not any(k in sp for k in ("剩余", "截止", "分", "提交", "批阅", "打回", "已完成", "未交", "待做")):
                            course_name = sp
                            break

            # Remaining time / deadline
            m_time = (
                re.search(r'class=["\'][^"\']*(?:time|date|countdown|remain)[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
            )
            remaining_text = _clean_text(m_time.group(1)) if m_time else ""
            full_text = _clean_text(blk)
            if not remaining_text:
                m_rem = re.search(r"((?:剩余|还有|距截止|仅剩)[^，。\s]{1,20}|20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}(?:\s+\d{1,2}:\d{2})?)", full_text)
                if m_rem:
                    remaining_text = m_rem.group(1).strip()

            status_group, status_label = _classify_homework_status(raw_status, full_text)
            remaining_sec = _parse_remaining_seconds(remaining_text or full_text)

            items.append(
                {
                    "id": work_url,
                    "title": title,
                    "courseName": course_name,
                    "courseId": course_id,
                    "classId": class_id,
                    "statusGroup": status_group,
                    "statusLabel": status_label,
                    "remainingText": remaining_text,
                    "remainingSeconds": remaining_sec,
                    "score": "",
                    "url": work_url,
                }
            )
        return items

    def fetch_course_homeworks(
        self,
        course_id: str,
        class_id: str,
        cpi: str,
        course_name: str = "",
        course_url: str = "",
    ) -> list[dict[str, Any]]:
        """Fetch all homeworks for a single course."""
        tokens = self._resolve_course_tokens(course_id, class_id, cpi, course_url)
        cpi = tokens.get("cpi") or cpi
        work_url = tokens.get("navUrls", {}).get("work") or ""
        if not work_url:
            enc = tokens.get("workEnc") or tokens.get("enc") or ""
            work_url = (
                f"https://mooc1.chaoxing.com/mooc-ans/mooc2/work/list"
                f"?courseId={course_id}&classId={class_id}&cpi={cpi}&ut=s&enc={urllib.parse.quote(enc)}"
            )
        try:
            final_u, body = self._request(work_url, timeout=12.0)
            items = self._parse_homework_list_html(body, final_u, course_name, course_id, class_id)
            _slog("course_homeworks(mooc2) course=%s items=%d bytes=%d", course_id, len(items), len(body))
            if items:
                return _sort_homeworks(items)
            if len(body) > 2000:
                _slog("course_homeworks(mooc2) 0-match sample: %s", _clean_text(body)[:280])
        except Exception:
            pass

        # Fallback: mobile task-list
        try:
            m_url = f"https://mooc1-api.chaoxing.com/work/task-list?courseId={course_id}&classId={class_id}&cpi={cpi}"
            final_u, body = self._request(m_url, mobile=True, timeout=12.0)
            items = self._parse_homework_list_html(body, final_u, course_name, course_id, class_id)
            _slog("course_homeworks(mobile) course=%s items=%d bytes=%d", course_id, len(items), len(body))
            if not items and len(body) > 2000:
                _slog("course_homeworks(mobile) 0-match sample: %s", _clean_text(body)[:280])
            return _sort_homeworks(items)
        except Exception:
            return []

    def fetch_all_homeworks(self, courses: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Fetch global '我的作业' across all courses, sorted per user specification."""
        if not self.is_logged_in():
            return {"ok": False, "loggedIn": False, "error": "尚未登录学习通账号", "homeworks": []}

        all_items: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        def _add_items(batch: list[dict[str, Any]]) -> None:
            for it in batch:
                u = str(it.get("url") or "")
                m_wid = re.search(r"workId=(\d+)", u, re.I)
                dedupe = f"wid:{m_wid.group(1)}:{it.get('title')}" if m_wid else f"u:{u}"
                if dedupe in seen_keys:
                    continue
                seen_keys.add(dedupe)
                all_items.append(it)

        # Strategy 1: Global mobile/web homework pages
        global_endpoints = [
            ("https://mooc1-api.chaoxing.com/work/stu-work", True),
            ("https://mooc1-api.chaoxing.com/mooc-ans/mooc2/work/all-task", False),
        ]
        for ep_url, use_mobile in global_endpoints:
            try:
                final_u, body = self._request(ep_url, mobile=use_mobile, timeout=12.0)
                parsed = self._parse_homework_list_html(body, final_u)
                if parsed:
                    _add_items(parsed)
                    break
            except Exception:
                continue

        # Strategy 2: Aggregate per-course homeworks gently sequentially if global endpoint returned empty
        if not all_items and not _is_rate_limited_now():
            course_list = courses if courses is not None else self.fetch_courses().get("courses") or []
            for c in course_list[:15]:
                if _is_rate_limited_now():
                    break
                cid = str(c.get("courseId") or "")
                clid = str(c.get("classId") or "")
                if not cid or not clid:
                    continue
                try:
                    _polite_pace(0.45)
                    _add_items(
                        self.fetch_course_homeworks(
                            cid,
                            clid,
                            str(c.get("cpi") or ""),
                            str(c.get("name") or ""),
                            str(c.get("courseUrl") or ""),
                        )
                    )
                except Exception:
                    continue

        return {"ok": True, "loggedIn": True, "homeworks": _sort_homeworks(all_items)}

    # =========================================================================
    # 3. Inbox / 收件箱
    # =========================================================================

    def fetch_inbox(self, last_value: str = "") -> dict[str, Any]:
        """Fetch Chaoxing inbox notices from notice.chaoxing.com."""
        if not self.is_logged_in():
            return {"ok": False, "loggedIn": False, "error": "尚未登录学习通账号", "messages": []}

        messages: list[dict[str, Any]] = []
        next_cursor = ""

        # Strategy 1: JSON API getNoticeList (type=2 is inbox; fallback type=0)
        for notice_type_param in ("2", "0"):
            try:
                _, raw = self._request(
                    "https://notice.chaoxing.com/pc/notice/getNoticeList",
                    method="POST",
                    data={
                        "type": notice_type_param,
                        "notice_type": "",
                        "lastValue": last_value,
                        "sort": "",
                        "kw": "",
                    },
                    headers={
                        "Referer": "https://notice.chaoxing.com/pc/notice/myNotice",
                        "X-Requested-With": "XMLHttpRequest",
                    },
                    timeout=12.0,
                )
                data = json.loads(raw)
                notices_box = data.get("notices")
                notice_list = []
                if isinstance(notices_box, dict):
                    notice_list = notices_box.get("list") or []
                    next_cursor = str(notices_box.get("lastGetId") or data.get("lastGetId") or "")
                elif isinstance(notices_box, list):
                    notice_list = notices_box
                    next_cursor = str(data.get("lastGetId") or "")

                if notice_list:
                    for n in notice_list:
                        nid = str(n.get("id") or n.get("idCode") or "")
                        title = _clean_text(n.get("title") or n.get("noticeTitle")) or "课程通知"
                        raw_content = str(n.get("content") or n.get("noticeContent") or "")
                        content_txt = _clean_text(raw_content)
                        sender = _clean_text(n.get("createrName") or n.get("senderName") or n.get("name")) or "学习通通知"
                        course_name = _clean_text(n.get("courseName") or n.get("clazzName"))
                        ts_raw = n.get("completeTime") or n.get("sendTime") or n.get("createTime") or 0
                        time_text = _clean_text(n.get("sendTimeStr") or n.get("time"))
                        ts_ms = 0
                        try:
                            ts_ms = int(ts_raw)
                            if ts_ms > 0 and not time_text:
                                sec = ts_ms / 1000.0 if ts_ms > 10**11 else float(ts_ms)
                                time_text = time.strftime("%Y-%m-%d %H:%M", time.localtime(sec))
                        except Exception:
                            if isinstance(ts_raw, str) and not time_text:
                                time_text = ts_raw

                        is_read = str(n.get("isread") or n.get("isRead") or "1")
                        unread = is_read in ("0", "False", "false")
                        detail_url = _abs_url(
                            "https://notice.chaoxing.com/",
                            str(n.get("url") or n.get("detailUrl") or ""),
                        ) or "https://notice.chaoxing.com/pc/notice/myNotice"

                        # Extract optional course/target metadata (recursively across nested attachments/JSON)
                        n_course_id = str(n.get("courseId") or n.get("courseid") or "").strip()
                        n_class_id = str(n.get("clazzId") or n.get("classId") or n.get("clazzid") or "").strip()
                        n_target_id = str(
                            n.get("workId")
                            or n.get("examId")
                            or n.get("examRelationId")
                            or n.get("taskrefId")
                            or n.get("objectId")
                            or ""
                        ).strip()
                        n_target_title = _clean_text(
                            n.get("examName") or n.get("workName") or n.get("paperName")
                        )

                        def _walk_notice_meta(obj: Any, depth: int = 0) -> None:
                            nonlocal n_course_id, n_class_id, course_name, n_target_id, n_target_title, detail_url
                            if depth > 4 or obj is None:
                                return
                            if isinstance(obj, str):
                                s = obj.strip()
                                if s.startswith("{") or s.startswith("["):
                                    try:
                                        _walk_notice_meta(json.loads(s), depth + 1)
                                    except Exception:
                                        pass
                                return
                            if isinstance(obj, list):
                                for item in obj:
                                    _walk_notice_meta(item, depth + 1)
                                return
                            if not isinstance(obj, dict):
                                return

                            if not n_course_id:
                                v = str(obj.get("courseId") or obj.get("courseid") or "").strip()
                                if v.isdigit():
                                    n_course_id = v
                            if not n_class_id:
                                v = str(obj.get("clazzId") or obj.get("classId") or obj.get("clazzid") or "").strip()
                                if v.isdigit():
                                    n_class_id = v
                            if not course_name:
                                cn = _clean_text(obj.get("courseName") or obj.get("clazzName"))
                                if cn:
                                    course_name = cn
                            if not n_target_id:
                                v = str(
                                    obj.get("workId")
                                    or obj.get("examId")
                                    or obj.get("examRelationId")
                                    or obj.get("taskrefId")
                                    or ""
                                ).strip()
                                if v.isdigit():
                                    n_target_id = v
                            if not n_target_title:
                                tt = _clean_text(
                                    obj.get("workName")
                                    or obj.get("examName")
                                    or obj.get("paperName")
                                    or obj.get("title")
                                    or obj.get("name")
                                )
                                if tt and tt != title:
                                    n_target_title = tt
                            if detail_url == "https://notice.chaoxing.com/pc/notice/myNotice":
                                for uk in ("url", "detailUrl", "jumpUrl", "pcUrl", "h5Url", "mobileUrl", "link"):
                                    uval = str(obj.get(uk) or "").strip()
                                    if uval and ("http://" in uval or "https://" in uval or uval.startswith("/")):
                                        cand_u = _abs_url("https://notice.chaoxing.com/", uval)
                                        if cand_u and "myNotice" not in cand_u:
                                            detail_url = cand_u
                                            break

                            for sub_k in ("att_chat_course", "content", "ext", "extra", "data", "attachment", "attachments", "object"):
                                if sub_k in obj and obj[sub_k] is not None:
                                    _walk_notice_meta(obj[sub_k], depth + 1)

                        try:
                            for top_k in ("attachment", "attachments", "ext", "extra"):
                                if n.get(top_k) is not None:
                                    _walk_notice_meta(n.get(top_k), 0)
                        except Exception:
                            pass

                        # Fallback: extract hidden URL / IDs from raw HTML content if still missing
                        scan_blob = f"{detail_url}\n{raw_content}"
                        if detail_url == "https://notice.chaoxing.com/pc/notice/myNotice" and raw_content:
                            m_url = re.search(r"""https?://[^\s"'<>]+chaoxing\.com[^\s"'<>]+""", raw_content, re.I)
                            if m_url:
                                detail_url = m_url.group(0)
                                scan_blob = f"{detail_url}\n{raw_content}"
                        if not n_course_id:
                            m_cid = re.search(r"courseId=(\d+)", scan_blob, re.I)
                            if m_cid:
                                n_course_id = m_cid.group(1)
                        if not n_class_id:
                            m_clid = re.search(r"(?:classId|clazzId)=(\d+)", scan_blob, re.I)
                            if m_clid:
                                n_class_id = m_clid.group(1)
                        if not n_target_id:
                            m_tid = re.search(r"(?:workId|examId|examRelationId|taskrefId)=(\d+)", scan_blob, re.I)
                            if m_tid:
                                n_target_id = m_tid.group(1)

                        messages.append(
                            {
                                "id": nid or f"{title}_{ts_ms}",
                                "title": title,
                                "sender": sender,
                                "courseName": course_name,
                                "courseId": n_course_id,
                                "classId": n_class_id,
                                "targetId": n_target_id,
                                "targetTitle": n_target_title,
                                "summary": content_txt[:120],
                                "content": content_txt,
                                "timeText": time_text,
                                "timestamp": ts_ms,
                                "unread": unread,
                                "url": detail_url,
                            }
                        )
                    break
            except Exception:
                continue

        return {
            "ok": True,
            "loggedIn": True,
            "messages": messages,
            "lastValue": next_cursor,
            "webUrl": "https://notice.chaoxing.com/pc/notice/myNotice",
        }

    # =========================================================================
    # 4. Course Detail (任务 / 章节 / 作业 / 考试 / 老师发布的更多内容)
    # =========================================================================

    def _fetch_course_tasks(self, course_id: str, class_id: str, cpi: str) -> list[dict[str, Any]]:
        """Fetch classroom tasks / activities (签到、投票、问卷、讨论、抢答、选人、随堂练等)."""
        url = (
            f"https://mobilelearn.chaoxing.com/v2/apis/active/student/activelist"
            f"?fid=0&courseId={course_id}&classId={class_id}&_={int(time.time() * 1000)}"
        )
        try:
            _, raw = self._request(url, mobile=True, timeout=12.0)
            data = json.loads(raw)
        except Exception:
            return []

        lst = (data.get("data") or {}).get("activeList") or []
        type_names = {
            2: "签到",
            4: "抢答",
            5: "主题讨论",
            11: "选人",
            14: "问卷",
            23: "评分",
            35: "分组任务",
            42: "随堂练习",
            43: "投票",
            45: "通知",
        }
        tasks: list[dict[str, Any]] = []
        for a in lst[:50]:
            aid = str(a.get("id") or "")
            if not aid:
                continue
            status_val = int(a.get("status") or 0)  # 1=进行中, 2=已结束
            atype = int(a.get("activeType") or 0)
            type_label = type_names.get(atype, "课堂活动")
            title = _clean_text(a.get("nameOne")) or type_label
            sub_parts = [
                _clean_text(a.get("nameTwo")),
                _clean_text(a.get("nameThree")),
                _clean_text(a.get("nameFour")),
            ]
            subtitle = " · ".join(p for p in sub_parts if p)
            start_ms = int(a.get("startTime") or 0)
            time_text = ""
            if start_ms > 0:
                try:
                    time_text = time.strftime("%m-%d %H:%M", time.localtime(start_ms / 1000.0))
                except Exception:
                    pass
            act_url = _abs_url("https://mobilelearn.chaoxing.com/", str(a.get("url") or ""))
            if not act_url:
                act_url = (
                    f"https://mobilelearn.chaoxing.com/widget/pcpick/stu/index"
                    f"?courseId={course_id}&jclassId={class_id}&cpi={cpi}"
                )
            tasks.append(
                {
                    "id": aid,
                    "title": title,
                    "typeLabel": type_label,
                    "activeType": atype,
                    "ongoing": status_val == 1,
                    "statusLabel": "进行中" if status_val == 1 else "已结束",
                    "subtitle": subtitle,
                    "timeText": time_text,
                    "startTime": start_ms,
                    "url": act_url,
                }
            )
        # Ongoing first, then newest
        tasks.sort(key=lambda x: (0 if x["ongoing"] else 1, -int(x.get("startTime") or 0)))
        return tasks

    def _parse_exam_list_html(self, body: str, base_url: str) -> list[dict[str, Any]]:
        """Parse mooc2/exam/exam-list & exam/test/reanswerlist HTML."""
        exams: list[dict[str, Any]] = []
        seen: set[str] = set()

        # Match <li> cards or .ulDiv items
        blocks = re.findall(r"<li\b[^>]*>.*?</li>", body, re.S | re.I)
        for blk in blocks:
            m_data = re.search(r'<li\b[^>]*\bdata=["\']([^"\']+)["\']', blk, re.I)
            m_href = re.search(r'href=["\']([^"\']*(?:exam|test|paper|reversion)[^"\']*)["\']', blk, re.I)
            m_onclick = re.search(r"onclick=[\"'][^\"']*?(https?://[^\"'()]+|/exam[^\"'()]+)", blk, re.I)
            raw_u = (
                (m_data.group(1) if m_data else "")
                or (m_href.group(1) if m_href else "")
                or (m_onclick.group(1) if m_onclick else "")
            )
            exam_url = _abs_url(base_url, raw_u)
            if not exam_url:
                continue
            low_u = exam_url.lower()
            if "exam-list" in low_u or "examlist" in low_u:
                continue
            if exam_url in seen:
                continue
            seen.add(exam_url)

            m_title = (
                re.search(r'class=["\'][^"\']*(?:overHidden2|exam-title|titTxt|mark_name)[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
                or re.search(r"<p\b[^>]*>(.*?)</p>", blk, re.S | re.I)
            )
            title = _clean_text(m_title.group(1)) if m_title else ""
            if not title:
                continue

            full_text = _clean_text(blk)
            m_status = re.search(r'class=["\'][^"\']*(?:status|fl\s+status)[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
            status_label = _clean_text(m_status.group(1)) if m_status else ""
            if not status_label:
                for kw in ("进行中", "待考试", "未开始", "待批阅", "已完成", "已结束", "已过期", "已交卷"):
                    if kw in full_text:
                        status_label = kw
                        break
            if not status_label:
                status_label = "可参加"

            m_time = re.search(r'class=["\'][^"\']*(?:time|date)[^"\']*["\'][^>]*>(.*?)</', blk, re.S | re.I)
            time_text = _clean_text(m_time.group(1)) if m_time else ""
            if not time_text:
                m_t2 = re.search(r"(20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}[^\s]*|剩余[^，。\s]{1,18})", full_text)
                if m_t2:
                    time_text = m_t2.group(1)

            mobile_hint = any(k in full_text for k in ("仅限手机", "仅手机", "移动端", "学习通客户端", "APP"))
            exams.append(
                {
                    "id": exam_url,
                    "title": title,
                    "statusLabel": status_label,
                    "timeText": time_text,
                    "score": "",
                    "mobileHint": mobile_hint,
                    "url": exam_url,
                }
            )
        return exams

    def _fetch_course_exams(
        self,
        course_id: str,
        class_id: str,
        cpi: str,
        tokens: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], str]:
        """Fetch course exams & return (exams, exam_list_web_url)."""
        enc = tokens.get("examEnc") or tokens.get("enc") or ""
        stuenc = tokens.get("enc") or ""
        openc = tokens.get("openc") or ""
        ts_ms = int(time.time() * 1000)

        exam_list_url = tokens.get("navUrls", {}).get("exam") or (
            f"https://mooc1.chaoxing.com/exam-ans/mooc2/exam/exam-list"
            f"?courseId={course_id}&classId={class_id}&cpi={cpi}&ut=s"
            f"&enc={urllib.parse.quote(enc)}&openc={urllib.parse.quote(openc)}"
            f"&t={ts_ms}&stuenc={urllib.parse.quote(stuenc)}"
        )

        # Also try mooc2-ans/exam-ans mobile exam list endpoint if primary returns empty
        candidates = [
            (exam_list_url, False),
            (
                f"https://mooc1-api.chaoxing.com/exam-ans/exam/phone/task-list"
                f"?courseId={course_id}&classId={class_id}&cpi={cpi}&ut=s&enc={urllib.parse.quote(enc)}",
                True,
            ),
        ]
        for url, use_mobile in candidates:
            try:
                final_u, body = self._request(url, mobile=use_mobile, timeout=12.0)
                exams = self._parse_exam_list_html(body, final_u)
                _slog("course_exams(%s) course=%s items=%d bytes=%d", "mobile" if use_mobile else "mooc2", course_id, len(exams), len(body))
                if exams:
                    return exams, final_u
                if len(body) > 2000:
                    _slog("course_exams 0-match sample: %s", _clean_text(body)[:280])
            except Exception:
                continue
        return [], exam_list_url

    def fetch_course_detail(
        self,
        course_id: str,
        class_id: str,
        cpi: str,
        course_name: str = "",
        course_url: str = "",
    ) -> dict[str, Any]:
        """Fetch course workspace data gently (sequential + cache reuse to avoid Chaoxing 9010)."""
        if not self.is_logged_in():
            return {"ok": False, "loggedIn": False, "error": "尚未登录学习通账号"}

        # User explicitly opened a course -> allow fresh attempt if previous cooldown expired
        tokens: dict[str, Any] = {}
        rate_limited = False
        try:
            _polite_pace(0.35)
            tokens = self._resolve_course_tokens(course_id, class_id, cpi, course_url)
            cpi = tokens.get("cpi") or cpi
            if tokens.get("rateLimited") or _is_rate_limited_now():
                rate_limited = True
        except Exception:
            pass

        # Reuse cached studentcourse progress/chapters when available!
        prog = self.fetch_single_course_progress(
            course_id,
            class_id,
            cpi,
            course_url,
            allow_fallback_api=not rate_limited,
            use_cache=True,
        )
        if prog.get("rateLimited") or _is_rate_limited_now():
            rate_limited = True

        # Ensure chapter URLs carry enc/openc from resolved tokens if batch cache had omitted them
        study_enc = tokens.get("oldenc") or tokens.get("enc") or ""
        study_openc = tokens.get("openc") or ""
        if study_enc and prog.get("chapters"):
            patched_chapters = []
            for ch in prog["chapters"]:
                u = str(ch.get("studyUrl") or "")
                if u and "studentstudy" in u and "enc=" not in u:
                    u += f"&enc={urllib.parse.quote(study_enc)}"
                    if study_openc and "openc=" not in u:
                        u += f"&openc={urllib.parse.quote(study_openc)}"
                patched_chapters.append({**ch, "studyUrl": u})
            prog["chapters"] = patched_chapters
            if prog.get("firstUnfinishedChapterUrl") and "enc=" not in prog["firstUnfinishedChapterUrl"]:
                prog["firstUnfinishedChapterUrl"] += f"&enc={urllib.parse.quote(study_enc)}"
                if study_openc and "openc=" not in prog["firstUnfinishedChapterUrl"]:
                    prog["firstUnfinishedChapterUrl"] += f"&openc={urllib.parse.quote(study_openc)}"
            if prog.get("firstChapterUrl") and "enc=" not in prog["firstChapterUrl"]:
                prog["firstChapterUrl"] += f"&enc={urllib.parse.quote(study_enc)}"
                if study_openc and "openc=" not in prog["firstChapterUrl"]:
                    prog["firstChapterUrl"] += f"&openc={urllib.parse.quote(study_openc)}"

        # Fetch tasks, homeworks, exams gently sequentially (never 4-way concurrent burst!)
        tasks = self._safe_call(lambda: self._fetch_course_tasks(course_id, class_id, cpi), [])
        works: list[dict[str, Any]] = []
        exams: list[dict[str, Any]] = []
        exam_list_url = tokens.get("navUrls", {}).get("exam") or ""
        if not rate_limited and not _is_rate_limited_now():
            _polite_pace(0.35)
            works = self._safe_call(
                lambda: self.fetch_course_homeworks(course_id, class_id, cpi, course_name, course_url),
                [],
            )
        if not rate_limited and not _is_rate_limited_now():
            _polite_pace(0.35)
            exams, exam_list_url = self._safe_call(
                lambda: self._fetch_course_exams(course_id, class_id, cpi, tokens),
                ([], exam_list_url),
            )
        if _is_rate_limited_now():
            rate_limited = True

        nav_urls = tokens.get("navUrls") or {}
        extra_links: list[dict[str, str]] = []
        for key, label in (
            ("notice", "课程通知"),
            ("statistics", "学习统计"),
        ):
            u = nav_urls.get(key)
            if u:
                extra_links.append({"key": key, "label": label, "url": u})

        return {
            "ok": True,
            "loggedIn": True,
            "rateLimited": rate_limited,
            "courseId": course_id,
            "classId": class_id,
            "cpi": cpi,
            "completedTasks": int(prog.get("completedTasks") or 0),
            "unfinishedTasks": int(prog.get("unfinishedTasks") or 0),
            "totalTasks": int(prog.get("totalTasks") or 0),
            "firstUnfinishedChapterUrl": str(prog.get("firstUnfinishedChapterUrl") or ""),
            "firstUnfinishedChapterTitle": str(prog.get("firstUnfinishedChapterTitle") or ""),
            "firstChapterUrl": str(prog.get("firstChapterUrl") or ""),
            "chapters": prog.get("chapters") or [],
            "tasks": tasks,
            "homeworks": works,
            "exams": exams,
            "examListUrl": exam_list_url,
            "workListUrl": nav_urls.get("work") or "",
            "chapterListUrl": nav_urls.get("chapter") or "",
            "extraLinks": extra_links,
        }

    def fetch_course_single_tab(
        self,
        course_id: str,
        class_id: str,
        cpi: str,
        tab_key: str,
        course_name: str = "",
        course_url: str = "",
    ) -> dict[str, Any]:
        """Refresh ONLY the currently active tab of a course detail page."""
        if not self.is_logged_in():
            return {"ok": False, "loggedIn": False, "error": "尚未登录学习通账号"}

        tab = (tab_key or "").strip().lower()
        clear_rate_limit_cooldown()

        if tab == "tasks":
            tasks = self._fetch_course_tasks(course_id, class_id, cpi)
            return {"ok": True, "tab": "tasks", "tasks": tasks, "rateLimited": _is_rate_limited_now()}

        tokens: dict[str, Any] = {}
        try:
            tokens = self._resolve_course_tokens(course_id, class_id, cpi, course_url)
            cpi = tokens.get("cpi") or cpi
        except Exception:
            pass

        if tab == "chapters":
            # Bypass progress cache so pull-to-refresh fetches fresh chapter status
            prog = self.fetch_single_course_progress(
                course_id,
                class_id,
                cpi,
                course_url,
                allow_fallback_api=True,
                use_cache=False,
            )
            study_enc = tokens.get("oldenc") or tokens.get("enc") or ""
            study_openc = tokens.get("openc") or ""
            if study_enc and prog.get("chapters"):
                patched = []
                for ch in prog["chapters"]:
                    u = str(ch.get("studyUrl") or "")
                    if u and "studentstudy" in u and "enc=" not in u:
                        u += f"&enc={urllib.parse.quote(study_enc)}"
                        if study_openc and "openc=" not in u:
                            u += f"&openc={urllib.parse.quote(study_openc)}"
                    patched.append({**ch, "studyUrl": u})
                prog["chapters"] = patched
                for k in ("firstUnfinishedChapterUrl", "firstChapterUrl"):
                    if prog.get(k) and "enc=" not in prog[k]:
                        prog[k] += f"&enc={urllib.parse.quote(study_enc)}"
                        if study_openc and "openc=" not in prog[k]:
                            prog[k] += f"&openc={urllib.parse.quote(study_openc)}"
            return {
                "ok": True,
                "tab": "chapters",
                "completedTasks": int(prog.get("completedTasks") or 0),
                "unfinishedTasks": int(prog.get("unfinishedTasks") or 0),
                "totalTasks": int(prog.get("totalTasks") or 0),
                "firstUnfinishedChapterUrl": str(prog.get("firstUnfinishedChapterUrl") or ""),
                "firstUnfinishedChapterTitle": str(prog.get("firstUnfinishedChapterTitle") or ""),
                "firstChapterUrl": str(prog.get("firstChapterUrl") or ""),
                "chapters": prog.get("chapters") or [],
                "rateLimited": bool(prog.get("rateLimited") or _is_rate_limited_now()),
            }

        if tab == "homeworks":
            works = self.fetch_course_homeworks(course_id, class_id, cpi, course_name, course_url)
            return {
                "ok": True,
                "tab": "homeworks",
                "homeworks": works,
                "workListUrl": tokens.get("navUrls", {}).get("work") or "",
                "rateLimited": _is_rate_limited_now(),
            }

        if tab == "exams":
            exams, exam_list_url = self._fetch_course_exams(course_id, class_id, cpi, tokens)
            return {
                "ok": True,
                "tab": "exams",
                "exams": exams,
                "examListUrl": exam_list_url,
                "rateLimited": _is_rate_limited_now(),
            }

        return self.fetch_course_detail(course_id, class_id, cpi, course_name, course_url)

    @staticmethod
    def _safe_call(fn, default):
        try:
            return fn()
        except Exception:
            return default

    @staticmethod
    def _safe_future(fut, default):
        try:
            return fut.result()
        except Exception:
            return default


# =============================================================================
# Top-level JSON entry points invoked by Kotlin via Chaquopy
# =============================================================================

def _make_client(cookies_json: str) -> ChaoxingStudyClient:
    try:
        parsed = json.loads(cookies_json or "[]")
        cookies = parsed if isinstance(parsed, list) else []
    except Exception:
        cookies = []
    return ChaoxingStudyClient(cookies)


def fetch_study_courses_json(cookies_json: str) -> str:
    try:
        res = _make_client(cookies_json).fetch_courses()
        return json.dumps(res, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e), "courses": []}, ensure_ascii=False)


def fetch_study_courses_progress_json(cookies_json: str, courses_json: str) -> str:
    try:
        courses = json.loads(courses_json or "[]")
        if not isinstance(courses, list):
            courses = []
        res = _make_client(cookies_json).fetch_courses_progress_batch(courses)
        return json.dumps(res, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e), "progress": []}, ensure_ascii=False)


def fetch_single_course_progress_json(
    cookies_json: str,
    course_id: str,
    class_id: str,
    cpi: str,
    course_url: str = "",
    force_refresh: bool = False,
) -> str:
    """Fetch task-point progress for ONE course so UI can stream progress updates incrementally."""
    try:
        p = _make_client(cookies_json).fetch_single_course_progress(
            course_id=course_id,
            class_id=class_id,
            cpi=cpi,
            course_url=course_url,
            allow_fallback_api=False,
            use_cache=not force_refresh,
        )
        summary = {k: v for k, v in p.items() if k != "chapters"}
        return json.dumps({"ok": True, **summary}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)


def fetch_study_course_tab_json(
    cookies_json: str,
    course_id: str,
    class_id: str,
    cpi: str,
    tab_key: str,
    course_name: str = "",
    course_url: str = "",
) -> str:
    try:
        res = _make_client(cookies_json).fetch_course_single_tab(
            course_id=course_id,
            class_id=class_id,
            cpi=cpi,
            tab_key=tab_key,
            course_name=course_name,
            course_url=course_url,
        )
        return json.dumps(res, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)


def fetch_study_homeworks_json(cookies_json: str, courses_json: str = "") -> str:
    try:
        courses = None
        if courses_json:
            parsed = json.loads(courses_json)
            if isinstance(parsed, list):
                courses = parsed
        res = _make_client(cookies_json).fetch_all_homeworks(courses)
        return json.dumps(res, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e), "homeworks": []}, ensure_ascii=False)


def fetch_study_inbox_json(cookies_json: str, last_value: str = "") -> str:
    try:
        res = _make_client(cookies_json).fetch_inbox(last_value=last_value or "")
        return json.dumps(res, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e), "messages": []}, ensure_ascii=False)


def fetch_study_course_detail_json(
    cookies_json: str,
    course_id: str,
    class_id: str,
    cpi: str,
    course_name: str = "",
    course_url: str = "",
) -> str:
    try:
        res = _make_client(cookies_json).fetch_course_detail(
            course_id=course_id,
            class_id=class_id,
            cpi=cpi,
            course_name=course_name,
            course_url=course_url,
        )
        return json.dumps(res, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)
