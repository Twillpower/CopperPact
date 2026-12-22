"""Independent native fragments and negative controls. No files or editor required."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from copperpact.footprint_patch import check_embedded, prepare


SETTINGS = dict(width=180, gap=170, mask=55)


def record(kind, uid, **body):
    head = dict(type=kind, ticket=15)
    if uid is not None:
        head["id"] = uid
    return (json.dumps(head)+"||"+json.dumps(body)+"|\n").encode("utf8")


def head(doc, uid):
    return record("DOCHEAD", None, docType=doc, uuid=uid)


# Decoys deliberately have the same values as the fields to patch.
INK = (b'{"type":"POLY","ticket":7,"id":"stroke"}|| { "layerId":3, "locked":false,'
       b' "other":{"width":4.00,"path":[-10,27,"L",20,27]}, "text":"quoted \\"width\\"",'
       b' "width" : 4.00 , "path" : [-10,27,"L",20,27] } |\r\n')
PAD = record("PAD", "terminal", num="7", layerId=1, centerX=10, centerY=-5)
BODY = record("POLY", "body", layerId=48, width=4, path=[-10, 27, "L", 20, 27], locked=True)
LAYER = record("LAYER", '["LAYER",3]', layerType="TOP_SILK", locked=False, use=True)
TEMPLATE = head("FOOTPRINT", "used")+LAYER+PAD+INK+BODY
UNUSED = head("FOOTPRINT", "unused")+INK.replace(b"false", b"true")
PAGE = head("SCH_PAGE", "page")+record("ATTR", "note", value="unrelated").rstrip(b"|\n")
RAW = b"\xef\xbb\xbf"+UNUSED+TEMPLATE+PAGE


def fixture(refs=("K8",)):
    # Absolute pad coordinates from (+254, -127) um, with odd dimensions.
    inputs = [(0, [2254, 2873], [509, 255]), (90, [2127, 3254], [255, 509]),
              (180, [1746, 3127], [509, 255]), (270, [1873, 2746], [255, 509])]
    board = dict(unit="um", parts=[], pads=[])
    source = dict(parts=[])
    pcb = head("PCB", "pcb")
    for i, ref in enumerate(refs):
        angle, at, size = inputs[i]
        source["parts"].append(dict(ref=ref, footprint="used"))
        board["parts"].append(dict(ref=ref, rotation=angle, at=[2000, 3000]))
        board["pads"].append(dict(ref=ref, pin="7", at=at, size=size))
        owner = "p"+str(i)
        pcb += record("COMPONENT", owner, angle=angle)
        pcb += record("ATTR", owner+"a", parentId=owner, key="Designator", value=ref)
        pcb += record("ATTR", owner+"b", parentId=owner, key="Footprint", value="used")
    return board, source, pcb


class FootprintPatch(unittest.TestCase):
    def test_byte_spans_hashes_and_zero_changes(self):
        board, source, _ = fixture()
        original = deepcopy((board, source, SETTINGS))
        result, plan = prepare(RAW, board, source, SETTINGS)
        self.assertEqual(original, (board, source, SETTINGS))
        # A four-mil stroke needs more width. Its centre is already far enough away.
        expected = RAW.replace(INK, INK.replace(b'"width" : 4.00', b'"width" : 7.087'))
        self.assertEqual(result, expected)
        self.assertEqual(plan["before_sha256"], sha256(RAW).hexdigest())
        self.assertEqual(plan["after_sha256"], sha256(expected).hexdigest())
        change, = plan["changes"]
        self.assertEqual(change["refs"], ["K8"])
        self.assertEqual(change["before"], dict(width=4, path=[-10, 27, "L", 20, 27]))
        self.assertEqual(change["after"]["width"], 7.087)
        self.assertEqual(plan["geometry_unit"], "mil")
        self.assertEqual(plan["settings"], SETTINGS)
        self.assertNotIn("quoted", json.dumps(plan))
        second, current = prepare(result, board, source, SETTINGS)
        self.assertEqual(second, expected)
        self.assertEqual(current["changes"], [])
        self.assertEqual(current["boxes"], plan["boxes"])

    def test_shared_instance_inverse_rotation_and_global_bounds(self):
        board, source, _ = fixture(("K8", "T2", "X13", "Z1"))
        calls = []

        def adjust(rows, pads, **settings):
            calls.append((pads, settings))
            rows[0][2]["path"] = [-10, 7, "L", 20, 7]
            rows[0][2]["width"] = 8
            return rows, [-400, -200, 700, 300]

        with patch("copperpact.footprint_ink.fit", side_effect=adjust):
            result, plan = prepare(RAW, board, source, SETTINGS)
        expected = INK.replace(b'"width" : 4.00', b'"width" : 8')
        expected = expected.replace(b'"path" : [-10,27,"L",20,27]', b'"path" : [-10,7,"L",20,7]')
        self.assertEqual(result, RAW.replace(INK, expected))
        self.assertEqual(calls, [([[-1, -255, 509, 1]], SETTINGS)])
        self.assertEqual(plan["changes"][0]["refs"], ["K8", "T2", "X13", "Z1"])
        self.assertEqual(plan["boxes"], dict(K8=[1600, 2800, 2700, 3300], T2=[1700, 2600, 2200, 3700],
                                              X13=[1300, 2700, 2400, 3200], Z1=[1800, 2300, 2300, 3400]))
        board["pads"][1]["at"][0] += 1
        with self.assertRaisesRegex(ValueError, "共享"):
            prepare(RAW, board, source, SETTINGS)

    def test_fill_moves_as_a_unit_and_keeps_its_identity(self):
        board, source, _ = fixture(("D14",))
        path = [8, 7, "L", 12, 7, 12, 11, 8, 11, 8, 7]
        fill = record("FILL", "mark", layerId=3, fillStyle="SOLID", width=.2,
                      locked=False, path=[path])
        raw = RAW.replace(INK, fill)
        updated, plan = prepare(raw, board, source, SETTINGS)
        change, = plan["changes"]
        self.assertEqual((change["kind"], change["id"], change["refs"]), ("FILL", "mark", ["D14"]))
        self.assertEqual(change["after"]["width"], .2)
        after, = change["after"]["path"]
        self.assertEqual(after[2], "L")
        self.assertGreater(after[1]*25.4-1-55-.2*12.7, 170)
        for i in (0, 3, 5, 7, 9):
            self.assertAlmostEqual(after[i]-path[i], after[0]-path[0])
            self.assertAlmostEqual(after[i+1]-path[i+1], after[1]-path[1])
        self.assertEqual(updated, raw.replace(json.dumps([path]).encode(),
                         json.dumps([after], separators=(",", ":")).encode()))

    def test_inputs_identity_locks_and_hidden_attributes(self):
        board, source, _ = fixture()
        hidden = record("ATTR", "hidden", layerId=3, keyVisible=False, valueVisible=False)
        for payload in (RAW.replace(INK, hidden), RAW.replace(INK, b"")):
            result, plan = prepare(payload, board, source, SETTINGS)
            self.assertEqual(result, payload)
            self.assertEqual(plan["boxes"], {})
        for payload in (RAW.replace(INK, INK.replace(b"false", b"true")),
                        RAW.replace(LAYER, LAYER.replace(b"false", b"true")),
                        RAW.replace(INK, hidden.replace(b"false", b"true")),
                        RAW.replace(INK, INK.replace(b'"POLY"', b'"IMAGE"')),
                        RAW.replace(INK, INK.replace(b'"width" :', b'"width":1,"width" :')),
                        RAW.replace(INK, INK+INK), RAW.replace(TEMPLATE, b""), RAW+b"\n"+TEMPLATE,
                        RAW+TEMPLATE,
                        RAW.replace(INK, b'{"type":"POLY","id":"retired"}|||\n')):
            with self.assertRaises(ValueError):
                prepare(payload, board, source, SETTINGS)
        for setting in (dict(SETTINGS, width=180.0), dict(SETTINGS, mask=-1), dict(SETTINGS, mask=True),
                        dict(SETTINGS, gap=0), dict(SETTINGS, width=10001),
                        dict(SETTINGS, extra=4), {"width": 180}):
            with self.subTest(setting=setting), self.assertRaises(ValueError):
                prepare(RAW, board, source, setting)
        for change in (dict(side="Bottom"), dict(rotation=45), dict(rotation=True), dict(ref="alien")):
            other = deepcopy(board)
            other["parts"][0].update(change)
            with self.assertRaises(ValueError):
                prepare(RAW, other, source, SETTINGS)

    def test_reject_out_of_scope_solver_changes(self):
        board, source, _ = fixture()
        for change in ("extra", "layer", "id", "order"):
            def wrong(rows, *args, **kwargs):
                if change == "extra":
                    rows[0][2]["other"]["width"] = 8
                elif change == "layer":
                    rows[0][2]["layerId"] = 1
                elif change == "id":
                    rows[0] = ("POLY", "unknown", rows[0][2])
                else:
                    rows.clear()
                return rows, [-400, -200, 700, 300]
            with patch("copperpact.footprint_ink.fit", side_effect=wrong), self.assertRaises(ValueError):
                prepare(RAW, board, source, SETTINGS)

    def test_embedded_template_and_actual_parent_links(self):
        board, source, pcb = fixture(("K8", "T2"))
        changed, _ = prepare(RAW, board, source, SETTINGS)
        template = TEMPLATE.replace(b'"width" : 4.00', b'"width" : 7.087')
        self.assertTrue(check_embedded(changed, template+pcb, source))
        with self.assertRaisesRegex(ValueError, "已存在 PCB"):
            prepare(TEMPLATE+pcb, board, source, SETTINGS)
        for damaged in (TEMPLATE+pcb, template, pcb, template+template+pcb,
                        template.replace(b'"ticket":7', b'"ticket":9')+pcb,
                        template.replace(b"centerX", b"unknown")+pcb,
                        template.replace(BODY, b"")+pcb,
                        template+pcb.replace(b'"used"', b'"unused"', 1),
                        template+pcb.replace(b'"T2"', b'"K8"'),
                        template+pcb.replace(b'"parentId": "p1"', b'"parentId": "p0"', 1)):
            with self.assertRaises(ValueError):
                check_embedded(changed, damaged, source)
