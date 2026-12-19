"""One checked preview, one fresh project, ordered page receipts, one board netlist."""
from collections import Counter
from base64 import b64decode, b64encode
from io import BytesIO
from zipfile import ZipFile, BadZipFile
import re
from importlib.resources import as_file, files
import json

from .contract import digest
from .drawing import store
from .folio import prepare, verify
from .folio_layout import layout
from .library import Project, EdaError, require
from .sheet_preview import save_preview
from .workspace import fingerprint


def _invoke(project, action, **args):
    project.guard()
    data = json.dumps(dict(action=action, **args), separators=(",",":"))
    require(len(data)+data.count('"')<28000, "图页批次超过 CLI 容量")
    with as_file(files("copperpact").joinpath("folio.js")) as script:
        r = project.call("invoke","--session",project.sid,"--timeout","120000",
                         "--code-file",script.resolve().as_posix(),"--args",data)
    require(type(r) is dict and not r.get("failure"), action+" · "+str(r.get("failure") if isinstance(r,dict) else "无回执"))
    return r


def _lines(page):
    leads = [[p["net"],p["line"],p["label"]] for cell in page["units"] for p in cell["pins"] if p["line"]]
    return leads + page.get("rails",[])


def _wire_groups(page):
    """Keep connected branches together. Equal names alone never join geometry."""
    lines = _lines(page)
    ends = {}
    for i, (net, line, label) in enumerate(lines):
        for point in (tuple(line[:2]), tuple(line[2:])):
            ends.setdefault(point, []).append(i)
    seen = set()
    result = []
    for start, (net, _, _) in enumerate(lines):
        if start in seen:
            continue
        todo, segments, labels = [start], [], []
        while todo:
            i = todo.pop()
            if i in seen:
                continue
            seen.add(i)
            name, line, label = lines[i]
            if name != net:
                raise ValueError("导线端点短接 " + name + " / " + net)
            segments.append(line)
            if label:
                labels.append(label)
            for point in (tuple(line[:2]), tuple(line[2:])):
                todo.extend(ends[point])
        if len(labels)!=1:
            raise ValueError("连通支路应有唯一网标 " + net)
        result.append([net,segments,labels[0]])
    return result


def _part(cell):
    return dict(unit=cell["unit"], ref=cell["ref"], code=cell["code"], at=cell["at"],
                anchor=cell["anchor"], native=cell["native"],
                pins=[[p["number"],p["name"],*p["at"],p["net"] is None] for p in cell["pins"]])


def _key(page, i, receipt):
    return dict(page=receipt["ids"][i], name=page["name"], i=i, schematic=receipt["schematic"])


def _write(project, job):
    pages = job["layout"]
    receipt = _invoke(project,"setup",names=[p["name"] for p in pages])
    receipt.update(physical={},units=[])
    for i, page in enumerate(pages):
        key = _key(page,i,receipt)
        ids = {}
        # Respect the Windows command line and per-invocation time limits.
        for cell_batch in _batches(page["units"]):
            batch = [_part(c) for c in cell_batch]
            for item in batch:
                if item["native"]:
                    item["physicalPins"] = ",".join(sorted(job["parts"][item["ref"]]["pins"]))
            bindings = {p["code"]:[job["library"][p["code"]][k] for k in
                        ("device","symbol","footprint","name")] for p in batch}
            r = _invoke(project,"populate",**key,parts=batch,bindings=bindings)
            require(set(r["ids"])=={p["unit"] for p in batch},"器件创建回执缺失")
            ids.update(r["ids"])
        receipt["units"].append(ids)
        r = _invoke(project,"connect",**key,ids=ids,lines=_wire_groups(page),physical=receipt["physical"],
                    anchors={c["unit"]:c["anchor"] for c in page["units"] if c["native"]},
                    frames=page["frames"],texts=page["texts"])
        receipt["physical"] = r["physical"]
        store(project.folder,f"created-{i+1:02}.json",ids)
    require(set(receipt["physical"])==set(job["parts"]) and
            len(set(receipt["physical"].values()))==len(job["parts"]), "物理器件标识重复或缺失")
    return receipt


def _batches(cells):
    group, size = [], 0
    for cell in cells:
        cost = len(json.dumps(_part(cell)))*1.3+280
        if group and (size+cost>21500 or len(group)>=12):
            yield group
            group,size = [],0
        group.append(cell)
        size += cost
    if group:
        yield group


def _segment(line):
    if len(line)!=4:
        raise ValueError("导线不是单段")
    return tuple(sorted((tuple(line[:2]),tuple(line[2:]))))


