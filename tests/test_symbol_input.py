from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from copperpact.cli import main
from copperpact.contract import digest
from copperpact.library import symbol_shapes
from tests.test_sheet import fixture


def row(code="C1"):
    # Geometry order need not match either the footprint or the physical pin order.
    geometry = dict(uuid="c"*32, bodyBBox=dict(minX=-10.5, minY=-5, maxX=10.5, maxY=5),
                    pins=[dict(pinNumber="2", pinName="2", x=20, y=0, side="right"),
                          dict(pinNumber="1", pinName="1", x=-20, y=0, side="left")])
    return dict(code=code, name="pair", device="a"*32, footprint="b"*32, symbol="c"*32,
                pins=[["1", "1"], ["2", "2"]], pads=["2", "1"], geometry=geometry)


def report(*rows):
    data = dict(schema="copperpact.library.v1", bridge="mock", retrieved="2026-01-01", rows=list(rows))
    return dict(data, sha256=digest(data))


class SymbolInputTests(unittest.TestCase):
    def setUp(self):
        self.design, self.expected, self.library = fixture()
        self.shape = dict(pins=[[-20, 0, "left"], [20, 0, "right"]], body=[-10.5, -5, 10.5, 5])

    def test_merge_projects_only_geometry(self):
        first = row()
        first["geometry"]["textAnchors"] = [{"key": "Name", "x": 10, "y": 15}]
        reports = [report(first, row("C8")), report(row())]
        self.assertEqual(symbol_shapes(reports, self.library), {"C1": self.shape})
        changed = row()
        changed["geometry"]["pins"][0]["x"] += 5
        with self.assertRaisesRegex(ValueError, "冲突"):
            symbol_shapes([*reports, report(changed)], self.library)

    def test_invalid_identity_or_numbering_even_with_fresh_digest(self):
        for change in (dict(code="C01"), dict(supplier="C9"), dict(name="swap"),
                       dict(device="d"*32), dict(footprint="d"*32), dict(symbol="e"*32),
                       dict(pins=[["2", "1"], ["1", "2"]]), dict(pads=["1", "1"])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                symbol_shapes([report(dict(row(), **change))], self.library)
        with self.assertRaises(ValueError):
            symbol_shapes([report(row(), row())], self.library)

    def test_invalid_geometry_even_with_fresh_digest(self):
        for change in (dict(pinNumber="1"), dict(pinName="1"), dict(side="left"),
                       dict(x=True), dict(x=2), dict(y=40), dict(side="west")):
            bad = row()
            bad["geometry"]["pins"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                symbol_shapes([report(bad)], self.library)
        bad = row()
        bad["geometry"]["bodyBBox"]["maxY"] = -5
        with self.assertRaises(ValueError):
            symbol_shapes([report(bad)], self.library)

    def test_cli_repeated_option_and_stale_report(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library["parts"]["C2"] = deepcopy(self.library["parts"]["C1"])
        self.design["parts"]["other"][-1] = self.expected["pins"]["J9"][0] = "C2"

        def save(name, payload):
            path = root / name
            path.write_text(json.dumps(payload), encoding="utf8")
            return str(path)

        args = ["draw", save("input", self.design), "--expected", save("oracle", self.expected),
                "--library", save("bindings", self.library), "--json",
                "--symbols", save("one", report(row())), "--symbols", save("two", report(row("C2")))]
        output = io.StringIO()
        with patch("copperpact.library.Project") as host, redirect_stdout(output), redirect_stderr(io.StringIO()):
            self.assertEqual(main(args[:-2]), 2)  # The second component needs its own evidence.
            self.assertEqual(main(args), 5)
            self.assertEqual(json.loads(output.getvalue())["page"]["shapes"], {"C1": self.shape, "C2": self.shape})
            self.assertEqual(len(json.loads(output.getvalue())["routes"]), 2)
            stale = report(row("C2"))
            stale["rows"][0]["geometry"]["pins"][0]["x"] += 5
            save("two", stale)
            self.assertEqual(main(args), 2)
            host.assert_not_called()
