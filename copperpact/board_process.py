"""Conditional fabrication review. No implicit factory, host, file lookup or authorization."""
from copy import deepcopy
from dataclasses import dataclass
from io import BytesIO
from itertools import combinations
from math import hypot, pi
from zipfile import ZipFile

from .board_assembly import inspect_assembly
from .board_layers import _parse, _track_nets, verify_layers
from .board_native import _drills, _records
from .contract import fields, digest, string
from .pcb_rules import _box_gap, _line_gap
from .sheet import ensure


def profile(choice):
    """Reference conditions and conservative project budgets, see docs/board-process.md."""
    minima = dict(line=100, clearance=100, smd_gap=150, smd_size=250, edge=200, drill=150,
                  pth_ring=250, via_ring=75, pth_gap=450, via_gap=200, via_track=200, pth_track=280,
                  mask_web=100, mask_track=90, silk_line=150, silk_mask=150, text=1000)
    if choice == "jlc-green-1oz":
        return dict(schema="copperpact.process.v1", unit="um", source="https://jlcpcb.com/capabilities/pcb-capabilities",
                    revision="2026-12-23", conditions="FR-4 / 2L / 1.6 mm / 1 oz / green / routed",
                    minimum=minima, max_drill=6300, mask_budget_nm=1000, stencil=120, area_permille=660)
    fields(choice, ("schema", "unit", "source", "revision", "conditions", "minimum", "max_drill",
                    "mask_budget_nm", "stencil", "area_permille"))
    fields(choice["minimum"], minima)
    for key in ("source", "revision", "conditions"):
        string(choice[key])
    ensure(choice["schema"] == "copperpact.process.v1" and choice["unit"] == "um" and
           all(type(v) is int and 0 < v <= 10**6 for v in (*choice["minimum"].values(),
               choice["max_drill"], choice["stencil"], choice["area_permille"])) and
           type(choice["mask_budget_nm"]) is int and 0 <= choice["mask_budget_nm"] <= 10**6 and
           choice["max_drill"] >= choice["minimum"]["drill"], "工艺条件缺失或数值无效")
    return deepcopy(choice)


@dataclass(frozen=True)
class _Shape:
    # A round rectangle is its inner rectangle dilated by a disk. A circle
    # has a point core and a track has a segment core.
    key: str
    net: str | None
    box: tuple
    radius: float
    axis: tuple = ()

    def bounds(self):
        l, b, r, t = self.box
        d = self.radius
        return l-d, b-d, r+d, t+d

    def gap(self, other):
        if self.axis and other.axis:
            value = _line_gap(*self.axis, *other.axis)
        elif self.axis or other.axis:
            line, rect = (self, other) if self.axis else (other, self)
            l, b, r, t = rect.box
            corners = [(l,b), (r,b), (r,t), (l,t)]
            value = 0 if any(l <= x <= r and b <= y <= t for x,y in line.axis) else min(
                _line_gap(*line.axis, a, c) for a,c in zip(corners, corners[1:] + corners[:1]))
        else:
            value = _box_gap(self.box, other.box)
        return value - self.radius - other.radius

    def covers(self, inner):
        # Signed distance from the most exposed corner of the inner core.
        l, b, r, t = self.box
        x, y, u, v = inner.box
        dx, dy = max(l-x, u-r), max(b-y, v-t)
        return self.radius-inner.radius - (hypot(max(dx, 0), max(dy, 0)) + min(0, max(dx, dy)))


def _flash(key, net, point, tool):
    x, y = map(float, point)
    kind, width, height, radius = tool
    w, h = float(width)/2, float(height)/2
    rad = min(w, h) if kind in ("circle", "oval") else float(radius)
    a, b = w-rad, h-rad
    ensure(min(a,b) >= 0, "光圈圆角超出边界")
    return _Shape(key, net, (x-a, y-b, x+a, y+b), rad)


def _ratio(tool, thickness):
    kind, w, h, _ = tool
    a, b = float(w), float(h)
    diameter = min(a,b) if kind in ("circle","oval") else 0
    area = a*b - (1-pi/4)*diameter**2
    perimeter = 2*(a+b)-(4-pi)*diameter
    return area / (perimeter*thickness)


