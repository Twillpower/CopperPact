"""Bounded DC and timing checks against an independent physical pin ledger."""
from fractions import Fraction as F
from itertools import product
import re

from .contract import digest, fields, string
from .folio import _physical
from .sheet import ensure

PPM = 1_000_000


def _num(value, low=0, high=10**12):
    ensure(type(value) is int and low <= value <= high, "量值需要范围内的整数")
    return F(value)


def _interval(pair):
    ensure(type(pair) is list and len(pair)==2, "需要上下界")
    lo, hi = map(_num, pair)
    ensure(lo<=hi, "上下界颠倒")
    return lo, hi


def _names(values):
    ensure(type(values) is list and values, "需要非空列表")
    for item in values:
        string(item)
    ensure(len(values)==len(set(values)), "名称重复")
    return values


def _limits(item):
    value = _num(item["nominal"], 1)
    tolerance = _num(item["initial_ppm"], 0, PPM-1)
    drift = _num(item["drift_ppm"], 0, PPM-1)
    error = (tolerance + drift) / PPM
    ensure(error < 1, "元件公差与漂移超限")
    return value*(1-error), value*(1+error)


def _actual(folder, design, values):
    """Use only the original, closed EDA run, including dynamic component defaults."""
    from .folio_guard import _evidence, _snapshot
    from .pageguard import device_attributes
    from .workspace import run_folder, files_of, fingerprint
    root = run_folder(folder)
    job, receipt, report = _evidence(root)
    ensure({k:job[k] for k in design}==design, "重开证据与当前设计不同")
    stamp, _, groups = _snapshot(root, job, receipt)
    n = len(groups)
    ensure(stamp==report["project_sha256"], "工程在核验后发生变化")
    files = files_of(root, pages=n)
    evidence = {}
    factors = {"":1, "k":1000, "M":10**6, "p":F(1,1000), "n":1, "u":1000, "µ":1000, "μ":1000}
    for i, ids in enumerate(receipt["units"],1):
        name = job["pages"][i-1]["name"]
        raw, = [v for k,v in files.items() if k.endswith("/"+name+".esch2")]
        defaults = device_attributes(raw)
        for ref, owner in ids.items():
            if ref not in values:
                continue
            attrs = {}
            for head, item in groups[i][owner].values():
                if head["type"]=="ATTR" and item.get("parentId")==owner:
                    key = item["key"]
                    ensure(key not in attrs, "属性重复 " + ref)
                    attrs[key] = item.get("value")
            props = dict(defaults[attrs["Device"]])
            props.update({k:v for k,v in attrs.items() if v is not None})
            is_r = values[ref]["unit"]=="ohm"
            pattern = r"([0-9]+(?:\.[0-9]+)?)\s*" + (r"([kM]?)Ω" if is_r else r"([pnuµμ])F")
            m = re.fullmatch(pattern, props.get("Value") or "")
            t = re.fullmatch(r"±([0-9]+(?:\.[0-9]+)?)%", props.get("Tolerance") or "")
            ensure(m and t and props.get("Supplier Part")==design["parts"][ref]["code"],
                   "缺原生料号、数值或容差 " + ref)
            evidence[ref]=(F(m[1])*factors[m[2]], F(t[1])*10_000)
    ensure(evidence.keys()==values.keys() and fingerprint(root,pages=n)==stamp, "未覆盖元件或工程读回期间变化")
    return evidence,stamp


