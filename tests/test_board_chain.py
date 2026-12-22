"""Offline synthetic closed-sheet to board review. No library or editor access."""

from contextlib import chdir
from copy import deepcopy
import csv
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from copperpact import board_flow, board_plan, board_source
from copperpact.contract import digest
from copperpact.drawing import store
from copperpact.sheet import observation_key, prepare, verify
from copperpact.workspace import fingerprint
from tests.test_recovery import PNG
from tests.test_sheet import fixture, readback


def profile():
    rules = dict(edge=450, gap=500, grid=200, clearance=150, width=200, step=150,
                 mask=40, limit=32000, bridge=dict(diameter=600, drill=300,
                                                   ring=130, clearance=170))
    return dict(schema="copperpact.board.v1", unit="um", board=[0, 0, 26000, 15000],
                keepouts=[], placement={}, rules=rules)


def sheet():
    design, oracle, library = fixture()
    design["parts"]["other"][-1] = "C2"
    oracle["pins"]["J9"][0] = "C2"
    library["parts"]["C2"] = dict(name="plated-pair", device="c"*32,
                                   footprint="d"*32, roles=["1", "2"])
    job = prepare(design, oracle, library)
    obs = dict(readback(), page="sheet", **observation_key(job))
    # Hand-authored reopen evidence is independent of the serialized PAD records.
    through = [1, 2, *range(15, 47)]
    obs["parts"][0].update(package="twin", geometry=[
        ["1", "RECT", "NORMAL", True, -50, 0, 90, 40, 30, [1]],
        ["2", "RECT", "NORMAL", True, 50, 0, 90, 40, 30, [1]]])
    obs["parts"][1].update(code="C2", footprint="d"*32, local_footprint="plated",
                           package="post", geometry=[
        ["1", "RECT", "NORMAL", True, -50, 0, 0, 60, 60, through],
        ["2", "ELLIPSE", "NORMAL", True, 50, 0, 0, 60, 60, through]])
    records = []
    for code, local, source, title, mpn, drilled in (
            ("C1", "local", "b"*32, "twin", "pair", False),
            ("C2", "plated", "d"*32, "post", "plated-pair", True)):
        attrs = {"Supplier Part": code, "Footprint": local,
                 "Manufacturer Part": mpn, "Manufacturer": "Synthetic components"}
        records.extend([
            ("DOCHEAD", dict(docType="DEVICE", uuid="device-"+code)),
            ("META", dict(attributes=attrs)),
            ("DOCHEAD", dict(docType="FOOTPRINT", uuid=local)),
            ("META", dict(source=source+"|edition", title=title)),
            ("POLY", dict(layerId=48, width=2, path=[-90, -40, "L", 90, -40, 90, 40,
                                                     -90, 40, -90, -40])),
        ])
        for number, x in (("1", -50), ("2", 50)):
            style = dict(padType="ELLIPSE" if drilled and number == "2" else "RECT",
                         width=60 if drilled else 40, height=60 if drilled else 30)
            hole = dict(holeType="ROUND", width=30, height=30) if drilled else None
            records.append(("PAD", dict(num=number, padType="NORMAL", plated=True, specialPad=False,
                                        defaultPad=style, hole=hole, centerX=x, centerY=0,
                                        padAngle=0 if drilled else 90, layerId=12 if drilled else 1,
                                        padOffsetX=0, padOffsetY=0)))
    records.append(("DOCHEAD", dict(docType="SCH_PAGE", uuid="sheet")))
    return job, obs, records


def save(folder, job, obs, records):
    circuit = folder / "Circuit"
    circuit.mkdir(parents=True)
    (circuit / "Circuit.eprj3").write_text("{}", encoding="utf8")
    data = "".join(json.dumps(dict(type=kind, id=str(i))) + "||" + json.dumps(value) + "|\n"
                   for i, (kind, value) in enumerate(records))
    (circuit / "P1.esch2").write_text(data, encoding="utf8")
    receipt = dict(page="sheet", ids={p["ref"]: p["primitive"] for p in obs["parts"]})
    report = dict(verify(job, obs), project_sha256=fingerprint(folder),
                  preview_sha256=sha256(PNG).hexdigest(), receipt_sha256=digest(receipt))
    (folder / "sheet.png").write_bytes(PNG)
    for name, obj in (("drawing", job), ("observed", obs), ("report", report), ("receipt", receipt)):
        store(folder, name+".json", obj)
    return folder


