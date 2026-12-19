"""Independent physical oracle frozen from CH340E MSOP10 and THVD14xx D top views."""
from copy import deepcopy
import unittest

from copperpact.modules import solve, differences


def specs(**updates):
    data = dict(source="uart", target="rs485", supply="external", mv=3300, logic_mv=3300,
                available_ma=100, allocations_ma={"line": 70}, rate_bps=115200, isolated=False,
                direction="hardware", duplex="half", termination="external",
                resources={"tx": "PA1", "rx": "PA2", "enable": "PA3"})
    return {**data, **updates}


def chained(**updates):
    return {**specs(source="usb", supply="usb", mv=5000, logic_mv=5000, direction="auto",
                    resources={}, allocations_ma={"bridge": 20, "line": 70}), **updates}


# Hand-authored, whole nets. A name match alone cannot satisfy these assertions.
EXPECTED = {
    "usb.dp": ["in.dp", "bridge.1"],
    "usb.dm": ["in.dm", "bridge.2"],
    "uart.tx": ["bridge.8", "line.4"],
    "uart.rx": ["line.1", "bridge.9"],
    "uart.enable": ["bridge.6", "line.2", "line.3"],
    "rs485.a": ["line.6", "out.a"],
    "rs485.b": ["line.7", "out.b"],
    "bridge.v3": ["bridge.10", "bridge.aux.1"],
    "power": ["usb.vbus", "bridge.7", "line.8", "bridge.bypass.1", "line.bypass.1"],
    "ground": ["usb.gnd", "bridge.3", "line.5", "bridge.bypass.2", "line.bypass.2", "bridge.aux.2"],
}


class ModuleTests(unittest.TestCase):
    def test_single(self):
        p = solve(specs())
        self.assertEqual(p["status"], "review_required")
        self.assertEqual(p["selected"], {"line": "C2671345"})
        self.assertEqual(p["rail"]["margin_ma"], 30)
        self.assertEqual(p["cost"]["missing"], ["C1591", "C2671345"])
        self.assertIsNone(p["cost"]["known_fen"])
        self.assertIsNone(p["cost"]["total_fen"])
        self.assertEqual(solve(specs(rate_bps=1000000))["selected"]["line"], "C2671361")

    def test_endpoints(self):
        ir = solve(chained())["circuit"]
        self.assertEqual(differences(EXPECTED, ir["nets"]), {})
        self.assertEqual(sorted(ir["nc"]), ["bridge.4", "bridge.5"])
        self.assertEqual(len(ir["devices"]), 5)
        broken = deepcopy(ir["nets"])
        broken["rs485.a"] = ["line.6", "out.b"]
        broken["rs485.b"] = ["line.7", "out.a"]
        broken["power"].remove("line.bypass.1")
        diff = differences(EXPECTED, broken)
        self.assertEqual(set(diff), {"rs485.a", "rs485.b", "power"})
        self.assertEqual(diff["rs485.a"], dict(missing=["out.a"], extra=["out.b"]))
        self.assertEqual(diff["power"]["missing"], ["line.bypass.1"])

    def test_replace(self):
        ir = solve(specs())["circuit"]
        self.assertEqual(sorted(ir["devices"]), ["line", "line.bypass"])
        self.assertCountEqual(ir["nets"]["power"], ["external.vcc", "line.8", "line.bypass.1"])
        self.assertCountEqual(ir["nets"]["uart.enable"], ["in.enable", "line.2", "line.3"])
        for net in ("rs485.a", "rs485.b"):
            self.assertCountEqual(ir["nets"][net], EXPECTED[net])

    def test_stop(self):
        self.assertIsNone(solve(chained(rate_bps=49))["circuit"])
        p = solve(specs(isolated=True))
        self.assertIsNone(p["circuit"])
        self.assertTrue({"data_isolation", "isolated_power"} <= set(p["gaps"]))
        for change in [dict(direction="auto"), dict(duplex="full"), dict(termination="onboard"),
                       dict(target="can"), dict(logic_mv=1800), dict(resources={}),
                       dict(mv=6000), dict(rate_bps=50000001), dict(allocations_ma={}),
                       dict(choices={"line": "C99652"})]:
            with self.subTest(change=change):
                self.assertIsNone(solve(specs(**change))["circuit"])
        for change in [dict(available_ma=69), dict(resources={"tx":"a","rx":"b","enable":"a"})]:
            self.assertEqual(solve(specs(**change))["status"], "rejected")

    def test_bad_evidence(self):
        from unittest.mock import patch
        from copperpact.catalog import PARTS, OBSERVED
        for code in ("C1591", "C99652"):
            with patch.dict(PARTS[code], source=""):
                self.assertIsNone(solve(chained())["circuit"])
        with patch.dict(OBSERVED["rows"][0], pads=["1"]):
            self.assertIsNone(solve(chained())["circuit"])

    def test_cost(self):
        def price(fen, qty=1):
            return dict(unit_fen=fen, currency="CNY", quantity=qty, date="2026-01-02", source="合成")
        quotes = {"C2671345": price(60), "C2671361": price(45), "C1591": price(8, 3)}
        p = solve(chained(quotes=quotes, prefer="cost"))
        self.assertEqual(p["selected"]["line"], "C2671361")
        self.assertEqual(p["cost"]["known_fen"], 69)
        self.assertIsNone(p["cost"]["total_fen"])
        quotes["C99652"] = price(500)
        self.assertEqual(solve(chained(quotes=quotes, prefer="cost"))["cost"]["total_fen"], 569)
        quotes["C2671345"] = price(40, 1000)
        self.assertIsNone(solve(chained(quotes=quotes, prefer="cost"))["circuit"])
        locked = solve(chained(quotes=quotes, choices={"line": "C2671345"}, prefer="cost"))
        self.assertEqual(locked["cost"]["missing"], ["C2671345"])
        quotes["C99652"]["currency"] = "USD"
        with self.assertRaises(ValueError):
            solve(chained(quotes=quotes))

    def test_bridge_only(self):
        result = solve(chained(target="uart", allocations_ma={"bridge": 20},
                               termination="none", duplex="none"))
        self.assertEqual(result["modules"], ["bridge"])
        self.assertCountEqual(result["circuit"]["nets"]["uart.rx"], ["bridge.9", "out.rx"])

    def test_direction_and_identity(self):
        from unittest.mock import patch
        from copperpact.catalog import MODULES
        pins = list(MODULES["line"]["pins"])
        pins[3] = ("D", "uart.tx", "out")
        with patch.dict(MODULES["line"], pins=pins), self.assertRaisesRegex(ValueError, "uart.tx"):
            solve(chained())
        with self.assertRaises(ValueError):
            solve(specs(mv=True))
        with self.assertRaises(ValueError):
            solve(specs(available_ma=1.5))
