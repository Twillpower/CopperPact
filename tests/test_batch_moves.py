"""Hand-authored graphs and local snapshots, without packaged drawings or an editor."""
from copy import deepcopy
from contextlib import chdir, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from copperpact.library import EdaError
from copperpact.preservation import topology, written_ids
from copperpact.revision import capture, merge, normalized, revise, translate
from copperpact.terminals import check_clearance, edges, ends, guard_from_page
from tests.test_reroute import pair
from tests.test_revision import request
from tests.test_terminal_moves import graph, evidence


def both(left=(105,660),right=(230,660),**options):
    return request(allow=["first","other"],moves={"first":list(left),"other":list(right)},**options)


class BatchMoveTests(unittest.TestCase):
    def setUp(self):
        self.job,self.base,self.guard = pair()

    def apply(self, change, current=None):
        return merge(self.job,self.base,current or self.base,change,guard=self.guard)

    def test_double_move_uses_final_length_and_one_geometry(self):
        # The first move alone would lengthen two already long wires.
        with self.assertRaisesRegex(ValueError,"长度"):
            self.apply(request(moves={"first":[105,660]}))
        _,after,moves,_ = self.apply(both())
        self.assertEqual(len(written_ids(moves)),4)
        self.assertCountEqual(moves[0]["wires"],moves[1]["wires"])
        for before,actual,preview in zip(self.base["wires"],after["wires"],moves[0]["wires"]):
            self.assertEqual(preview["old"],before["line"])
            self.assertEqual(actual["line"],[105,before["line"][1],230,before["line"][3]])
            self.assertEqual(preview["line"],actual["line"])
        self.assertEqual(self.base,pair()[1])

    def test_both_off_axis_keep_labels_and_do_not_depend_on_line_order(self):
        change = both((115,640),(240,640))
        _,after,_,_ = self.apply(change)
        self.assertEqual(topology(after),topology(self.base))
        for wire in after["wires"]:
            self.assertGreater(len(wire["line"]),4)
            x,y = self.guard["labels"][wire["id"]]["at"]
            self.assertTrue(any(u<=x<=a and v<=y<=b for (u,v),(a,b) in edges(wire["line"])))
        reverse = deepcopy(self.base)
        reverse["parts"].reverse()
        reverse["wires"].reverse()
        for w in reverse["wires"]:
            w["line"] = w["line"][2:] + w["line"][:2]
        change["moves"] = dict(reversed(list(change["moves"].items())))
        self.assertEqual(normalized(self.apply(change,reverse)[1]),normalized(after))

    def test_shared_tap_allows_two_routes_without_moving_the_third(self):
        base = graph()
        guard = guard_from_page(evidence(base),base)
        for field in guard["attributes"]["partP"].values():
            field["offset"][0] = -20
        updates = {"P":[145,300],"R":[210,340]}
        shape = dict(body=[-2,-2,2,2],pins=[[0,0,"right"]])
        parts = {p["ref"]:dict(ref=p["ref"],at=updates.get(p["ref"],p["at"]),rotation=0,
                               code="X",binding=dict(name="x"),pins=["N"],group=0)
                 for p in base["parts"]}
        job = dict(page=dict(frames=[dict(box=[25,455,300,250])],rails={},shapes={"X":shape}),parts=parts)
        after,moves = translate(base,updates,guard=guard,job=job)
        check_clearance(job,after,guard)
        self.assertEqual(topology(after),topology(base))
        self.assertEqual(len(ends(after)[160,360]),3)
        self.assertEqual(moves[0]["wires"],moves[1]["wires"])
        self.assertEqual(after["wires"][0]["line"][-12:],base["wires"][0]["line"][-12:])
        self.assertEqual(len(after["wires"][0]["line"]),36)

    def test_refuse_swapped_or_coincident_ends_and_locked_wires(self):
        for req in (both((250,660),(100,660)),both((155,660),(155,660)),
                    both(locked_wires=["A"]),both(locked_wires=["missing"]),
                    both(locked_wires=["B","B"]),both(locked_wires="A"),
                    both(require_known_locks=1)):
            with self.subTest(req=req),self.assertRaises(ValueError):
                self.apply(req)

    def test_strict_lock_coverage_and_explicit_lock_are_distinct(self):
        ident = self.base["parts"][0]["primitive"]
        self.guard["unknown_locks"] = {ident:["Name"]}
        self.apply(both())
        with self.assertRaisesRegex(ValueError,"缺少明确"):
            self.apply(both(require_known_locks=True))
        self.guard["unknown_locks"] = {}
        self.apply(both(require_known_locks=True))
        self.guard["locked"] = ["A"]
        with self.assertRaisesRegex(ValueError,"锁定"):
            self.apply(both())

    def test_inherited_lock_and_unusable_lock_evidence(self):
        obs = graph()
        raw = evidence(obs)
        child = b'|\n{"type":"ATTR","id":"hint"}||{"parentId":"s0","key":"Note","locked":true}|'
        guard = guard_from_page(raw+child,obs)
        self.assertEqual(guard["locked"],["tree"])
        self.assertIn("COMPONENT",guard["unknown_locks"]["partL"])
        with self.assertRaisesRegex(ValueError,"锁定"):
            translate(obs,{"L":[105,350]},guard=guard)
        for flag in (b'null',b'0',b'"false"',b'true,"isLocked":false'):
            with self.subTest(flag=flag),self.assertRaisesRegex(ValueError,"锁定"):
                guard_from_page(raw+child.replace(b'true',flag),obs)

    def test_preview_counts_and_stale_lock_policy(self):
        snap = (self.job,self.base,{},"same-project")
        state = {p["primitive"]:"part" for p in self.base["parts"]}
        state.update(A="first",B="second")
        self.guard["unknown_locks"] = {}
        with patch("copperpact.revision.snapshot",return_value=snap), \
                patch("copperpact.revision.saved_guard",return_value=self.guard), \
                patch("copperpact.revision.page_state",return_value=state), \
                patch("copperpact.revision.clone") as clone:
            preview = revise("base","active",both())
            self.assertEqual(preview["wire_count"],2)
            self.assertEqual(preview["shared_wires"],["A","B"])
            with self.assertRaisesRegex(ValueError,"失效"):
                revise("base","active",both(require_known_locks=True),preview["approval"])
            with self.assertRaisesRegex(ValueError,"锁定"):
                revise("base","active",both(locked_wires=["A"]),preview["approval"])
            clone.assert_not_called()

    def test_interrupted_batch_cannot_be_recaptured_or_resumed(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        receipt = dict(page=self.base["page"],ids={p["ref"]:p["primitive"] for p in self.base["parts"]})
        snap = (self.job,self.base,receipt,"source")
        state = {p["primitive"]:"part" for p in self.base["parts"]}
        state.update(A="one",B="two")
        for fail_at,reason in (("move","移动及保存"),("read","重开核验")):
            folder = Path.cwd()/"runs"/("drawing-"+fail_at)
            folder.mkdir(parents=True)
            project = Mock(folder=folder)
            project.opened.return_value = nullcontext()
            with self.subTest(fail_at=fail_at), \
                    patch("copperpact.revision.snapshot",return_value=snap), \
                    patch("copperpact.revision.saved_guard",return_value=self.guard), \
                    patch("copperpact.revision.page_state",return_value=state), \
                    patch("copperpact.revision.fingerprint",return_value="source"), \
                    patch("copperpact.revision.clone",return_value=project) as clone, \
                    patch("copperpact.revision.invoke",return_value=receipt) as move, \
                    patch("copperpact.revision.reopen",side_effect=EdaError("read interrupted")) as read:
                if fail_at == "move":
                    move.side_effect = EdaError("write interrupted")
                token = revise("base","current",both())["approval"]
                with self.assertRaisesRegex(EdaError,reason+".*"+folder.name+".*interrupted"):
                    revise("base","current",both(),token)
                self.assertEqual(read.called,fail_at=="read")
                self.assertTrue((folder/"proposal.json").exists())
                self.assertFalse((folder/"report.json").exists())
                with self.assertRaisesRegex(ValueError,"未完成核验"):
                    capture(folder)
                clone.assert_called_once()
