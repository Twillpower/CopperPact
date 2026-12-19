"""Hand-authored wire graphs. No catalogue, route generator or example inputs."""
from copy import deepcopy
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from copperpact.drawing import reopen
from copperpact.library import EdaError
from copperpact.revision import normalized, translate
from copperpact.sheet import leads, prepare
from copperpact.terminals import check_tracks, guard_from_page
from tests.test_sheet import fixture, readback
from tests.test_recovery import PNG_BASE64


def graph():
    # One unordered, branched wire. Pin L connects through an elbow.
    parts = [dict(ref=k, primitive="part"+k, at=[x,y], points=[[x,y]], pins=["N"])
             for k,x,y in (("L",100,350),("R",210,360),("P",160,300))]
    wire = dict(id="tree", net="N", line=[
        160,360,210,360, 160,300,160,360, 130,360,130,350,
        130,350,100,350, 160,360,130,360])
    return dict(page="current",parts=parts,wires=[wire])


def evidence(obs, **label):
    records = []
    def add(kind,record_id,**values):
        records.append(json.dumps(dict(type=kind,id=record_id))+"||"+json.dumps(values))
    add("DOCHEAD","other",docType="SYMBOL",uuid="library")
    add("WIRE","tree",locked=True)
    add("DOCHEAD","p",docType="SCH_PAGE",uuid="current")
    for p in obs["parts"]:
        ident = p["primitive"]
        x,y = p["at"]
        add("COMPONENT",ident,x=x,y=y)
        for attr,dy in (("Designator",10),("Name",-10)):
            add("ATTR",ident+attr,parentId=ident,key=attr,x=x,y=y+dy,valueVisible=True)
    add("WIRE","tree",locked=False)
    line = obs["wires"][0]["line"]
    for i in range(0,len(line),4):
        x,y,u,v = line[i:i+4]
        add("LINE","s"+str(i),lineGroup="tree",startX=x,startY=y,endX=u,endY=v)
    values = dict(parentId="tree",key="NET",x=185,y=360,rotation=0,value="N",
                  align="LEFT_BOTTOM",valueVisible=True,locked=False)
    values.update(label)
    add("ATTR","a",**values)
    return "|\n".join(records).encode()