def _images(encoded, names):
    """The host exports a ZIP for multiple pages. Never extract vendor paths."""
    if len(names)==1:
        return [encoded]
    try:
        with ZipFile(BytesIO(b64decode(encoded, validate=True))) as z:
            members = z.infolist()
            require(len(members)==len(names) and sum(m.file_size for m in members)<=128_000_000,
                    "图页数量或文件大小不符")
            images = []
            for i, name in enumerate(names,1):
                pattern = rf"[^/\\]+_{i}-{re.escape(name)}_\d{{4}}-\d{{2}}-\d{{2}}\.png"
                candidates = [m for m in members if re.fullmatch(pattern,m.filename)]
                require(len(candidates)==1 and candidates[0].file_size<=32_000_000,
                        "无法唯一确定图页预览 "+name)
                images.append(b64encode(z.read(candidates[0])).decode("ascii"))
            return images
    except (ValueError,BadZipFile,RuntimeError) as e:
        raise EdaError("原生多页预览包无效") from e


def _assemble(project, key, codes, width, row):
    """Re-read ranges of a native multi-page ZIP without sharing mutable editor state."""
    data = bytearray()
    header = {k:v for k,v in row.items() if k not in ("segment","preview")}
    require(header.get("id")==key["page"] and header.get("name")==key["name"],
            "预览分段不属于当前图页")
    total = None
    for part in range(32):
        require(type(row) is dict and set(row)==header.keys() | {"segment","preview"}
                and all(row[k]==v for k,v in header.items()), "预览分段元数据发生变化")
        segment = row["segment"]
        require(type(segment) is dict and set(segment)=={"offset","total"} and
                type(segment["offset"]) is int and segment["offset"]==len(data) and
                type(segment["total"]) is int and 0<segment["total"]<=129_000_000 and
                (total is None or total==segment["total"]), "预览分段偏移或长度不符")
        total = segment["total"]
        try:
            require(type(row["preview"]) is str, "预览分段编码错误")
            block = b64decode(row["preview"], validate=True)
        except ValueError as exc:
            raise EdaError("预览分段编码错误") from exc
        require(block and len(data)+len(block)<=total, "预览分段为空或越界")
        data.extend(block)
        if len(data)==total:
            require(data.startswith(b"PK\x03\x04"), "分段导出需要原生多页预览包")
            # _images checks all names, sizes and per-file CRCs before use.
            return dict(header, preview=b64encode(data).decode("ascii"))
        if part == 31:
            break
        row = _invoke(project, "read", **key, codes=codes, exportPages=True,
                      previewWidth=width, offset=len(data))
    raise EdaError("预览分段超过次数上限")


