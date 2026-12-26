"""Local, single-user companion for the EDA extension and the browser."""

import argparse
import base64
import hmac
from copy import deepcopy
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
from pathlib import Path
import re
import secrets
import socket
from threading import Condition, Lock, Thread
from time import monotonic

from .study_progress import listener

from .assistant import Conversation
from .contract import canonical, decode
from .live_control import DrawingControl
from .project_dialog import ProjectDialog
from .records import read_request

PORT = 47631
HOST = "127.0.0.1"
LIMIT = 512000


def read_body(headers, stream):
    """Accept fixed-length browser POSTs and the desktop SDK's chunked JSON."""
    lengths = headers.get_all("Content-Length", [])
    encodings = headers.get_all("Transfer-Encoding", [])
    if not encodings:
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
            raise ValueError("需要唯一的请求长度")
        length = int(lengths[0])
        if not 0 < length <= LIMIT:
            raise ValueError("请求长度超出限制")
        data = stream.read(length)
        if len(data) != length:
            raise ValueError("请求正文不完整")
        return data

    # Only one framing scheme. Do not interpret chunk extensions or trailers.
    if lengths or len(encodings) != 1 or encodings[0].strip().lower() != "chunked":
        raise ValueError("请求传输格式冲突或不支持")
    body = bytearray()
    # Bound framing work independently of the payload size.
    for _ in range(4096):
        line = stream.readline(19)
        if not re.fullmatch(rb"[a-fA-F0-9]{1,16}\r\n", line):
            raise ValueError("分块长度无效")
        size = int(line, 16)
        if size > LIMIT - len(body):
            raise ValueError("请求长度超出限制")
        part = stream.read(size)
        if len(part) != size or stream.read(2) != b"\r\n":
            raise ValueError("分块正文不完整")
        if not size:
            return bytes(body)
        body.extend(part)
    raise ValueError("请求分块过多")


