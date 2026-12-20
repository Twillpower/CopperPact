"""Three-way merge for component translations on managed single-sheet projects."""
from collections import Counter
from copy import deepcopy
from warnings import warn

from .contract import digest, fields
from .drawing import check_receipt, invoke, reopen, store
from .library import EdaError
from .native_locks import check_writable, lock_report
from .notes import note_edits, read_notes
from .records import read_request
from .pageguard import page_groups, page_state
from .preservation import check_saved, edit_details, outside, protected_edits, topology, written_ids
from .reroute import move_terminals
from .shorten import moved_guard, route
from .sheet import ensure, leads, observation_key, position, sheet_content, verify
from .sheet_preview import saved_preview
from .terminals import check_anchors, check_clearance, crossings, edges, ends, saved_guard
from .wire_quality import quality
from .workspace import clone, files_of, fingerprint, run_folder


def _evidence(root):
    """Check the saved run separately from the user's current Circuit files."""
    def read(name):
        file = root / (name + ".json")
        ensure(file.resolve() == file, "记录重定向")
        return read_request(file)[0]

    ensure((root/"report.json").is_file(), "本次工程未完成核验，请从上次核验版重新预览")
    report = read("report")
    ensure(report.get("consistent") is True, "工程未通过核验，请从上次核验版重新预览")
    job, obs, receipt = map(read, ("drawing", "observed", "receipt"))
    try:
        check_receipt(obs, receipt)
        preview = saved_preview(root)
    except EdaError as error:
        raise ValueError("工程证据不完整 · " + str(error)) from error
    if "preview_sha256" in report or "receipt_sha256" in report:
        ensure(report.get("preview_sha256") == preview and report.get("receipt_sha256") == digest(receipt),
               "工程预览或回执与本次报告不符")
        original = report.get("project_sha256")
        ensure(type(original) is str and len(original) == 64 and
               all(c in "0123456789abcdef" for c in original), "缺少有效的原工程摘要")
    else:
        warn("历史报告未绑定预览摘要，仅能检查 PNG 完整性，无法确认图片来源。", RuntimeWarning)
    verified = verify(job, obs)
    if "dividers" in job:
        from .dividers import validate, verify_labels
        checks = validate(job["dividers"], job["parts"])
        names = saved_guard(root, obs)["display_names"]
        ensure(checks == job.get("divider_checks") == report.get("divider_checks") and
               verify_labels(job["dividers"], obs, names) == report.get("divider_labels"),
               "分压断言或实际阻值不符")
    if verified["observation_identity"] == "unbound" and "observation_identity" not in report:
        # Before observation binding, the report still covered both full digests.
        del verified["observation_identity"]
    ensure(verified["consistent"] and all(report.get(k) == v for k,v in verified.items()),
           "工程记录身份或核验结果不匹配")
    proposal = root / "proposal.json"
    if proposal.exists() or proposal.is_symlink():
        ensure(report.get("retained_sha256") == read("proposal").get("retained_sha256"),
               "改版记录缺失或核验未通过")
    return job, obs, receipt, report


def snapshot(folder):
    root = run_folder(folder)
    job, obs, receipt, report = _evidence(root)
    sha = fingerprint(root)
    ensure(sha == report.get("project_sha256"), "工程已修改，请先在副本重新回读")
    return job, obs, receipt, sha


def inspect_locks(folder):
    """Inspect the same verified saved sheet as revise, without opening the editor."""
    job,obs,_,sha = snapshot(folder)
    raw = next(data for name,data in files_of(folder).items() if name.endswith(".esch2"))
    report = lock_report(page_groups(raw,obs["page"]))
    ensure(fingerprint(folder)==sha,"检查时工程发生变化")
    return dict(mode="offline",status="review_required",release_allowed=False,
                project_id=job["project_id"],project_sha256=sha,
                summary=dict(Counter(report["states"].values())),
                parts={p["primitive"]:p["ref"] for p in obs["parts"]},
                wires={w["id"]:w["net"] for w in obs["wires"]},**report)


def index(rows, key):
    result = {row[key]:row for row in rows}
    ensure(len(rows) == len(result) and all(result), "重复或丢失的稳定标识")
    return result


