"""Three-way merge for component translations on managed single-sheet projects."""
from copy import deepcopy

from .contract import digest, fields
from .drawing import invoke, reopen, store
from .records import read_request
from .sheet import ensure, leads, position, verify
from .workspace import clone, fingerprint, run_folder


def snapshot(folder):
    root = run_folder(folder)
    def read(name):
        file = root / (name + ".json")
        ensure(file.resolve() == file, "记录重定向")
        return read_request(file)[0]

    job, obs, receipt, report = map(read, ("drawing", "observed", "receipt", "report"))
    ensure(report["input_sha256"] == digest(job) and report["observed_sha256"] == digest(obs)
           and receipt["page"] == obs["page"] and receipt["ids"] ==
           {p["ref"]: p["primitive"] for p in obs["parts"]}, "工程记录身份不匹配")
    ensure(report.get("consistent") is True and verify(job, obs)["consistent"], "工程证据不完整")
    sha = fingerprint(root)
    ensure(sha == report.get("project_sha256"), "工程已修改，请先在副本重新回读")
    return job, obs, receipt, sha


def index(rows, key):
    result = {row[key]:row for row in rows}
    ensure(len(rows) == len(result) and all(result), "重复或丢失的稳定标识")
    return result


def translate(obs, updates):
    result = deepcopy(obs)
    owners = leads(obs)
    moves = []
    for part in result["parts"]:
        ref = part["ref"]
        if ref not in updates:
            continue
        target, old = updates[ref], part["at"]
        position(target)
        dx, dy = target[0]-old[0], target[1]-old[1]
        ensure(dx % 5 == 0 and dy % 5 == 0, "增量必须满足 5 单位网格")
        part["at"] = target
        points = part["points"]
        part["points"] = [[x+dx,y+dy] for x,y in part["points"]]
        move = dict(ref=ref, id=part["primitive"], old=old, at=target, wires=[])
        for w in result["wires"]:
            if owners[w["id"]] == ref:
                line = w["line"]
                # Keep the far endpoint anchored to its existing label or power flag.
                ensure(len(line) == 4, "折线需要单独布线确认")
                x,y,u,v = line
                ensure((x == u and dx == 0) or (y == v and dy == 0), "只支持沿原引线移动")
                if [x,y] in points:
                    changed = [x+dx,y+dy,u,v]
                else:
                    changed = [x,y,u+dx,v+dy]
                a,b,c,d = changed
                ensure((a-c)*(x-u)+(b-d)*(y-v)>0 and 5 <= abs(a-c)+abs(b-d) <= 75,
                       "引线长度或方向越界")
                w["line"] = changed
                move["wires"].append(dict(w, old=line))
        ensure(len(move["wires"]) == sum(n is not None for n in part["pins"]), "共享导线需重新布线")
        moves.append(move)
    ensure(len({tuple(p["at"]) for p in result["parts"]}) == len(result["parts"]), "目标位置重复")
    ensure(leads(result) == owners, "移动会改变导线连接归属")
    return result, moves


def normalized(obs):
    """The editor may reverse a straight segment. Keep its ID, net and both ends."""
    wires = index(obs["wires"], "id")
    for key, wire in wires.items():
        line = wire["line"]
        if len(line) == 4 and line[:2] > line[2:]:
            wires[key] = dict(wire, line=line[2:] + line[:2])
    return dict(obs, parts=index(obs["parts"], "primitive"), wires=wires)


def merge(job, baseline, current, change):
    fields(change, ("schema", "project_id", "allow", "locked", "moves", "attempt"))
    ensure(change["schema"] == "copperpact.moves.v1" and change["project_id"] == job["project_id"],
           "改版所属项目或版本不符")
    ensure(type(change["attempt"]) is int and 1 <= change["attempt"] <= 3, "已达三轮修正上限")
    for k in ("allow", "locked"):
        keys = change[k]
        ensure(type(keys) is list and all(type(x) is str and x in job["parts"] for x in keys)
               and len(set(keys)) == len(keys), "未知或重复的保护范围")
    allow, locked, wanted = set(change["allow"]), set(change["locked"]), change["moves"]
    ensure(type(wanted) is dict and wanted and not allow & locked and wanted.keys() <= allow,
           "改动越界或涉及锁定对象")
    ensure(verify(job, baseline)["consistent"], "基线不完整")
    user = index(current["parts"], "ref")
    proposed, manual = {}, {}
    for key, part in job["parts"].items():
        ref, old = part["ref"], part["at"]
        ensure(ref in user, "人工版缺器件")
        now = user[ref]["at"]
        if old != now:
            ensure(key not in locked, "锁定对象被移动 " + key)
            manual[ref] = now
        if key in wanted:
            target = wanted[key]
            position(target)
            if target != old and target != now:
                ensure(old == now, "同对象冲突 " + key)
                proposed[ref] = target
    expected, _ = translate(baseline, manual)
    ensure(normalized(expected) == normalized(current), "网络、图元身份或范围外内容已变化")
    after, moves = translate(current, proposed)
    updated = deepcopy(job)
    for part in updated["parts"].values():
        ref = part["ref"]
        part["at"] = proposed.get(ref, user[ref]["at"])
        x,y,w,h = job["page"]["frames"][part["group"]]["box"]
        u,v = part["at"]
        ensure(x+25<=u<=x+w-25 and y-h+25<=v<=y-45, "移动越过模块边界")
    ensure(verify(updated, after)["consistent"], "预计移动后图纸不一致或引线越界")
    return updated, after, moves, manual


def revise(base, current, change, approval=None):
    job, baseline, receipt, bsha = snapshot(base)
    active, user, ids, usha = snapshot(current)
    ensure(receipt == ids and active["project_id"] == job["project_id"], "版本身份不符")
    updated, expected, moves, kept = merge(job, baseline, user, change)
    proposal = dict(base=bsha, current=usha, baseline=digest(baseline), observed=digest(user),
                    input_sha256=digest(job), change=change, moves=moves, preserved=kept)
    token = digest(proposal)
    if approval is None:
        return dict(**proposal, approval=token, release_allowed=False, mode="preview", status="review_required")
    ensure(token == approval and moves, "预览已失效或没有新变化")
    project = clone(current, usha)
    version = project.check_host()
    ensure(fingerprint(base) == bsha and fingerprint(current) == usha, "确认后源工程发生变化")
    store(project.folder, "drawing.json", updated)
    store(project.folder, "proposal.json", proposal)
    with project.opened():
        result = invoke(project, "move", moves=moves, ids=receipt["ids"])
        ensure(result == receipt, "图元或图页身份变化")
    store(project.folder, "receipt.json", receipt)
    return reopen(project, updated, receipt, version, expected=expected, sources=[(base,bsha),(current,usha)])


def capture(folder):
    """Refresh a manually saved user version by opening an independent clone only."""
    root = run_folder(folder)
    def read(name):
        path = root / (name + ".json")
        ensure(path.resolve() == path, "记录重定向")
        return read_request(path)[0]
    job, receipt = read("drawing"), read("receipt")
    before = fingerprint(root)
    project = clone(root, before)
    version = project.check_host()
    store(project.folder, "receipt.json", receipt)
    return reopen(project, job, receipt, version, capture=True, sources=[(root, before)])
