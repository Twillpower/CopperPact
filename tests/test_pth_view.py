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

    def test_same_size_square_and_round_keep_both_profiles_on_one_band(self):
        self.board["pads"][0]["shape"] = self.changes[0]["shape"] = "rect"
        self.changes[1]["shape"] = "circle"
        doc = ElementTree.fromstring(svg(self.board, pth=dict(changes=self.changes)))
        band, = doc.findall('{*}g[@data-pth]')
        self.assertEqual(band.find('{*}rect').get("height"), "90")
        labels = {node.text for node in band.findall('{*}text')}
        self.assertTrue({"方盘 S8.L", "圆盘 S8.R", "盘宽 2.000", "双面窗宽 2.080"} <= labels)
        self.assertNotIn("铜盘 Ø2.000", labels)
        # Same land width in both shapes, with circular holes for each lead.
        self.assertEqual([float(r.get("width")) for r in band.findall('{*}rect')[1:]], [27.2, 34])
        self.assertEqual([float(c.get("r")) for c in band.findall('{*}circle')],
                         [6.8, 13.6, 6.8, 8.5, 17, 8.5])
        for pin, y in (("A", 1100), ("B", 5500)):
            self.board["pads"].append(dict(self.board["pads"][1], pin=pin, at=[8000, y]))
            self.changes.append(dict(self.changes[1], pin=pin))
        doc = ElementTree.fromstring(svg(self.board, pth=dict(changes=self.changes)))
        band, = doc.findall('{*}g[@data-pth]')
        self.assertEqual(band.find('{*}rect').get("height"), "90")
        self.assertIn("圆盘 S8（R、A、B）", list(band.itertext()))
        for shape in ("circle", "oval", None):
            self.changes[0]["shape"] = shape
            with self.subTest(shape=shape), self.assertRaisesRegex(ValueError, "焊盘不符"):
                svg(self.board, pth=dict(changes=self.changes))

    def test_square_only_has_two_round_drills_and_no_round_lands(self):
        for pad, change in zip(self.board["pads"], self.changes):
            pad["shape"] = change["shape"] = "rect"
        doc = ElementTree.fromstring(svg(self.board, pth=dict(changes=self.changes)))
        band, = doc.findall('{*}g[@data-pth]')
        self.assertIn("方盘 S8.L  S8.R", list(band.itertext()))
        self.assertEqual([float(r.get("width")) for r in band.findall('{*}rect')[1:]], [48, 60])
        self.assertEqual([float(c.get("r")) for c in band.findall('{*}circle')], [12, 15])
        self.board["pads"][1].pop("shape")
        with self.assertRaisesRegex(ValueError, "焊盘不符"):
            svg(self.board, pth=dict(changes=self.changes))

    def _top_masks(self):
        self.board["parts"].append(dict(ref="D4", assembly="smd", mpn="test", code="A4",
                                        footprint="flat", rotation=0, at=[1200, 3000],
                                        box=[400, 1800, 2000, 4200]))
        self.board["pads"].extend(dict(ref="D4", pin=pin, net=None, at=[1200, y],
                                       size=[500, 750], drill=0)
                                  for pin, y in (("8", 2400), ("9", 3600)))
        return [dict(ref="D4", pin=pin, expansion=40) for pin in ("8", "9")]

    def test_top_mask_note_and_rejections(self):
        masks = self._top_masks()
        plain = ElementTree.fromstring(svg(self.board, pth=dict(changes=self.changes)))
        doc = ElementTree.fromstring(svg(self.board, pth=dict(changes=self.changes, masks=masks)))
        self.assertEqual(int(doc.get("height"))-int(plain.get("height")), 22)
        note, = doc.findall('{*}g[@data-mask]')
        text = " ".join(t.text for t in note.findall('{*}text'))
        for token in ("D4（8、9）", "单边外扩 40 µm", "圆角待实测", "不得制造"):
            self.assertIn(token, text)
        for bad in (None, [{}], [masks[0]]*2, [dict(ref="S8", pin="L", expansion=40)],
                    [dict(masks[0], pin="missing")], [dict(masks[0], expansion=41)],
                    [dict(masks[0], expansion=40.0)]):
            with self.subTest(masks=bad), self.assertRaisesRegex(ValueError, "贴片阻焊"):
                svg(self.board, pth=dict(changes=self.changes, masks=bad))
        self.board["pads"][-1]["shape"] = "oval"
        with self.assertRaisesRegex(ValueError, "顶层矩形"):
            svg(self.board, pth=dict(changes=self.changes, masks=masks))
        self.board["pads"][-1]["shape"] = "rect"
        self.board["parts"][-1]["side"] = "Bottom"
        with self.assertRaisesRegex(ValueError, "顶层矩形"):
            svg(self.board, pth=dict(changes=self.changes, masks=masks))

    def test_index_above_body_and_labels_with_multiple_cards_and_mask(self):
        self.board["pads"][0]["shape"] = self.changes[0]["shape"] = "rect"
        self.changes[1]["minimum"] = 325
        pth = dict(changes=self.changes, masks=self._top_masks())
        plain = svg(self.board, pth=pth)
        self.assertEqual(plain, svg(self.board, pth=pth, indexes=[]))
        self.assertNotIn("外侧三角标识", plain)
        corners = [(2600, 1600), (9400, 1600), (9400, 5000), (2600, 5000)]
        tip = [(3550.5, 860), (4449.5, 860), (4000, 1220.25)]
        lines = [[140.5, *a, *b] for loop in (corners, tip)
                 for a, b in zip(loop, loop[1:]+loop[:1])]
        index = dict(ref="S8", pin="L", strokes=lines)
        doc = ElementTree.fromstring(svg(self.board, pth=pth, indexes=[index]))
        self.assertEqual(int(doc.get("height"))-int(ElementTree.fromstring(plain).get("height")), 22)
        overlay, = [g for g in doc.findall('{*}g') if g.find('{*}g[@data-index]') is not None]
        self.assertEqual(overlay.get("transform"), doc.find('{*}g').get("transform"))
        self.assertGreater(list(doc).index(overlay), list(doc).index(doc.find("{*}text[.='S8']")))
        ink = overlay.find('{*}g')
        self.assertEqual(ink.get("stroke"), "#fff")
        self.assertEqual(ink.get("stroke-linecap"), "round")
        self.assertIsNone(ink.get("stroke-dasharray"))
        self.assertEqual([(p.get("stroke-width"), p.get("d")) for p in ink.findall('{*}path')],
                         [(str(w), f"M{x} {y} L{u} {v}") for w, x, y, u, v in lines])
        first, second = doc.findall('{*}g[@data-pth]')
        self.assertEqual(first.get("transform"), "translate(0 110)")
        self.assertEqual(second.get("transform"), "translate(0 214)")
        mask = doc.find('{*}g[@data-mask]/{*}text')
        label, = [t for t in doc.findall('{*}text') if "外侧三角标识" in t.text]
        self.assertIn("方盘 S8.L 的分隔线改为", label.text)
        self.assertIn(" 328.00000)", mask.get("transform"))
        self.assertIn(" 350.00000)", label.get("transform"))

    def test_label_clears_overhanging_outline_and_does_not_obscure_pad(self):
        self.board["pads"][0]["shape"] = "rect"
        # The ink overhangs the nominal body on all sides. There is room above it.
        points = [(2300, 1300), (9700, 1300), (9700, 5300), (2300, 5300)]
        lines = [[200, *a, *b] for a, b in zip(points, points[1:]+points[:1])]
        index = dict(ref="S8", pin="L", strokes=lines)
        doc = ElementTree.fromstring(svg(self.board, indexes=[index]))
        label = doc.find("{*}text[.='S8']")
        y = float(label.get("transform").split()[1].rstrip(")"))
        self.assertLess(y+13, 150+(6600-5400)*1072/12000)
        self.assertIn("位号仅供定位", "".join(doc.itertext()))

    def test_index_rejects_invalid_targets_and_strokes(self):
        self.board["pads"][0]["shape"] = "rect"
        index = dict(ref="S8", pin="L", strokes=[[125, 3200, 900, 4000, 1000]])
        bad = [[index, index], [dict(index, pin="R")], [dict(index, ref="other")]]
        for stroke in ([], [[120, 4000, 500, 4100]], [[125, float("nan"), 500, 4100, 500]],
                       [[0, 4000, 500, 4100, 500]], [[125, 4000, 500, 4000, 500]],
                       [[125, 4000, 500, 4100, 6570]], [['1" opacity="0', 4200, 500, 4300, 500]]):
            bad.append([dict(index, strokes=stroke)])
        for indexes in bad:
            with self.subTest(indexes=indexes), self.assertRaisesRegex(ValueError, "丝印标记"):
                svg(self.board, indexes=indexes)

    def _window_plan(self):
        self.board["pads"][0]["shape"] = self.changes[0]["shape"] = "rect"
        masks = self._top_masks()
        windows = [dict(ref="S8", pin="L", faces=["GTS", "GBS"]),
                   dict(ref="D4", pin="8", faces=["GTS"]),
                   dict(ref="D4", pin="9", faces=["GTS"])]
        return dict(changes=self.changes, masks=masks, rect_windows=windows,
                    settings=dict(rect_windows=windows))

    def test_square_window_review_uses_absolute_board_sizes_without_hole_cards(self):
        plan = self._window_plan()
        doc = ElementTree.fromstring(svg(self.board, pth=plan))
        self.assertIsNone(doc.find('{*}g[@data-pth]'))
        self.assertIsNone(doc.find('{*}g[@data-mask]'))
        self.assertNotIn("圆角待实测", "".join(doc.itertext()))
        labels = "".join(doc.find('{*}g[@data-window="review"]').itertext())
        for text in ("双面", "顶面", "D4.8  D4.9", "S8.L", "2.080 × 2.080 mm", "0.580 × 0.830 mm",
                     "负扩展关闭自动开窗", "阻焊层实心矩形填充", "角部放大示意", "导出待验证"):
            self.assertIn(text, labels)
        edges = doc.find('.//{*}g[@data-window="edges"]')
        self.assertEqual(edges.get("fill"), "none")
        self.assertEqual([tuple(float(rect.get(k)) for k in ("x", "y", "width", "height"))
                          for rect in edges.findall('{*}rect')],
                         [(2960, 2260, 2080, 2080), (910, 1985, 580, 830), (910, 3185, 580, 830)])
        self.assertTrue(all("rx" not in r.attrib and "ry" not in r.attrib for r in edges))

    def test_window_review_keeps_through_hole_limits_visible(self):
        plan = self._window_plan()

        def rows():
            doc = ElementTree.fromstring(svg(self.board, pth=plan))
            return ["".join(g.itertext()) for g in doc.findall('.//{*}g[@data-hole-target]')]

        row, = rows()
        for word in ("S8.L", "S8.R", "孔径 1.000", "盘宽 2.000", "窗宽 2.080",
                     "预算余环 0.350", "要求 ≥ 0.300"):
            self.assertIn(word, row)
        self.board["parts"][0]["ref"] = "K5"
        for item in [*self.board["pads"], *self.changes, *plan["rect_windows"]]:
            if item["ref"] == "S8":
                item["ref"] = "K5"
        self.board["pads"][1].update(drill=900)
        self.changes[1].update(drill=900, minimum=310, remaining=400)
        a, b = rows()
        self.assertIn("K5.L", a)
        self.assertIn("K5.R", b)
        self.assertIn("孔径 0.900", b)
        self.assertIn("要求 ≥ 0.310", b)
        self.changes[1]["mask"] += 1
        with self.assertRaisesRegex(ValueError, "焊盘不符"):
            rows()

    def test_winding_uses_first_four_physical_strokes_and_ignores_index_tip(self):
        plan = self._window_plan()
        revisions = set()
        points = [(2600, 1600), (9400, 1600), (9400, 5000), (2600, 5000)]
        for corners, expected in ((points, "逆时针"), (points[::-1], "顺时针")):
            strokes = [[146.2, *a, *b] for a, b in zip(corners, corners[1:]+corners[:1])]
            strokes += [[146.2, 3600, 1600, 4000, 1200], [146.2, 4000, 1200, 4400, 1600]]
            indexes = [dict(ref="S8", pin="L", strokes=strokes)]
            doc = ElementTree.fromstring(svg(self.board, pth=plan, indexes=indexes))
            self.assertIn(f"S8.L 外框{expected}行笔", "".join(doc.itertext()))
            revisions.add(next(t for t in doc.itertext() if t.startswith("修订摘要 ")))
            self.assertEqual(len(doc.findall('.//{*}g[@data-index]/{*}path')), 6)
            strokes[2][1] += 1
            with self.assertRaisesRegex(ValueError, "四段"):
                svg(self.board, pth=plan, indexes=indexes)
        self.assertEqual(len(revisions), 2)

    def test_rect_windows_check_side_shape_uniqueness_and_request(self):
        plan = self._window_plan()
        both, top, other = plan["rect_windows"]
        for windows in ([], None, [both, both], [dict(top, faces=["GBS"])], [dict(both, faces=["GTS"])],
                        [dict(both, pin="R")], [dict(top, ref="missing")], [dict(top, faces=both["faces"])],
                        [dict(top, pin=8)], [{}]):
            with self.subTest(windows=windows), self.assertRaisesRegex(ValueError, "矩形开窗"):
                svg(self.board, pth=dict(rect_windows=windows))
        with self.assertRaisesRegex(ValueError, "约束"):
            svg(self.board, pth=dict(plan, rect_windows=[both, other]))
        self.board["parts"][-1]["side"] = "Bottom"
        with self.assertRaisesRegex(ValueError, "板面"):
            svg(self.board, pth=dict(rect_windows=[top]))