def _read_page(project, key, codes, export):
    """Retry only an explicit size refusal, never a failed or mutating action."""
    width = 2400
    for attempt in range(3):
        row = _invoke(project, "read", **key, codes=codes, exportPages=export, previewWidth=width)
        if "segment" in row:
            require(export and key["i"]>0, "非末页或单页不应返回分段")
            return _assemble(project, key, codes, width, row)
        if "oversize" not in row:
            return row
        encoded, budget = row.get("encoded"), row.get("budget")
        require(export and row["oversize"] is True and set(row) == {"oversize","encoded","budget"}
                and type(encoded) is int and type(budget) is int and 0 < budget < encoded,
                "无效的预览大小回执")
        require(width > 1200 and attempt < 2, "整套图页预览超出 CLI 返回容量，请减少单次图页内容")
        # Grid density and text can prevent compressed size from scaling as area.
        width = max(1200, min(width * 5 // 6, int(width * 0.95 * (budget / encoded)**0.5)))


def _read(project, job, receipt):
    pages, pictures, raw = [], [], []
    for i,page in enumerate(job["layout"]):
        ids = receipt["units"][i]
        codes = {ids[c["unit"]]:c["code"] for c in page["units"]}
        current = _read_page(project, _key(page,i,receipt), codes, i+1==len(job["layout"]))
        image = current.pop("preview")
        require(current.get("paper")=="Drawing-Symbol_"+page.get("paper","A4"), "重开后图框不符")
        store(project.folder,f"read-{i+1:02}.json",current)
        raw.append(current)
    circuit = _invoke(project,"netlist",ids=receipt["ids"])
    store(project.folder,"netlist.json",circuit)
    if len(raw)>1:
        store(project.folder,"export.json",dict(encoded=image))
    for i, data in enumerate(_images(image,[p["name"] for p in raw]),1):
        pictures.append(save_preview(project.folder,data))
        (project.folder/"sheet.png").rename(project.folder/f"page-{i:02}.png")
    rows = {r["ref"]:r for r in circuit["rows"]}
    require(len(rows)==len(circuit["rows"]), "整板导出位号重复")
    parts = {}
    diagnostics = []
    def check(test, why):
        if not test:
            diagnostics.append(why)
    for ref, r in rows.items():
        pins = {n:net for n,net,name in r["pins"]}
        check(len(pins)==len(r["pins"]),ref+" 重复物理脚")
        check(r["uid"]==receipt["physical"].get(ref),ref+" 物理标识")
        if ref in job["parts"]:
            lib = job["library"][job["parts"][ref]["code"]]
            check({n:name or "" for n,net,name in r["pins"]}=={n:s or "" for n,s in lib["pins"]},ref+" 脚名")
        parts[ref] = dict(code=r["code"],pins=pins)
    for i,(page,current) in enumerate(zip(job["layout"],raw)):
        ids = receipt["units"][i]
        actual = {c["id"]:c for c in current["items"]}
        mark = f"图页 {i+1} "
        check(current["id"]==receipt["ids"][i] and current["title"] is False,mark+"图页身份或图签")
        check(set(actual)==set(ids.values()) and len(actual)==len(current["items"]),mark+"图元集合")
        check(sorted(current["texts"])==sorted(t[:3] for t in page["texts"]),mark+"标题或注释")
        planned = {_segment(line):net for net,line,label in _lines(page)}
        check(Counter(_segment(line) for net,line in current["wires"])==
              Counter(_segment(line) for net,line,label in _lines(page)),mark+"导线端点")
        check(all(not net or net==planned.get(_segment(line)) for net,line in current["wires"]),
              mark+"导线网名")
        units = {}
        for cell in page["units"]:
            ref,unit = cell["ref"],cell["unit"]
            c = actual.get(ids[unit])
            if not c:
                continue
            check(c["ref"]==ref and c["at"]==cell["at"], unit+" 位号或坐标")
            x,y = cell["anchor"]
            fields = c.get("fields",[])
            visible = {k:[v,u,w] for k,v,u,w,t in fields}
            values = {k:t for k,v,u,w,t in fields}
            check(len(fields)==2 and visible=={"Designator":[True,x,y],"Name":[True,x,y-12]}
                  and values["Designator"]==ref and values["Name"] in
                  (job["library"][cell["code"]]["name"],"={Value}","={Manufacturer Part}"),unit+" 标注")
            check(c["uid"]==receipt["physical"][ref],unit+" 原生物理标识")
            check(not cell["native"] or c.get("native")==cell["native"],unit+" 分部")
            check(rows.get(ref,{}).get("footprint")==c["footprint"],unit+" 封装")
            check({n:[name or "",x,y] for n,name,x,y,nc in c["pins"]}==
                  {p["number"]:[p["name"] or "",*p["at"]] for p in cell["pins"]}
                  and len(c["pins"])==len(cell["pins"]),unit+" 符号引脚")
            units[unit] = dict(id=c["id"],pins={n:nc for n,name,x,y,nc in c["pins"]})
        pages.append(dict(name=current["name"],id=current["id"],units=units))
    return dict(project_id=job["project_id"],input_sha256=digest(job),pages=pages,parts=parts,
                drc=circuit["drc"],native=diagnostics,previews=pictures)


def _report(job, observed, mode):
    r = verify(job, observed)
    native = observed.get("native")
    r["checks"]["native"] = native if type(native) is list else ["缺原生图元证据"]
    r["consistent"] = r["consistent"] and not r["checks"]["native"]
    return dict(r,mode=mode,status="review_required" if r["consistent"] else "rejected")


def execute(design, expected, reports, approval=None, observed=None):
    job = prepare(design, expected, reports)
    job["layout"] = layout(job)
    for page in job["layout"]:
        _wire_groups(page)
    stamp = digest(job)
    # Replacing a title symbol alone does not set the editor's rule boundary.
    oversize = [p["name"] for p in job["layout"] if p.get("paper")=="A3"]
    if observed is not None:
        if approval is not None:
            raise ValueError("重放不能同时写入")
        return _report(job,observed,"offline")
    if approval is None:
        return dict(project_id=job["project_id"],input_sha256=stamp,changes=job["layout"],
                    links=job["links"],mode="preview",status="review_required",release_allowed=False,
                    preview_only_pages=oversize)
    if approval!=stamp:
        raise ValueError("多页工程确认摘要不符")
    if oversize:
        raise ValueError("A3 仅支持预览，请拆页、缩短网名或选用原生分部符号 · " + ", ".join(oversize))
    project = Project(drawing=True)
    folder = project.folder
    store(folder,"job.json",job)
    phase = "初始化"
    try:
        version = project.initialize(display_name=job["project_id"])
        phase = "逐页放置与连线"
        with project.opened():
            receipt = _write(project,job)
        store(folder,"receipt.json",receipt)
        phase = "保存重开核对"
        with project.opened():
            observed = _read(project,job,receipt)
        store(folder,"observed.json",observed)
        report = _report(job,observed,"eda")
        report.update(folder=folder.as_posix(),bridge=version,receipt_sha256=digest(receipt),
                      project_sha256=fingerprint(folder,pages=len(job["pages"])))
        store(folder,"report.json",report)
        return report
    except (ValueError,OSError,KeyError,TypeError,IndexError) as err:
        raise EdaError(f"{phase} · {folder.name} · 保留现场，请重新预览 · {err}") from err
