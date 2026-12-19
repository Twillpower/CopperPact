"""Independent page records for native lock evidence and edit boundaries."""
import json
import unittest

from copperpact.native_locks import check_writable, lock_report
from copperpact.pageguard import page_groups


def report(*records):
    rows = [(dict(type="DOCHEAD"), dict(docType="SCH_PAGE", uuid="sheet"))]
    rows.extend((dict(type=kind, id=ident), data) for kind, ident, data in records)
    raw = "\n".join(json.dumps(h)+"||"+json.dumps(d)+"|" for h,d in rows).encode()
    return lock_report(page_groups(raw, "sheet"))


class NativeLockTests(unittest.TestCase):
    def test_aliases_keep_their_source_and_explicit_false(self):
        rows = [("COMPONENT", "c", dict(isLocked=False)),
                ("ATTR", "name", dict(parentId="c", key="Name", locked=False, isLocked=False)),
                ("ATTR", "ref", dict(parentId="c", key="Designator", locked=False)),
                ("TEXT", "note", dict(isLocked=True))]
        result = report(*rows)
        self.assertEqual(result["states"], {"c":"unlocked", "note":"locked"})
        self.assertEqual(result["locked"], ["note"])
        self.assertEqual(result["missing"], {})
        self.assertEqual([r["fields"] for r in result["evidence"]["c"]],
                         [{"isLocked":False}, {"locked":False, "isLocked":False}, {"locked":False}])
        self.assertEqual(json.loads(json.dumps(result)), report(*reversed(rows)))
        check_writable(result, {"c"}, strict=True)
        with self.assertRaisesRegex(ValueError, "锁定"):
            check_writable(result, {"c","note"})

    def test_wire_segments_attributes_and_pin_flags_protect_their_owner(self):
        rows = [("WIRE","w",dict(locked=False)),
                ("LINE","s",dict(lineGroup="w")),
                ("ATTR","net",dict(parentId="w",key="NET",locked=False))]
        check_writable(report(*rows), {"w"}, strict=True)
        segment = ("LINE","s",dict(lineGroup="w",locked=True))
        style = ("ATTR","color",dict(parentId="s",key="Color",isLocked=True))
        for changed, child in (([rows[0],segment,rows[2]],"s"), (rows+[style],"color")):
            result = report(*changed)
            self.assertEqual(result["locked"], ["w"])
            self.assertEqual([r["id"] for r in result["evidence"]["w"] if r["locked"]], [child])
            with self.assertRaisesRegex(ValueError, "锁定"):
                check_writable(result, {"w"})
        pin = report(("COMPONENT","c",{}),
                     ("ATTR","nc",dict(parentId="c-pin7",key="NO_CONNECT",locked=True)))
        self.assertEqual(pin["states"], {"c":"locked"})
        self.assertEqual(pin["unknown_locks"], {"c":["COMPONENT"]})

    def test_strict_coverage_is_per_target_and_per_visible_field(self):
        rows = [("COMPONENT","c",{}), ("WIRE","w",dict(locked=False)),
                ("ATTR","n",dict(parentId="w",key="NET")),
                ("ATTR","d",dict(parentId="c",key="Designator")),
                ("ATTR","v",dict(parentId="c",key="Name")),
                ("ATTR","f",dict(parentId="c",key="Note",valueVisible=True)),
                ("ATTR","k",dict(parentId="c",key="Units",keyVisible=True)),
                ("ATTR","p",dict(parentId="c",key="Custom",x=0,y=0)),
                ("TEXT","t",{}), ("TEXT","known",dict(locked=False))]
        result = report(*rows)
        self.assertEqual(result["unknown_locks"],
                         {"c":["COMPONENT","Custom","Designator","Name","Note","Units"],
                          "t":["TEXT"], "w":["NET"]})
        self.assertEqual(result["missing"]["w"],
                         [dict(id="n",kind="ATTR",key="NET",required=True)])
        self.assertEqual(result["locked"], [])
        check_writable(result, {"known"}, strict=True)
        for target in ("t","c","w"):
            self.assertEqual(result["states"][target], "unknown")
            check_writable(result, [target])
            with self.assertRaisesRegex(ValueError, "缺少明确"):
                check_writable(result, [target], strict=True)
        with self.assertRaises(ValueError):
            check_writable(result, ["not-in-page"])

    def test_hidden_metadata_is_recorded_but_never_mistaken_for_a_lock(self):
        rows = [("META","meta",dict(title="locked")),
                ("RECT","r",dict(locked=False,text={"locked":None})),
                ("COMPONENT","c",dict(locked=False,attrs={"isLocked":True})),
                ("ATTR","a",dict(parentId="c",key="locked",value="true",x=None,y=None)),
                ("TABLE","table",dict(rowLocked=[1],colLocked=[1]))]
        result = report(*rows)
        self.assertEqual(result["states"], {"c":"unlocked","r":"unlocked"})
        self.assertEqual(result["missing"]["c"],
                         [dict(id="a",kind="ATTR",key="locked",required=False)])
        check_writable(result, {"c","r"}, strict=True)
        rows[-2][2]["locked"] = True
        self.assertEqual(report(*rows)["locked"], ["c"])

    def test_invalid_and_contradictory_flags_never_authorize_writes(self):
        for fields in (dict(locked=True,isLocked=False), dict(locked=1), dict(isLocked=0),
                       dict(locked=None), dict(isLocked="false"), dict(locked=[])):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError,"锁定"):
                report(("WIRE","w",dict(locked=False)), ("LINE","s",dict(lineGroup="w",**fields)))
