"""LCEDA sessions are explicit. Only packaged JavaScript can be invoked."""

from base64 import b64decode
from importlib.resources import as_file, files
import json

from .contract import digest
from .routing import preview_routes, route
from .workspace import fingerprint
from .library import Project, require
from .sheet import design_check, ensure, verify
from .placement import attributes, text_width


def invoke(project, action, **args):
    project.guard()
    data = json.dumps(dict(action=action, **args), separators=(",", ":"))
    require(len(data) + data.count('"') < 28000, "操作数据超过 CLI 单次容量")
    with as_file(files("copperpact").joinpath("sheet.js")) as script:
        result = project.call("invoke", "--session", project.sid, "--timeout", "120000",
                              "--code-file", script.resolve().as_posix(), "--args", data)
    require(isinstance(result, dict), "缺少 EDA 回执")
    require(not result.get("failure"), action + " · " + str(result.get("failure")))
    return result


def store(folder, filename, data):
    with (folder / filename).open("x", encoding="utf8") as target:
        json.dump(data, target, ensure_ascii=False, indent=2)


def right_edges(job):
    """The native value may be shorter than its model. Align on the symbol side."""
    edges = {}
    for part in job["parts"].values():
        if part.get("label_side") == "left":
            shape = job["page"]["shapes"][part["code"]]
            (x,_), _ = attributes(part, shape)
            edges[part["ref"]] = x + text_width(part["ref"])
    return edges


def reopen(project, job, receipt, version, *, expected=None, capture=False, sources=(), guard=None,
           retained=None, authorized=frozenset()):
    with project.opened():
        page = job.get("page", {})
        observed = invoke(project, "read", titles=bool(page.get("titles")),
                          rightAligned=list(right_edges(job)),
                          orientation=page.get("style") == "functional.v3")
    observed["reopened"] = True
    png = b64decode(observed.pop("preview", ""), validate=True)
    require(png.startswith(b"\x89PNG\r\n\x1a\n"), "预览导出失败")
    folder = project.folder
    (folder / "sheet.png").write_bytes(png)
    store(folder, "observed.json", observed)
    require(receipt.get("page") and observed.get("page") == receipt["page"], "重开图页不匹配")
    require(receipt.get("ids") == {p["ref"]: p["primitive"] for p in observed["parts"]}, "图元身份变化")
    if capture:
        by_ref = {p["ref"]: p for p in observed["parts"]}
        for part in job["parts"].values():
            part["at"] = by_ref[part["ref"]]["at"]
        store(folder, "drawing.json", job)
    report = verify(job, observed)
    if expected is not None:
        from .revision import normalized
        require(normalized(expected) == normalized(observed), "存在未授权差异，保留副本待查")
    if guard is not None:
        from .terminals import saved_guard
        require(saved_guard(folder, observed) == guard, "重开后网标、标注或锁定状态变化")
        report["native_sha256"] = digest(guard)
    if retained is not None:
        from .pageguard import page_state
        from .preservation import outside
        saved = outside(page_state(folder,observed["page"]),authorized)
        require(saved == retained, "重开后保护范围内存在原生改动")
        report.update(retained_sha256=digest(saved),retained_groups=len(saved))
    for source, original in sources:
        require(fingerprint(source) == original, "原件摘要已变化")
    report.update(bridge=version, folder=folder.as_posix(), project_sha256=fingerprint(folder))
    store(folder, "report.json", report)
    return report


def draw(job, approval):
    ensure(not design_check(job), "独立预期与电路不一致")
    ensure(approval == digest(job), "确认摘要不符")
    shapes = job["page"].get("shapes")
    parts = list(job["parts"].values())
    title = job["page"].get("titles")
    if shapes:
        parts = [dict(p, anchors=attributes(p,shapes[p["code"]])) for p in parts]
        plan = preview_routes(job)
    project = Project(drawing=True)
    store(project.folder, "drawing.json", job)
    version = project.initialize(display_name=job["project_id"] if title else None)
    with project.opened():
        placement = invoke(project, "place", parts=parts, title=title)
        routes = route(job, placement["pins"])
        if shapes:
            ensure(routes == plan, "实际引脚与离线布线不符")
        store(project.folder, "routes.json", routes)
        receipt = invoke(project, "connect", routes=routes, name=job["name"],
                         rightEdges=right_edges(job),
                         panels=job["page"].get("panels", []),
                         index=job["page"].get("index", []), title=title,
                         ids=placement["ids"], frames=job["page"]["frames"])
    store(project.folder, "receipt.json", receipt)
    return reopen(project, job, receipt, version)
