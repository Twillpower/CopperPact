"""The optional readability rule must reach approval and survive the second derivation."""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from copperpact.board_native import _derived
from tests.test_board_marks import setup


class ClarityScope(TestCase):
    def test_footprint_separation_and_binding(self):
        board, ink = setup()
        source = {"parts": [{"ref": "T7", "footprint": "pkg"}]}
        raw = {"A.esch2": b"original"}
        base = {"gap": 170, "width": 180, "mask": 60}
        settings = dict(ink["settings"], clarity=300)

        def apply(data, candidate, origin, options):
            self.assertEqual((data, candidate, origin, options), (b"original", board, source, base))
            return b"copy", {"boxes": deepcopy(ink["boxes"]), "settings": options}

        with patch("copperpact.footprint_patch.prepare", side_effect=apply), \
                patch("copperpact.ink_output.check_layout"):
            with self.assertRaisesRegex(ValueError, "标识"):
                _derived(raw, board, source, dict(base, clarity=250))
            _, approved = _derived(raw, board, source, settings)
            self.assertEqual(approved["settings"], settings)
            self.assertTrue(all(m["advantage_um"] >= 300 for m in approved["marks"]))
            self.assertEqual(_derived(raw, board, source, settings, approved)[1], approved)
            with self.assertRaisesRegex(OSError, "预览"):
                _derived(raw, board, source, dict(settings, clarity=301), approved)
            self.assertEqual(raw["A.esch2"], b"original")