class TerminalMoveTests(unittest.TestCase):
    def setUp(self):
        self.obs = graph()
        self.guard = guard_from_page(evidence(self.obs), self.obs)

    def test_move_leaf_without_moving_the_tap_or_elbow(self):
        for ref,target,offset in (("P",[160,310],5),("L",[125,350],14),("R",[215,360],2)):
            after, moves = translate(self.obs,{ref:target},guard=self.guard)
            wire, = moves[0]["wires"]
            changed = [i for i,(a,b) in enumerate(zip(wire["old"],wire["line"])) if a!=b]
            self.assertEqual(changed,[offset])
            self.assertEqual(guard_from_page(evidence(after),after),self.guard)
            self.assertEqual(self.obs,graph())

    def test_segment_permutations_keep_all_endpoints(self):
        other = deepcopy(self.obs)
        line = other["wires"][0]["line"]
        pairs = [line[i:i+4] for i in range(0,len(line),4)]
        line[:] = [v for s in reversed(pairs) for v in s[2:]+s[:2]]
        self.assertEqual(normalized(other),normalized(self.obs))
        line[0] += 5
        self.assertNotEqual(normalized(other),normalized(self.obs))

    def test_no_evidence_contact_multiple_ends_or_direction_change(self):
        with self.assertRaisesRegex(ValueError,"共享"):
            translate(self.obs,{"L":[105,350]})
        for updates in ({"L":[130,350]}, {"L":[135,350]}, {"L":[100,345]},
                        {"P":[160,360]}, {"L":[95,350],"P":[160,305]}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                translate(self.obs,updates,guard=self.guard)
        self.obs["parts"].append(dict(ref="M",primitive="m",at=[160,360],pins=["N"],points=[[160,360]]))
        with self.assertRaisesRegex(ValueError,"末端"):
            translate(self.obs,{"M":[155,360]},guard=self.guard)

    def test_lock_or_detached_label(self):
        for lock in ("partR","tree"):
            with self.assertRaisesRegex(ValueError,"锁定"):
                translate(self.obs,{"R":[205,360]},guard=dict(self.guard,locked=[lock]))
        with self.assertRaisesRegex(ValueError,"脱离"):
            translate(self.obs,{"R":[180,360]},guard=self.guard)
        with self.assertRaisesRegex(ValueError,"重叠"):
            translate(self.obs,{"R":[185,360]},guard=self.guard)

    def test_reject_new_interior_crossing_even_when_the_netlist_matches(self):
        self.obs["parts"].append(dict(ref="B",primitive="partB",at=[90,340],pins=["V"],points=[[90,340]]))
        self.obs["wires"].append(dict(id="flag",net="",line=[90,340,90,355]))
        leads(self.obs)
        with self.assertRaisesRegex(ValueError,"交叉"):
            translate(self.obs,{"L":[85,350]},guard=self.guard)

    def test_saved_label_identity_and_page_scope(self):
        self.assertEqual(self.guard["locked"], [])
        for change in (dict(valueVisible=False),dict(parentId="other"),dict(value="M"),dict(x=1000)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                guard_from_page(evidence(self.obs,**change),self.obs)
        for change in (dict(x=180),dict(rotation=90),dict(locked=True)):
            self.assertNotEqual(self.guard,guard_from_page(evidence(self.obs,**change),self.obs))
        invalid = evidence(self.obs).replace(b'"startX": 160',b'"startX": 155',1)
        with self.assertRaisesRegex(ValueError,"原生线段"):
            guard_from_page(invalid,self.obs)

    def test_retired_line_record_does_not_replace_a_required_edge(self):
        raw = evidence(self.obs)
        retired = b'|\n{"type":"LINE","id":"past"}|||'
        self.assertEqual(self.guard,guard_from_page(raw+retired,self.obs))
        missing = b'|\n'.join(row for row in raw.split(b'|\n') if b'"s0"' not in row)
        with self.assertRaisesRegex(ValueError,"原生线段"):
            guard_from_page(missing+retired,self.obs)
        with self.assertRaises(ValueError):
            guard_from_page(raw+retired.replace(b'LINE',b'WIRE'),self.obs)

    def test_clearance_includes_text_body_and_flags(self):
        def check(ink=(),symbols=()):
            check_tracks(self.obs,self.guard["labels"],{},set(ink),set(symbols),set())
        check()
        with self.assertRaisesRegex(ValueError,"标注"):
            check(ink=[(160,340)])
        with self.assertRaisesRegex(ValueError,"穿过"):
            check(symbols=[(160,340)])
        with self.assertRaisesRegex(ValueError,"遮挡"):
            check(ink=[(185,365)])
        pin = dict(points=[[120,220]],pins=["SUPPLY"])
        stub = dict(id="a",net="",line=[120,220,120,240])
        obs = dict(parts=[pin],wires=[stub])
        with self.assertRaisesRegex(ValueError,"遮挡"):
            check_tracks(obs,{},{"SUPPLY":"Power"},{(120,250)},set(),set())

    def test_saved_guard_drift_blocks_report_even_with_matching_graph(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project = Mock(folder=root)
        project.opened.return_value = nullcontext()
        expected = dict(readback(),page="sheet",reopened=True)
        obs = dict(expected,preview=PNG_BASE64)
        receipt = dict(page="sheet",ids={p["ref"]:p["primitive"] for p in obs["parts"]})
        with patch("copperpact.drawing.invoke",return_value=obs), \
                patch("copperpact.terminals.saved_guard",return_value={"locked":["changed"]}) as read:
            with self.assertRaisesRegex(EdaError,"标注"):
                reopen(project,prepare(*fixture()),receipt,"mock",expected=expected,guard={"locked":[]})
            read.assert_called_once()
        self.assertTrue((root/"observed.json").is_file())
        self.assertFalse((root/"report.json").exists())
