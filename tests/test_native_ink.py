"""Cross-stage guards for opt-in project-local ink changes."""
from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact import board_flow, board_native as native, ink_output
from copperpact.board_silk import _parse
from copperpact.workspace import fingerprint
from tests.test_board_chain import profile, save, sheet
from tests.test_board_native import sample


class NativeInk(unittest.TestCase):
    def test_expanded_envelope_and_drill(self):
        for ref in ("Q2", "T12"):
            board, source, _, _ = sample(ref=ref)
            board["vias"] = []
            items = {ref: {"id": "test"}}
            ink = dict(boxes={ref:[1900, 1700, 3200, 3900]})
            self.assertEqual(native._placement(board, items)[0][5], 3500)
            self.assertEqual(native._placement(board, items, ink)[0][5], 4200)
            board["vias"] = [["LINK", 2600, 5100, 650, 310]]
            self.assertNotEqual(native._placement(board, items, ink)[0][5], 4200)
            ink.update(settings=dict(mask=60, gap=160), changes=[dict(kind="POLY", refs=[ref],
                       after=dict(width=7, path=[-12, 45, "L", 12, 45]))])
            ink_output.check_layout(board, ink)
            board["vias"][0][2] = 3700
            with self.assertRaisesRegex(ValueError, "钻边"):
                ink_output.check_layout(board, ink)

    def test_confirm_binds_recomputed_plan_to_original(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        folder = save(Path("runs/drawing-ink"), *sheet())
        before = fingerprint(folder)
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("host")))
        settings = dict(width=190, mask=57, gap=160)
        constraints = dict(profile(), silk=settings)
        plan = dict(boxes={}, changes=[], settings=settings, project_sha256="b"*64)
        with patch.object(native, "apply", side_effect=AssertionError("write")), \
                patch.object(native, "preflight", return_value=deepcopy(plan)) as initial:
            view = board_flow.execute(folder, constraints, native=True)
            self.assertEqual(view["footprint_silk"], plan)
            initial.return_value["project_sha256"] = "c"*64
            with self.assertRaisesRegex(ValueError, "已过期"):
                board_flow.execute(folder, constraints, view["approval"], native=True)
            for choice in (None, {}, dict(settings, gap=140), dict(settings, mask=39)):
                with self.assertRaisesRegex(ValueError, "封装丝印"):
                    board_flow.execute(folder, dict(profile(), silk=choice), native=True)
            with self.assertRaisesRegex(ValueError, "封装丝印"):
                board_flow.execute(folder, constraints)
        self.assertEqual(fingerprint(folder), before)
        self.assertEqual(list(Path("runs").iterdir()), [folder])

    def test_independent_gto_commands(self):
        # A 20 mil semicircle and a short vertical line with independent metric endpoints.
        top = _parse(b"G04 Layer: TopSilkscreenLayer*\n%FSLAX45Y45*%\n%MOMM*%\n"
                     b"%ADD10C,0.2032*%\nG75*\nG54D10*\nG01X254000Y254000D02*\n"
                     b"G03X304800Y254000I25400J0D01*\nG01X304800Y276860D01*\nM02*", "GTO")
        board, source, _, _ = sample(ref="Q8")
        line = dict(footprint="shape", refs=["Q8"], kind="POLY", id="a",
                    after=dict(width=8, path=[0, 0, "ARC", 180, 20, 0, "L", 20, 9]))
        plan = dict(bindings=source["parts"], changes=[line])
        with patch.object(ink_output, "_read_layers", return_value={"GTO":top}):
            self.assertEqual(ink_output.check_changes(board, b"", plan), 2)
            for after in (dict(width=7), dict(path=[0, 0, "ARC", -180, 20, 0]),
                          dict(path=[20, 0, "L", 20, 10])):
                with self.assertRaisesRegex(ValueError, "GTO"):
                    ink_output.check_changes(board, b"", dict(plan, changes=[
                        dict(line, after={**line["after"], **after})]))
            with self.assertRaisesRegex(ValueError, "GTO"):
                ink_output.check_changes(board, b"", dict(plan, changes=[line, line]))

    def test_reverse_arc_must_cover_same_side_and_cannot_be_reused(self):
        board, source, _, _ = sample(ref="H9")
        arc = dict(footprint="shape", refs=["H9"], kind="POLY", id="round",
                   after=dict(width=10, path=[0, 0, "ARC", 180, 30, 0]))
        plan = dict(bindings=source["parts"], changes=[arc])
        # Traverse the lower semicircle from right to left, radius 381 µm.
        raw = (b"G04 Layer: TopSilkscreenLayer*\n%FSLAX45Y45*%\n%MOMM*%\n"
               b"%ADD10C,0.254*%\nG75*\nG54D10*\nG01X330200Y254000D02*\n"
               b"G02X254000Y254000I-38100J0D01*\nM02*")
        for data in (raw, raw.replace(b"G02", b"G03"), raw.replace(b"0.254", b"0.253"),
                     raw.replace(b"Y254000", b"Y254006")):
            with patch.object(ink_output, "_read_layers", return_value={"GTO":_parse(data, "GTO")}):
                if data == raw:
                    self.assertEqual(ink_output.check_changes(board, b"", plan), 1)
                else:
                    with self.assertRaisesRegex(ValueError, "GTO"):
                        ink_output.check_changes(board, b"", plan)
                with self.assertRaisesRegex(ValueError, "GTO"):
                    ink_output.check_changes(board, b"", dict(plan, changes=[arc,arc]))

    def test_export_fails_closed_even_after_drc(self):
        for w, gap in ((149.99, 200), (155, 149.99), (None, None)):
            fake = dict(complete=True, status="review_required", min_width_um=w,
                        min_mask_gap_um=gap, issues=[])
            with patch("copperpact.board_silk.inspect_silk", return_value=fake), \
                    self.assertRaisesRegex(OSError, "未达标"):
                native.check_ink({}, b"", {})
