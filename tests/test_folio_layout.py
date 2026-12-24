"""Offline layout and host gates, with synthetic four-sided and split parts.

Every physical pin must survive placement, including NC. Only matching nets may
share a direct segment. A stale preview, a partial observation, invalid geometry
or overflowing content must never open the editor or authorize release. Choose
A3 only when necessary. Each shared rail must reach every aligned branch on
the wiring grid without connecting another network or an unused pin.
"""
from base64 import b64decode, b64encode
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

from copperpact import folio_host as host
from copperpact.contract import digest
from copperpact.folio import prepare
from copperpact.folio_layout import layout
from tests.test_folio import inputs, observation, report, row
from tests.test_recovery import OTHER, PNG, PNG_BASE64


def _single():
    numbers = [str(i) for i in range(1, 145)]
    chip = row("C8", numbers)
    geo = chip["geometry"]
    geo["bodyBBox"] = dict(minX=-180, minY=-180, maxX=180, maxY=180)
    nets = {}
    for point in geo["pins"]:
        n = point["pinNumber"]
        edge, track = divmod(int(n)-1, 36)
        step = -175 + 10*track
        x, y = ((-190,step), (190,step), (step,190), (step,-190))[edge]
        point.update(x=x, y=y, side=("left","right","top","bottom")[edge])
        nets[n] = None if not track else f"BUS_{track}"
    design = dict(schema="copperpact.folio.v1", project_id="dense", name="四边封装",
                  pages=[dict(name="引脚", groups=[dict(title="信号", units=["U8"])])],
                  parts={"U8":dict(code="C8", pins=nets)}, links=[])
    pin_table = {str(i): None if i%36 == 1 else f"BUS_{(i-1)%36}" for i in range(1,145)}
    expected = dict(schema="copperpact.folio.expected.v1", project_id="dense", source="matrix",
                    parts={"U8":dict(code="C8", pins=pin_table)}, links={})
    return design, expected, [report(chip)]