class Engine:
    """Expose immutable snapshots even while EDA or the model is working."""

    def __init__(self, conversation):
        self.chat = conversation
        self.control = DrawingControl()
        self.lock = Lock()
        self.changed = Condition(self.lock)
        self.snapshot = deepcopy(conversation.state())
        self.busy = None
        self.drawing = False
        self.progress = None

    def _progress(self,label,done,total):
        with self.changed:
            self.progress = dict(label=label,done=done,total=total)
            self.changed.notify_all()

    def _foreground(self, action):
        return getattr(self.chat,"integrated",False) and (
            action == "create" or action == "export" and self.snapshot.get("board",{}).get("native") is True)

    def submit(self, body, *, from_plugin=False):
        with self.lock:
            if self.busy or body.get("revision") != self.snapshot["revision"]:
                raise ValueError("任务执行中或确认已过期，请刷新")
            action = body.get("action")
            if not isinstance(action, str) or (action not in (
                    "send", "lookup", "create", "configure", "reset", "board", "board_guide", "export", "process")
                    and action not in getattr(self.chat, "actions", {})):
                raise ValueError("未知操作")
            workspace = self.snapshot.get("workspace")
            if workspace and not workspace["current"] and action not in ProjectDialog.actions:
                raise ValueError("请先选择或新建项目。如未看到项目入口，请升级铜契扩展。")
            self.drawing = self._foreground(action)
            layout = None
            if self.drawing and from_plugin:
                from .desktop_layout import capture_host
                layout = capture_host()
            self.busy = action
            self.started = monotonic()
            Thread(target=self._work, args=(body,layout), daemon=False).start()

    def _work(self, body, layout=None):
        error = None
        drawing = self._foreground(body["action"])
        token = listener.set(self._progress)
        try:
            if drawing:
                conversation = self.chat.chat if isinstance(self.chat,ProjectDialog) else self.chat
                with self.control.bind(conversation,layout):
                    self.chat.advance(body)
            else:
                self.chat.advance(body)
        except (OSError, RuntimeError, ValueError) as exc:
            error = str(exc)[:400]
        except Exception:
            error = "任务未完成，请检查约束和本机环境。未自动重试。"
        finally:
            listener.reset(token)
            if error and drawing:
                self.control.stopped("绘制已停止，请核对保存点，勿重复写入。"+error)
            with self.lock:
                self.progress = None
                self.snapshot = deepcopy(self.chat.state())
                if error:
                    self.snapshot["error"] = error
                self.busy = None
                self.drawing = False
                self.changed.notify_all()

    def state(self, wait=0):
        with self.changed:
            # Coalesce duplicate polls while EDA is working. Completing a job
            # wakes every reader immediately. Only the read path can wait.
            if wait and not self.drawing and self.busy in ("send", "lookup", "board", "board_guide", "export", "process"):
                last = self.progress
                self.changed.wait_for(lambda: self.busy is None or last is not self.progress, timeout=wait)
            if self.progress:
                return dict(self.snapshot,busy=self.busy,progress=dict(self.progress,
                            seconds=int(monotonic()-self.started)))
            return dict(self.snapshot, busy=self.busy)

    def image(self, revision):
        state = self.state()
        if (state["stage"] not in ("complete", "verified") or state["revision"] != revision
                or state["busy"] or not state.get("output")):
            raise ValueError("没有匹配的重开图")
        folder = Path(state["output"]["folder"])
        from .sheet_preview import read_preview
        image = read_preview(folder)
        if sha256(image).hexdigest() != state["output"]["preview_sha256"]:
            raise ValueError("重开图已变化")
        return dict(png=base64.b64encode(image).decode("ascii"))


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    rejected_post = False

    def send_response(self, code, message=None):
        self.rejected_post = self.command == "POST" and code >= 400
        super().send_response(code, message)

    def finish(self):
        # Windows can reset a connection with unread request bytes before
        # the peer receives its error response. Half-close after flushing.
        super().finish()
        if not self.rejected_post:
            return
        try:
            self.connection.shutdown(socket.SHUT_WR)
            deadline = monotonic() + 0.1
            budget = LIMIT
            while budget > 0:
                left = deadline - monotonic()
                if left <= 0:
                    break
                self.connection.settimeout(left)
                chunk = self.connection.recv(min(budget, 16384))
                if not chunk:
                    break
                budget -= len(chunk)
        except OSError:
            pass  # The client may have closed its side already.

    def log_message(self, *_):
        pass  # Never log request data or a pairing credential.

    def _check(self):
        address = f"{HOST}:{self.server.server_port}"
        origin = self.headers.get("Origin")
        allowed = ("null", "https://pro.lceda.cn", "https://pro.easyeda.com", "http://" + address)
        if (self.headers.get_all("Host") != [address] or
                (origin is not None and (origin not in allowed or self.headers.get_all("Origin") != [origin]))):
            self.send_error(403)
            return False
        return True

    def _respond(self, status, data, mime="application/json"):
        body = (data if isinstance(data, bytes) else
                json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf8"))
        self.send_response(status)
        if self.headers.get("Origin"):
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "POST")
            allowed = "Authorization, Content-Type"
            if self.headers["Origin"] in ("https://pro.lceda.cn", "https://pro.easyeda.com"):
                allowed += ", X-CopperPact-Client"
            self.send_header("Access-Control-Allow-Headers", allowed)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; connect-src 'self'; "
                         "style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._check():
            return
        # Only installed engines opt in. A fresh challenge authenticates the
        # listener before the extension sends a bearer to the fixed local port.
        desktop = getattr(self.server, "desktop", None)
        match = re.fullmatch(r"/desktop/([a-f0-9]{64})", self.path)
        if desktop and match:
            if (self.headers.get_all("X-CopperPact-Client") != ["eda"] or
                    self.headers.get("Origin") not in (None, f"http://{HOST}:{self.server.server_port}") or
                    any(h.lower().startswith("sec-fetch-") for h in self.headers)):
                return self._respond(403, dict(error="仅供桌面插件连接"))
            message = f"CopperPact/{desktop['version']}/{match[1]}".encode("ascii")
            proof = hmac.digest(self.server.key.encode("ascii"), message, "sha256").hex()
            return self._respond(200, dict(**desktop, proof=proof))
        if self.path == "/":
            self._respond(200, files("copperpact").joinpath("assistant.html").read_bytes(), "text/html")
        else:
            self.send_error(404)

    def do_OPTIONS(self):
        if self._check():
            self._respond(200, {})

    def _control_error(self, integrated):
        """Report the failed boundary without echoing request headers or credentials."""
        origin = self.headers.get("Origin")
        chunked = self.headers.get("Transfer-Encoding","").strip().lower() == "chunked"
        if (origin or integrated) and self.headers.get_all("X-CopperPact-Client") != ["eda"]:
            client = "标识不符" if "X-CopperPact-Client" in self.headers else "缺少标识"
            source = "无来源头" if not origin else "空来源" if origin == "null" else "已知来源"
            framing = "分块" if chunked else "定长"
            return f"请在立创 EDA 插件中操作绘制控制（{client}，{source}，{framing}）"
        # Desktop sys_ClientUrl sets Origin to the destination, just like our
        # web page. It sends chunked JSON. Browser fetch uses a fixed body and
        # cannot set Transfer-Encoding. read_body already checked every frame.
        if origin == f"http://{HOST}:{self.server.server_port}":
            if not chunked or any(h.lower().startswith("sec-fetch-") for h in self.headers):
                return "本机网页不支持绘制控制，请在立创 EDA 插件中操作"

    def do_POST(self):
        if not self._check():
            return
        auth = self.headers.get("Authorization", "")
        if not secrets.compare_digest(auth.encode("utf8"), ("Bearer " + self.server.key).encode("ascii")):
            return self._respond(401, dict(error="请检查本机配对码"))
        if self.headers.get_content_type() != "application/json":
            return self._respond(415, dict(error="需要 JSON"))
        try:
            body = decode(read_body(self.headers, self.rfile).decode("utf8"))
            # Reject overflowed numbers and lone surrogate escapes before storing any chat state.
            canonical(body).encode("utf8")
            engine = self.server.engine
            # Paired browser clients can read the notebook, but cannot drive a foreground
            # editor, including by renewing the heartbeat of a continuous run.
            action = body.get("action") if self.path == "/action" else None
            if (self.path in ("/live","/live/chat") or action in ("project_checkpoint","project_recover")
                    or engine._foreground(action)):
                reason = self._control_error(getattr(engine.chat,"integrated",False))
                if reason:
                    return self._respond(403, dict(error=reason))
            if self.path == "/live":
                return self._respond(200, engine.control.request(body))
            if self.path == "/live/chat":
                return self._respond(200, engine.control.discuss(body))
            if self.path == "/state" and not body:
                return self._respond(200, engine.state(wait=2))
            if self.path == "/image" and set(body) == {"revision"}:
                return self._respond(200, engine.image(body["revision"]))
            if self.path == "/action":
                engine.submit(body,from_plugin=self.headers.get_all("X-CopperPact-Client")==["eda"])
                return self._respond(202, dict(accepted=True))
            self._respond(404, dict(error="未知请求"))
        except (ValueError, OSError, RecursionError) as exc:
            self._respond(400, dict(error=str(exc)[:250]))


