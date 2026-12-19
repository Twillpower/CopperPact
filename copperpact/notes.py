"""Reconcile independent, horizontal header text against two native pages."""
from collections import Counter
from math import ceil

from .pageguard import page_groups
from .sheet import ensure, position
from .workspace import files_of


def read_notes(folder, obs):
    raw = next(data for name,data in files_of(folder).items() if name.endswith(".esch2"))
    groups = page_groups(raw, obs["page"])
    notes = {key:group[key][1] for key,group in groups.items() if group[key][0]["type"]=="TEXT"}
    native = Counter((item["x"],item["y"],item["value"]) for item in notes.values())
    ensure(native == Counter(map(tuple,obs["notes"])), "独立文本与原生回读不一致")
    return notes


def _bounds(item):
    x,y,size,value = (item[k] for k in ("x","y","fontSize","value"))
    position([x,y])
    ensure(item.get("rotation")==0 and item.get("align")=="LEFT_BOTTOM"
           and item.get("yAxisDirection")=="up" and not item.get("fontFamily")
           and type(size) in (int,float) and 0<size<=100
           and type(value) is str and value.strip() and value.isprintable(),
           "无法估算独立文本范围")
    # The native A4 sheet uses a bottom-left reference and an upward Y axis.
    return x-3,y-3,x+ceil(size*1.1*len(value))+3,y+ceil(size*1.25)+2


def _style(row):
    return {k:v for k,v in row.items() if k not in ("x","y","zIndex")}


def note_edits(page, before, after):
    """Allow translation only in clear space above all functional and index boxes."""
    ensure(before.keys()==after.keys(), "独立文本身份变化")
    top = max(frame["box"][1] for frame in page["frames"]+page.get("panels",[]))
    changes = []
    for key,item in sorted(after.items()):
        old = before[key]
        start,end = [old["x"],old["y"]],[item["x"],item["y"]]
        if start==end:
            ensure(old["value"]==item["value"], "独立文本内容变化")
            continue
        ensure(_style(old)==_style(item), "独立文本内容或格式变化")
        for row in (old,item):
            left,bottom,right,upper = _bounds(row)
            ensure(15<=left and right<=1150 and top<bottom and upper<=815,
                   "独立文本移动超出图框上方留白区")
        for other,row in after.items():
            if key==other:
                continue
            l,b,r,t = _bounds(row)
            ensure(r<left or right<l or t<bottom or upper<b, "独立文本重叠")
        changes.append(dict(owner=key,id=key,field="TEXT",old=start,at=end))
    return changes
