"""Opt-in review artwork. Never change the engineering archive or issue a substituted production ZIP."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from .board_process import profile, review
from .board_silk import _read_layers
from .board_native import check_gerber
from .contract import canonical
from .sheet import ensure


def _comparison(board, old, new):
    w,h = board["board"][2:]
    scale = min(560/w, 800/h)
    top = 105
    height = round(top+h*scale+89)
    rows = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1240 {height}" width="1240" '
            f'height="{height}" font-family="Microsoft YaHei,sans-serif" fill="#163d39">',
            '<rect width="100%" height="100%" fill="#f3f7f4"/>',
            '<text x="36" y="39" font-size="24" font-weight="bold">顶面丝印与实际阻焊窗</text>',
            '<text x="1200" y="39" font-size="17" text-anchor="end">顶视图　·　待人工复核</text>']
    for i, (layers,name) in enumerate(((old,"原生导出"),(new,"独立候选　·　仅位号和首脚标识"))):
        dx = 310+620*i-w*scale/2
        rows.append(f'<text x="{310+620*i}" y="81" text-anchor="middle" font-size="19">{name}</text>')
        rows.append(f'<g transform="translate({dx} {top+h*scale}) scale({scale} {-scale})">')
        rows.append(f'<rect width="{w}" height="{h}" fill="#103c39"/>')
        for (x,y),shape,a,b,r,_ in layers["GTS"].windows:
            radius = min(a,b)/2 if shape in ("circle","oval") else r
            rows.append(f'<rect x="{x-a/2}" y="{y-b/2}" width="{a}" height="{b}" rx="{radius}" fill="#fbc56c"/>')
        for pad in board["pads"]:
            if pad["drill"]:
                x,y = pad["at"]
                rows.append(f'<circle cx="{x}" cy="{y}" r="{pad["drill"]/2}" fill="#122825"/>')
        for chain,_ in layers["GTO"].fills:
            points = " ".join(f"{x},{y}" for x,y in chain)
            rows.append(f'<polygon points="{points}" fill="white"/>')
        for (x,y),(u,v),r,_ in layers["GTO"].segments:
            rows.append(f'<path d="M{x} {y}L{u} {v}" stroke="white" stroke-width="{2*r}" stroke-linecap="round"/>')
        rows.append('</g>')
    rows.extend([f'<text x="36" y="{height-46}" font-size="16">白色为丝印，金色为阻焊开口。弧线以小段近似，精确尺寸见检测报告。</text>',
                 f'<text x="36" y="{height-19}" font-size="16">请核实逐件方向、极性和原有说明文字。此图不代表生产授权。</text></svg>'])
    return "\n".join(rows).encode("utf8")


def alternative(folder, board, gerber, cam, choice, reference, source_sha256, original):
    from .board_legend import legend
    target = Path(folder)
    ensure(not target.exists(), "丝印复核目录已存在")
    rules = profile(choice)["minimum"]
    layer, labels = legend(board, gerber, width=max(180,rules["silk_line"]),
                           height=max(1250,rules["text"]), clearance=max(180,rules["silk_mask"]))
    buffer = BytesIO()
    with ZipFile(BytesIO(gerber)) as src, ZipFile(buffer, "w", ZIP_DEFLATED) as dest:
        name, = [n for n in src.namelist() if n.upper().endswith(".GTO")]
        for member in src.namelist():
            dest.writestr(member, layer if member == name else src.read(member))
    proposed = buffer.getvalue()
    with ZipFile(BytesIO(gerber)) as src, ZipFile(buffer) as dest:
        ensure(src.namelist() == dest.namelist() and all(
            dest.read(n) == (layer if n == name else src.read(n)) for n in src.namelist()), "候选层范围错误")
        before = sha256(src.read(name)).hexdigest()
    check_gerber(proposed, board)
    result = review(board, proposed, None, cam, choice, reference, _legend=labels)
    ensure(result["silk"]["complete"] and not set(result["failed"]) &
           {"silk","silk_mask","silk_line","text","designators"}, "替代丝印未通过分层检查")
    ensure(result["assembly"] == original["assembly"] and result["apertures"] == original["apertures"],
           "替代丝印不应改变装配或开窗")
    result["pending"].append("compare_original_markings")
    plot = _comparison(board, _read_layers(gerber), _read_layers(proposed))
    document = dict(kind="top_legend_proposal", release_allowed=False, source_sha256=source_sha256,
                    original_layer_sha256=before, layer_sha256=sha256(layer).hexdigest(),
                    geometry=labels, original=original, candidate=result,
                    notice="候选仅保留位号和首脚标识。核对遗漏的原始标记、功能说明、方向及极性。禁止直接用于制造。")
    target.mkdir()
    for filename, data in (("candidate.GTO",layer), ("comparison.svg",plot),
                           ("report.json",(canonical(document)+"\n").encode("utf8"))):
        path = target/filename
        with path.open("xb") as stream:
            stream.write(data)
        ensure(path.read_bytes() == data, "丝印候选写后核对失败")
    return dict(folder=str(target), layer_sha256=document["layer_sha256"], failed=result["failed"],
                status=result["status"], release_allowed=False, notice=document["notice"])
