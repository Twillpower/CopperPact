"""本机 CLI 适配层，仅创建和操作本轮独占的空工程。"""

from contextlib import contextmanager
import argparse
from datetime import datetime, timezone
import json
import logging
import os
import re
import sys
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from .contract import digest, fields, string


class EdaError(OSError):
    pass


def require(condition, message):
    if not condition:
        raise EdaError(message)


SEARCH = """
const rows=await eda.lib_Device.search(__CLI__.args.key,undefined,undefined,undefined,100,__CLI__.args.page);
return rows.map(d=>({name:d.name,brand:d.manufacturer,code:d.supplierId,mpn:d.manufacturerId,
  package:d.footprintName,description:d.description,device:d.uuid,footprint:d.footprintUuid,symbol:d.symbolUuid}));
"""


def search(project, key, page=1):
    """Query a bounded public catalog page. Never evaluate catalog text or follow its URLs."""
    require(isinstance(key,str) and re.fullmatch(r"[A-Z0-9]{3,24}",key)
            and type(page) is int and 1 <= page <= 6, "检索词或页码超出范围")
    rows = project._catalog(SEARCH, dict(key=key, page=page))
    require(type(rows) is list and len(rows)<=100 and all(type(r) is dict for r in rows), "系统库响应异常")
    return rows