def translate(obs, updates, *, guard=None, job=None, protected=(), follow_labels=False):
    result = deepcopy(obs)
    owners = leads(obs)
    terminals = ends(obs)
    wires = index(result["wires"], "id")
    targets = {}
    locked = set(guard["locked"]) if guard else set()
    moves = []
    for part in result["parts"]:
        ref = part["ref"]
        if ref not in updates:
            continue
        ensure(part["primitive"] not in locked, "器件或其属性已锁定 " + ref)
        ensure(part["primitive"] not in protected, "器件已有人工变动 " + ref)
        target, old = updates[ref], part["at"]
        position(target)
        dx, dy = target[0]-old[0], target[1]-old[1]
        ensure(dx % 5 == 0 and dy % 5 == 0, "增量必须满足 5 单位网格")
        part["at"] = target
        points = part["points"]
        part["points"] = [[x+dx,y+dy] for x,y in part["points"]]
        move = dict(ref=ref, id=part["primitive"], old=old, at=target, wires=[])
        for point, net in zip(points, part["pins"]):
            if net is None:
                continue
            attached = terminals[tuple(point)]
            ensure(len(attached) == 1, "引脚不是唯一末端，需重新布线")
            ident, offset, _ = attached[0]
            w = wires[ident]
            shared = owners[ident] != ref
            ensure(not shared or guard, "共享导线缺少原生保护证据")
            ensure(len(w["line"]) == 4 or guard, "折线缺少原生保护证据")
            ensure(ident not in locked, "导线或其属性已锁定")
            ensure(not guard or ident not in guard.get("blank_net",{}), "含原生空网标的线组只读")
            ensure(not guard or ident not in guard.get("unknown_locks",{}), "导线或网标锁定状态不明")
            ensure(ident not in protected, "导线已有人工变动 " + ident)
            tips = targets.setdefault(ident,{})
            ensure(offset not in tips, "同一末端存在冲突")
            ensure(not tips or (job and guard), "多端移动缺少完整图纸证据")
            tips[offset] = (ref,(point[0]+dx,point[1]+dy))
            if ident not in move["wires"]:
                move["wires"].append(ident)
        if guard:
            attrs = guard["attributes"].get(part["primitive"])
            ensure(attrs and all(a["rotation"] == 0 and a["align"] in (None,"LEFT_BOTTOM","RIGHT_BOTTOM")
                                 for a in attrs.values()), "缺少标注或暂不支持此旋转或对齐方式")
            move["attributes"] = attrs
            for ident in move["wires"]:
                label = guard["labels"].get(ident)
                ensure(not label or label["at"] not in part["points"], "引脚将与网标重叠")
        moves.append(move)
    ensure(len({tuple(p["at"]) for p in result["parts"]}) == len(result["parts"]), "目标位置重复")
    original = index(obs["wires"], "id")
    shifts = {}
    if job and guard and job["page"].get("style")=="functional.v3" and targets:
        shifts = route(job,obs,result,guard,targets,owners,follow_labels)
        guard = moved_guard(guard,shifts)
    else:
        move_terminals(job,obs,result,guard,targets,owners)
    # Every affected component previews the same complete wire. The adapter
    # writes the final geometry once, after moving all participating parts.
    for move in moves:
        move["wires"] = [dict(wires[i],old=original[i]["line"][:]) for i in move["wires"]]
        for wire in move["wires"]:
            if wire["id"] in shifts:
                wire["label"] = shifts[wire["id"]]
    ensure(leads(result) == owners, "移动会改变导线连接归属")
    ensure(crossings(result) == crossings(obs), "移动会改变非连接交叉")
    if guard:
        ensure(topology(result) == topology(obs), "移动会改变接点或端点归属")
        check_anchors(result, guard["labels"])
    return result, moves


def normalized(obs):
    """The editor may reverse or reorder segments within one wire identity."""
    wires = index(obs["wires"], "id")
    for key, wire in wires.items():
        wires[key] = dict(wire, line=edges(wire["line"]))
    return dict(obs, parts=index(obs["parts"], "primitive"), wires=wires)


