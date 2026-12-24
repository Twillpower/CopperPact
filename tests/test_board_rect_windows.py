"""Verify explicit, sharp-cornered mask openings on a synthetic closed drawing."""

from contextlib import chdir
from copy import deepcopy
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact import board_native, board_pth
from copperpact.board_flow import execute
from copperpact.board_layers import verify_layers
from copperpact.library import EdaError
from copperpact.revision import snapshot
from copperpact.workspace import fingerprint
from tests.test_board_chain import profile
from tests.test_board_layers import layer, packed, rounded
from tests.test_board_mixed_pth import mixed_sheet, pads
from tests.test_board_pth_chain import closed_sheet


def records(raw):
    for line in raw.decode().splitlines():
        head, body = line.split("||", 1)
        yield json.loads(head), json.loads(body.removesuffix("|"))


def pack(rows):
    return "".join(json.dumps(h) + "||" + json.dumps(b) + "|\n" for h, b in rows).encode()


def with_layers():
    with patch("tests.test_board_pth_chain.save", new=mixed_sheet):
        root = closed_sheet()
    path = root / "Circuit" / "P1.esch2"
    rows = []
    for head, body in records(path.read_bytes()):
        rows.append((head, body))
        if head["type"] == "META" and "source" in body:
            for layer, kind in ((5, "TOP_SOLDER_MASK"), (6, "BOT_SOLDER_MASK")):
                rows.append((dict(type="LAYER", id=f'["LAYER",{layer}]'),
                             dict(layerType=kind, use=True, locked=False)))
    path.write_bytes(pack((dict(h, ticket=i), b) for i, (h, b) in enumerate(rows, 1)))
    report = root / "report.json"
    data = json.loads(report.read_text("utf8"))
    data["project_sha256"] = fingerprint(root)
    report.write_text(json.dumps(data), encoding="utf8")
    return root