def _temporary(cause):
    # CLI text can contain catalog data or credentials. Never classify by message.
    if isinstance(cause, subprocess.TimeoutExpired):
        return None if cause.output or cause.stderr else "超时"
    if isinstance(cause, TimeoutError):
        return "超时"
    if isinstance(cause, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return "连接中断"
    return None


def check_log_access(path):
    """Open an existing log without creating, truncating or appending data."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise EdaError("当前进程无法写入专业版日志，请检查运行环境和文件占用，未启动 CLI") from exc
    os.close(fd)


def _check_windows_log():
    if sys.platform != "win32":
        return
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as folders:
            documents, _ = winreg.QueryValueEx(folders, "Personal")
    except OSError:
        return
    check_log_access(Path(os.path.expandvars(documents)) / "LCEDA-Pro" / "logs" / "logs")


class _Bridge:
    def __init__(self):
        self.exe = shutil.which("lceda-pro.exe")
        require(self.exe, "找不到 lceda-pro.exe")
        self.folder = Path.cwd()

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
        _check_windows_log()
        info = self.call("doctor")
        require(info.get("connected") and info.get("versionMatch"), "CLI 未连接或版本不一致")
        require(info.get("resultChannel"), "EDA 结果通道未就绪，请先打开专业版主程序并等待加载完成")
        require(self.call("mode", "query")["mode"] == "HALF_OFFLINE", "需本机半离线模式")
        return info["bridgeVersion"]

    @staticmethod
    def probe_pcb():
        """A host-only probe must not allocate a drawing or open any project."""
        version = _Bridge().check_host()
        require(version.split(".")[:3] == ["4", "1", "128"], "尚未核验此 PCB 桥接版本")
        return version


class Project(_Bridge):
    sid = None
    visible = False
    handoff = False
    verify_visible = False
    catalog_retries = 0
    _stdio = None

    def __init__(self, *, drawing=False):
        super().__init__()
        root = self.folder.resolve(strict=True) / "runs"
        root.mkdir(exist_ok=True)
        require(root.resolve(strict=True) == root, "runs 不可为外部链接")
        self.folder = Path(tempfile.mkdtemp(dir=root, prefix="drawing-" if drawing else "lookup-"))
        name = "Circuit" if drawing else "LibraryProbe"
        self.path = self.folder / name / (name + ".eprj3")

    def initialize(self, *, display_name=None):
        version = self.check_host()
        self.path.parent.mkdir()
        # 只在首次打开前写空索引。图页、库及图元完全交给客户端管理。
        self.path.write_text(json.dumps({"name": display_name or self.path.stem, "format": "folder", "profile": {
            k: {} for k in ("boards", "schematics", "sheets", "pcbs", "panels", "blockSymbols",
                            "simSchematics", "simulations")}, "config": {}}), encoding="utf8")
        return version

    def sessions(self):
        rows = self._stdio.sessions() if self._stdio is not None else self.call("session", "list")
        require(type(rows) is list and all(type(s) is dict and type(s.get("sessionId")) in (int, str)
                and str(s["sessionId"]).strip() for s in rows), "会话列表格式异常")
        sessions = {str(s["sessionId"]): s for s in rows}
        require(len(sessions) == len(rows), "会话标识重复")
        return sessions

    def guard(self):
        row = self.sessions().get(self.sid, {})
        path = row.get("path")
        require(row.get("origin") == "cli" and row.get("headless") is (not self.visible)
                and type(path) is str and Path(path).is_absolute()
                and Path(path).resolve() == self.path, "会话归属不符")
        if self._stdio is not None:
            require(self.visible and not self.handoff and self._stdio.sid == self.sid
                    and row.get("status") == "alive",
                    "前台绘制会话已变化")

    def start_drawing_channel(self):
        """Only a visible, owned drawing may hold a client between steps."""
        from .eda_stdio import connect
        require(self.visible and self.sid and not self.handoff, "缺少独占前台会话")
        if self._stdio is None:
            self._stdio = connect(self.exe, self.folder, self.sid)

    @contextmanager
    def opened(self, *, visible=False, settle=False):
        require(type(visible) is bool and self.sid is None and not self.handoff, "不可复用已交接或活动会话")
        self.visible = visible
        previous = self.sessions()
        layout = None
        if visible:
            from .live_control import current
            control = current.get()
            if control:
                layout = control.layout
                windows = layout.before() if layout else None
        result = self.call("open", "--path", self.path.as_posix(), "--headless", "false" if visible else "true")
        sid = str(result["sessionId"])
        require(sid not in previous, "拒绝复用会话")
        self.sid = sid
        try:
            self.guard()
            if settle:
                # Existing multi-page folders already have sheet files when the editor starts.
                # Avoid issuing the first CLI probe while the renderer is still booting.
                time.sleep(15)
            # 空索引首次打开时客户端自行创建默认板和图页。过早 invoke 可能挂起。
            for _ in range(90):
                if any(self.path.parent.glob("sch/*/*.esch2")):
                    break
                time.sleep(1)
            else:
                raise EdaError("客户端未生成默认图页")
            for _ in range(12):
                self.guard()
                # Existing pages appear immediately on disk during a reopen.
                # Give the bridge the same time to load them as a folio read.
                ready = self.call("invoke", "--session", self.sid, "--timeout", "120000", "--code",
                                  "const p=eda.dmt_Project, q=(await p.getCurrentProjectInfo())?.uuid;"
                                  "if (!q || await p.getReadyState(__CLI__.args.path)!=='ready') return false;"
                                  "if (!await p.waitForReady(q,60000)) return false;"
                                  "const boards=await eda.dmt_Board.getAllBoardsInfo();"
                                  "return !!boards?.[0]?.schematic?.page?.length;",
                                  "--args", json.dumps({"path": self.path.as_posix()}))
                if ready is True:
                    break
                time.sleep(1)
            else:
                raise EdaError("工程加载超时")
            if visible and control:
                control.arranged(layout(self, previous, windows) if layout else None)
            yield
        except BaseException:
            # Preserve a visible working window on interruption or conflicting edits.
            self.handoff = visible
            raise
        finally:
            # Cleanup always uses a fresh CLI check, including after pipe loss.
            link, self._stdio = self._stdio, None
            if link is not None:
                link.close()
            self.guard()
            result = self.call("session", "close", "--session", self.sid, "--destroy",
                               "false" if self.handoff else "true")
            require(result["status"] == "closed", "请检查编辑器会话")
            self.sid = None

    def _catalog(self, script, params):
        """Only these two fixed reads may repeat. Never wrap call() or opened()."""
        require(script is SEARCH or script is LOOKUP, "仅可执行固定查库脚本")
        require(type(self.sid) is str and self.sid.strip() and not self.handoff, "无独占查库会话")
        label = "系统库检索" if script is SEARCH else "系统库详情"

        def scope():
            return self.sid, self.path, self.folder, self.exe, self.visible, self.handoff

        original = scope()
        command = ("invoke", "--session", self.sid, "--timeout", "120000",
                   "--code", script, "--args", json.dumps(params))
        reason = None
        for attempt in (1, 2):
            require(scope() == original, "查库工程或会话已变化")
            try:
                self.guard()
            except (OSError, ValueError, RuntimeError, TypeError):
                raise EdaError("查库会话核验失败，请检查工程归属和本机连接") from None
            require(scope() == original, "查库工程或会话已变化")
            if attempt == 2:
                logging.getLogger(__name__).warning("%s%s，已核验原会话，补试一次", label, reason)
                self.catalog_retries += 1
            try:
                result = self.call(*command)
            except EdaError as exc:
                reason = _temporary(exc.__cause__)
                if not reason:
                    raise EdaError(f"{label}失败，请检查连接、权限和返回格式") from None
                if attempt == 2:
                    raise EdaError(f"{label}第 2 次{reason}，已停止查询") from None
            else:
                require(scope() == original, "查库工程或会话已变化")
                return result

    def query(self, codes):
        codes = tuple(codes)
        rows = self._catalog(LOOKUP, {"codes": codes})
        require(type(rows) is list and len(rows) == len(codes), "返回数量不符")
        require(all(type(row) is dict and row.get("code") == code for row, code in zip(rows, codes)),
                "返回编号不符")
        return rows


LOOKUP = """
const rows = [];
for (const code of __CLI__.args.codes) {
  const d = await eda.lib_Device.getByLcscIds(code);
  const s = d?.symbol, f = d?.footprint;
  const info = s?.uuid && await eda.lib_Symbol.get(s.uuid,s.libraryUuid);
  const names = info?.subPartNames;
  let sym, unitGeometries;
  if (Array.isArray(names) && names.length > 1) {
    if (new Set(names).size !== names.length || names.some(n=>typeof n !== "string" || !n.trim()))
      throw new Error("Invalid subpart names: " + code);
    unitGeometries = Object.create(null);
    sym = {uuid:s.uuid, pins:[]};
    for (const name of names) {
      const unit = await eda.lib_Symbol.getGeometry(s.uuid,s.libraryUuid,name);
      if (!unit || unit.uuid !== s.uuid || !Array.isArray(unit.pins) || !unit.pins.length)
        throw new Error("Missing subpart geometry: " + code + " " + name);
      unitGeometries[name] = unit;
      sym.pins.push(...unit.pins);
    }
  } else {
    sym = s?.uuid && await eda.lib_Symbol.getGeometry(s.uuid,s.libraryUuid);
  }
  const fp = f?.uuid && await eda.lib_Footprint.getGeometry(f.uuid,f.libraryUuid);
  rows.push({code, name:d?.name, device:d?.uuid, symbol:s?.uuid, footprint:f?.uuid,
    package:f?.name, supplier:d?.attributes?.["Supplier Part"],
    pins:sym?.pins?.map(p=>[p.pinNumber,p.pinName]), geometry:sym,
    ...(unitGeometries ? {unitGeometries} : {}),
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


def _symbol_shape(row, binding):
    code = row["code"]
    geometry = row.get("geometry")
    if (not complete(row) or type(binding) is not dict or type(geometry) is not dict
            or any(not re.fullmatch("[a-f0-9]{32}", row[k]) for k in ("device", "symbol", "footprint"))
            or any(row[k] != binding.get(k) for k in ("device", "name", "footprint"))
            or geometry.get("uuid") != row["symbol"] or row.get("supplier", code) != code):
        raise ValueError("符号与器件库身份不一致 " + code)

    roles, pins = binding.get("roles"), geometry.get("pins")
    names = dict(row["pins"])
    if (type(roles) is not list or type(pins) is not list or len(pins) != len(roles)
            or names != {str(i): role for i, role in enumerate(roles, 1)}):
        raise ValueError("符号引脚与器件库不一致 " + code)

    def dimension(value):
        if type(value) not in (int, float) or not -10000 <= value <= 10000:
            raise ValueError("符号坐标无效 " + code)
        return value

    box = geometry.get("bodyBBox")
    keys = ("minX", "minY", "maxX", "maxY")
    fields(box, keys)
    body = [dimension(box[k]) for k in keys]
    left, bottom, right, top = body
    if left >= right or bottom >= top:
        raise ValueError("符号本体边界无效 " + code)

    # Preserve physical numbering even when the symbol stores pins out of order.
    numbered, points = {}, set()
    for pin in pins:
        number = pin.get("pinNumber") if type(pin) is dict else None
        if (type(number) is not str or number in numbered or number not in names
                or names[number] != pin.get("pinName")):
            raise ValueError("符号脚号或名称不匹配 " + code)
        x, y, side = dimension(pin.get("x")), dimension(pin.get("y")), pin.get("side")
        # Some symbols terminate a pin exactly on the body boundary.
        on_edge = (bottom <= y <= top and (side == "left" and x <= left or side == "right" and x >= right)
                   or left <= x <= right and (side == "top" and y >= top or side == "bottom" and y <= bottom))
        if (x, y) in points or not on_edge:
            raise ValueError("符号引脚方向或位置无效 " + code)
        numbered[number] = [x, y, side]
        points.add((x, y))
    return dict(pins=[numbered[str(i)] for i in range(1, len(pins)+1)], body=body)


def symbol_shapes(reports, library):
    """Verify lookup reports offline and expose only relative geometry to layout."""
    if (type(library) is not dict or library.get("schema") != "copperpact.bindings.v1"
            or type(library.get("parts")) is not dict):
        raise ValueError("缺器件库绑定")
    shapes, symbols = {}, {}
    for report in reports:
        fields(report, ("schema", "bridge", "retrieved", "rows", "sha256"))
        if (report["schema"] != "copperpact.library.v1"
                or report["sha256"] != digest({k:v for k,v in report.items() if k != "sha256"})):
            raise ValueError("查库报告版本或摘要不符")
        string(report["bridge"])
        string(report["retrieved"])
        if type(report["rows"]) is not list or not report["rows"]:
            raise ValueError("查库报告无器件")
        seen = set()
        for row in report["rows"]:
            code = row.get("code") if type(row) is dict else None
            if type(code) is not str or not re.fullmatch(r"C[1-9][0-9]{0,11}", code) or code in seen:
                raise ValueError("查库报告编号无效或重复")
            seen.add(code)
            if code not in library["parts"]:
                continue
            shape = _symbol_shape(row, library["parts"][code])
            if code in shapes and (symbols[code] != row["symbol"] or shapes[code] != shape):
                raise ValueError("多份查库报告的符号冲突 " + code)
            shapes[code], symbols[code] = shape, row["symbol"]
    return shapes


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
