"""Read the review drawing independently of the native package builder."""
import unittest
from xml.etree import ElementTree

from copperpact.board_view import svg


class ThroughHolePreview(unittest.TestCase):
    def setUp(self):
        self.board = dict(unit="um", board=[0, 0, 12000, 6600], rules=dict(mask=40),
                          parts=[dict(ref="S8", mpn="toggle", code="a17", footprint="switch",
                                      at=[6000, 3300], box=[2600, 1600, 9400, 5000],
                                      assembly="pth", rotation=90)],
                          pads=[dict(ref="S8", pin=pin, net=None, at=[x, 3300],
                                     size=[2000, 2000], drill=1000)
                                for pin, x in (("L", 4000), ("R", 8000))],
                          lines=[], vias=[])
        self.changes = [dict(ref="S8", pin=pin, old_drill=800, old_land=1600, drill=1000,
                             land=2000, mask=2080, lower=940, upper=1100, ring=500,
                             offset=70, loss=30, remaining=350, minimum=300, audit_id=i)
                        for i, pin in enumerate(("L", "R"))]

    def test_combined_band_diameters_and_scale(self):
        plain = ElementTree.fromstring(svg(self.board))
        doc = ElementTree.fromstring(svg(self.board, pth=dict(changes=self.changes)))
        band, = doc.findall('{*}g[@data-pth]')
        self.assertIsNone(plain.find('{*}g[@data-pth]'))
        self.assertEqual(int(doc.get("height"))-int(plain.get("height")), 104)
        self.assertEqual(plain.find('{*}g').get("transform").split("scale(")[1],
                         doc.find('{*}g').get("transform").split("scale(")[1])
        self.assertEqual([float(c.get("r")) for c in band.findall('{*}circle')], [24, 12, 30, 15])
        labels = {item.text for item in band.findall('{*}text')}
        self.assertTrue({"S8.L  S8.R", "原孔 Ø0.800", "新孔 Ø1.000", "铜盘 Ø2.000",
                         "双面开窗 Ø2.080", "成品孔 0.940–1.100", "标称孔环 0.500",
                         "剩余孔环 0.350", "单边要求 ≥ 0.300", "装配待核实"} <= labels)

    def test_different_limits_separate_and_literal_pin_labels_wrap_safely(self):
        name = '</title><script>alert("x")</script>&'
        self.changes[0]["pin"] = self.board["pads"][0]["pin"] = name
        self.changes[1]["minimum"] = 320
        source = svg(self.board, pth=dict(changes=self.changes))
        self.assertNotIn("<script", source)
        doc = ElementTree.fromstring(source)
        first, second = doc.findall('{*}g[@data-pth]')
        self.assertEqual(first.find('{*}title').text, "S8."+name)
        self.assertGreater(int(first.find('{*}rect').get("height")), int(second.find('{*}rect').get("height")))
        self.assertIn("单边要求 ≥ 0.320", list(second.itertext()))

    def test_chart_must_match_actual_holes(self):
        for change in (dict(ref="other"), dict(pin="R"), dict(drill=1010),
                       dict(land=2030, mask=2110), dict(mask=2090)):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "焊盘不符"):
                svg(self.board, pth=dict(changes=[dict(self.changes[0], **change), self.changes[1]]))
        with self.assertRaisesRegex(ValueError, "清单为空"):
            svg(self.board, pth=dict(changes=[]))
