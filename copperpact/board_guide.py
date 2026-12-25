"""Local, bounded conversation for rectangular board proposals. No host calls."""

from copy import deepcopy
from math import isqrt
import re

from . import pcb_place
from .board_plan import _placement
from .board_source import geometry
from .sheet import ensure


# Planning assumptions only. Never overlay these on a supplied process profile.
_RULES = dict(edge=2000, gap=2000, grid=250, width=200, clearance=200, step=200,
              limit=200000, mask=50, bridge=dict(diameter=700, drill=300, ring=150, clearance=200))
_NUMBER = r"([0-9]{1,4}(?:\.[0-9]{1,3})?)"
_UNIT = r"(?:mm|毫米)"
_SIZE = re.compile(rf"(?:PCB)?(?:板框|板子|板)?(?:尺寸)?(?:改为|改成|用|为|做成|大小)?"
                   rf"{_NUMBER}{_UNIT}?[x×*]{_NUMBER}{_UNIT}", re.I)
_VALUE = re.compile(rf"(线宽|铜间距|板边净距|器件间距)(?:改为|改成|为)?{_NUMBER}{_UNIT}", re.I)
_SIDE = re.compile(r"(?:把|将)?([A-Za-z][A-Za-z0-9_.-]*)(?:放在|放到|放|在|靠|移到|移至)?([左右上下])(?:边|侧|半区)?")
_KEYS = {"线宽": "width", "铜间距": "clearance", "板边净距": "edge", "器件间距": "gap"}
_AUTO = {"自动推荐": "均衡", "推荐": "均衡", "推荐尺寸和布局": "均衡", "均衡": "均衡",
         "留更多空间": "宽松", "宽松": "宽松"}


def defaults():
    return deepcopy(_RULES)


def native_preview(folder, profile):
    """Retry only a geometric via conflict, always with a fresh preview."""
    from .board_flow import execute
    from .board_process import profile as process_profile
    from .ink_output import ViaInkConflict

    minima = process_profile("jlc-green-1oz")["minimum"]
    rules = profile["rules"]
    silk = dict(width=(6*minima["silk_line"]+4)//5, gap=(6*minima["silk_mask"]+4)//5,
                mask=rules["mask"], designator_mil=75)
    failures = []
    for scale in (100, 105, 110, 115):
        step = (rules["step"]*scale+99)//100
        candidate = dict(profile, rules=dict(rules, step=step), silk=silk)
        try:
            result = execute(folder, candidate, native=True)
        except ViaInkConflict as exc:
            failures.append(f"{step} µm · {exc}")
            continue
        return candidate, result, failures
    raise ValueError("丝印与过孔冲突，已停止试排。" + "。".join(failures))


def _um(value):
    whole, _, fraction = value.partition(".")
    n = int(whole) * 1000 + int(fraction.ljust(3, "0"))
    ensure(n > 0, "尺寸必须大于零")
    return n


def _parse(text, refs, previous):
    ensure(type(text) is str and 0 < len(text.strip()) <= 500, "请用 1～500 字描述板框或位置")
    draft = deepcopy(previous) if previous else dict(size="均衡", sides={}, rules={})
    seen = set()
    for clause in re.split(r"[,，、;；\n。]+", text.strip().rstrip("。")):
        ensure(not re.search(r"[\d.]\s+[\d.]", clause), "数值中请勿留空格")
        item = re.sub(r"\s+", "", clause)
        item = re.sub(r"^(?:请)?(?:帮我|我想要|我想|我要)?", "", item)
        if item in _AUTO or (match := _SIZE.fullmatch(item)):
            key = "板框"
            draft["size"] = _AUTO[item] if item in _AUTO else [_um(v) for v in match.groups()]
        elif match := _VALUE.fullmatch(item):
            key, value = match.groups()
            field = _KEYS[key]
            amount = _um(value)
            ensure(amount >= _RULES[field], f"{key}不能低于推荐基线 {_RULES[field]/1000:g} mm")
            draft["rules"][field] = amount
        elif match := _SIDE.fullmatch(item):
            ref, side = match.groups()
            matches = [r for r in refs if r.casefold() == ref.casefold()]
            ensure(len(matches) == 1, f"请核对位号 {ref}，未在本图唯一匹配")
            key, = matches
            draft["sides"][key] = side
        elif item == "自动布局":
            key = "自动布局"
            draft["sides"].clear()
        else:
            raise ValueError(f"未识别「{clause[:48]}」。请写宽×高并带 mm，或写位号和方向。"
                             "多项用逗号分隔，禁区或精确定位请用高级导入。")
        ensure(key not in seen, f"{key} 重复，请只保留一个要求")
        seen.add(key)
    ensure("自动布局" not in seen or not seen.intersection(refs), "自动布局与指定位置冲突，请选一种")
    return draft


