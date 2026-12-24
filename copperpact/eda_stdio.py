"""Private, session-scoped transport for the desktop CLI's MCP stdio interface."""

from importlib.resources import files
import json
import subprocess
from threading import Thread

from .contract import decode
from .library import EdaError, require


_PROTOCOL = "2025-06-18"
_LIMIT = 8 * 1024 * 1024


def connect(exe, folder, sid):
    """Fall back only while negotiating capabilities. No project action has run."""
    try:
        child = subprocess.Popen(
            [exe, "--mcp", "stdio"], cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        return None
    link = _Link(child, sid)
    try:
        link.negotiate()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        link.close()
        return None
    except BaseException:
        link.close()
        raise
    return link


class _Link:
    def __init__(self, child, sid):
        self.child = child
        self.sid = sid
        self.sequence = 0

    def close(self):
        child, self.child = self.child, None
        if child is None:
            return
        try:
            child.stdin.close()
            child.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            child.kill()
            child.wait(timeout=2)
        finally:
            child.stdout.close()

    def _rpc(self, method, params, *, timeout=10, notification=False):
        child = self.child
        require(child is not None and child.poll() is None, "EDA 常驻通道已断开")
        self.sequence += 1
        packet = dict(jsonrpc="2.0", method=method, params=params)
        if not notification:
            packet["id"] = self.sequence
        raw = json.dumps(packet, allow_nan=False, separators=(",", ":")).encode("ascii") + b"\n"
        reply = []

        # Bound both pipe writes and reads. Windows anonymous pipes cannot be
        # polled with select(). One worker owns the channel, one request at a time.
        def exchange():
            try:
                child.stdin.write(raw)
                child.stdin.flush()
                if not notification:
                    # The Windows CLI emits an empty line on startup.
                    for _ in range(4):
                        line = child.stdout.readline(_LIMIT + 1)
                        if line not in (b"\r\n", b"\n"):
                            if line.endswith(b"\n") and len(line) <= _LIMIT:
                                reply.append(line)
                            return
                else:
                    reply.append(None)
            except (OSError, ValueError):
                return

        worker = Thread(target=exchange, daemon=True)
        worker.start()
        worker.join(timeout)
        if worker.is_alive():
            # A timed-out invoke may still complete in the editor. Do not try
            # the same operation over a new channel, even if no bytes arrived.
            child.kill()
            worker.join(2)
            raise EdaError("EDA 常驻通道超时，操作结果未知，未重试")
        require(reply, "EDA 常驻通道回执不完整，未重试")
        if notification:
            return
        obj = decode(reply[0].decode("utf8"))
        require(obj.get("jsonrpc") == "2.0" and type(obj.get("id")) is int
                and obj["id"] == self.sequence and "error" not in obj
                and type(obj.get("result")) is dict, "EDA 常驻通道回执不匹配")
        return obj["result"]

    def _tool(self, name, args, *, timeout=10):
        result = self._rpc("tools/call", dict(name="lceda-pro." + name, arguments=args), timeout=timeout)
        content = result.get("content")
        require(result.get("isError") is False and type(content) is list and len(content) == 1
                and type(content[0]) is dict and content[0].get("type") == "text"
                and type(content[0].get("text")) is str, "EDA 常驻通道操作失败或返回格式异常")
        return decode(content[0]["text"])

    def negotiate(self):
        info = self._rpc("initialize", dict(protocolVersion=_PROTOCOL, capabilities={},
                                           clientInfo=dict(name="CopperPact", version="1")))
        require(info["protocolVersion"] == _PROTOCOL and type(info["capabilities"]["tools"]) is dict,
                "EDA 常驻接口版本不匹配")
        self._rpc("notifications/initialized", {}, notification=True)
        tools = self._rpc("tools/list", {})["tools"]
        require({"lceda-pro.help", "lceda-pro.call"} <= {t["name"] for t in tools}, "缺少 EDA 命令")
        for path, keys in (("session.list", set()), ("invoke", {"session", "args", "code", "timeout"})):
            spec = self._tool("help", dict(path=path))
            require(spec["path"] == path and not spec["isGroup"]
                    and keys <= spec["inputSchema"]["properties"].keys(), "EDA 命令不兼容")

    def _call(self, path, params, timeout):
        try:
            value = self._tool("call", dict(path=path, input=params), timeout=timeout)
            require(value.get("ok") is True and value.get("path") == path
                    and "data" in value and "error" not in value,
                    "EDA 命令回执不匹配")
            return value["data"]
        except (ValueError, RecursionError) as exc:
            raise EdaError("EDA 常驻通道回执无效，未重试") from exc

    def sessions(self):
        return self._call("session.list", {}, 15)

    def sheet(self, sid, data):
        require(sid == self.sid, "EDA 常驻通道会话已变化")
        script = files("copperpact").joinpath("sheet.js").read_text("utf8")
        return self._call("invoke", dict(session=sid, code=script, args=decode(data), timeout=120000), 150)

    def board(self, sid, data):
        require(sid == self.sid, "EDA 常驻通道会话已变化")
        script = files("copperpact").joinpath("board_native.js").read_text("utf8")
        return self._call("invoke", dict(session=sid, code=script, args=decode(data), timeout=120000), 150)
