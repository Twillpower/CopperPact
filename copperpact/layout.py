"""Single schematic style. Units are 10 mil, the working grid is 5 units."""
from collections import Counter

from .contract import string


def check_density(ref, count):
    require(count <= 12, f"{ref} 含 {count} 个引脚，超过自动布局支持的引脚密度（每件最多 12 脚）。"
            "请核对分部件符号与焊盘，不能截断引脚表。")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def auto_groups(parts, modules, rails):
    # Keep module instances intact. Otherwise prefer uncommon shared signals
    # over high fan-out supplies. Names and vendor IDs are never classifiers.
    groups = {}
    for key, module in modules.items():
        groups.setdefault(module, []).append(key)
    todo = [k for k in parts if k not in modules]
    signals = {k:set(p["pins"])-{None}-set(rails) for k,p in parts.items()}
    freq = Counter(n for nets in signals.values() for n in nets)
    for key in todo:
        def score(group):
            common = signals[key] & set().union(*(signals[i] for i in group))
            return sum(1/freq[n] for n in sorted(common))
        best = max((g for g in groups.values() if len(g) < 6), key=score, default=[])
        if best and score(best) > 0:
            best.append(key)
        else:
            groups[len(groups)] = [key]
    return [[str(k) if isinstance(k,str) else f"功能组 {i}",
             [members[j:j+3] for j in range(0,len(members),3)]]
            for i,(k,members) in enumerate(groups.items(),1)]


def compose(parts, spec, modules, *, shapes=None):
    require(type(spec) is dict and spec.keys() <= {"sections","rails","rotation"}, "未知排版字段")
    rails, angles = spec.get("rails", {}), spec.get("rotation", {})
    require(type(rails) is dict and type(angles) is dict, "需要电源域和方向映射")
    groups = spec["sections"] if "sections" in spec else auto_groups(parts, modules, rails)
    require(type(groups) is list and groups, "需要功能区列表")
    all_nets = {n for p in parts.values() for n in p["pins"] if n}
    require(all(n in all_nets and role in ("Power","AnalogGround") for n,role in rails.items()),
            "未确认的电源或参考地")
    require(all(k in parts and type(v) is int and v in (0,90,180,270) for k,v in angles.items()),
            "不支持的器件朝向")
    if shapes is not None:
        from .placement import arrange
        return arrange(parts, groups, rails, angles, shapes)
    seen, sections = set(), []
    for group in groups:
        require(type(group) is list and len(group)==2, "功能区需要标题与成员")
        title, rows = group
        string(title, 25)
        require(type(rows) is list and rows, "功能区不能为空")
        widths, gutter = [], 0
        for row in rows:
            require(type(row) is list and row, "器件行不能为空")
            cells = []
            for key in row:
                require(type(key) is str and key in parts and key not in seen, "重复或未知的功能区成员")
                seen.add(key)
                count = len(parts[key]["pins"])
                check_density(parts[key].get("ref", key), count)
                cells.append(190 if count > 5 else 150 if count > 2 else 125)
            # A right-facing label starts beyond the pin and its short lead.
            # Reserve its ink width on the outer edge without stretching the row.
            outer = parts[row[-1]]["pins"]
            length = max((len(n) for n in outer if n and n not in rails), default=0)
            reach = 65 if len(outer) > 5 else 70 if len(outer) > 2 else 35
            gutter = max(gutter, reach + 5*length - (cells[-1]//10*5 + 20))
            widths.append(cells)
        width = max(max(map(sum, widths))+40, 45+len(title)*14)
        sections.append((title, rows, widths, width+gutter, gutter, len(rows)*115+45))
    require(seen == parts.keys(), "存在未分组器件")
    # Shelf packing. Never stretch a sparse circuit to fill the paper.
    x, top, height, frames = 35, 755, 0, []
    for index,(title,rows,widths,w,gutter,h) in enumerate(sections):
        if x+w > 1145:
            top -= height+10
            x, height = 35, 0
        require(x+w <= 1145 and top-h >= 185, "功能区超出单页可用空间，请拆页")
        frames.append(dict(title=title, box=[x,top,w,h]))
        for j,(row,cells) in enumerate(zip(rows,widths)):
            left = x + (w-gutter-sum(cells))//10*5
            for key,span in zip(row,cells):
                p = parts[key]
                p.update(at=[left+span//10*5,top-95-j*115], group=index, rotation=angles.get(key,0))
                left += span
        x += w+10
        height = max(height,h)
    return dict(style="functional.v1", frames=frames, rails=rails)
