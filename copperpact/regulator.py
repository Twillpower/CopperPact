"""Extract TI adjustable-regulator limits and solve a resistive feedback network."""
from decimal import Decimal
from math import ceil, floor
import re

from .sheet import ensure

FAMILY = "LM317L"
ORDER = re.compile(FAMILY + r"[CI]PK(?:G3)?")
E24 = (10,11,12,13,15,16,18,20,22,24,27,30,33,36,39,43,47,51,56,62,68,75,82,91)
E96 = (100,102,105,107,110,113,115,118,121,124,127,130,133,137,140,143,
       147,150,154,158,162,165,169,174,178,182,187,191,196,200,205,210,
       215,221,226,232,237,243,249,255,261,267,274,280,287,294,301,309,
       316,324,332,340,348,357,365,374,383,392,402,412,422,432,442,453,
       464,475,487,499,511,523,536,549,562,576,590,604,619,634,649,665,
       681,698,715,732,750,768,787,806,825,845,866,887,909,931,953,976)


def manual(pages):
    """Support the PK columns of the combined legacy/new chip table, not OCR."""
    text = ["\n".join(" ".join(row.split()) for row in page.replace("μ","µ").splitlines()
                     if row.strip()) for page in pages]
    ensure(text and re.search(r"\b"+FAMILY+r"\b",text[0]) and
           any("Texas Instruments" in p for p in text[:3]), "手册封面不符")
    sources = {}

    def one(key, pattern):
        rows = [(n,m) for n,page in enumerate(text,1) for m in re.finditer(pattern,page,re.M)]
        ensure(len(rows) == 1, "缺少唯一的手册表项 " + key)
        sources[key] = rows[0][0]
        return rows[0][1].groups()

    editions = set(re.findall(r"\bSLCS[0-9]+[A-Z]+\b", "\n".join(text)))
    ensure(len(editions) == 1, "缺少唯一的手册版本")
    orders = {}
    for n, page in enumerate(text,1):
        for part in re.findall(r"^(\w+) Active Production SOT-89 \(PK\) \| 3 ", page, re.M):
            if ORDER.fullmatch(part):
                orders[part] = n
    ensure(orders, "未找到有效在产 PK 订货号")
    pin_text, = one("pins", r"^NAME D PW LP PK TYPE\(1\) DESCRIPTION\n([\s\S]{1,600}?)\n\(1\) I = Input")
    pairs = re.findall(r"^(INPUT|OUTPUT|ADJUSTMENT) [\d, ]+ ([1-3]) [IO] ", pin_text, re.M)
    pins = {n:k for k,n in pairs}
    ensure(len(pairs) == len(pins) == 3 and set(pins.values()) == {"INPUT","OUTPUT","ADJUSTMENT"},
           "PK 引脚不完整")
    ranges, = one("operating", r"5\.3 Recommended Operating Conditions\n([\s\S]{1,850}?)TJ Operating junction")
    ensure("Input-to-output differential voltage" in ranges, "压差列不完整")
    bounds = re.findall(r"CSO:(?:SHE|TID|RFB)\) ([0-9.]+) ([0-9.]+)(?: V)?$", ranges, re.M)
    ensure(len(bounds) == 7, "工作范围列数异常")
    def common(rows):
        limits = [(int(Decimal(lo)*1000),int(Decimal(hi)*1000)) for lo,hi in rows]
        return [max(l for l,h in limits),min(h for l,h in limits)]
    volts, delta = common(bounds[:3]), common(bounds[3:6])
    max_t = int(bounds[6][1])
    min_i,max_i = one("current", r"^IO Output current ([\d.]+) (\d+) mA$")
    theta = one("thermal", r"SOT-89 \(PK, 3 PINS\)[\s\S]{1,330}?RθJA (?:[\d.]+ ){3}([\d.]+) ([\d.]+) ([\d.]+) °C/W")
    load = one("minimum", r"CSO:SHE\) [\d.]+ ([\d.]+)\nMinimum output current to\n"
               r".*CSO:TID\) [\d.]+ ([\d.]+) mA maintain regulation\nNew chip .*? [\d.]+ ([\d.]+)$")
    bias = one("bias", r"^(\d+) (\d+)\nADJUSTMENT current CSO:TID\) µA\nNew chip .*? (\d+) (\d+)$")
    dmin,dmax,imin,imax,*v = one("reference", r"Reference voltage \(output VI – VO = ([\d.]+)V to ([\d.]+)V, IO = "
                       r"([\d.]+)mA to ([\d.]+)mA, P ≤ CSO:TID\) ([\d.]+) ([\d.]+) ([\d.]+) V\n"
                       r"to ADJUSTMENT\) rated dissipation\nNew chip .*? ([\d.]+) ([\d.]+) ([\d.]+)$")
    ref = [int(Decimal(x)*1000) for x in v]
    delta = [max(delta[0],int(Decimal(dmin)*1000)), min(delta[1],int(Decimal(dmax)*1000))]
    caps = one("application", r"^C1 = ([\d.]+) µF C2 = ([\d.]+) µF\nR2\nFigure 7-1\. Typical Application")
    one("equation", r"^VREF × \(1 \+ R2 / R1\) \+ IADJ × R2 \(2\)$")
    ensure(all(0 < a < b < c for a,b,c in [ref[:3],ref[3:]]) and
           all(0 < int(a) <= int(b) for a,b in (bias[:2],bias[2:])) and min(map(float,theta)) > 0 and
           all(Decimal(x)*1000 == int(Decimal(x)*1000) for x in (*caps,*v,dmin,dmax)) and
           0 < delta[0] < delta[1] and 0 < volts[0] < volts[1], "手册上下限异常")
    return dict(edition=editions.pop(), orders=orders, pins=pins, pages=sources, volts_mv=volts,
                delta_mv=delta, max_c=max_t, theta_c_w=max(map(float,theta)),
                reference_mv=[min(ref[::3]),ref[1],max(ref[2::3])], typical_mv=ref[1::3],
                adj_ua=[int(bias[0]),max(int(bias[1]),int(bias[3]))],
                current_ma=[max(map(float,(*load,min_i,imin))),min(int(max_i),float(imax))],
                caps_nf=[int(Decimal(x)*1000) for x in caps])


