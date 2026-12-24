"""Read the actual two-page archive shape without a host, model or user files."""

from contextlib import chdir
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact.contract import digest
from copperpact import folio_board, folio_source
from copperpact.folio_source import check_board, source
from copperpact.library import EdaError
from copperpact.workspace import fingerprint
from tests.test_folio import row
from tests.test_folio_guard import _line, _write


def archive(folder, project="relay-test", net="NODE", ref="X37"):
    # A split symbol with alphabetic pins and an explicitly unused pad.
    lib = row("C96", ["A", "B", "Z"])
    physical = dict(code="C96", pins={"B":net, "Z":None, "A":net})
    expected = dict(schema="copperpact.folio.expected.v1", project_id=project, source="external ledger",
                    parts={ref:physical}, links={net:[1,2]})
    part = dict(code="C96", pins={"A":net, "B":net, "Z":None}, units={"P":["A"], "Q":["B","Z"]})
    job = dict(schema="copperpact.folio.v1", project_id=project, name="Bridge fixture",
               expected=digest(expected), pages=[], parts={ref:part}, links=[net], layout=[], library={"C96":lib})
    receipt = dict(ids=["p", "q"], schematic="sch", physical={ref:"physical"}, units=[])
    obs = dict(project_id=project, pages=[], parts={ref:physical}, drc=[], native=[], previews=[])
    profile = dict(boards={"board":dict(uuid="board")}, schematics={"sch":dict(uuid="sch", board="board")},
                   sheets={}, pcbs={"pcb":dict(uuid="pcb", board="board")})
    files = {"blank.epcb2":"\n".join([_line("DOCHEAD",None,docType="PCB",uuid="pcb"),
                                      _line("META","META",board="board")])}
    records = {"netlist":dict(rows=[dict(ref=ref, uid="physical", footprint="land", code="C96",
                                         pins=[["A",net,"pin_A"],["Z",None,"pin_Z"],["B",net,"pin_B"]])], drc=[])}
    folder.mkdir(parents=True)
    for n, uid in enumerate(receipt["ids"],1):
        name, suffix = ("Entry", "P") if n==1 else ("Return", "Q")
        unit = ref+"."+suffix
        profile["sheets"][uid] = dict(uuid=uid, title=name, schematic_uuid="sch", zIndex=n)
        receipt["units"].append({unit:"unit"})
        job["pages"].append(dict(name=name, groups=[dict(title="Front end", units=[unit])]))
        image = ("synthetic "+name).encode()
        (folder / f"page-{n:02}.png").write_bytes(image)
        obs["previews"].append(sha256(image).hexdigest())
        fields = {"Device":"dev" if n==1 else "", "Footprint":"land" if n==1 else None, "Symbol":"lib",
                  "Manufacturer":"Fabricator", "Manufacturer Part":"part", "Designator":ref,
                  "Convert to PCB":"yes", "Supplier Part":"C96", "Unique ID":"physical"}
        lines = [_line("DOCHEAD", None, docType="DEVICE", uuid="dev"),
                 _line("META", "META", source="a"*32, attributes={}),
                 _line("DOCHEAD", None, docType="SYMBOL", uuid="lib"), _line("META", "META", source="b"*32),
                 _line("DOCHEAD", None, docType="FOOTPRINT", uuid="land"),
                 _line("META", "META", source="c"*32+"|owner", title="package"),
                 _line("POLY", "box", layerId=48, width=0, path=[-100,-60,"L",100,-60,100,60,-100,60,-100,-60])]
        for pin, x in (("A",-80), ("Z",0), ("B",80)):
            lines.append(_line("PAD", "pad"+pin, num=pin, centerX=x, centerY=0, padAngle=0, plated=True,
                               layerId=1, padType="NORMAL", specialPad=[], netName="", padOffsetX=0, padOffsetY=0,
                               hole=None, defaultPad=dict(padType="RECT",width=40,height=20)))
        lines.extend([_line("DOCHEAD", None, docType="SCH_PAGE", uuid=uid),
                      _line("META", "META", schematic="sch", title=name, zIndex=n),
                      _line("COMPONENT", "unit", partId=suffix, x=20, y=30),
                      _line("WIRE", "wire"),
                      _line("LINE", "edge", lineGroup="wire", startX=5, endX=10, startY=30, endY=30),
                      _line("ATTR", "label", parentId="wire", key="NET", value=net, x=5, y=30, valueVisible=True)])
        lines.extend(_line("ATTR", f"att{i}", key=k, value=v, parentId="unit") for i,(k,v) in enumerate(fields.items()))
        files[uid+".esch2"] = "\n".join(lines)
        pins = [[p,"pin_"+p,30 if p=="Z" else 10,30,p=="Z"] for p in part["units"][suffix]]
        unit_pins = [dict(number=p,name=role,at=[x,y],net=None if nc else net,line=None if nc else [5,30,10,30],
                          label=None if nc else [5,30,0]) for p,role,x,y,nc in pins]
        cell = dict(unit=unit, ref=ref, at=[20,30], anchor=[20,60], pins=unit_pins, code="C96", native=suffix)
        job["layout"].append(dict(name=name, texts=[], units=[cell]))
        read = dict(id="unit", ref=ref, uid="physical", native=suffix, at=[20,30], pins=pins, footprint="land",
                    fields=[["Designator",True,20,60,ref],["Name",True,20,48,"={Manufacturer Part}"]])
        records[f"read-{n:02}"] = dict(id=uid, title=False, name=name, items=[read], wires=[[net,[5,30,10,30]]],
                                       texts=[], paper="Drawing-Symbol_A4")
        records[f"created-{n:02}"] = {unit:"unit"}
        obs["pages"].append(dict(id=uid, name=name, units={unit:dict(id="unit", pins={p[0]:p[-1] for p in pins})}))
    files["Circuit.eprj3"] = json.dumps(dict(name=project,format="folder",profile=profile))
    _write(folder, files)
    stamp = fingerprint(folder,pages=2)
    obs.update(input_sha256=digest(job))
    checks = {k:[] for k in ("identity","pages","units","parts","pins","links","drc","native")}
    report = dict(project_id=project,input_sha256=digest(job),observed_sha256=digest(obs),project_sha256=stamp,
                  mode="eda",status="review_required",consistent=True,release_allowed=False,
                  checks=checks,receipt_sha256=digest(receipt))
    records.update(job=job,observed=obs,report=report,receipt=receipt)
    for k,v in records.items():
        (folder / (k+".json")).write_text(json.dumps(v),encoding="utf8")
    return expected, stamp


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.folder = Path("runs/drawing-original")
        self.expected, self.stamp = archive(self.folder)

    def load(self):
        return source(self.folder, self.expected, project_sha256=self.stamp)

    def test_shared_physical_identity_and_new_project(self):
        src = self.load()
        self.assertEqual(src["pages"],["p","q"])
        self.assertEqual(len(src["parts"]),1)
        self.assertEqual(src["parts"][0]["uid"],"physical")
        folder = Path("runs/drawing-renamed")
        expected, stamp = archive(folder, "alternate", "LINE_2", "P603")
        new = source(folder,expected,project_sha256=stamp)
        self.assertEqual(dict(new["parts"][0]["pins"]),{"A":"LINE_2","B":"LINE_2","Z":None})
        with self.assertRaises(ValueError):
            source(folder,self.expected,project_sha256=stamp)
        with self.assertRaises(ValueError):
            source(folder,expected,project_sha256=self.stamp)
        with self.assertRaises(ValueError):
            source(self.folder,self.expected,project_sha256=self.stamp,input_sha256=new["input_sha256"])
        self.assertEqual(fingerprint(self.folder,pages=2),self.stamp)

    def test_changed_evidence(self):
        for filename, change in [
            ("receipt",lambda r:r["ids"].reverse()),
            ("report",lambda r:r.update(mode="offline")),
            ("created-02",lambda r:r.update(fake="unit")),
            ("read-02",lambda r:r["items"][0]["pins"][1].__setitem__(-1,False)),
            ("read-02",lambda r:r["items"][0].update(footprint="borrowed")),
            ("read-01",lambda r:r["items"][0].update(uid="different")),
            ("netlist",lambda r:r["rows"][0]["pins"][2].__setitem__(1,"wrong")),
            ("netlist",lambda r:r["drc"].append("warning")),
        ]:
            with self.subTest(filename=filename):
                path = self.folder/(filename+".json")
                original = path.read_bytes()
                data = json.loads(original)
                change(data)
                path.write_text(json.dumps(data),encoding="utf8")
                with self.assertRaises(ValueError):
                    self.load()
                path.write_bytes(original)
        (self.folder/"page-01.png").write_bytes(b"stale")
        with self.assertRaises(ValueError):
            self.load()

    def test_archive_can_be_verified_without_examples_or_test_package(self):
        shutil.copytree(Path(folio_source.__file__).parent, "copperpact", ignore=shutil.ignore_patterns("__pycache__"))
        code = ("import sys,json; from copperpact.folio_source import source,check_board; "
                "folder, expected, stamp, board=json.load(sys.stdin); "
                "s=source(folder,expected,project_sha256=stamp);print(json.dumps(check_board(s,board)))")
        data = [self.folder.as_posix(), self.expected, self.stamp, self.board(self.load())]
        run = subprocess.run([sys.executable, "-B", "-S", "-E", "-X", "utf8", "-c", code],
                             input=json.dumps(data), capture_output=True, encoding="utf8", timeout=30)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertTrue(json.loads(run.stdout)["consistent"])

    def test_two_page_board_preview_binds_project_and_geometry(self):
        second = Path("runs/drawing-alternate")
        expected, stamp = archive(second, "other-project", "PAIR", "W51")
        calls, receipts = [], []
        for folder, assertion, revision, ref, net in (
            (self.folder, self.expected, self.stamp, "X37", "NODE"),
            (second, expected, stamp, "W51", "PAIR")
        ):
            src = source(folder, assertion, project_sha256=revision)
            board = self.board(src, ref, net)
            # The unused third land lies directly between the two live lands.
            board.update(board=[0,0,12000,10000], keepouts=[], holes={"bolt":[9500,5000,1200]}, vias=[],
                         rules=dict(width=150,edge=500,clearance=150,mask=40,
                                    bridge=dict(diameter=600,drill=300,clearance=150,ring=125)),
                         lines=[[net,1,180,4000,2968,5000,3968], [net,1,180,5000,3968,5000,6032],
                                [net,1,180,5000,6032,4000,7032]], release_allowed=False)
            args = [folder.as_posix(), assertion, board]
            review = folio_board.preview(*args)
            self.assertEqual(review["key"],dict(pages=["p","q"], schematic="sch", pcb="pcb"))
            self.assertEqual(review["counts"],dict(parts=1,pads=3,nc=1,nets=1,lines=3,vias=0,holes=1))
            self.assertEqual(review["labels"][0][0],ref)
            self.assertEqual(review["board_sha256"], digest(board))
            self.assertFalse(review["release_allowed"])
            calls.append(args)
            receipts.append(review)
        self.assertNotEqual(receipts[0]["approval"],receipts[1]["approval"])
        wider = deepcopy(calls[-1])
        wider[-1]["lines"][1][2] = 250
        self.assertNotEqual(folio_board.preview(*wider)["approval"],receipts[1]["approval"])
        with patch.object(folio_board,"restore",side_effect=AssertionError("unexpected board write")) as restore:
            for args, stale in ((calls[1],receipts[0]), (wider,receipts[1])):
                with self.assertRaisesRegex(EdaError, "确认已过期"):
                    folio_board.apply(*args,approval=stale["approval"])
            restore.assert_not_called()
        self.assertEqual(set(Path("runs").iterdir()), {self.folder,second})
        shutil.copytree(Path(folio_source.__file__).parent, "copperpact", ignore=shutil.ignore_patterns("__pycache__"))
        code = ("import sys,json; from copperpact.folio_board import preview; "
                "print(json.dumps([preview(*args) for args in json.load(sys.stdin)]))")
        run = subprocess.run([sys.executable, "-B", "-S", "-E", "-X", "utf8", "-c", code],
                             input=json.dumps(calls), capture_output=True, encoding="utf8", timeout=30)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(run.stdout),receipts)

    def test_same_native_footprint_can_be_checked_in_saved_pcb(self):
        path = self.folder/"Circuit"
        paper = (path/"p.esch2").read_text(encoding="utf8").splitlines()
        raw = "\n".join(paper[4:10] + [(path/"blank.epcb2").read_text(encoding="utf8")]).encode()
        self.assertEqual(folio_source._footprints(raw),self.load()["footprints"])
        with self.assertRaises(ValueError):
            folio_source._footprints((path/"p.esch2").read_bytes())

    def test_raw_project_conflicts_even_if_rehashed(self):
        for name, before, after in [
            ("p.esch2",'"width": 40','"width": 42'),
            ("q.esch2",'"value": "NODE"','"value": "OTHER"'),
            ("p.esch2",'"value": "physical"','"value": "stray"'),
            ("blank.epcb2",'"board": "board"','"board": "other"'),
            ("blank.epcb2",'"board": "board"}|','"board": "board"}|\n'+_line("VIA", "old"))
        ]:
            with self.subTest(name=name,before=before):
                path = self.folder/"Circuit"/name
                original = path.read_bytes()
                path.write_text(original.decode().replace(before,after),encoding="utf8")
                report = self.folder/"report.json"
                new_stamp = fingerprint(self.folder,pages=2)
                self.assertNotEqual(self.stamp,new_stamp)
                report.write_text(json.dumps(dict(json.loads(report.read_bytes()),project_sha256=new_stamp)),
                                  encoding="utf8")
                with self.assertRaises(ValueError):
                    source(self.folder,self.expected,project_sha256=new_stamp)
                path.write_bytes(original)

    def board(self,src,ref="X37",network="NODE"):
        inputs = {k:src[k] for k in ("project_sha256","input_sha256","expected_sha256")}
        pads = [dict(ref=ref, pin=pin, net=net, at=[4000,y], size=[508,1016], shape="rect",
                     bbox=[3746,y-508,4254,y+508], drill=0, slot=None)
                for pin, net, y in (("A",network,2968), ("B",network,7032), ("Z",None,5000))]
        component = dict(ref=ref,code="C96",rotation=90,at=[4000,5000],box=[2476,2460,5524,7540])
        return dict(inputs=inputs,unit="um",parts=[component],
                    pads=pads,footprint_vias=[])

    def test_pad_and_hole_proof(self):
        src = self.load()
        b = self.board(src)
        stats = check_board(src,b)
        self.assertEqual([stats[k] for k in ("parts","nets","pads","nc")],[1,1,3,1])
        fp = src["footprints"]["land"]
        fp["pads"]["A"].update(hole={"holeType":"SLOT","width":20,"height":10},relativeAngle=0,layerId=12)
        b["pads"][0].update(slot=[254,508],drill=254)
        fp["vias"].append(dict(viaType="NORMAL",netName="",centerX=0,centerY=0,holeDiameter=5,viaDiameter=10))
        b["footprint_vias"].append(dict(ref="X37",owner="Z",net=None,x=4000,y=5000,hole=127,diameter=254))
        self.assertTrue(check_board(src,b)["consistent"])
        for change in (lambda v:v["pads"][0].update(slot=[508,254]),
                       lambda v:v["pads"][2].update(net="NODE"),
                       lambda v:v["pads"].append(v["pads"][1]),
                       lambda v:v["pads"][0].update(at=[4000,2969]),
                       lambda v:v["footprint_vias"][0].update(net="NODE"),
                       lambda v:v["footprint_vias"].clear(),
                       lambda v:v["parts"][0].update(uid="wrong"),
                       lambda v:v["parts"][0].update(box=[2477,2460,5524,7540]),
                       lambda v:v["parts"][0].update(rotation=270)):
            with self.subTest(change=change):
                wrong = deepcopy(b)
                change(wrong)
                with self.assertRaises(ValueError):
                    check_board(src,wrong)

    def test_polygon_retains_both_orientation_records(self):
        src = self.load()
        b = self.board(src)
        pad = src["footprints"]["land"]["pads"]["Z"]
        pad.update(padAngle=90,defaultPad=dict(padType="POLYGON",path=[-20,-10,"L",20,-10,20,10,-20,10,-20,-10]))
        b["pads"][2].update(shape="polygon",size=[1016,508],bbox=[3492,4746,4508,5254],
                            raw_bbox=[3746,4492,4254,5508],
                            polygon=[[4508,5254],[3492,5254],[3492,4746],[4508,4746],[4508,5254]],
                            raw_polygon=[[4254,4492],[4254,5508],[3746,5508],[3746,4492],[4254,4492]])
        self.assertTrue(check_board(src,b)["consistent"])
        b["pads"][2].pop("raw_polygon")
        with self.assertRaises(ValueError):
            check_board(src,b)