def _estimate(parts, rules, draft):
    # Reserve a gap around each envelope and aim for a 3:2 landscape outline.
    # A half-board constraint must fit the entire package, not just its origin.
    gap, edge = rules["gap"], rules["edge"]
    area = width = height = 0
    for part in parts:
        l, b, r, t = part["box"]
        w, h = r-l, t-b
        side = draft["sides"].get(part["ref"])
        area += (w + gap) * (h + gap)
        width = max(width, w * (2 if side in ("左", "右") else 1))
        height = max(height, h * (2 if side in ("上", "下") else 1))
    # Padded envelopes occupy about half the usable area before fitting.
    base = isqrt(area * 4 // 3) + 1

    def rounded(n):
        return ((n + 2*edge + 2*rules["grid"] + 999) // 1000) * 1000
    return [rounded(max(width, base*3//2)), rounded(max(height, base))]


def _placement_hints(parts, sides, w, h):
    regions = {"左": [0,0,w//2,h], "右": [(w+1)//2,0,w,h],
               "上": [0,(h+1)//2,w,h], "下": [0,0,w,h//2]}
    goals = {"左": [0,h//2], "右": [w,h//2], "上": [w//2,h], "下": [w//2,0]}
    hints = {ref: dict(region=regions[side], target=goals[side]) for ref, side in sides.items()}
    # Through-hole assemblies can need access. This is a soft preference only;
    # a drill is not proof of connector function or mating direction.
    counts = {side: list(sides.values()).count(side) for side in ("左", "右")}
    for part in parts:
        ref = part["ref"]
        if ref not in hints and all(p["drill"] for p in part["pads"]):
            side = min(counts, key=counts.get)
            hints[ref] = dict(target=goals[side])
            counts[side] += 1
    return hints


def propose(saved, text, previous=None):
    identity, parts = geometry(saved["folder"])
    ensure(identity["project_sha256"] == saved["sha256"] and
           identity["drawing_sha256"] == saved["job_sha256"], "板级建议与核验图不符")
    ensure(parts, "需要已核验的封装外廓")
    draft = _parse(text, [p["ref"] for p in parts], previous)
    rules = {**deepcopy(_RULES), **draft["rules"]}
    size = draft["size"]
    auto = isinstance(size, str)
    initial = _estimate(parts, rules, draft) if auto else size
    # Grow from the *fitted* balanced outline, never from a smaller estimate.
    roomy = size == "宽松"
    for scale in ([100, 125, 150, 175] if auto else [100]):
        w, h = [(v*scale+99)//100 for v in initial]
        ensure(min(w, h) > rules["edge"]*2, "板框不足以保留板边净距，请增大尺寸")
        placement = _placement_hints(parts, draft["sides"], w, h)
        rows = [dict(p, **placement.get(p["ref"], {})) for p in parts]
        spec = dict(unit="um", board=[0,0,w,h], rules=rules, parts=rows, keepouts=[])
        request = _placement(spec)
        try:
            pcb_place.place(request)
        except ValueError:
            if not auto or scale >= 150:
                raise
            continue
        if not roomy:
            break
        roomy = False
    profile = dict(schema="copperpact.board.v1", unit="um", board=[0,0,w,h],
                   placement=placement, keepouts=[], rules=rules)
    basis = f"根据 {len(parts)} 个封装外廓和间距估算（{size}）" if auto else "按指定板框"
    positions = "、".join(f"{ref} 在{side}半区" for ref, side in draft["sides"].items())
    summary = f"{w/1000:.9g} × {h/1000:.9g} mm · {basis}。"
    if positions:
        summary += positions + "。"
    summary += "其余按功能组和网络自动布局。" if positions else "按功能组和网络自动布局。"
    if len(placement) > len(draft["sides"]):
        summary += "通孔件优先靠近左右板边，请核实插拔方向。"
    summary += "、".join(f"{name} {rules[k]/1000:.9g} mm" for name, k in _KEYS.items()) + "。"
    return profile, dict(draft=draft, summary=summary)
