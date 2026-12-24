"""Execute approved operations in an owned, visible LCEDA window."""
from hashlib import sha256
import json
from time import monotonic

from .contract import digest
from .drawing import invoke, right_edges, store
from .library import EdaError, require
from .live_control import current
from .placement import pins_at
from .workspace import files_of, restore


class Takeover(Exception):
    """Automation stopped without marking a partial drawing as verified."""


def panel():
    raise EdaError("请在专业版铜契插件中启动前台绘制")


def region(job):
    boxes = [f["box"] for f in job["page"]["frames"]]
    if not boxes:
        return None
    return [min(x for x,y,w,h in boxes)-30, max(x+w for x,y,w,h in boxes)+30,
            max(y for x,y,w,h in boxes)+25, min(y-h for x,y,w,h in boxes)-60]


def steps(job, parts, routes, *, initial):
    page = job["page"]
    actions = []
    if initial:
        actions.append(("绘制分区和图纸说明", "connect", dict(
            routes=[], name=job["name"], frames=page["frames"],
            panels=page.get("panels", []), index=page.get("index", []))))
    for part in parts:
        actions.append((f"放置 {part['ref']}  ·  {part['binding']['name']}", "place", dict(parts=[part])))
    for route in routes:
        actions.append(("连接 "+route["net"], "connect", dict(routes=[route], append=True)))
    if initial:
        edges = right_edges(job)
        if edges or not routes:
            actions.append(("对齐标注", "connect", dict(routes=[], append=True, rightEdges=edges)))
        actions[-1][2]["title"] = page.get("titles")
    return actions


def _apply(project, job, prior, stamp, action):
    _, kind, args = action
    response = invoke(project, kind, live=stamp, ids=prior["ids"], **args)
    require(response["page"] == prior["page"], "图页已变化")
    current = response.pop("stamp")
    if kind == "place":
        part, = args["parts"]
        ref = part["ref"]
        shape = job["page"]["shapes"][part["code"]]
        require(response["pins"] == {ref:list(pins_at(part,shape))}
                and set(response["ids"]) == {ref} and ref not in prior["ids"], "实际引脚或位号与预览不符")
        response = dict(page=prior["page"], ids={**prior["ids"],**response["ids"]})
    if kind in ("connect", "move", "refeed"):
        require(response == prior, "图元身份发生变化")
    return response, current


def _checkpoint(project, receipt):
    data = files_of(project.folder)
    sha = digest({name:sha256(raw).hexdigest() for name,raw in data.items()})
    return data, sha, receipt


def perform(project, job, actions, receipt=None, *, start=0, expected=None):
    """Never replay a destructive inverse. Fork the last saved state on undo."""
    require(bool(actions), "没有可执行的步骤")
    total = len(actions)
    board = None if receipt else (job["page"].get("titles") or {}).get("board")
    history, events = [], []
    started = monotonic()
    controller = current.get()
    require(type(start) is int and 0 <= start <= total and
            (not start or receipt and expected and controller), "缺少当前断点身份")
    journal = controller.journal if controller else None
    with (controller.panel() if controller else panel()) as ask:
        if start:
            controller.resume_at(start, actions[start-1][0])
        while True:
            with project.opened(visible=True):
                state = invoke(project, "focus", board=board, region=region(job))
                board = None
                if receipt is None:
                    receipt = dict(ids={},page=state["page"])
                require(receipt["page"] == state["page"], "保存点图页变化")
                if controller:
                    controller.attach(project.folder.name,state["stamp"][1])
                stamp = state["stamp"]
                saved = _checkpoint(project,receipt)
                if expected:
                    require(saved[1]==expected,"打开后断点文件已变化，停止恢复")
                    expected=None
                history.append(saved)
                while True:
                    index = start + len(history)-1
                    if journal and (index or journal.written):
                        journal.save(project.folder, job, actions, index, history[-1])
                    label = actions[index][0] if index < total else "已保存全部步骤，可撤销或重开核验"
                    command = ask(index, total, label)
                    events.append(dict(index=index,command=command,seconds=round(monotonic()-started,2)))
                    if command == "take":
                        store(project.folder,"visual.json",events)
                        raise Takeover(f"已交给你编辑 · {project.folder.name}。自动操作已停止，当前版本未核验。")
                    require(files_of(project.folder) == history[-1][0], "保存文件已变化，停止自动操作")
                    if command in ("undo","finish"):
                        require((command=="undo" and index>start) or (command=="finish" and index==total),
                                "控制步骤无效")
                        invoke(project,"check",live=stamp)
                        store(project.folder,"visual.json",events)
                        break
                    require(command in ("step","run") and index < total, "无效控制指令")
                    receipt,stamp = _apply(project,job,receipt,stamp,actions[index])
                    history.append(_checkpoint(project,receipt))
                    require(sum(len(raw) for data,_,_ in history for raw in data.values()) <= 128_000_000,
                            "保存点超过内存上限，已停止并保留现场")
            if command == "finish":
                project.verify_visible = True
                return project, receipt
            history.pop()
            data,sha,receipt = history.pop()
            previous = project
            project = restore(data,sha)
            store(project.folder,"drawing.json",job)
            for name in ("proposal.json","routes.json"):
                path = previous.folder/name
                if path.exists():
                    require(path.resolve()==path and path.stat().st_nlink==1, "副本元数据异常")
                    store(project.folder,name,json.loads(path.read_text("utf8")))