def expected_guard(guard,moves):
    return moved_guard(guard,{w["id"]:w["label"] for m in moves for w in m["wires"] if "label" in w})


def merge(job, baseline, current, change, *, guard=None, protected=()):
    optional = {"locked_wires","require_known_locks","follow_labels"}
    ensure(type(change) is dict, "改版输入必须为对象")
    fields(change, {"schema","project_id","allow","locked","moves","attempt"} | (optional & change.keys()))
    strict = change.get("require_known_locks",False)
    follow = change.get("follow_labels",False)
    ensure(type(follow) is bool and (not follow or guard and job["page"].get("style")=="functional.v3"),
           "网标随动要求无效或缺少原生证据")
    fixed_wires = change.get("locked_wires",[])
    ensure(type(strict) is bool and type(fixed_wires) is list and
           all(type(i) is str and i for i in fixed_wires) and len(set(fixed_wires)) == len(fixed_wires),
           "原生锁定要求或线组保护清单无效")
    ensure(guard or not (strict or fixed_wires), "当前版缺少原生锁定证据")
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
            if target != now:
                ensure(old == now, "同对象冲突 " + key)
                proposed[ref] = target
    if "project_id" in current or "input_sha256" in current:
        saved = deepcopy(job)
        for part in saved["parts"].values():
            part["at"] = user[part["ref"]]["at"]
        ensure(all(current.get(k) == v for k,v in observation_key(saved).items()), "人工版回读身份不符")
    # A projected move is not a saved observation. Neither the previous input
    # digest nor its project label may be inherited by the predicted sheet.
    baseline, current = sheet_content(baseline), sheet_content(current)
    if guard:
        protected = set(protected) | check_saved(baseline,current,allow_junctions=True)
        frozen = {user[job["parts"][k]["ref"]]["primitive"] for k in locked}
        ensure(set(fixed_wires) <= {w["id"] for w in current["wires"]}, "未知锁定线组")
        ensure(not protected & (frozen | set(fixed_wires)), "锁定对象有人工变动")
        if strict:
            ensure("unknown_locks" in guard and
                   not any(user[ref]["primitive"] in guard["unknown_locks"] for ref in proposed),
                   "目标器件或标注缺少明确的原生锁定状态")
        guard = dict(guard,locked=sorted(set(guard["locked"]) | set(fixed_wires)))
    else:
        expected, _ = translate(baseline, manual)
        ensure(normalized(expected) == normalized(current), "网络、图元身份或范围外内容已变化")
    updated = deepcopy(job)
    for part in updated["parts"].values():
        ref = part["ref"]
        part["at"] = proposed.get(ref, user[ref]["at"])
        x,y,w,h = job["page"]["frames"][part["group"]]["box"]
        u,v = part["at"]
        ensure(x+25<=u<=x+w-25 and y-h+25<=v<=y-45, "移动越过模块边界")
    after, moves = translate(current, proposed, guard=guard, job=updated, protected=protected,
                             follow_labels=follow)
    ensure(verify(updated, after)["consistent"], "预计移动后图纸不一致或引线越界")
    if guard:
        if "states" in guard:
            check_writable(guard,written_ids(moves),strict=strict)
        check_clearance(updated, after, expected_guard(guard,moves))
    return updated, after, moves, manual


