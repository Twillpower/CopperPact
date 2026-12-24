"""LCEDA sessions are explicit. Only packaged JavaScript can be invoked."""

from importlib.resources import as_file, files
import json

from .contract import digest
from .routing import preview_routes, route
from .workspace import fingerprint, run_folder
from .library import EdaError, Project, require
from .sheet import design_check, ensure, observation_key, sheet_content, verify
from .sheet_preview import save_preview, saved_preview
from .placement import attributes, text_width


def invoke(project, action, **args):
    if action == "focus" and project.visible:
        project.start_drawing_channel()
    project.guard()
    data = json.dumps(dict(action=action, **args), separators=(",", ":"))
    require(len(data) + data.count('"') < 28000, "操作数据超过 CLI 单次容量")
    if project._stdio is not None:
        result = project._stdio.sheet(project.sid, data)
    else:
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


def check_receipt(observed, receipt):
    """Use the same page and identity checks on the live and archived readback."""
    require(type(receipt) is dict and type(receipt.get("page")) is str and receipt["page"].strip()
            and observed.get("page") == receipt["page"] and type(observed.get("pages")) is int
            and observed["pages"] == 1, "重开图页缺失或不匹配")
    require(type(observed.get("drc")) is list, "缺少原生规则结果")
    parts = observed.get("parts")
    require(type(parts) is list and parts and all(
        type(p) is dict and all(type(p.get(k)) is str and p[k].strip() for k in ("ref","primitive"))
        for p in parts), "缺少原生器件身份")
    ids = {p["ref"]:p["primitive"] for p in parts}
    require(len(parts) == len(ids) == len(set(ids.values())) and receipt.get("ids") == ids,
            "图元身份变化")


def reopen(project, job, receipt, version, **checks):
    """Publish evidence only for a fresh run. Keep failed copies for diagnosis."""
    folder = project.folder
    try:
        for name in ("sheet.png", "observed.json", "report.json"):
            path = folder / name
            require(not path.exists() and not path.is_symlink(), "拒绝复用已有证据 " + name)
        return _reopen(project, job, receipt, version, **checks)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        raise EdaError(f"重开核验失败 · {folder.name} 仅供排查，请从已确认输入或上次核验版重试 · {error}") from error


def _reopen(project, job, receipt, version, *, expected=None, capture=False, sources=(), guard=None,
            retained=None, authorized=frozenset(), module_guard=None, added_wires=None):
    with (project.opened(visible=True) if getattr(project,"verify_visible",False) else project.opened()):
        page = job.get("page", {})
        observed = invoke(project, "read", titles=bool(page.get("titles")),
                          rightAligned=list(right_edges(job)),
                          orientation=page.get("style") == "functional.v3")
        if getattr(project,"verify_visible",False):
            # Detach the bridge, leaving the reopened drawing in the native editor.
            project.handoff = True
    observed = dict(observed, reopened=True)
    folder = project.folder
    preview = save_preview(folder, observed.pop("preview", None))
    check_receipt(observed, receipt)
    if capture:
        by_ref = {p["ref"]: p for p in observed["parts"]}
        for part in job["parts"].values():
            part["at"] = by_ref[part["ref"]]["at"]
        store(folder, "drawing.json", job)
    # Bind only after applying the saved positions. Never overwrite contradictory
    # identity fields in the host response with the values we expected.
    observed = {**observation_key(job), **observed}
    store(folder, "observed.json", observed)
    report = verify(job, observed)
    if job.get("page",{}).get("modular"):
        from .module_change import readback, wire_ids, native, check_labels
        if module_guard is None:
            wire_ids(job,observed)
            _,guard_data,retired = native(folder,observed)
            ensure(not retired,"初版包含删除记录")
            check_labels(job,observed,guard_data)
        else:
            report.update(readback(folder,job,observed,*module_guard))
    if "dividers" in job:
        from .dividers import verify_labels
        from .terminals import saved_guard
        names = saved_guard(folder, observed)["display_names"]
        report["divider_labels"] = verify_labels(job["dividers"], observed, names)
        report["divider_checks"] = job["divider_checks"]
    if expected is not None:
        from .revision import normalized
        require(normalized(expected) == normalized(sheet_content(observed)), "存在未授权差异，保留副本待查")
    if guard is not None:
        from .terminals import saved_guard
        require(saved_guard(folder, observed) == guard, "重开后网标、标注或锁定状态变化")
        report["native_sha256"] = digest(guard)
    if retained is not None:
        from .pageguard import page_state
        from .preservation import outside
        if added_wires is not None:
            from .filter_edit import additions
            authorized = authorized | additions(observed,*added_wires)
        saved = outside(page_state(folder,observed["page"]),authorized)
        require(saved == retained, "重开后保护范围内存在原生改动")
        report.update(retained_sha256=digest(saved),retained_groups=len(saved))
    for source, original in sources:
        require(fingerprint(source) == original, "原件摘要已变化")
    folder = run_folder(folder)
    require(saved_preview(folder) == preview, "预览落盘核对失败")
    report.update(bridge=version, folder=folder.as_posix(), project_sha256=fingerprint(folder),
                  preview_sha256=preview, receipt_sha256=digest(receipt))
    store(folder, "report.json", report)
    return report


def draw(job, approval, *, foreground=False):
    ensure(not design_check(job), "独立预期与电路不一致")
    ensure(approval == digest(job), "确认摘要不符")
    shapes = job["page"].get("shapes")
    parts = list(job["parts"].values())
    title = job["page"].get("titles")
    if shapes:
        parts = [dict(p, anchors=attributes(p,shapes[p["code"]])) for p in parts]
        plan = preview_routes(job)
    ensure(not foreground or shapes, "前台放置需要已核验的符号几何")
    project = Project(drawing=True)
    store(project.folder, "drawing.json", job)
    version = project.initialize(display_name=job["project_id"] if title else None)
    if foreground:
        from .visual import perform, steps
        store(project.folder, "routes.json", plan)
        project, receipt = perform(project, job, steps(job, parts, plan, initial=True))
        store(project.folder, "receipt.json", receipt)
        return reopen(project, job, receipt, version)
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
