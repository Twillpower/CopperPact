"""Three-way comparison of an original and an independently saved schematic."""
from collections import defaultdict

from .sheet import ensure, leads
from .terminals import crossings, edges, ends


def topology(obs):
    """Collapse only unpinned bends. Keep pin identity, junctions and all free ends."""
    pins = {tuple(point):(part["primitive"],i) for part in obs["parts"]
            for i,point in enumerate(part["points"])}
    terms = ends(obs)
    result = {}
    for wire in obs["wires"]:
        graph = defaultdict(set)
        for a,b in edges(wire["line"]):
            graph[a].add(b)
            graph[b].add(a)
        stops = {p:pins.get(p,p) for p in graph
                 if p in pins or len(graph[p]) != 2 or len(terms[p]) != 2}
        links = set()
        for origin in stops:
            for node in graph[origin]:
                prior = origin
                while node not in stops:
                    prior,node = node,next(iter(graph[node]-{prior}))
                links.add(frozenset((stops[origin],stops[node])))
        result[wire["id"]] = (wire["net"],links)
    return result


def _internal_taps(obs, terms):
    pins = {tuple(p) for part in obs["parts"] for p in part["points"]}
    return {p for p, rows in terms.items()
            if p not in pins and len(rows) == 3 and len({row[0] for row in rows}) == 1}


def _match_taps(groups, moving):
    """Name a moving T by the three sets of fixed stops reached along its arms."""
    result = {}
    for ident, (net, links) in groups.items():
        graph = defaultdict(set)
        for a, b in links:
            graph[a].add(b)
            graph[b].add(a)
        names = {}
        for tap in graph.keys() & moving:
            arms = set()
            for neighbor in graph[tap]:
                stops = set()
                pending = [(tap, neighbor)]
                # leads() has established a tree. Stop at a pin, fixed junction
                # or WIRE boundary, never using a bend as a branch identity.
                while pending:
                    prior, point = pending.pop()
                    if point in moving:
                        pending.extend((point, q) for q in graph[point] if q != prior)
                    else:
                        stops.add(point)
                ensure(stops, "无法确定人工版接点支路")
                arms.add(frozenset(stops))
            ensure(len(arms) == 3, "人工版接点支路不唯一")
            names[tap] = frozenset(arms)
        ensure(len(set(names.values())) == len(names), "人工版接点归属不唯一")
        result[ident] = net, {frozenset(names.get(p, p) for p in link) for link in links}
    return result


def check_saved(baseline, current, *, allow_junctions=False):
    """Compare saved paths. Only verified native edits may relocate internal T nodes."""
    ensure(type(allow_junctions) is bool, "人工版接点检查选项无效")
    for obs in (baseline, current):
        leads(obs)
        ids = [p.get("primitive") for p in obs["parts"]] + [w["id"] for w in obs["wires"]]
        ensure(all(type(i) is str and i for i in ids) and len(ids) == len(set(ids)),
               "人工版图元身份不唯一")
    ensure(crossings(baseline) == crossings(current), "人工版非连接交叉变化")
    old, new = topology(baseline), topology(current)
    before, after = ends(baseline), ends(current)
    if allow_junctions and old != new:
        a = _internal_taps(baseline, before)
        b = _internal_taps(current, after)
        # A T still at the original point cannot exchange branches with another T.
        old, new = _match_taps(old, a - b), _match_taps(new, b - a)
    ensure(old == new, "人工版线组、端点、接点或网名改变")
    def stable(obs):
        return dict(obs, parts={p["primitive"]:dict(p,at=None,points=None) for p in obs["parts"]},
                    wires={w["id"]:dict(w,line=None) for w in obs["wires"]})
    ensure(stable(baseline) == stable(current), "人工版存在未支持的器件或图页变化")
    parts = {p["primitive"]:p for p in baseline["parts"]}
    changed = set()
    for p in current["parts"]:
        old = parts[p["primitive"]]
        dx,dy = (a-b for a,b in zip(p["at"],old["at"]))
        ensure(dx%5 == dy%5 == 0 and p["points"] == [[x+dx,y+dy] for x,y in old["points"]],
               "人工版引脚未按器件平移 " + p["ref"])
        if dx or dy:
            changed.add(p["primitive"])
    old_lines = {w["id"]:edges(w["line"]) for w in baseline["wires"]}
    edited = {w["id"] for w in current["wires"] if edges(w["line"]) != old_lines[w["id"]]}
    # A shared native vertex also belongs to the incident neighboring groups.
    # Neither a remote equal net name nor a non-connecting crossing is a join.
    for terms in (before, after):
        for rows in terms.values():
            if any(row[0] in edited for row in rows):
                changed.update(row[0] for row in rows)
    return changed


def protected_edits(base, current, original, saved):
    """Supported saved edits stay read-only, including changed styles and added locks."""
    ensure(base.keys() == current.keys(), "原生图元增删或身份变化")
    changed = {key for key in current if current[key] != base[key]}
    # An inherited name can change in a DEVICE document outside the saved page.
    old_names, new_names = original.get("display_names",{}), saved.get("display_names",{})
    changed.update(key for key in old_names.keys() | new_names.keys()
                   if old_names.get(key) != new_names.get(key))
    ensure(set(original["locked"]) <= set(saved["locked"]) and
           not changed.intersection(original["locked"]), "人工版解锁或修改了锁定对象")
    for field in ("labels","attributes"):
        before,after = original[field],saved[field]
        ensure(before.keys() == after.keys(), "标注集合变化")
        for key,item in before.items():
            if field == "labels":
                ensure((item["id"],item["net"]) == (after[key]["id"],after[key]["net"]),
                       "网标身份或网络变化")
            else:
                ensure(all(item[k]["id"] == after[key][k]["id"] for k in item), "标注身份变化")
            if item != after[key]:
                changed.add(key)
    return changed


def edit_details(baseline, current, original, saved):
    """Explain independently shifted attributes, net anchors and manual path changes."""
    text, paths = [], []
    parts = {p["primitive"]:p for p in current["parts"]}
    for owner,fields in sorted(saved["attributes"].items()):
        for key,attr in sorted(fields.items()):
            old = original["attributes"][owner][key]
            if old!=attr:
                text.append(dict(owner=owner,ref=parts[owner]["ref"],field=key,id=attr["id"],
                                 old_offset=old["offset"],offset=attr["offset"],
                                 at=[a+b for a,b in zip(parts[owner]["at"],attr["offset"])]))
    before = {w["id"]:w for w in baseline["wires"]}
    old_terms,new_terms = ends(baseline),ends(current)
    def taps(terms,key):
        return sorted([list(p) for p,rows in terms.items()
                       if len(rows)>=3 and any(i==key for i,_,_ in rows)])
    for wire in current["wires"]:
        key = wire["id"]
        label = saved["labels"].get(key)
        if label and original["labels"][key]!=label:
            text.append(dict(owner=key,field="NET",id=label["id"],net=label["net"],
                             old=original["labels"][key]["at"],at=label["at"]))
        line = before[key]["line"]
        if edges(line)!=edges(wire["line"]):
            paths.append(dict(id=key,net=wire["net"],old_segments=len(line)//4,
                              segments=len(wire["line"])//4,old_junctions=taps(old_terms,key),
                              junctions=taps(new_terms,key)))
    return dict(text=text,paths=paths)


def written_ids(moves):
    return {m["id"] for m in moves} | {w["id"] for m in moves for w in m["wires"]}


def outside(state, approved):
    ensure(approved <= state.keys(), "目标图元无法唯一寻址")
    return {key:value for key,value in state.items() if key not in approved}
