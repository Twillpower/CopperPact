"""本机 CLI 适配层，仅创建和操作本轮独占的空工程。"""

from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


class EdaError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise EdaError(message)


class Project:
    def __init__(self):
        self.exe = shutil.which("lceda-pro.exe")
        require(self.exe, "找不到 lceda-pro.exe")
        root = Path.cwd() / "runs"
        root.mkdir(exist_ok=True)
        require(root.resolve() == root, "runs 不可为外部链接")
        self.folder = Path(tempfile.mkdtemp(dir=root, prefix="schematic-"))
        self.path = self.folder / "LoadLab" / "LoadLab.eprj3"
        self.sid = None
        self.seq = 0

    def call(self, *args):
        self.seq += 1
        action = args[0]
        try:
            p = subprocess.run([self.exe, *args], cwd=self.folder, capture_output=True, timeout=150)
            if args[:2] != ("session", "list"):
                (self.folder / f"{self.seq:02}-{action}.json").write_bytes(p.stdout)
            data = json.loads(p.stdout)
        except (ValueError, subprocess.TimeoutExpired, OSError) as e:
            raise EdaError(f"{action} 失败，请检查本机连接和会话") from e
        require(isinstance(data, dict), f"{action} 返回格式错误")
        require(p.returncode == 0 and data.get("ok") is True and "value" in data,
                f"{action} 失败 {str(data.get('error'))[:400]}")
        return data["value"]

    def initialize(self):
        info = self.call("doctor")
        require(all(info.get(k) for k in ("connected", "versionMatch", "resultChannel")), "CLI 未就绪")
        require(self.call("mode", "query")["mode"] == "HALF_OFFLINE", "需本机半离线模式")
        self.path.parent.mkdir()
        # 只在首次打开前写空索引。图页、库及图元完全交给客户端管理。
        self.path.write_text(json.dumps({"name": "LoadLab", "format": "folder", "profile": {
            k: {} for k in ("boards", "schematics", "sheets", "pcbs", "panels", "blockSymbols",
                            "simSchematics", "simulations")}, "config": {}}), encoding="utf8")
        return info["bridgeVersion"]

    def sessions(self):
        return {str(s["sessionId"]): s for s in self.call("session", "list")}

    def guard(self):
        row = self.sessions().get(self.sid, {})
        require(row.get("origin") == "cli" and row.get("headless") is True
                and Path(row.get("path") or "").resolve() == self.path, "会话归属不符")

    @contextmanager
    def opened(self):
        previous = self.sessions()
        result = self.call("open", "--path", self.path.as_posix(), "--headless", "true")
        self.sid = str(result["sessionId"])
        require(self.sid not in previous, "拒绝复用会话")
        try:
            self.guard()
            # 空索引首次打开时客户端自行创建默认板和图页。过早 invoke 可能挂起。
            for _ in range(90):
                if any(self.path.parent.glob("sch/*/*.esch2")):
                    break
                time.sleep(1)
            else:
                raise EdaError("客户端未生成默认图页")
            for _ in range(12):
                ready = self.call("invoke", "--session", self.sid, "--code",
                                  "const p=eda.dmt_Project; return !!(await p.getCurrentProjectInfo())?.uuid"
                                  " && await p.getReadyState(__CLI__.args.path)==='ready';",
                                  "--args", json.dumps({"path": self.path.as_posix()}))
                if ready:
                    break
                time.sleep(1)
            else:
                raise EdaError("工程加载超时")
            yield
        finally:
            self.guard()
            result = self.call("session", "close", "--session", self.sid, "--destroy", "true")
            require(result["status"] == "closed", "请检查隐藏会话")
            self.sid = None

    def invoke(self, script: Path, **args):
        self.guard()
        return self.call("invoke", "--session", self.sid, "--timeout", "120000",
                         "--code-file", script.resolve().as_posix(), "--args", json.dumps(args))