class BoardChain(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.host = self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("host")))
        self.folder = save(Path("runs/drawing-source"), *sheet())
        self.sha = fingerprint(self.folder)

    def tearDown(self):
        self.host.assert_not_called()

    def test_source_binding_geometry_and_placement(self):
        config = profile()
        config["placement"] = {"J7": dict(fixed=[4500, 7500]), "J9": dict(fixed=[21500, 7500])}
        original = deepcopy(config)
        identity, spec = board_source.source(self.folder, config)
        self.assertEqual(identity["project_sha256"], self.sha)
        first, second = spec["parts"]
        self.assertEqual(first["box"], [-2312, -1042, 2312, 1042])
        self.assertEqual(first["pads"][0], dict(pin="1", net="A", at=[-1270, 0],
                                                size=[762, 1016], shape="rect", drill=0))
        self.assertEqual(second["mpn"], "plated-pair")
        self.assertEqual(second["manufacturer"], "Synthetic components")
        self.assertEqual(second["package"], "post")
        self.assertEqual(second["pads"][1], dict(pin="2", net="A", at=[1270, 0],
                                                 size=[1524, 1524], shape="circle", drill=762))
        board = board_plan.plan(spec)
        self.assertTrue(board_plan.verify(spec, board))
        self.assertEqual([p["at"] for p in board["pads"]],
                         [[3230, 7500], [5770, 7500], [20230, 7500], [22770, 7500]])
        self.assertEqual({line[0] for line in board["lines"]}, {"A", "B"})
        self.assertEqual(config, original)
        self.assertEqual(fingerprint(self.folder), self.sha)

    def test_inconsistent_library_or_missing_geometry(self):
        for index, change in enumerate((
            lambda rows: rows[1][1]["attributes"].update({"Manufacturer Part": "unknown"}),
            lambda rows: rows[3][1].update(source="foreign"),
            lambda rows: rows[4][1]["path"].pop(),
            lambda rows: rows[5][1].update(centerX=-49),
            lambda rows: rows[6][1].update(num="1"),
            lambda rows: rows[-2][1].update(hole=None),
            lambda rows: rows[-2][1]["hole"].update(holeType="SLOT"),
            lambda rows: rows.insert(-1, ("VIA", dict(layerId=1))),
            lambda rows: rows.pop(-2),
        )):
            job, obs, records = sheet()
            change(records)
            folder = save(Path(f"runs/drawing-damaged-{index}"), job, obs, records)
            with self.subTest(index=index), self.assertRaises(ValueError):
                board_source.source(folder, profile())

    def test_reject_unbound_sheet_and_injected_inputs(self):
        job, obs, records = sheet()
        del obs["project_id"], obs["input_sha256"]
        folder = save(Path("runs/drawing-legacy"), job, obs, records)
        with self.assertRaisesRegex(ValueError, "重开"):
            board_source.source(folder, profile())
        for extra in (dict(nets={"x": []}), dict(placement={"other": {}}),
                      dict(placement={"J7": dict(pads=[])})):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                board_source.source(self.folder, dict(profile(), **extra))

    def test_preview_then_review_archive_once(self):
        config = profile()
        config["placement"] = {"J7": dict(fixed=[4500, 7500]), "J9": dict(fixed=[21500, 7500])}
        preview = board_flow.execute(self.folder, config)
        self.assertEqual(preview["status"], "review_required")
        self.assertFalse(preview["native"] or preview["release_allowed"])
        self.assertNotIn("package", preview)
        self.assertFalse(list(Path("runs").glob("board-*")))
        result = board_flow.execute(self.folder, config, preview["approval"])
        self.assertEqual(result["mode"], "offline")
        self.assertFalse(result["release_allowed"])
        self.assertIsNone(result["pcb"])
        package = Path(result["package"])
        self.assertTrue(package.is_absolute())
        self.assertEqual(sha256(package.read_bytes()).hexdigest(), result["sha256"])
        verified = board_flow.audit_package(package, result["sha256"])
        self.assertEqual(verified["project_sha256"], self.sha)
        with self.assertRaisesRegex(ValueError, "摘要"):
            board_flow.audit_package(package, "0"*64)
        with ZipFile(package) as archive:
            self.assertIsNone(archive.testzip())
            files = {k: archive.read(k) for k in archive.namelist()}
        manifest = json.loads(files.pop("manifest.json"))
        self.assertEqual(manifest["source"]["project_sha256"], self.sha)
        self.assertEqual(manifest["board_sha256"], digest(preview["board"]))
        self.assertFalse(manifest["native"] or manifest["release_allowed"])
        self.assertEqual(manifest["files"], {k: dict(bytes=len(v), sha256=sha256(v).hexdigest())
                                            for k, v in files.items()})
        self.assertFalse(any(k.startswith("native/") for k in files))
        self.assertEqual(files["Circuit/P1.esch2"], (self.folder/"Circuit/P1.esch2").read_bytes())
        self.assertIn(b"<svg", files["board.svg"])
        self.assertEqual(json.loads(files["board.json"]), preview["board"])
        self.assertEqual(json.loads(files["constraints.json"]), config)
        self.assertTrue(json.loads(files["cam-check.json"])["consistent"])
        for path in ("top.gtl", "bottom.gbl", "top.gts", "bottom.gbs", "top.gtp", "outline.gko"):
            self.assertTrue(files["cam/"+path].strip().endswith(b"M02*"))
        self.assertIn(b"X20.230Y7.500", files["cam/plated.drl"])
        self.assertIn(b"X22.770Y7.500", files["cam/plated.drl"])
        bom = list(csv.DictReader(files["cam/bom.csv"].decode("utf-8-sig").splitlines()))
        self.assertEqual([(p["Designator"], p["MPN"], p["Assembly"]) for p in bom],
                         [("J7", "pair", "smd"), ("J9", "plated-pair", "pth")])
        placement = list(csv.DictReader(files["cam/cpl.csv"].decode("utf-8-sig").splitlines()))
        self.assertEqual(placement, [{"Designator": "J7", "Mid X": "4.500", "Mid Y": "7.500",
                                      "Layer": "Top", "Rotation": "0"}])
        with self.assertRaisesRegex(ValueError, "已.*使用"):
            board_flow.execute(self.folder, config, preview["approval"])
        self.assertEqual(fingerprint(self.folder), self.sha)
        self.assertEqual(len(list(Path("runs").rglob("*.zip"))), 1)

    def test_changed_scope_or_modified_project_stops_export(self):
        config = profile()
        preview = board_flow.execute(self.folder, config)
        changed = deepcopy(config)
        changed["rules"]["width"] = 160
        other = board_flow.execute(self.folder, changed)
        self.assertNotEqual(preview["board_sha256"], other["board_sha256"])
        self.assertEqual({row[2] for row in other["board"]["lines"]}, {160})
        for settings, native in ((changed, False), (config, True)):
            with self.subTest(native=native), self.assertRaisesRegex(ValueError, "过期|范围"):
                board_flow.execute(self.folder, settings, preview["approval"], native=native)
        # An independently saved copy has the same bytes, but a different operation scope.
        duplicate = save(Path("runs/drawing-duplicate"), *sheet())
        self.assertEqual(fingerprint(duplicate), self.sha)
        with self.assertRaisesRegex(ValueError, "过期|范围"):
            board_flow.execute(duplicate, config, preview["approval"])
        sheet_file = self.folder / "Circuit/P1.esch2"
        modified = sheet_file.read_bytes() + b"\n"
        sheet_file.write_bytes(modified)
        with self.assertRaisesRegex(ValueError, "工程已修改"):
            board_flow.execute(self.folder, config, preview["approval"])
        self.assertEqual(sheet_file.read_bytes(), modified)
        self.assertFalse(list(Path("runs").glob("board-*")))

    def test_blocked_board_and_damaged_cam_fail_closed(self):
        config = profile()
        config["placement"] = {"J7": dict(fixed=[4500, 7500]), "J9": dict(fixed=[21500, 7500])}
        config["keepouts"] = [[12000, 0, 14000, 15000]]
        with self.assertRaisesRegex(ValueError, "未布通"):
            board_flow.execute(self.folder, config)
        config = profile()
        preview = board_flow.execute(self.folder, config)
        broken = board_flow.export_cam(preview["board"])
        broken["plated.drl"] = broken["plated.drl"].replace(b"C0.762", b"C0.650")
        with patch.object(board_flow, "export_cam", return_value=broken), self.assertRaises(ValueError):
            board_flow.execute(self.folder, config, preview["approval"])
        self.assertFalse(list(Path("runs").rglob("*.zip")))
        self.assertEqual(fingerprint(self.folder), self.sha)

    def test_interrupted_archive_never_replays(self):
        config = profile()
        token = board_flow.execute(self.folder, config)["approval"]
        with patch.object(board_flow, "_package", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                board_flow.execute(self.folder, config, token)
        with self.assertRaisesRegex(ValueError, "已.*使用"):
            board_flow.execute(self.folder, config, token)
        self.assertFalse(list(Path("runs").rglob("*.zip")))
        self.assertEqual(fingerprint(self.folder), self.sha)