def _measure(board, data, config):
    """Use the grid only for identity. All distances use the source 4.5 positions."""
    values = {}
    def sample(rule, value, *owners, maximum=False):
        if rule not in values or (value > values[rule][0] if maximum else value < values[rule][0]):
            values[rule] = (value, owners)

    with ZipFile(BytesIO(data)) as z:
        raw = {n.split(".")[-1].upper():z.read(n) for n in z.namelist()
               if n.split(".")[-1].upper() in ("GTL","GTS","GBL","GBS","GTP")
               or n.upper() == "DRILL_PTH_THROUGH.DRL"}
    holes = []
    for x,y,d in _drills(raw["DRL"], precise=True).elements() if "DRL" in raw else ():
        holes.append((tuple(map(round,(x,y))), tuple(map(float,(x,y))), float(d)))
    vias = {(x,y): n for n,x,y,_,_ in board["vias"]}
    w,h = board["board"][2:]
    pads = {tuple(p["at"]):p for p in board["pads"]}
    ensure(len(pads)+len(vias) == len(board["pads"])+len(board["vias"]) and
           not pads.keys() & vias.keys(), "孔位或焊盘重合")
    ensure(len(pads)+len(vias)+len(board["lines"]) <= 2000, "工艺逐对检查规模超限")
    paste = {}
    openings = []
    hole_shapes = []
    for center, point, diameter in holes:
        name = f"hole {center}"
        sample("drill", diameter, name)
        sample("max_drill", diameter, name, maximum=True)
        hole_shapes.append((center, _flash(name, None, point, ("circle",diameter,diameter,0))))
    for (a,s),(b,t) in combinations(hole_shapes,2):
        sample("via_gap" if a in vias and b in vias else "pth_gap", s.gap(t), s.key, t.key)
    measured_count = len(pads)+len(vias)
    for side, layer, mask in ((1,"GTL","GTS"), (2,"GBL","GBS")):
        if layer not in raw:
            continue
        flashes, lines = _parse(raw[layer], layer, precise=True)
        measured_count += lines.total()
        ensure(measured_count <= 2000, "工艺逐对检查规模超限")
        windows = _parse(raw[mask], mask, precise=True)[0] if mask in raw else {}
        copper, smd, tracks, masks = {}, [], [], []
        owners = _track_nets(board, side, lines)
        for point, tool in flashes.items():
            center = tuple(map(round,point))
            pad = pads.get(center)
            net = pad["net"] if pad else vias[center]
            name = pad["ref"]+"."+pad["pin"] if pad else "via "+str(center)
            obj = _flash(layer+" "+name, net, point, tool)
            copper[center] = (obj, point, tool)
            if pad and not pad["drill"]:
                sample("smd_size", float(min(tool[1:3])), obj.key)
                smd.append(obj)
        for a,b in combinations(smd, 2):
            if not a.net or a.net != b.net:
                sample("smd_gap", a.gap(b), a.key,b.key)
        for count,(width,start,end) in enumerate(lines.elements()):
            n = owners[width, start, end]
            a,b = tuple(map(float,start)), tuple(map(float,end))
            box = (*map(min,a,b), *map(max,a,b))
            obj = _Shape(f"{layer} {n} #{count}", n, box, float(width)/2, (a,b))
            sample("line", float(width), obj.key)
            sample("line_error", abs(float(width)-round(width)), obj.key, maximum=True)
            tracks.append(obj)
        all_copper = [item[0] for item in copper.values()]+tracks
        for obj in all_copper:
            l,b,r,t = obj.bounds()
            sample("edge", min(l,b,w-r,h-t), obj.key)
        for a,b in combinations(all_copper,2):
            if not a.net or a.net != b.net:
                sample("clearance", a.gap(b), a.key,b.key)
        for center,hole in hole_shapes:
            obj = copper[center][0]
            kind = "via" if center in vias else "pth"
            sample(kind+"_ring", obj.covers(hole), obj.key)
            for tr in tracks:
                if obj.net != tr.net:
                    sample(kind+"_track", hole.gap(tr), obj.key, tr.key)
        for point, tool in windows.items():
            center = tuple(map(round,point))
            obj, original, dimensions = copper[center]
            window = _flash(mask+" "+obj.key[4:], obj.net, point, tool)
            masks.append(window)
            l,b,r,t = window.bounds()
            sample("mask_edge", min(l,b,w-r,h-t), window.key)
            sample("mask_cover", window.covers(obj), window.key)
            expansion = [float((tool[k]-dimensions[k])/2) for k in (1,2)]
            offset = [float(x-y) for x,y in zip(point,original)]
            desired = board["rules"]["mask"]
            pad = pads[center]
            a,b = [v+2*desired for v in pad["size"]]
            expected = _flash("reference", obj.net, center, (tool[0],a,b,0))
            delta = max(abs(v-desired)+abs(o) for v,o in zip(expansion,offset))
            sample("mask_delta", delta, window.key, maximum=True)
            openings.append(dict(id=window.key, expansion_um=expansion, offset_um=offset,
                                 center_delta_um=[float(v-c) for v,c in zip(point,center)],
                                 reference_cover_um=round(window.covers(expected),6),
                                 radius_um=float(tool[3]), cover_um=round(window.covers(obj),6)))
            for tr in tracks:
                if tr.net != obj.net:
                    sample("mask_track", window.gap(tr), window.key, tr.key)
        for a,b in combinations(masks,2):
            sample("mask_web", a.gap(b), a.key, b.key)
        if side == 1 and "GTP" in raw:
            for point,tool in _parse(raw["GTP"], "GTP", precise=True)[0].items():
                obj,original,dimensions = copper[tuple(map(round,point))]
                sample("paste_error", float(max(abs(a-b) for a,b in zip((*point,*tool[1:]),
                       (*original,*dimensions[1:])))), obj.key, maximum=True)
                paste[obj.key] = round(_ratio(tool,config["stencil"]), 6)
                sample("area_ratio", _ratio(tool,config["stencil"]), obj.key)
    return values, openings, paste


