"""本机 CLI 适配层，仅创建和操作本轮独占的空工程。"""

from contextlib import contextmanager
import argparse
from datetime import datetime, timezone
import json
import re
import sys
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from .contract import digest


class EdaError(OSError):
    pass


def require(condition, message):
    if not condition:
        raise EdaError(message)


class Project:
    def __init__(self, *, drawing=False):
        self.exe = shutil.which("lceda-pro.exe")
        require(self.exe, "找不到 lceda-pro.exe")
        root = Path.cwd() / "runs"
        root.mkdir(exist_ok=True)
        require(root.resolve() == root, "runs 不可为外部链接")
        self.folder = Path(tempfile.mkdtemp(dir=root, prefix="drawing-" if drawing else "lookup-"))
        name = "Circuit" if drawing else "LibraryProbe"
        self.path = self.folder / name / (name + ".eprj3")
        self.sid = None

    def call(self, *args):
        action = args[0]
        try:
            p = subprocess.run([self.exe, *args], cwd=self.folder, capture_output=True, timeout=150)
            data = json.loads(p.stdout)
        except (ValueError, subprocess.TimeoutExpired, OSError) as e:
            raise EdaError(f"{action} 失败，请检查本机连接和会话") from e
        require(isinstance(data, dict), f"{action} 返回格式错误")
        require(p.returncode == 0 and data.get("ok") is True and "value" in data,
                f"{action} 失败，请检查连接和授权")
        return data["value"]

    def check_host(self):
        info = self.call("doctor")
        require(all(info.get(k) for k in ("connected", "versionMatch", "resultChannel")), "CLI 未就绪")
        require(self.call("mode", "query")["mode"] == "HALF_OFFLINE", "需本机半离线模式")
        return info["bridgeVersion"]

    def initialize(self):
        version = self.check_host()
        self.path.parent.mkdir()
        # 只在首次打开前写空索引。图页、库及图元完全交给客户端管理。
        self.path.write_text(json.dumps({"name": self.path.stem, "format": "folder", "profile": {
            k: {} for k in ("boards", "schematics", "sheets", "pcbs", "panels", "blockSymbols",
                            "simSchematics", "simulations")}, "config": {}}), encoding="utf8")
        return version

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
                self.guard()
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

    def query(self, codes):
        self.guard()
        return self.call("invoke", "--session", self.sid, "--timeout", "120000",
                         "--code", LOOKUP, "--args", json.dumps({"codes": codes}))


LOOKUP = """
const rows = [];
for (const code of __CLI__.args.codes) {
  const d = await eda.lib_Device.getByLcscIds(code);
  const s = d?.symbol, f = d?.footprint;
  const sym = s?.uuid && await eda.lib_Symbol.getGeometry(s.uuid,s.libraryUuid);
  const fp = f?.uuid && await eda.lib_Footprint.getGeometry(f.uuid,f.libraryUuid);
  rows.push({code, name:d?.name, device:d?.uuid, symbol:s?.uuid, footprint:f?.uuid,
    package:f?.name, supplier:d?.attributes?.["Supplier Part"],
    pins:sym?.pins?.map(p=>[p.pinNumber,p.pinName]),
    pads:fp?.pads?.map(p=>p.padNumber ?? p.number)});
}
return rows;
"""


def lookup(codes):
    if (not 1 <= len(codes) <= 16 or not all(re.fullmatch(r"C[1-9][0-9]{0,11}", c) for c in codes)
            or len(set(codes)) != len(codes)):
        raise ValueError("需要 1 到 16 个互异的公开商城编号")
    project = Project()
    version = project.initialize()
    with project.opened():
        rows = project.query(codes)
    require(isinstance(rows, list) and len(rows) == len(codes), "返回数量不符")
    for code, row in zip(codes, rows):
        require(isinstance(row, dict) and row.get("code") == code, "返回编号不符")
    report = dict(schema="copperpact.library.v1", bridge=version, rows=rows,
                  retrieved=datetime.now(timezone.utc).isoformat())
    return dict(report, sha256=digest(report))


def complete(row):
    if not all(isinstance(row.get(k), str) and row[k].strip()
               for k in ("code", "name", "device", "symbol", "footprint")):
        return False
    pins, pads = row.get("pins"), row.get("pads")
    if not isinstance(pins, list) or not pins or not isinstance(pads, list):
        return False
    if not all(isinstance(p, list) and len(p) == 2 and
               all(isinstance(v, str) and v.strip() for v in p) for p in pins):
        return False
    return (all(isinstance(n, str) and n.strip() for n in pads)
            and sorted(p[0] for p in pins) == sorted(pads)
            and len(pads) == len(set(pads)))


def main():
    parser = argparse.ArgumentParser(description="真实查库，仅使用本次新建的隐藏空工程")
    parser.add_argument("codes", nargs="+")
    try:
        report = lookup(parser.parse_args().codes)
        print(json.dumps(report, ensure_ascii=False))
        return 0 if all(map(complete, report["rows"])) else 5
    except ValueError as exc:
        parser.error(str(exc))
    except (OSError, KeyError, TypeError, AttributeError) as exc:
        print("查库中止，请检查临时会话和客户端", exc, file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
