"""Exercise preservation without native projects, assets or trusted status flags."""

from copy import deepcopy
import unittest

from copperpact.contract import digest
from copperpact.pcb_preserve import compare


def fixture():
    base = dict(schema="copperpact.inventory.v1", project_id="patch", unit="um",
                board=[0, 0, 14000, 23000], objects={
                    "A": dict(kind="part", locked=False, code="C42", ref="P1",
                              at=[3000, 1500], rotation=90, side="top"),
                    "B": dict(kind="hole", locked=True, at=[5000, 4000], diameter=2100),
                    "C": dict(kind="track", locked=True, net="BUS", layer=1, width=222,
                              path=[[200, 1000], [2500, 1000], [2500, 5000]])})
    saved = deepcopy(base)
    saved["objects"]["A"].update(at=[6000, 1500], locked=True)
    new = dict(kind="part", locked=False, code="C55", ref="X2",
               at=[9000, 8800], rotation=0, side="bottom")
    scope = dict(schema="copperpact.additions.v1", base_sha256=digest(base),
                 saved_sha256=digest(saved), protected=["A", "B", "C"], add={"D": new})
    observed = deepcopy(saved)
    observed["objects"]["D"] = deepcopy(new)
    return base, saved, observed, scope


class AppendOnlyTests(unittest.TestCase):
    def test_scoped(self):
        args = fixture()
        before = deepcopy(args)
        report = compare(*args)
        self.assertEqual(report["status"], "review_required")
        self.assertFalse(report["release_allowed"])
        self.assertEqual(report["manual"], ["A"])
        self.assertEqual(report["retained"], 3)
        self.assertEqual(report["added"], ["D"])
        self.assertEqual(args, before)

    def test_not_just_net_names_and_totals(self):
        for uid, change in [("A", dict(at=[3100, 1500])), ("A", dict(locked=False)),
                            ("B", dict(diameter=2200)), ("C", dict(layer=2)),
                            ("C", dict(width=200)), ("C", dict(net="ALT")),
                            ("C", dict(path=[[200, 1000], [2500, 1000]])),
                            ("D", dict(rotation=90))]:
            with self.subTest(uid=uid, change=change):
                args = fixture()
                args[2]["objects"][uid].update(change)
                self.assertEqual(compare(*args)["issues"][0][0], uid)
        args = fixture()
        rows = args[2]["objects"]
        rows["E"] = rows.pop("C")
        self.assertEqual(compare(*args)["issues"], [["C", "missing"], ["E", "unexpected"]])

    def test_stale_or_illegal_edit(self):
        base, saved, observed, scope = fixture()
        saved["objects"]["C"]["width"] = 240
        with self.assertRaisesRegex(ValueError, "失效"):
            compare(base, saved, observed, scope)
        scope["saved_sha256"] = digest(saved)
        observed["objects"]["C"]["width"] = 240
        self.assertEqual(compare(base, saved, observed, scope)["issues"], [["C", "identity_or_lock"]])

    def test_unknown_inputs(self):
        for uid, change in [("D", dict(ref="p1")), ("A", dict(locked=1)),
                            ("C", dict(width=True)), ("B", dict(at=[-1, 9])),
                            ("D", dict(release_allowed=True))]:
            args = fixture()
            args[2]["objects"][uid].update(change)
            with self.assertRaises(ValueError):
                compare(*args)
        for field, change in [("project_id", "other"), ("unit", "mil")]:
            args = fixture()
            args[2][field] = change
            with self.assertRaises(ValueError):
                compare(*args)
