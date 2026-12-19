"""Public case data outside the product and its dependency-free unit tests."""
from pathlib import Path
import unittest

from copperpact.records import read_request
from copperpact.sheet import prepare, design_check


def case(name):
    root = Path(__file__).resolve().parents[1] / "examples" / "r3"
    return [read_request(root / filename)[0] for filename in
            (name+".json", name+".expected.json", "library.json")]


class DrawingTests(unittest.TestCase):
    def test_two_inputs(self):
        for name, counts in [("bus", (7, 30, 10, 2)), ("load", (21, 55, 16, 0))]:
            job = prepare(*case(name))
            pins = [pin for part in job["parts"].values() for pin in part["pins"]]
            self.assertEqual((len(job["parts"]), len(pins), len(set(pins)-{None}), pins.count(None)), counts)
            self.assertEqual(design_check(job), [])

    def test_bad_boundary(self):
        data, oracle, library = case("bus")
        data["boundary"]["field"][-1].reverse()
        self.assertEqual(len(design_check(prepare(data, oracle, library))), 2)
        data["boundary"]["field"][-1].pop()
        with self.assertRaises(ValueError):
            prepare(data, oracle, library)