class LocalServer(ThreadingHTTPServer):
    def server_bind(self):
        # Windows SO_REUSEADDR could let a second process steal a live port.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def server(chat, port=PORT, *, project_root=Path(".local/projects")):
    # A host-supplied baseline or constraint file belongs to its dedicated session.
    if chat.stage == "start" and not chat.profile and not chat.reports:
        chat = ProjectDialog(chat, project_root)
    http = LocalServer((HOST, port), Handler)
    http.key = secrets.token_urlsafe(24)
    http.engine = Engine(chat)
    return http


def main():
    parser = argparse.ArgumentParser(description="铜契本地助手，默认禁用模型和 EDA")
    parser.add_argument("--constraints", help="独立准备的工程约束与核对表")
    parser.add_argument("--resume", help="从 runs 下已核验的逻辑或电源模块目录继续改图")
    parser.add_argument("--archive-board", nargs=2, metavar=("OPERATION", "PROFILE"),
                        help="配合 --resume 从既有原生导出和原约束恢复评审包，不启动 EDA")
    parser.add_argument("--balance-study",help="仅限本机已有的启动与纹波复算目录名，位于 runs 下")
    parser.add_argument("--field-reference",type=Path,help="非理想复算的已重开并联对照工程")
    parser.add_argument("--source-corners",nargs=12,type=float,metavar="X",
                        help="低端、高端各给出限流 mA、输入 mΩ/nH、远端支路 mΩ/nH、开关节点 pF")
    parser.add_argument("--manual-copy", help="配合 --resume 指定本机手工标注副本，仍需在对话中核对并确认")
    parser.add_argument("--symbols", action="append", default=[], help="已有的查库报告，可重复")
    parser.add_argument("--eda", action="store_true", help="允许用户在界面分别确认查库和新建工程")
    parser.add_argument("--headless", action="store_true", help="明确改用无控制条的后台批处理")
    parser.add_argument("--datasheets", action="store_true", help="允许检索并核对公开器件手册")
    parser.add_argument("--ngspice", help="本机可信 ngspice 控制台程序路径，默认从 PATH 查找")
    parser.add_argument("--pspice-cmd",help="可选，本机获许可的 Cadence pspice.exe 或 psp_cmd.exe 绝对路径")
    parser.add_argument("--ti-assets", help="双路电源手册和模型原包目录，仍须核对版本和摘要")
    parser.add_argument("--codex-calls", type=int, choices=range(4), default=0, help="本进程模型请求上限")
    args = parser.parse_args()
    if args.archive_board and (not args.resume or args.eda or args.codex_calls or args.datasheets or
                               args.manual_copy or args.balance_study or args.source_corners or
                               args.field_reference or args.constraints or args.symbols):
        parser.error("--archive-board 须与 --resume 单独使用，不能启用 EDA、模型或改图")
    if args.manual_copy and not args.resume:
        parser.error("--manual-copy 必须同时指定 --resume 原核验版")
    chat = Conversation(profile=read_request(args.constraints)[0] if args.constraints else None,
                        reports=[read_request(name)[0] for name in args.symbols],
                        allow_eda=args.eda, model_calls=args.codex_calls, online=args.datasheets,
                        ngspice=args.ngspice, ti_assets=args.ti_assets, foreground=args.eda and not args.headless,
                        integrated=True,pspice_cmd=args.pspice_cmd)
    if args.field_reference or args.source_corners:
        if not (args.resume and args.field_reference and args.source_corners):
            parser.error("偏压复核需要 --resume、--field-reference 和 --source-corners")
        from .nonideal import PARAMS
        chat.field_reference = args.field_reference
        chat.source_corners = [dict(zip(PARAMS,args.source_corners[i:i+6],strict=True)) for i in (0,6)]
    if args.balance_study:
        from .filter_balance import folder
        if not args.resume:
            parser.error("--balance-study 必须同时指定 --resume 原核验版")
        try:
            folder(args.balance_study)
        except (OSError,ValueError) as exc:
            parser.error(str(exc))
        chat.balance_study = args.balance_study
    if args.resume:
        try:
            if args.archive_board:
                operation, profile = args.archive_board
                chat.resume_archive(args.resume, operation, read_request(profile)[0])
            else:
                chat.resume(args.resume)
            if args.manual_copy:
                from .manual_power import resume_copy
                resume_copy(chat,args.manual_copy)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
            parser.error(f"无法恢复原理图或评审包 · {exc}")
    with server(chat) as http:
        print(f"铜契 · http://{HOST}:{PORT}/   配对码 {http.key}", flush=True)
        print("仅限本机。配对码请勿外发。Ctrl+C 停止服务。", flush=True)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
