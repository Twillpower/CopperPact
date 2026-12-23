"""Bounded reads of caller-selected, fixed vendor documents. No EDA operation here."""
from email.utils import parsedate_to_datetime
from errno import ECONNABORTED, ECONNRESET, ETIMEDOUT
from http.client import HTTPException, IncompleteRead, RemoteDisconnected
import socket
import ssl
from time import monotonic, sleep, time
from urllib.error import HTTPError, URLError


class Unavailable(OSError):
    """Transport failure only. A pinned, independently indexed document may report offline."""
    def __init__(self, attempts):
        self.attempts = list(attempts)
        super().__init__(" → ".join(attempts))


def _wait(value):
    if value is None:
        return .5
    try:
        if value.isascii() and value.isdigit():
            return max(.5, int(value))
        when = parsedate_to_datetime(value)
        if when.tzinfo is not None:
            return max(.5, when.timestamp()-time())
    except (ValueError, OverflowError, TypeError, OSError):
        pass
    return float("inf")


def _failure(error):
    if isinstance(error, HTTPError):
        with error:
            if error.code not in (408, 429, 500, 502, 503, 504):
                raise ValueError(f"资料来源返回 HTTP {error.code}，停止核对") from None
            return f"HTTP {error.code}", _wait((error.headers or {}).get("Retry-After"))
    if isinstance(error, URLError):
        error = error.reason
    if isinstance(error, ssl.SSLError) and not isinstance(error, ssl.SSLEOFError):
        raise ValueError("无法验证资料来源的安全连接") from None
    if isinstance(error, socket.gaierror) and error.errno == socket.EAI_AGAIN:
        return "域名暂时无法解析", .5
    if isinstance(error, TimeoutError) or getattr(error, "errno", None) == ETIMEDOUT:
        return "读取超时", .5
    if (isinstance(error, (ConnectionResetError, ConnectionAbortedError, RemoteDisconnected,
                           IncompleteRead, ssl.SSLEOFError)) or
            getattr(error, "errno", None) in (ECONNRESET, ECONNABORTED)):
        return "传输中断", .5
    if isinstance(error, (HTTPException, PermissionError)) or not isinstance(error, OSError):
        raise ValueError("资料响应协议或读取权限异常") from None
    return "连接不可用", None


def _read(response, url, limit, deadline):
    if response.geturl() != url or response.status != 200:
        raise ValueError("资料响应或来源异常")
    length = getattr(response, "headers", {}).get("Content-Length")
    if length is not None:
        if not length.isascii() or not length.isdigit() or len(length) > 12:
            raise ValueError("资料长度声明无效")
        length = int(length)
        if not 0 < length <= limit:
            raise ValueError("资料声明大小超限")
    data = bytearray()
    while True:
        chunk = response.read1(65536)
        if monotonic() > deadline:
            raise TimeoutError()
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > limit or (length is not None and len(data) > length):
            raise ValueError("资料实际大小超限")
        if len(data) >= 5 and not data.startswith(b"%PDF-"):
            raise ValueError("资料格式非 PDF")
    if length is not None and len(data) < length:
        raise IncompleteRead(b"", length-len(data))
    if not data.startswith(b"%PDF-"):
        raise ValueError("资料不是有效 PDF")
    return bytes(data)


def fetch_pdf(url, opener, *, timeout, budget, limit):
    """At most two fresh GETs. Do not join partial documents or retry validation errors."""
    attempts = []
    deadline = monotonic()+budget
    for attempt in range(2):
        remaining = deadline-monotonic()
        if remaining <= 0:
            break
        try:
            with opener.open(url, timeout=min(timeout, remaining)) as response:
                raw = _read(response, url, limit, deadline)
        except (HTTPException, OSError) as exc:
            reason, delay = _failure(exc)
            attempts.append(reason)
            if attempt or delay is None or delay >= deadline-monotonic():
                break
            sleep(delay)
        else:
            return raw, [*attempts, "读取成功"]
    raise Unavailable(attempts or ["读取超时"])