def review(board, gerber, pcb, cam, choice, reference=None, *, _legend=None):
    """Inspect a verified native package against caller-selected process assumptions."""
    from .board_silk import inspect_silk
    config = profile(choice)
    layers = verify_layers(board, gerber)
    values, openings, paste = _measure(board, gerber, config)
    silk = inspect_silk(board, gerber)
    assembly = inspect_assembly(board, cam, reference)
    for key, prop in (("silk_line","min_width_um"), ("silk_mask","min_mask_gap_um")):
        if silk[prop] is not None:
            values[key] = silk[prop], ("GTO/GBO",)
    seen = set()
    if _legend:
        for label in _legend["labels"]:
            seen.add(label["ref"])
            if "text" not in values or label["height_um"] < values["text"][0]:
                values["text"] = label["height_um"], (label["ref"],)
    for (doc,_),kind,_,row in (() if _legend else _records(pcb)):
        if doc == "PCB" and kind == "ATTR" and row and row.get("key") == "Designator" and row.get("valueVisible"):
            ref = row["value"]
            ensure(ref not in seen and row["layerId"] == 3 and not row.get("mirror"), "位号重复、镜像或错层")
            seen.add(ref)
            for field,rule in (("fontSize","text"),("strokeWidth","silk_line")):
                value = row[field]*25.4
                if rule not in values or value < values[rule][0]:
                    values[rule] = value,(ref,)
    limits = dict(config["minimum"], mask_cover=0, mask_edge=0, area_ratio=config["area_permille"]/1000)
    upper = dict(mask_delta=config["mask_budget_nm"]/1000, paste_error=0,
                 max_drill=config["max_drill"], line_error=0)
    checks, failed = {}, []
    for name,(value,objects) in sorted(values.items()):
        limit = upper[name] if name in upper else limits[name]
        ok = value <= limit+1e-8 if name in upper else value >= limit-1e-8
        checks[name] = dict(measured=round(value,6), limit=limit,
                            bound="max" if name in upper else "min", passed=ok, objects=list(objects))
        if not ok:
            failed.append(name)
    if seen != {p["ref"] for p in board["parts"]}:
        failed.append("designators")
    if not silk["complete"] or silk["status"] == "blocked":
        failed.append("silk")
    if not assembly["consistent"]:
        failed.append("assembly")
    mask_checks = [k for k in checks if k.startswith("mask_")]
    return dict(status="rejected" if failed else "review_required", release_allowed=False,
                process=config, process_sha256=digest(config), board_sha256=digest(board),
                mask_exact=layers["mask_match"] and all(not any(p["center_delta_um"]) for p in openings),
                mask_within_limits=bool(openings) and
                all(checks[k]["passed"] for k in mask_checks), apertures=openings,
                paste_area_ratios=paste, checks=checks, failed=failed, silk=silk, assembly=assembly,
                pending=["factory_options","physical_assembly","silk_legibility","stencil_approval"]+
                        ([] if assembly["complete"] else ["assembly_reference"]))