def _split():
    design, expected, reports = inputs()
    main, contact = reports[0]["rows"]
    sections = {}
    for native, suffix in (("bank B","2"), ("bank A","1")):
        numbers = design["parts"]["X14"]["units"][suffix]
        pins = [p for p in main["geometry"]["pins"] if p["pinNumber"] in numbers]
        for i, point in enumerate(pins):
            point.update(x=50 if i%2 else -50, y=10*(i//2-16), side="right" if i%2 else "left")
        sections[native] = dict(uuid=main["symbol"], pins=pins,
                                bodyBBox=dict(minX=-40, minY=-170, maxX=40, maxY=170))
    main["unitGeometries"] = sections
    return design, expected, [report(main, _two_pin(contact))]


def _two_pin(contact):
    contact["geometry"]["bodyBBox"] = dict(minX=-10, minY=-10, maxX=10, maxY=10)
    for p in contact["geometry"]["pins"]:
        left = p["pinNumber"] == "1"
        p.update(x=-20 if left else 20, y=0, side="left" if left else "right")
    return contact


def _expand(geo, axis, extent=900):
    # Keep both edges outside a centred body so only the paper size is at fault.
    geo["bodyBBox"].update({"min"+axis: -extent, "max"+axis: extent})
    lower, upper = ("left","right") if axis == "X" else ("bottom","top")
    for point in geo["pins"]:
        if point["side"] in (lower,upper):
            point[axis.lower()] = -(extent+10) if point["side"] == lower else extent+10


def _pairs(pairs):
    contact = _two_pin(row("C47", ["1","2"]))
    refs = ["T"+str(i) for i in range(1, len(pairs)+1)]
    design = dict(schema="copperpact.folio.v1", project_id="branches", name="Signals", links=[],
                  pages=[dict(name="Branches", groups=[dict(title="Signals", units=refs)])])
    expected = dict(schema="copperpact.folio.expected.v1", project_id="branches", source="pairs", links={})
    design["parts"] = {ref:dict(code="C47", pins={"1":a,"2":b}) for ref,(a,b) in zip(refs,pairs)}
    expected["parts"] = {ref:dict(code="C47", pins=dict(zip(("1","2"),pairs[i])))
                         for i,ref in enumerate(refs)}
    return design, expected, [report(contact)]


class FolioLayoutTests(unittest.TestCase):
    def test_long_index_reserves_complete_lines(self):
        from copperpact.folio_layout import _page
        job = prepare(*_pairs([("A","B"),("A","B")]))
        index = {f"BUS_{n:02d}":[1,3,19,38] for n in range(24)}
        sheet = _page(job,job["pages"][0],1,index)
        rows = [row for row in sheet["texts"] if row[2].startswith("跨页")]
        self.assertGreater(len(rows),1)
        self.assertTrue(all(len(row[2])*5+10 <= 1080 for row in rows))
        self.assertEqual([x for row in rows for x in row[2][6:].split("     ")],
                         [k+"  03/19/38" for k in index])
        self.assertLess(max(y for _,y,_,_ in sheet["frames"]),min(row[1] for row in rows)-10)
        with self.assertRaisesRegex(ValueError,"索引太长"):
            _page(job,job["pages"][0],1,{"Q"*240:[1,3]})

    def test_bottom_contact_body_clearance(self):
        from copperpact.folio_layout import _cell
        job = prepare(*_pairs([("A","B"),("A","B")]))
        geo = job["library"]["C47"]["geometry"]
        geo["bodyBBox"].update(minY=-20,maxY=0)
        for i,p in enumerate(geo["pins"]):
            p.update(x=i*10,y=-20,length=20,side="bottom")
        self.assertGreater(_cell(job,"T1")["anchor"][1]-12,20)

    def test_caption_clears_both_body_orientations_without_mirroring_pins(self):
        from copperpact.folio_layout import _cell
        job = prepare(*_pairs([("CLK","REF"), ("REF","CLK")]))
        geo = job["library"]["C47"]["geometry"]
        for pin in geo["pins"]:
            pin["y"] = 10
        for low, high in ((-23.5, 12), (-12, 23.5), (-91, 12), (-15, 15)):
            with self.subTest(low=low, high=high):
                geo["bodyBBox"].update(minY=low, maxY=high)
                before = deepcopy(geo)
                cell = _cell(job, "T1")
                value_y = cell["anchor"][1] - 12
                self.assertGreaterEqual(value_y, max(high, -low) + 4)
                self.assertGreaterEqual(cell["bounds"][3], cell["anchor"][1] + 9)
                self.assertEqual(sorted((p["x"], p["y"]) for p in cell["pins"]),
                                 [(-20, 10), (20, 10)])
                self.assertEqual(geo, before)

    def test_caption_uses_existing_space_before_enlarging_cell(self):
        from copperpact.folio_layout import _cell
        job = prepare(*_pairs([("S","R"), ("S","R")]))
        geo = job["library"]["C47"]["geometry"]
        normal = _cell(job, "T1")
        geo["bodyBBox"]["minY"] = -15
        shifted = _cell(job, "T1")
        self.assertGreater(shifted["anchor"][1], normal["anchor"][1])
        self.assertEqual(shifted["bounds"][3], normal["bounds"][3])
        self.assertEqual(shifted["pins"], normal["pins"])
        geo["bodyBBox"]["minY"] = -600
        with self.assertRaisesRegex(ValueError, "超过页面高度"):
            layout(job)

    def setUp(self):
        project = self.enterContext(patch.object(host, "Project"))
        self.addCleanup(project.assert_not_called)

    def test_four_sided_large_symbol(self):
        job = prepare(*_single())
        [page] = layout(job)
        [cell] = page["units"]
        self.assertIsNone(cell["native"])
        self.assertEqual(len(cell["pins"]), 144)
        origin_x, origin_y = cell["at"]
        by_number = {p["number"]:p for p in cell["pins"]}
        self.assertEqual(by_number.keys(), job["parts"]["U8"]["pins"].keys())
        for number, net in job["parts"]["U8"]["pins"].items():
            pin = by_number[number]
            self.assertEqual(pin["net"], net)
            if net is None:
                self.assertIsNone(pin["line"])
                self.assertIsNone(pin["label"])
                continue
            x, y, u, v = pin["line"]
            self.assertEqual(pin["at"], [x,y])
            self.assertTrue(0 < u < 1190 and 0 < v < 780)
            self.assertEqual(pin["label"], [min(x,u), min(y,v), 0 if y == v else 90])
            if int(number) <= 72:
                self.assertEqual(y, v)
                self.assertGreater((u-x)*(x-origin_x), 0)
            else:
                self.assertEqual(x, u)
                self.assertGreater((v-y)*(y-origin_y), 0)

    def test_paper_follows_occupied_extent_without_rescaling(self):
        for axis, extent, size in (("X",450,"A4"), ("X",690,"A3"), ("Y",410,"A3")):
            design, expected, reports = _single()
            [chip] = reports[0]["rows"]
            _expand(chip["geometry"], axis, extent)
            job = prepare(design, expected, [report(chip)])
            job["layout"] = layout(job)
            [page] = job["layout"]
            [cell] = page["units"]
            with self.subTest(axis=axis, extent=extent):
                self.assertEqual(page.get("paper","A4"), size)
                width, top = (1650,1120) if size == "A3" else (1170,790)
                x,y = cell["at"]
                l,b,r,t = cell["bounds"]
                self.assertTrue(0 < x+l < x+r < width and 0 < y+b < y+t < top)
                points = {p["number"]:p["at"] for p in cell["pins"]}
                self.assertEqual(points, {p["pinNumber"]:[x+p["x"],y+p["y"]] for p in chip["geometry"]["pins"]})
                replies = [dict(ids=["sheet"], schematic="s"), dict(ids={"U8":"symbol"}),
                           dict(physical={"U8":"whole"})]
                with patch.object(host, "_invoke", side_effect=replies) as bridge, patch.object(host, "store"):
                    receipt = host._write(MagicMock(), job)
                preview = host.execute(design, expected, [report(chip)])
                self.assertEqual(preview["preview_only_pages"], [page["name"]] if size=="A3" else [])
                if size=="A3":
                    with patch.object(host,"Project") as editor, self.assertRaisesRegex(ValueError,"A3"):
                        host.execute(design,expected,[report(chip)],approval=preview["input_sha256"])
                    editor.assert_not_called()
                wrong = "Drawing-Symbol_A4" if size == "A3" else "Drawing-Symbol_A3"
                with patch.object(host, "_invoke", return_value=dict(paper=wrong,preview=PNG_BASE64)), \
                        patch.object(host, "store"), self.assertRaisesRegex(host.EdaError,"图框"):
                    host._read(MagicMock(), job, receipt)

    def test_split_units_and_page_references(self):
        args = _split()
        before = deepcopy(args)
        preview = host.execute(*args)
        self.assertEqual(host.execute(*args), preview)
        self.assertEqual(args, before)
        self.assertEqual(preview["mode"], "preview")
        self.assertFalse(preview["release_allowed"])
        self.assertEqual(preview["links"], ["RETURN"])
        self.assertEqual([p["name"] for p in preview["changes"]], ["Front","Rear"])
        for i, page in enumerate(preview["changes"], 1):
            bank, connector = page["units"]
            self.assertEqual(bank["native"], "bank A" if i == 1 else "bank B")
            self.assertEqual(bank["ref"], "X14")
            self.assertEqual(len(bank["pins"]), 64 if i == 1 else 66)
            self.assertLess(bank["at"][0]+bank["bounds"][2], connector["at"][0]+connector["bounds"][0])
            texts = [t[2] for t in page["texts"]]
            self.assertTrue(any("RETURN" in t and f"{3-i:02}" in t for t in texts))
            self.assertFalse(any("SENSE" in t or "DRIVE" in t for t in texts))
            self.assertEqual("See page 1" in texts, i == 2)

    def test_only_facing_pins_on_the_same_net_share_a_wire(self):
        for same in (True, False):
            pair = ("DRIVE","RETURN")
            [page] = layout(prepare(*_pairs([pair, pair[::-1] if same else pair])))
            a,b = page["units"]
            right = next(p for p in a["pins"] if p["number"] == "2")
            left = next(p for p in b["pins"] if p["number"] == "1")
            self.assertEqual(len(host._lines(page)), 3 if same else 4)
            if same:
                self.assertEqual(right["line"], right["at"] + left["at"])
                self.assertIsNone(left["label"])
                self.assertIsNone(left["line"])
            else:
                self.assertLess(right["line"][2], left["line"][2])

    def test_routing_grid_includes_merged_labels_and_vertical_leads(self):
        pair = ("WIDE_TRACK_1","SLIM_1")
        for args in (_single(), _split(), _pairs([pair,pair[::-1]]), _pairs([pair]*3)):
            for page in layout(prepare(*args)):
                for cell in page["units"]:
                    self.assertTrue(all(v%5 == 0 for v in cell["at"]))
                for net, line, label in host._lines(page):
                    x,y,u,v = line
                    self.assertNotEqual(x==u, y==v)
                    self.assertTrue(all(n%5 == 0 for n in line), line)
                    if label:
                        a,b,angle = label
                        self.assertEqual((a%5,b%5), (0,0), label)
                        self.assertTrue(min(x,u)<=a<=max(x,u) and min(y,v)<=b<=max(y,v))
                        self.assertEqual(angle, 90 if x==u else 0)

    def test_off_grid_connected_pin_is_rejected_without_rounding(self):
        for axis in ("x","y"):
            design, expected, reports = _pairs([("BUS","OUT")]*3)
            [contact] = reports[0]["rows"]
            contact["geometry"]["pins"][0][axis] += 1
            job = prepare(design, expected, [report(contact)])
            before = deepcopy(job)
            with self.subTest(axis=axis):
                with self.assertRaisesRegex(ValueError, "连接引脚偏离栅格"):
                    layout(job)
                self.assertEqual(job, before)

    def test_native_groups_follow_connected_endpoints(self):
        [page] = layout(prepare(*_pairs([("FIRST","SECOND")]*4)))
        groups = host._wire_groups(page)
        self.assertEqual({name:len(lines) for name,lines,label in groups}, {"FIRST":7,"SECOND":7})
        self.assertEqual(len(groups), 2)
        for name, lines, label in groups:
            self.assertTrue(label)
            self.assertCountEqual(lines,[line for n,line,_ in host._lines(page) if n==name])
        broken = deepcopy(page)
        broken["rails"][0][0] = "UNRELATED"
        with self.assertRaisesRegex(ValueError, "短接"):
            host._wire_groups(broken)
        broken = deepcopy(page)
        broken["rails"].pop(0)
        with self.assertRaisesRegex(ValueError, "唯一网标"):
            host._wire_groups(broken)
        [separate] = layout(prepare(*_pairs([("FIRST","SECOND")]*2)))
        self.assertEqual(len(host._wire_groups(separate)), 4)

    def test_parallel_captions_have_clearance_before_packing(self):
        from copperpact.lettering import advance
        for name in ("S", "WIDE_MODULE_WWW_123456", "并联支路长名称测试"):
            job = prepare(*_pairs([("UP","DOWN")]*4))
            job["library"]["C47"]["name"] = name
            original = deepcopy(job)
            [page] = layout(job)
            self.assertEqual(job, original)
            for unit in page["units"][1:]:
                lo, hi = sorted(pin["line"][2] for pin in unit["pins"])
                x = unit["anchor"][0]
                self.assertGreaterEqual(x - lo, 10)
                self.assertGreaterEqual(hi - x - max(36, advance(name)), 10)
                self.assertLessEqual(unit["at"][0] + unit["bounds"][0], lo)
                self.assertGreaterEqual(unit["at"][0] + unit["bounds"][2], hi)
            self.assertEqual(len(host._wire_groups(page)), 2)

    def test_parallel_rails_join_each_branch_without_duplicate_labels(self):
        left, right = "BUS_1", "BRANCH_2"
        dual = [(left,right)]*3
        one = [(left,right)]*2 + [(left,"LONGER_OUTPUT")]*2
        for pairs, shared in ((dual, {left,right}), (one, {left}), ([p[::-1] for p in one], {left})):
            [page] = layout(prepare(*_pairs(pairs)))
            with self.subTest(pairs=pairs):
                targets = {net:[] for net in shared}
                leads = []
                self.assertEqual(len(page["units"]), len(pairs))
                for i, cell in enumerate(page["units"]):
                    for pin in cell["pins"]:
                        net = pairs[i][int(pin["number"])-1]
                        self.assertEqual(pin["net"], net)
                        self.assertEqual(pin["line"][:2], pin["at"])
                        self.assertEqual(pin["line"][1], pin["line"][3])
                        self.assertEqual(pin["label"] is not None, i==0 or net not in shared)
                        leads.append([net, pin["line"], pin["label"]])
                        if net in shared:
                            targets[net].append(pin["line"][2:])
                rails = []
                for net, ends in targets.items():
                    for a,b in zip(ends, ends[1:]):
                        self.assertEqual(a[0], b[0])
                        self.assertGreater(a[1], b[1])
                        rails.append([net,a+b,None])
                self.assertCountEqual(page["rails"], rails)
                self.assertCountEqual(host._lines(page), leads+rails)

    def test_rails_do_not_bridge_distinct_or_unaligned_pins(self):
        pair = ("A","B")
        for pairs in ([pair]*2, [pair,pair[::-1]]*2, [pair,pair,("A",None)], [("A","A")]*3):
            with self.subTest(pairs=pairs):
                [page] = layout(prepare(*_pairs(pairs)))
                self.assertFalse(page.get("rails"))
                self.assertTrue(all(x!=u and y==v for _,(x,y,u,v),_ in host._lines(page)))
        design, expected, reports = _pairs([pair]*3)
        [contact] = reports[0]["rows"]
        longer = deepcopy(contact)
        longer["code"] = "C48"
        _expand(longer["geometry"], "X", 30)
        for doc in (design,expected):
            doc["parts"]["T2"]["code"] = "C48"
        [page] = layout(prepare(design, expected, [report(contact,longer)]))
        self.assertFalse(page.get("rails"))
        self.assertEqual(len(host._lines(page)), 6)

    def test_page_batches_keep_one_physical_part_across_banks(self):
        args = _split()
        job = prepare(*args)
        job["layout"] = layout(job)
        previous = {"X14":"whole", "P7":"a"}
        physical = dict(previous, P9="b")
        replies = [dict(ids=["front","rear"], schematic="schematic"),
                   dict(ids={"X14.1":"a1","P7":"a2"}), dict(physical=previous),
                   dict(ids={"X14.2":"b1","P9":"b2"}), dict(physical=physical)]
        with patch.object(host, "_invoke", side_effect=replies) as bridge, patch.object(host, "store"):
            receipt = host._write(MagicMock(), job)
        calls = bridge.call_args_list
        self.assertEqual([c.args[1] for c in calls], ["setup","populate","connect","populate","connect"])
        self.assertEqual(calls[-1].kwargs["physical"], previous)
        self.assertEqual(receipt["physical"], physical)
        oracle = args[1]["parts"]["X14"]["pins"]
        flags = {}
        for i, native in ((1,"bank A"), (3,"bank B")):
            bank, contact = calls[i].kwargs["parts"]
            self.assertEqual(bank["native"], native)
            self.assertEqual(bank["ref"], "X14")
            self.assertEqual(bank["physicalPins"].split(","), sorted(oracle))
            self.assertIsNone(contact["native"])
            for number, name, x, y, nc in bank["pins"]:
                self.assertNotIn(number, flags)
                flags[number] = nc
        self.assertEqual(flags, {n:net is None for n,net in oracle.items()})

    def test_invalid_or_oversized_geometry_blocks_preview(self):
        for fault in ("width", "height", "pitch", "coincident", "side", "coordinate", "missing"):
            design, expected, reports = _single()
            [chip] = reports[0]["rows"]
            geo = chip["geometry"]
            a, b = geo["pins"][:2]
            if fault == "width": _expand(geo, "X")
            if fault == "height": _expand(geo, "Y")
            if fault == "pitch": b["x"] = a["x"]-5
            if fault == "coincident": b["x"] = a["x"]
            if fault == "side": a["side"] = "unknown"
            if fault == "coordinate": a["x"] = False
            if fault == "missing": del geo["bodyBBox"]
            job = prepare(design, expected, [report(chip)])
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                layout(job)
        design, expected, reports = _split()
        main, contact = reports[0]["rows"]
        _expand(contact["geometry"], "X")
        with self.assertRaisesRegex(ValueError, "图面"):
            host.execute(design, expected, [report(main,contact)])

    def test_inward_facing_leads_cannot_pass_spacing_checks_alone(self):
        # Swap opposing edges together to preserve track pitch and uniqueness.
        for a,b in (("left","right"), ("top","bottom")):
            design, expected, reports = _single()
            [chip] = reports[0]["rows"]
            for p in chip["geometry"]["pins"]:
                p["side"] = {a:b, b:a}.get(p["side"], p["side"])
            job = prepare(design, expected, [report(chip)])
            with self.subTest(axis=a), self.assertRaises(ValueError):
                layout(job)

    def test_changed_sheet_library_or_oracle_invalidates_approval(self):
        stamp = host.execute(*_split())["input_sha256"]
        for fault in ("sheet","library","oracle"):
            design, expected, reports = _split()
            if fault == "sheet": design["pages"][0]["notes"] = ["Revised"]
            if fault == "oracle": expected["source"] = "next revision"
            if fault == "library":
                main, contact = reports[0]["rows"]
                reports = [report(main, dict(contact, device="1"*32))]
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                host.execute(design, expected, reports, approval=stamp)

    def test_native_preview_archive_binds_page_number_and_literal_title(self):
        def archive(*files):
            data = BytesIO()
            with ZipFile(data,"w") as bundle:
                for name, content in files:
                    bundle.writestr(name, content)
            return b64encode(data.getvalue()).decode("ascii")

        names = ["A+B", "输入 (2)"]
        front = ("review_1-A+B_2025-04-15.png", PNG)
        rear = ("review_2-输入 (2)_2025-04-15.png", OTHER)
        encoded = archive(rear, front)
        self.assertEqual(list(map(b64decode, host._images(encoded, names))), [PNG,OTHER])
        for invalid in (PNG_BASE64, archive(front), archive(front, rear, ("extra.png", PNG)),
                        archive(front, ("other_1-A+B_2025-04-15.png", OTHER)),
                        archive(rear, ("../"+front[0], PNG)),
                        archive(rear, (front[0].replace("A+B","AAAB"), PNG)),
                        archive(rear, (front[0].replace("_1-","_2-"), PNG))):
            with self.assertRaises(host.EdaError):
                host._images(invalid, names)

    def test_replay_requires_binding_and_native_evidence(self):
        args = _split()
        job = prepare(*args)
        job["layout"] = layout(job)
        obs = dict(observation(job, args[1]), native=[])
        result = host.execute(*args, observed=obs)
        self.assertTrue(result["consistent"], result["checks"])
        self.assertEqual(result["mode"], "offline")
        self.assertEqual(result["status"], "review_required")
        self.assertFalse(result["release_allowed"])
        with self.assertRaises(ValueError):
            host.execute(*args, approval=digest(job), observed=obs)
        for key in ("project_id","input_sha256","native"):
            partial = dict(obs)
            del partial[key]
            result = host.execute(*args, observed=partial)
            with self.subTest(missing=key):
                self.assertFalse(result["consistent"])
                self.assertEqual(result["status"], "rejected")
                self.assertTrue(result["checks"]["native" if key=="native" else "identity"])
                self.assertFalse(result["release_allowed"])

    def test_native_readback_checks_wire_and_text_even_with_clean_netlist(self):
        args = _single()
        job = prepare(*args)
        job["layout"] = layout(job)
        [page] = job["layout"]
        [cell] = page["units"]
        table = args[1]["parts"]["U8"]["pins"]
        lib = job["library"]["C8"]
        board = dict(rows=[dict(ref="U8", uid="whole", code="C8", footprint=lib["footprint"],
                                pins=[[n,table[n],name] for n,name in lib["pins"]])], drc=[])
        receipt = dict(ids=["sheet"], units=[{"U8":"symbol"}], physical={"U8":"whole"}, schematic="s")
        x, y = cell["anchor"]
        # Attribute order, segment direction and collection order are immaterial.
        item = dict(id="symbol", ref="U8", uid="whole", at=cell["at"], footprint=lib["footprint"],
                    pins=[[p["number"],p["name"],*p["at"],table[p["number"]] is None] for p in cell["pins"]],
                    fields=[["Name",True,x,y-12,lib["name"]], ["Designator",True,x,y,"U8"]])
        wires = [[table[p["number"]],p["line"][2:]+p["line"][:2]]
                 for p in reversed(cell["pins"]) if p["line"]]
        raw = dict(id="sheet", name=page["name"], items=[item], preview=PNG_BASE64, title=False,
                   paper="Drawing-Symbol_A4",
                   texts=[t[:3] for t in reversed(page["texts"])], wires=wires)
        valid = ("none", "={Value}", "={Manufacturer Part}")
        for fault in (*valid, "net", "segment", "missing", "hidden", "value", "ref", "position", "text"):
            data = deepcopy(raw)
            component = data["items"][0]
            if fault.startswith("="): component["fields"][0][4] = fault
            if fault == "net": data["wires"][0][0] = "WRONG"
            if fault == "segment": data["wires"][0][1][0] += 10
            if fault == "missing": del component["fields"]
            if fault == "hidden": component["fields"][1][1] = False
            if fault == "value": component["fields"][0][4] = "wrong"
            if fault == "ref": component["fields"][1][4] = "U9"
            if fault == "position": component["fields"][0][2] += 30
            if fault == "text": data["texts"][0][2] = "wrong"
            with self.subTest(fault=fault), patch.object(host, "_invoke", side_effect=[data,board]), \
                    TemporaryDirectory() as folder:
                obs = host._read(MagicMock(folder=Path(folder)), job, receipt)
                self.assertEqual((Path(folder)/"page-01.png").read_bytes(), PNG)
                result = host.execute(*args, observed=obs)
                self.assertEqual(bool(result["checks"]["native"]), fault not in valid)
                self.assertEqual(result["consistent"], fault in valid)
                self.assertFalse(result["release_allowed"])
