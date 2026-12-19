"""Geometry only. Connectivity to the intended pins is verified separately."""
from collections import defaultdict

from .contract import string
from .sheet import _connected, ensure
from .terminals import crossings, edges


def quality(obs):
    """Measure native WIREs in drawing units, without using layout or net names.

    Each ID must appear once. An unsplit interior crossing is not a vertex.
    Explicit vertices are shared across wire IDs, including branch junctions.
    """
    ensure(type(obs) is dict and type(obs.get("wires")) is list, "缺少原生导线列表")
    seen = set()
    graph = defaultdict(set)
    length = segments = 0
    for wire in obs["wires"]:
        ensure(type(wire) is dict and type(wire.get("line")) is list, "缺少导线几何")
        ident, line = wire.get("id"), wire["line"]
        string(ident)
        ensure(ident not in seen, "重复导线身份 " + ident)
        seen.add(ident)
        ensure(all(type(n) is int or (type(n) is float and n.is_integer()) for n in line),
               "导线坐标须为有限整数 " + ident)
        local = defaultdict(set)
        for a, b in edges(line):
            ensure((a[0] == b[0]) != (a[1] == b[1]), "导线非正交或长度为零 " + ident)
            ensure(b not in graph[a], "重复线段 " + ident)
            graph[a].add(b)
            graph[b].add(a)
            local[a].add(b)
            local[b].add(a)
            length += abs(int(a[0])-int(b[0])) + abs(int(a[1])-int(b[1]))
            segments += 1
        ensure(_connected(local, next(iter(local))) == local.keys(), "线组不连续 " + ident)

    # On each row and column, adjacent endpoints must have no intervening
    # vertex. This also rejects partial overlaps, without rasterizing wires.
    for axis in (0, 1):
        tracks = defaultdict(list)
        for p in graph:
            tracks[p[axis]].append(p)
        for track in tracks.values():
            track.sort()
            for i, p in enumerate(track):
                for q in graph[p]:
                    if p[axis] == q[axis] and p < q:
                        ensure(track[i+1] == q, "导线重叠或接点未分段")

    visited = set()
    bends = junctions = 0
    for p, neighbors in graph.items():
        if p not in visited:
            nodes = _connected(graph, p)
            ensure(sum(len(graph[q]) for q in nodes) == 2*(len(nodes)-1), "导线存在多余回路")
            visited.update(nodes)
        if len(neighbors) == 2:
            a, b = neighbors
            bends += a[0] != b[0] and a[1] != b[1]
        elif len(neighbors) >= 3:
            junctions += 1
    return dict(length=length, segments=segments, bends=bends,
                junctions=junctions, crossings=len(crossings(obs)))