def feedback(spec, data, upper=None):
    """Choose E24 upper with minimum-load margin, E96 lower nearest the inverse equation."""
    low,typ,high = data["reference_mv"]
    bias,maximum = data["adj_ua"]
    minimum,limit = data["current_ma"]
    target = spec["out_mv"]
    ensure(0 < minimum < limit and 0 < bias <= maximum, "静态电流依据无效")
    if upper is None:
        # At least 5% above minimum load, including +1% upper resistor corner.
        allowed = [r*10 for r in E24 if low/(r*10*1.01) >= minimum*1.05]
        ensure(allowed, "找不到满足空载要求的上臂")
        upper = max(allowed)
    ideal = (target-typ)/(typ/upper + bias/1000)
    ensure(100 <= ideal <= 976, "反馈下臂超出已核实的电阻区间")
    lower = min(E96, key=lambda x: abs(x-ideal))
    return evaluate(spec, data, upper, lower)


def evaluate(spec, data, upper, lower):
    """Independent forward calculation. Round indicated extrema outwards."""
    vin, target = spec["in_mv"], spec["out_mv"]
    low,typ,high = data["reference_mv"]
    bias,maximum = data["adj_ua"]
    minimum,limit = data["current_ma"]
    # mV / ohm = mA. No minimum adjustment current is guaranteed.
    imin,imax = low/(upper*1.01),high/(upper*0.99)
    vmin = floor(low + imin*lower*0.99)
    vmax = ceil(high + (imax + maximum/1000)*lower*1.01)
    nominal = typ + (typ/upper + bias/1000)*lower
    total = spec["load_ma"] + imax + maximum/1000
    tol = spec["tolerance_pct"]
    ensure(0 < tol <= 15 and 0 < spec["load_ma"] and 0 <= spec["ambient_c"] <= 50,
           "需明确轻载电流、室温和合理的正偏差范围")
    ensure(vmin*100 >= target*(100-tol) and vmax*100 <= target*(100+tol),
           f"基准、调节电流和电阻偏差下估计 {vmin}～{vmax} mV，超出输出容差")
    ensure(data["volts_mv"][0] <= vmin <= vmax <= data["volts_mv"][1] and
           data["delta_mv"][0] <= vin-vmax and vin <= data["delta_mv"][1],
           "输入压差不足或超出已核实范围，请核对输入及目标电压")
    ensure(imin >= minimum and total <= min(limit,spec["available_ma"]), "最小负载或供电电流预算不足")
    # Include the adjustment current in a conservative regulator dissipation bound.
    mw = ceil(((vin-vmin)*(spec["load_ma"]+imax)+vin*maximum/1000)/1000)
    tj = ceil(spec["ambient_c"]+mw*data["theta_c_w"]/1000)
    ensure(tj + 20 <= data["max_c"], "按手册热阻估算的结温余量不足 20 ℃")
    return dict(upper=upper, lower=lower, nominal_mv=round(nominal,2), range_mv=[vmin,vmax],
                min_load_ua=floor(imin*1000), input_ua=ceil(total*1000), dissipation_mw=mw, junction_c=tj,
                resistor_mw=[ceil(imax*high/1000),ceil((imax+maximum/1000)**2*lower*1.01/1000)])