class RectangularMasks(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("host")))
        self.enterContext(patch("copperpact.board_native.apply", side_effect=AssertionError("write")))
        self.root = with_layers()
        _, obs, _, self.sha = snapshot(self.root)
        self.rows = obs["parts"]
        self.raw = (self.root / "Circuit" / "P1.esch2").read_bytes()
        self.both = dict(ref="J9", pin="1", faces=["GTS", "GBS"])
        self.top = dict(ref="J7", pin="2", faces=["GTS"])
        source = dict(square_pins=["1"], solder_nm=50800, paste_nm=0,
                      max_lead=[450, 450], span_tolerance=100)
        pair = dict(ref="J9", footprint="d"*32, pins=["1", "2"], pitch=2540, old_drill=762,
                    old_land=1524, drill=900, land=1900, lead=[400, 400], drawing="rev E", source=source)
        self.request = dict(project_sha256=self.sha, process="jlc-green-1oz",
                            tolerance=dict(minus=85, plus=135, position=80, loss=35, minimum=260),
                            groups=[pair], masks=[dict(ref="J7", footprint="b"*32, pins=["2"])],
                            rect_windows=[self.both, self.top])
        self.config = dict(profile(), pth=self.request, silk=dict(width=150, gap=150, mask=40),
                           placement={"J7": dict(fixed=[4500, 7500]), "J9": dict(fixed=[21500, 7500])})

    def tearDown(self):
        self.assertEqual(fingerprint(self.root), self.sha)

    def derive(self, *, raw=None, **changes):
        return board_pth.derive(raw or self.raw, self.rows, dict(self.request, **changes),
                                self.sha, self.config["rules"])

    def test_explicit_faces_keep_all_other_pad_properties(self):
        request = deepcopy(self.request)
        del request["rect_windows"]
        auto, baseline, _ = board_pth.derive(self.raw, self.rows, request, self.sha, self.config["rules"])
        raw, rows, plan = self.derive()
        self.assertEqual(plan["rect_windows"], [self.both, self.top])
        self.assertEqual(rows, baseline)
        expected, actual = pads(auto), pads(raw)
        for key, faces in ((("local", "2"), ["top"]), (("plated", "1"), ["top", "bottom"])):
            for face in faces:
                field = face + "SolderExpansion"
                self.assertLess(actual[key][field], 0)
                expected[key][field] = actual[key][field]
        self.assertEqual(actual, expected)

        # Pin two is a 40 x 30 mil pad rotated by 90 degrees. Both its
        # dimensions and the centre must be measured in footprint coordinates.
        shapes = []
        for (_, uid), kind, _, body in board_native._records(raw):
            if kind != "FILL":
                continue
            self.assertEqual(body["fillStyle"], "SOLID")
            self.assertEqual(body["netName"], "")
            path = body["path"]
            if len(path) == 1:
                path, = path
            self.assertEqual(path[2], "L")
            self.assertEqual(path[:2], path[-2:])
            points = [round(v*25.4, 3) for v in path[:2] + path[3:-2]]
            shapes.append((uid, body["layerId"], sorted(zip(points[::2], points[1::2]))))
        square = [(-2260, -990), (-2260, 990), (-280, -990), (-280, 990)]
        smd = [(849, -548), (849, 548), (1691, -548), (1691, 548)]
        self.assertCountEqual(shapes, [("local", 5, smd), ("plated", 5, square), ("plated", 6, square)])

    def test_label_size_is_bound_independently_of_copper(self):
        from copperpact.board_view import svg
        old = execute(self.root, self.config, native=True)
        for invalid in (42, 101, True, "76", 78.0, None):
            self.config["silk"]["designator_mil"] = invalid
            with self.assertRaisesRegex(ValueError, "字号"):
                execute(self.root, self.config, native=True)
        self.config["silk"]["designator_mil"] = 76
        new = execute(self.root, self.config, native=True)
        self.assertEqual(new["board"], old["board"])
        self.assertEqual([v[5:7] for v in new["silk"]], [[76, 7], [76, 7]])
        ink = new["footprint_silk"]
        self.assertEqual(ink["after_sha256"], old["footprint_silk"]["after_sha256"])
        self.assertEqual(ink["designators"], new["silk"])
        image = svg(new["board"], pth=ink["pth"], designators=ink["designators"])
        self.assertIn("76 mil", image)
        self.assertEqual(image.count('data-designator="target"'), 2)
        bad = deepcopy(new["silk"])
        bad[0][1] += 1
        with self.assertRaisesRegex(ValueError, "位号"):
            svg(new["board"], pth=ink["pth"], designators=bad)
        with self.assertRaisesRegex(ValueError, "范围已变化"):
            execute(self.root, self.config, old["approval"], native=True)

    def test_reject_duplicate_missing_or_wrong_faces_and_targets(self):
        for items in ([], [self.top, self.top], [dict(self.top, pin="1")], [dict(self.both, pin="2")],
                      [dict(self.both, faces=["GTS"])], [dict(self.top, faces=["GTS", "GBS"])],
                      [dict(self.top, faces=["GBS"])], [dict(self.both, faces=["GTS", "GTS"])],
                      [dict(self.top, faces=["GTP"])], [dict(self.top, width=842)]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                self.derive(rect_windows=items)

    def test_only_enabled_unlocked_mask_layers(self):
        for ticket in (False, -1, "1"):
            invalid = pack((dict(h, ticket=ticket) if h["type"] == "PAD" else h, b)
                           for h, b in records(self.raw))
            with self.subTest(ticket=ticket), self.assertRaises(ValueError):
                self.derive(raw=invalid)
        invalid = pack((h, dict(b, defaultPad=dict(b["defaultPad"], radius=False))
                        if h["type"] == "PAD" and b["hole"] is None else b) for h, b in records(self.raw))
        with self.assertRaises(ValueError):
            self.derive(raw=invalid)
        for changes in (dict(locked=True), dict(use=False), dict(layerType="TOP_PASTE_MASK")):
            raw = pack((h, dict(b, **changes) if h["id"] == '["LAYER",5]' else b)
                       for h, b in records(self.raw))
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.derive(raw=raw)
        top_only = pack((h, b) for h, b in records(self.raw) if h["id"] != '["LAYER",6]')
        with self.assertRaises(ValueError):
            self.derive(raw=top_only)
        self.derive(raw=top_only, rect_windows=[self.top])
        rows = list(records(self.raw))
        rows.insert(-1, (dict(type="FILL", id="old-window", ticket=85),
                         dict(layerId=6, locked=False, fillStyle="SOLID",
                              path=[[-89, -39, "L", -89, 39, -11, 39, -11, -39, -89, -39]])))
        with self.assertRaises(ValueError):
            self.derive(raw=pack(rows))

    def test_native_preview_rederives_and_checks_each_window(self):
        result = execute(self.root, self.config, native=True)
        self.assertTrue(result["cam_check"]["consistent"])
        self.assertEqual(result["mode"], "preview")
        board, ink = result["board"], result["footprint_silk"]
        _, source, files, _, revision = board_native._source(self.root, self.sha, board, pth=self.request)
        derived, current = board_native._derived(files, board, source, self.config["silk"], ink,
                                                 revision=revision)
        self.assertEqual(current, ink)
        sheet = derived["P1.esch2"]
        board_pth.check_archive(self.request, self.sha, board, ink, sheet)
        rows = list(records(sheet))
        board_pth.check_archive(self.request, self.sha, board, ink, pack(rows))
        for i, (h, b) in enumerate(rows):
            if h["type"] == "FILL":
                damaged = deepcopy(b)
                path = damaged["path"]
                if len(path) == 1:
                    path, = path
                path[0] += 1
                bad = [rows[:i] + rows[i+1:], rows[:i] + [(h, damaged)] + rows[i+1:]]
            elif h["type"] == "PAD" and (b["topSolderExpansion"] or 0) < 0:
                restored = 2 if b["hole"] else None
                bad = [rows[:i] + [(h, dict(b, topSolderExpansion=restored))] + rows[i+1:]]
                if b["hole"]:
                    bad.append(rows[:i] + [(h, dict(b, bottomSolderExpansion=2))] + rows[i+1:])
            else:
                continue
            for invalid in bad:
                with self.subTest(row=i), self.assertRaises(ValueError):
                    board_pth.check_archive(self.request, self.sha, board, ink, pack(invalid))
        self.request["rect_windows"] = [self.both]
        with self.assertRaisesRegex(ValueError, "确认已过期"):
            execute(self.root, self.config, result["approval"], native=True)

    def test_artwork_rejects_residual_rounding_or_duplicate_flash(self):
        board = dict(unit="um", rules=dict(mask=40), lines=[], vias=[], pads=[
            dict(ref="J7", pin="2", at=[5770, 7500], size=[762, 1016], shape="rect", drill=0),
            dict(ref="J9", pin="1", at=[20230, 7500], size=[1900, 1900], shape="rect", drill=900)])
        top = "G54D10*\nG01X577000Y750000D03*"
        both = "G54D11*\nG01X2023000Y750000D03*"
        mounted, through = "%ADD10R,0.762X1.016*%", "%ADD11R,1.9X1.9*%"
        first, second = "%ADD10R,0.842X1.096*%", "%ADD11R,1.98X1.98*%"
        layers = dict(GTL=layer("TopLayer", mounted+"\n"+through, top+"\n"+both),
                      GBL=layer("BottomLayer", through, both),
                      GTP=layer("TopPasteMaskLayer", mounted, top),
                      GTS=layer("TopSolderMaskLayer", first+"\n"+second, top+"\n"+both),
                      GBS=layer("BottomSolderMaskLayer", second, both))
        self.assertTrue(verify_layers(board, packed(layers))["mask_match"])
        from copperpact.board_windows import exact_centres
        exact_centres(board, packed(layers), [self.top, self.both])
        for face, before, after in (("GTS", b"X577000", b"X577001"),
                                    ("GBS", b"X2023000", b"X2022999")):
            shifted = packed({**layers, face: layers[face].replace(before, after)})
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, "中心"):
                exact_centres(board, shifted, [self.top, self.both])
        macro = rounded(b"0.08X-0.381X-0.508X-0.381X0.508")
        altered = layers["GTS"].replace(first.encode(), macro)
        plan = dict(pth=dict(changes=[self.both], masks=[self.top]))
        with self.assertRaisesRegex(EdaError, "阻焊"):
            board_native.check_ink(board, packed(dict(layers, GTS=altered)), plan)
        duplicate = layer("BottomSolderMaskLayer", second, both+"\n"+both)
        with self.assertRaises(ValueError):
            verify_layers(board, packed(dict(layers, GBS=duplicate)))