def _evaluate(rule, values, rails, parts):
    """Integers at the boundary, exact rationals for every acceptance decision."""
    kind = rule["kind"]
    def schema(keys):
        fields(rule, ["id","kind","source",*keys.split()])
    def limits(ref, unit="ohm"):
        string(ref)
        ensure(ref in values and values[ref]["unit"]==unit, "元件数值或单位缺失 " + ref)
        return _limits(values[ref])
    def pair(ref, a, b):
        ensure(a!=b and set(parts[ref]["pins"].values())=={a,b}, "电阻网络归属不符 " + ref)
    def rail():
        string(rule["rail"])
        ensure(rule["rail"] in rails, "未声明受监控电源")
        return rails[rule["rail"]]
    if kind=="feedback":
        schema("rail sense return top bottom reference_uv bias_na window_uv")
        name, sense, ground = (rule[k] for k in ("rail","sense","return"))
        for key in (name,sense,ground):
            string(key)
        ensure(len({name,sense,ground})==3 and name not in rails, "反馈网络重复")
        a,b = limits(rule["top"])
        c,d = limits(rule["bottom"])
        pair(rule["top"],name,sense)
        pair(rule["bottom"],sense,ground)
        ref_min,ref_max = _interval(rule["reference_uv"])
        low,high = _interval(rule["window_uv"])
        ensure(ref_min>0 and low>0, "电源下限须为正")
        bias_uv = _num(rule["bias_na"])*b/1000
        lo,hi = ref_min*(1+a/d)-bias_uv,ref_max*(1+b/c)+bias_uv
        rails[name]=(lo,hi)
        return {"minimum_uv":lo,"maximum_uv":hi}, {"low_uv":lo-low,"high_uv":high-hi}
    if kind=="supervisor":
        schema("rail falling_uv hysteresis_ppm operating_min_uv reserve_uv")
        lo,_ = rail()
        fall_min,fall_max = _interval(rule["falling_uv"])
        rise = fall_max*(1+_num(rule["hysteresis_ppm"],0,PPM)/PPM)
        return {"release_max_uv":rise,"headroom_uv":lo-rise}, {
            "release_uv":lo-rise-_num(rule["reserve_uv"]),
            "assert_uv":fall_min-_num(rule["operating_min_uv"],1)}
    if kind=="logic":
        schema("rail high_min_uv low_max_uv high_ratio_ppm low_ratio_ppm")
        lo,hi = rail()
        vih = _num(rule["high_ratio_ppm"],1,PPM)
        vil = _num(rule["low_ratio_ppm"],0,PPM)
        ensure(vih>vil, "逻辑门限不相容")
        return {}, {"high_uv":_num(rule["high_min_uv"])-hi*vih/PPM,
                    "low_uv":lo*vil/PPM-_num(rule["low_max_uv"])}
    if kind=="dissipation":
        schema("resistor peak_uv allowed_uw")
        rmin,_ = limits(rule["resistor"])
        maximum = _num(rule["peak_uv"],1)**2/(rmin*PPM)
        return {"maximum_uw":maximum},{"power_uw":_num(rule["allowed_uw"],1)-maximum}
    if kind=="divider":
        schema("series upper lower bleed switch full_scale_uv switch_mohm clamp_na on_na off_na range_uv off_max_uv")
        names = _names([rule[k] for k in ("series","upper","lower","bleed")])
        bounds = [limits(ref) for ref in names]
        # A series chain feeds a shunt, followed by a switch and another shunt.
        def terminals(ref):
            nets = set(parts[ref]["pins"].values())
            ensure(len(nets)==2 and None not in nets, "分压支路不完整 " + ref)
            return nets
        series, upper, lower, bleed = map(terminals,names)
        def common(left, right):
            ensure(len(left & right)==1, "分压节点不唯一")
            return next(iter(left & right))
        shared = common(lower,bleed)
        taps = _names(rule["switch"])
        ensure(len(taps)==2, "开关需要两个端点")
        before, after = (_net(parts,t) for t in taps)
        ensure(common(upper,lower)==before and after in bleed and
               len({shared,before,after,common(series,upper)})==4 and
               len(series | upper | lower | bleed)==5, "分压或开关通路不符")
        source = _num(rule["full_scale_uv"],1)
        ron = _num(rule["switch_mohm"])/1000
        clamp,on = _num(rule["clamp_na"])/1000,_num(rule["on_na"])/1000
        # The clamp lies between series and upper. The load is after the switch.
        samples = []
        for s,u,l,b,r,i,j in product(*bounds,(0,ron),(0,clamp),(-on,on)):
            conductance = 1/(s+u) + 1/l + 1/(b+r)
            samples.append(((source-i*s)/(s+u)-j)/conductance*b/(b+r))
        lo,hi = min(samples),max(samples)
        off = _num(rule["off_na"])*bounds[-1][1]/1000
        floor,ceiling = _interval(rule["range_uv"])
        return {"minimum_uv":lo,"maximum_uv":hi,"unpowered_uv":off}, {
            "low_uv":lo-floor,"high_uv":ceiling-hi,"unpowered_uv":_num(rule["off_max_uv"])-off}
    if kind=="sequence":
        schema("up down required blank delays us_per_nf timer_ppm paths")
        up,down,required = (_names(rule[k]) for k in ("up","down","required"))
        ensure(len(up)>=2 and set(up)==set(down)==set(required) and set(up)<=rails.keys(),
               "时序未覆盖声明的电源")
        paths = rule["paths"]
        fields(paths, up)
        # Evidence for each stage includes its physical enable and status paths.
        edges = set()
        for rail_name in up:
            path = paths[rail_name]
            ensure(type(path) is list and len(path)>=2, "缺少控制或返回路径")
            nets = set()
            for edge in path:
                ensure(len(_names(edge))==2 and _net(parts,edge[0])==_net(parts,edge[1]),
                       "时序端点未连通 " + rail_name)
                key = frozenset(edge)
                ensure(key not in edges, "时序证据重复 " + rail_name)
                edges.add(key)
                nets.add(_net(parts,edge[0]))
            ensure(len(nets)>=2, "时序控制和状态不可共用一条网络 " + rail_name)
        delays = _names(rule["delays"])
        ensure(len(delays)==len(up)-1 and rule["blank"] not in delays, "阶段延时数量或标识不符")
        scale = _num(rule["us_per_nf"],1)
        tol = _num(rule["timer_ppm"],0,PPM-1)/PPM
        def timer(ref):
            a,b = limits(ref,"nF")
            return a*scale*(1-tol), b*scale*(1+tol)
        blank = timer(rule["blank"])
        periods = [timer(k) for k in delays]
        result = {}
        for j,suffix in enumerate(("min_us","max_us")):
            gap = sum(p[j] for p in periods)
            result.update({"blank_"+suffix:blank[j],"last_check_"+suffix:gap+len(up)*blank[j],
                           "last_disable_"+suffix:gap,"smallest_gap_"+suffix:min(p[j] for p in periods)})
        return result,{"startup_order":0 if up==required else -1,
                       "shutdown_order":0 if down==required[::-1] else -1}
    raise ValueError("未知电气模型 " + kind)


