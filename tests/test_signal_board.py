"""Coupled conductors must survive normal routing, dense retries and CAM round trips."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from copperpact import board_plan, board_cam, board_view, board_native, board_flow
from copperpact.contract import digest
from tests.test_board_plan import design, part


def channel(names=("phase", "inverse", "return")):
    spec = design()
    a, b, c = names
    spec["rules"].update(pairs=[dict(nets=[a,b], gap=580, skew=0, parallel=6000)],
                         plane=dict(net=c, pitch=160, margin=200, escape=0))
    spec["parts"] = [part("Q"+str(i), n, [x,y]) for i,(n,x,y) in enumerate(
        [(a,1800,4400), (b,1800,3600), (a,10200,4400), (b,10200,3600)])]
    spec["parts"].extend([part("T3", c, [2000,1600], (800,800), 400),
                          part("T4", c, [9600,1600], (800,800), 400)])
    return spec


class SignalBoard(TestCase):
    def test_independent_corridor_and_renamed_inputs(self):
        for names in (("p", "n", "common"), ("L3", "R9", "screen")):
            spec = channel(names)
            before = deepcopy(spec)
            board = board_plan.plan(spec)
            self.assertEqual(spec, before)
            self.assertTrue(board_plan.verify(spec, board))
            review = board["routing_review"]
            pair, = review["pairs"]
            self.assertEqual(pair["corridor"], [2060,3600,9940,4400])
            self.assertEqual(pair["parallel"], 7880)
            self.assertEqual(pair["lengths"], [8400,8400])
            plane = review["plane"]
            self.assertEqual(plane["covered"][0]["box"], [1490,3290,10510,4710])
            self.assertEqual(plane["anchors"], [[2000,1600],[9600,1600]])
            self.assertIn('data-plane="2"', board_view.svg(board))
            strips = board["lines"][-plane["strips"]:]
            self.assertTrue(all(s[:3]==[names[2], 2, 220] for s in strips))
            self.assertTrue(all(0 < t[4]-s[4] <= 160 for s,t in zip(strips, strips[1:])))
            board_native._coverage(board["lines"])
            files = board_cam.export_cam(board)
            self.assertTrue(board_cam.verify_cam(board, files)["consistent"])
            corrupt = files["bottom.gbl"].replace(b"D01*", b"D02*", 1)
            with self.assertRaises(ValueError):
                board_cam.verify_cam(board, {**files, "bottom.gbl":corrupt})

    def test_route_damage_and_report_tampering(self):
        spec = channel()
        board = board_plan.plan(spec)
        for change in ("missing", "side", "gap", "duplicate", "report", "obstacle", "unconnected"):
            bad = deepcopy(board)
            lines = bad["lines"]
            if change == "missing":
                del lines[-12]
            elif change == "side":
                lines[0][1] = 2
            elif change == "gap":
                bad["rules"]["pairs"][0]["gap"] += 1
            elif change == "duplicate":
                lines[-1] = lines[-2]
            elif change == "obstacle":
                bad["keepouts"] = [[5000,3900,5300,4200]]
            elif change == "unconnected":
                # Bottom copper cannot mask a broken routed network.
                del lines[2]
            else:
                bad["routing_review"]["pairs"][0]["skew"] = 1
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    board_plan.verify(spec, bad)
                with self.assertRaises(ValueError):
                    board_cam.export_cam(bad)

    def test_dense_retries_keep_pair_priority(self):
        spec = channel()
        spec["rules"]["dense"] = True
        with patch.object(board_plan, "_route", side_effect=ValueError("initial unavailable")):
            board = board_plan.plan(spec)
        self.assertTrue(board_plan.verify(spec, board))
        self.assertEqual(board["routing_review"]["pairs"][0]["parallel"], 7880)

    def test_archive_requires_the_same_external_limits(self):
        spec = channel()
        board = board_plan.plan(spec)
        files = board_cam.export_cam(board)
        audit = board_cam.verify_cam(board, files)
        profile = {k:deepcopy(spec[k]) for k in ("rules", "board", "keepouts")}
        project = {"circuit": b"snapshot"}
        identity = {"project_sha256": digest({"circuit": sha256(b"snapshot").hexdigest()})}
        for changed in (False, True):
            with TemporaryDirectory() as tmp, patch.object(board_flow, "files_of", return_value=project):
                if changed:
                    profile["rules"]["plane"]["pitch"] += 1
                folder = Path(tmp)
                payload = board_flow._bundle(folder, board, profile, identity, files, audit, None)
                path = board_flow._package(folder, payload, identity, board, False)
                checksum = sha256(path.read_bytes()).hexdigest()
                if changed:
                    with self.assertRaisesRegex(ValueError, "规则不符"):
                        board_flow.audit_package(path, checksum)
                else:
                    result = board_flow.audit_package(path, checksum)
                    self.assertEqual(result["routing_review"], board["routing_review"])
                    self.assertFalse(result["release_allowed"])

    def test_independent_switches(self):
        for remove, keep in (("pairs","plane"), ("plane","pairs")):
            spec = channel()
            del spec["rules"][remove]
            board = board_plan.plan(spec)
            self.assertEqual(set(board["routing_review"]), {keep})
            self.assertTrue(board_plan.verify(spec, board))
        spec = channel()
        spec["rules"]["pairs"][0]["parallel"] = 7881
        with self.assertRaisesRegex(ValueError, "差分"):
            board_plan.plan(spec)
        spec = channel()
        spec["rules"]["plane"]["pitch"] = 177
        with self.assertRaisesRegex(ValueError, "铜带"):
            board_plan.plan(spec)
