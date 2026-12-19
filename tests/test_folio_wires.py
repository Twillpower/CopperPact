"""Physical terminals and saved native grouping on independently edited folios."""
from contextlib import chdir
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact.contract import digest
from copperpact.folio_edit import execute
from copperpact.folio_guard import review
from copperpact.workspace import fingerprint
from tests.test_folio_guard import _fixture, _line, _write


def _wire(key, paths, name, point, *, locked=False):
    rows = [_line("WIRE",key,locked=locked)]
    for i,(x,y,u,v) in enumerate(paths):
        rows.append(_line("LINE",key+str(i),lineGroup=key,startX=x,startY=y,endX=u,endY=v))
    if name:
        rows.append(_line("ATTR",key+"-net",parentId=key,key="NET",value=name,
                          x=point[0],y=point[1],valueVisible=True,locked=False))
    return "\n".join(rows)


def _replace(raw, wire):
    rows = [s for s in raw.splitlines() if json.loads(s.split("||")[0]).get("id") not in ("wire","tag","segment")]
    return "\n".join(rows+[wire])


def _retired(kind, key):
    return json.dumps(dict(type=kind,id=key,ticket=10)) + "|||"


TRUNK = [(90,120,100,120), (100,120,110,120), (100,120,100,160)]
SHIFT = [(90,120,90,130), (90,130,100,130), (100,130,110,130), (110,130,110,120),
         (100,130,100,160)]
LOCAL = [(120,190,220,190)]


def _split(name):
    return "\n".join([_wire("left",TRUNK[:1],name,(90,120)),
                      _wire("right",TRUNK[1:2],name,(110,120)),
                      _wire("arm",TRUNK[2:],name,(100,160))])


class WireTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.base, self.user, self.out = [Path("runs")/("drawing-"+s) for s in ("base","hand","result")]
        self.changes = [dict(page=2,id="note",before="Check output bias",after="Verify bias")]
        self.seed()

    def seed(self, *, split=False, locked=False, name="LINK"):
        files, records = _fixture()
        job, obs = records["job"], records["observed"]
        job["parts"]["X7"]["pins"] = {"A":name,"B":name}
        obs["parts"]["X7"]["pins"] = {"A":name,"B":name}
        files["two.esch2"] = files["two.esch2"].replace("LINK",name)
        part = dict(code="C59",pins={"1":name,"2":name,"3":None,"4":"LOCAL","5":"LOCAL"})
        job["parts"]["P9"] = deepcopy(part)
        job["pages"][0]["groups"][0]["units"].append("P9")
        pts = [[110,120],[100,160],[100,210],[120,190],[220,190]]
        job["layout"][0]["units"].append(dict(unit="P9",at=[150,150],
               pins=[dict(number=str(i),at=p) for i,p in enumerate(pts,1)]))
        obs["parts"]["P9"] = part
        obs["pages"][0]["units"]["P9"] = dict(id="socket",pins={n:v is None for n,v in part["pins"].items()})
        r = records["receipt"]
        r["units"][0]["P9"] = "socket"
        r["physical"]["P9"] = "second"
        self.prefix = _replace(files["one.esch2"],"") + "\n".join([
            _line("COMPONENT","socket",partId="S",x=150,y=150),
            _line("ATTR","s1",parentId="socket",key="Designator",value="P9"),
            _line("ATTR","s2",parentId="socket",key="Unique ID",value="second"),
            _line("ATTR","s3",parentId="socket-3",key="NO_CONNECT",value="yes")])
        trunk = _split(name) if split else _wire("bus",TRUNK,name,(90,120),locked=locked)
        files["one.esch2"] = self.page(trunk)
        self.files = files
        _write(self.base,files)
        _write(self.user,files)
        obs["input_sha256"] = digest(job)
        records["report"].update(project_sha256=fingerprint(self.base,pages=2),input_sha256=digest(job),
                                 observed_sha256=digest(obs),receipt_sha256=digest(r))
        for key, data in records.items():
            (self.base/(key+".json")).write_text(json.dumps(data),encoding="utf8")

    def page(self, trunk, local=LOCAL):
        return "\n".join([self.prefix,trunk,_wire("aux",local,"LOCAL",(120,190))])

    def inspect(self, page):
        _write(self.user,{"one.esch2":page})
        return review(self.base,self.user,self.changes)

    def test_changed_branch_and_label_keep_remote_pin_and_manual_path(self):
        self.seed(name="OTHER_NAME")
        shift = self.page(_wire("bus",SHIFT,"OTHER_NAME",(100,130)))
        report = self.inspect(shift)
        self.assertTrue(report["consistent"],report["conflicts"])
        [summary] = report["wire_analysis"]
        self.assertEqual(summary["affected_pages"],[1,2])
        self.assertEqual(summary["old_junctions"],[[100,120]])
        self.assertEqual(summary["junctions"],[[100,130]])
        [wire] = summary["wires"]
        self.assertEqual(wire["current"]["pins"],["P9.1","P9.2","X7.A"])
        self.assertEqual(wire["events"],["reshaped","labels","branches"])
        other = self.files["two.esch2"].replace("Check output bias","Verify bias")
        options = dict(approval=report["input_sha256"],result=self.out)
        _write(self.out,{**self.files,"one.esch2":shift,"two.esch2":other})
        self.assertTrue(review(self.base,self.user,self.changes,**options)["consistent"])
        _write(self.out,{"one.esch2":self.files["one.esch2"]})
        self.assertFalse(review(self.base,self.user,self.changes,**options)["consistent"])

    def test_hidden_and_orphan_labels_block_even_with_unchanged_terminals(self):
        self.seed(name="RETURN_2")
        moved = _wire("bus",SHIFT,"RETURN_2",(100,130))
        for field in ('"valueVisible": false','"valueVisible": null','"keyVisible": true'):
            hidden = moved.replace('"valueVisible": true',field)
            self.assertIn("网标隐藏"," ".join(self.inspect(self.page(hidden))["conflicts"]))
        for key,owner in (("NET",None),("_NETLABEL_","note"),("NET","bus0"),("NET","socket"),
                          ("NO_CONNECT",None),("NO_CONNECT","aux")):
            with self.subTest(key=key,owner=owner):
                extra = _line("ATTR","detached",key=key,value="RETURN_2",
                              x=100,y=120,parentId=owner,valueVisible=True)
                bad = self.inspect(self.files["one.esch2"]+"\n"+extra)
                self.assertIn("归属"," ".join(bad["conflicts"]))

    def test_retired_ids_split_and_merge_are_preserved(self):
        retired = [_retired("WIRE","bus"),_retired("ATTR","bus-net"),_retired("LINE","bus0")]
        manual = self.page("\n".join([_split("LINK"),*retired]))
        review1 = self.inspect(manual)
        self.assertTrue(review1["consistent"],review1["conflicts"])
        items = {p["id"]:p["wire"] for p in review1["protected"]}
        self.assertEqual(items["bus"]["events"],["deleted","split"])
        self.assertEqual(items["bus"]["successors"],["arm","left","right"])
        for wire in ("left","right","arm"):
            self.assertEqual(items[wire]["events"],["added"])
        with self.assertRaisesRegex(ValueError,"身份重复"):
            self.inspect(manual+"\n"+_retired("WIRE","left"))
        self.seed(split=True)
        merged = self.inspect(self.page(_wire("whole",TRUNK,"LINK",(100,120))))
        self.assertTrue(merged["consistent"], merged["conflicts"])
        joined = next(p for p in merged["protected"] if p["id"]=="whole")
        self.assertEqual(joined["wire"]["events"],["added","merged"])
        self.assertEqual(joined["affected_pages"], [1,2])

    def test_unnamed_shared_endpoint_still_requires_native_netlist(self):
        group = _wire("bus",TRUNK[:2],"LINK",(100,120))+"\n"+_wire("arm",TRUNK[2:],None,None)
        preview = self.inspect(self.page(group))
        self.assertEqual(preview["wire_analysis"][0]["unnamed_groups"],["arm"])
        self.assertFalse(preview["can_apply"])
        arm = next(p for p in preview["protected"] if p["id"]=="arm")
        self.assertEqual((arm["nets"],arm["affected_pages"]),(["LINK"],[1,2]))

    def test_breaks_shorts_ambiguity_and_nc_fail_before_any_host_call(self):
        def trunk(paths, name="LINK"):
            return _wire("bus",paths,name,(90,120))
        attacks = [
            (self.page(trunk(TRUNK[:-1])),"断开"),
            (self.page(trunk(TRUNK,"LOCAL")),"错网"),
            (self.page(trunk(TRUNK+[(100,160,100,210)])),"不连接脚"),
            (self.page(trunk(TRUNK+[(100,160,120,160),(120,160,120,190)])),"短接"),
            (self.page(trunk([(90,120,110,120)])+"\n"+_wire("arm",TRUNK[-1:],None,None)),"中部"),
            (self.page(trunk(TRUNK+[(100,120,100,100)])),"未接分支"),
            (self.page(trunk(TRUNK+[(100,120,100,130)])),"中部"),
            (self.page(trunk(TRUNK+[(100,120,110,130)])),"斜线"),
            (self.page(trunk(TRUNK+[(10,10,20,10)])),"断线"),
            (self.page(trunk(TRUNK)+"\n"+_wire("extra",[(5,5,10,5)],"LINK",(5,5))),"孤立"),
            (self.page(trunk(TRUNK)).replace('"value": "yes"', '"value": "no"'),"不连接标记"),
            (self.page(trunk(TRUNK)).replace('"y": 150','"y": 165'),"断开"),
            (self.page(_wire("bus",TRUNK,"LINK",(90,130))),"网标脱离"),
            (self.page(""),"断开")]
        with patch("copperpact.folio_edit.Project") as factory:
            for case, reason in attacks:
                with self.subTest(reason=reason):
                    plan = self.inspect(case)
                    self.assertIn(reason," ".join(plan["conflicts"]))
                    blocked = execute(self.base,self.user,self.changes,plan["input_sha256"])
                    self.assertFalse(blocked["can_apply"])
            factory.assert_not_called()

    def test_interior_crossing_is_not_a_junction(self):
        # The extended trunk crosses LOCAL strictly inside both line segments.
        points = TRUNK[:2] + [(100,120,100,150),(100,150,140,150),(140,150,140,200),
                            (140,200,110,200),(110,200,110,160),(110,160,100,160)]
        report = self.inspect(self.page(_wire("bus",points,"LINK",(100,120))))
        self.assertTrue(report["consistent"],report["conflicts"])
        self.assertEqual(report["wire_analysis"][0]["junctions"], [[100,120]])

    def test_native_lock_and_intersecting_notes_are_protected(self):
        self.seed(locked=True)
        p = self.inspect(self.page(_wire("bus",SHIFT,"LINK",(90,120),locked=True)))
        self.assertIn("锁定"," ".join(p["conflicts"]))
        _write(self.user,self.files)
        routes = [(50,120,80,120),(80,120,80,540),(80,540,90,540),(90,540,90,120)]
        two = _replace(self.files["two.esch2"],_wire("wire",routes,"LINK",(65,120)))
        _write(self.user,{"two.esch2":two})
        clash = review(self.base,self.user,self.changes)
        self.assertIn("相交"," ".join(clash["conflicts"]))
        self.assertTrue(review(self.base,self.user,[dict(page=1,id="note",
                        before="Check input range",after="Review input")])["consistent"])