def _net(parts, endpoint):
    ref, sep, pin = endpoint.partition(".")
    ensure(sep and pin in parts[ref]["pins"], "无效物理端点 " + endpoint)
    net = parts[ref]["pins"][pin]
    ensure(net is not None, "端点空接 " + endpoint)
    return net


def assess(spec, design, drawing=None):
    """Never infer a manufacturing or power-on release from static comparisons."""
    try:
        fields(spec, ("schema","project_id","parts","values","rules","pending"))
        fields(design, ("schema","project_id","name","parts","links","pages"))
        ensure(spec["schema"]=="copperpact.electrical.v1" and design["schema"]=="copperpact.folio.v1"
               and spec["project_id"]==design["project_id"], "设计与电气规则身份不同")
        string(spec["project_id"])
        parts, values, rules = spec["parts"],spec["values"],spec["rules"]
        _physical(parts)
        _physical(design["parts"])
        ensure(type(values) is dict and values and type(rules) is list and rules, "电气依据不能为空")
        for ref,item in values.items():
            fields(item, ("unit","nominal","initial_ppm","drift_ppm"))
            ensure(item["unit"] in ("ohm","nF") and len(parts[ref]["pins"])==2, "需要两端元件 " + ref)
            _limits(item)
        conflicts = []
        for ref in sorted(parts.keys() | design["parts"].keys()):
            actual = design["parts"].get(ref,{})
            if ref not in parts or any(actual.get(k)!=parts[ref][k] for k in ("code","pins")):
                conflicts.append("料号或端点不符 " + ref)
        stamp = None
        if drawing is not None:
            measured,stamp = _actual(drawing,design,values)
            for ref,item in values.items():
                if measured[ref]!=(item["nominal"],item["initial_ppm"]):
                    conflicts.append("原生标称值或容差不符 " + ref)
        rails,results,seen = {},[],set()
        for rule in rules:
            for field in ("id","kind","source"):
                string(rule[field])
            ensure(rule["id"] not in seen, "检查编号重复")
            seen.add(rule["id"])
            computed, margins = _evaluate(rule,values,rails,parts)
            failed = [k for k,v in margins.items() if v<0]
            if failed:
                conflicts.append(rule["id"]+" · "+", ".join(failed))
            def rounded(row):
                return {k:round(float(v),6) for k,v in row.items()}
            results.append(dict(id=rule["id"], kind=rule["kind"], source=rule["source"],
                                computed=rounded(computed),margins=rounded(margins),failed=failed))
        ensure(type(spec["pending"]) is list, "待核项必须为列表")
        for note in spec["pending"]:
            string(note)
        return dict(mode="offline", status="rejected" if conflicts else "review_required",
                    project_id=spec["project_id"], input_sha256=digest([spec,design]),
                    drawing_sha256=stamp, checks=results, conflicts=conflicts, pending=spec["pending"],
                    release_allowed=False)
    except (TypeError, KeyError, IndexError, AttributeError) as err:
        raise ValueError("电气约束缺少对象、端点或必要量值") from err