def revise(base, current, change, approval=None, *, foreground=False):
    job, baseline, receipt, bsha = snapshot(base)
    active, user, ids, usha = snapshot(current)
    ensure(receipt == ids and active["project_id"] == job["project_id"], "版本身份不符")
    guard, retained, protected = None, None, set()
    comparable, notes = baseline, []
    if job["page"].get("style") == "functional.v3":
        saved_job = deepcopy(job)
        by_ref = index(user["parts"],"ref")
        for part in saved_job["parts"].values():
            part["at"] = by_ref[part["ref"]]["at"]
        ensure(active == saved_job, "当前版更换了设计、布局约束或独立预期")
        guard = saved_guard(current, user)
        state = page_state(current, user["page"])
        original_guard = saved_guard(base,baseline)
        protected = protected_edits(page_state(base, baseline["page"]),state,original_guard,guard)
        if baseline.get("notes") != user.get("notes"):
            notes = note_edits(job["page"],read_notes(base,baseline),read_notes(current,user))
            ensure(all(item["owner"] in protected for item in notes), "独立文本缺少保护证据")
            comparable = dict(baseline,notes=user["notes"])
        check_clearance(active,user,guard)
    updated, expected, moves, kept = merge(job,comparable,user,change,guard=guard,protected=protected)
    proposal = dict(base=bsha, current=usha, baseline=digest(baseline), observed=digest(user),
                    input_sha256=digest(job), change=change, moves=moves, preserved=kept)
    if guard:
        authorized = written_ids(moves)
        retained = outside(state,authorized)
        proposal["native_sha256"] = digest(guard)
        proposal["protected"] = sorted(protected | check_saved(sheet_content(comparable),sheet_content(user),
                                                             allow_junctions=True))
        proposal["manual_edits"] = edit_details(baseline,user,original_guard,guard)
        proposal["manual_edits"]["text"].extend(notes)
        if "states" in guard:
            proposal["lock_summary"] = dict(Counter(guard["states"].values()))
            proposal["target_locks"] = {key:guard["states"][key] for key in sorted(authorized)}
        proposal["native_locked"] = guard["locked"]
        proposal["readonly_blank_net"] = sorted(guard.get("blank_net",{}))
        proposal["quality"] = dict(current=quality(user),proposed=quality(expected))
        proposal["unknown_locks"] = {m["ref"]:guard["unknown_locks"][m["id"]] for m in moves
                                     if m["id"] in guard.get("unknown_locks",{})}
        counts = Counter(w["id"] for m in moves for w in m["wires"])
        proposal["wire_count"] = len(counts)
        proposal["shared_wires"] = sorted(key for key,count in counts.items() if count > 1)
        proposal["retained_sha256"] = digest(retained)
        proposal["rerouted"] = list(dict.fromkeys(w["id"] for m in moves for w in m["wires"]
                                                 if len(w["line"]) > len(w["old"])))
    token = digest(proposal)
    if approval is None:
        return dict(**proposal, approval=token, release_allowed=False, mode="preview", status="review_required")
    ensure(token == approval and moves, "预览已失效或没有新变化")
    project = clone(current, usha)
    version = project.check_host()
    ensure(fingerprint(base) == bsha and fingerprint(current) == usha, "确认后源工程发生变化")
    store(project.folder, "drawing.json", updated)
    store(project.folder, "proposal.json", proposal)
    phase = "移动及保存"
    try:
        if foreground:
            from .visual import perform
            label = "移动 " + "、".join(m["ref"] for m in moves) + " 并调整相连导线"
            project,result = perform(project,updated,[(label,"move",dict(moves=moves))],receipt)
        else:
            with project.opened():
                result = invoke(project, "move", moves=moves, ids=receipt["ids"])
        ensure(result == receipt, "图元或图页身份变化")
        store(project.folder, "receipt.json", receipt)
        phase = "重开核验"
        return reopen(project, updated, receipt, version, expected=expected, guard=expected_guard(guard,moves),
                      retained=retained, authorized=written_ids(moves),
                      sources=[(base,bsha),(current,usha)])
    except (OSError,ValueError) as error:
        raise EdaError(f"{phase}失败 · {project.folder.name} 仅供排查，请从上次核验版重新预览 · {error}") from error


def capture(folder):
    """Refresh a manually saved user version by opening an independent clone only."""
    root = run_folder(folder)
    # The saved evidence must be complete even for a first draw or capture.
    # A user edit legitimately changes Circuit, so clone its *current* bytes.
    job, _, receipt, _ = _evidence(root)
    before = fingerprint(root)
    retained = (page_state(root,receipt["page"])
                if job.get("page",{}).get("style") == "functional.v3" else None)
    project = clone(root, before)
    version = project.check_host()
    store(project.folder, "receipt.json", receipt)
    return reopen(project,job,receipt,version,capture=True,retained=retained,sources=[(root,before)])
