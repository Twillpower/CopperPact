"""Measure synthetic top legend strokes independently of the editor font size."""

from io import BytesIO
import unittest
from zipfile import ZipFile

from copperpact.board_text import measure
from tests.test_board_layers import layer


FIRST = ["part-1", "L8", 3000, 4000, 1000, 1000, 42, 7, 90]
SECOND = ["part-2", "TP_A", 4100, 7000, 5000, 2000, 70, 7, 270]
LINE = "G01X110000Y110000D02*\nG01X180000Y192220D01*"
LONG = "G01X510000Y210000D02*\nG01X650000Y315000D01*"
START, END = "G04 Text Start*", "G04 Text End*"


def archive(lines, *, width="0.1778", start=START, end=END, prefix="", extra=False, missing=False):
    ops = f"{prefix}\n{start}\nG54D10*\n{lines}\n{end}"
    raw = layer("TopSilkscreenLayer", f"%ADD10C,{width}*%", ops)
    data = BytesIO()
    with ZipFile(data, "w") as z:
        if not missing:
            z.writestr("Gerber_TopSilkscreenLayer.GTO", raw)
        if extra:
            z.writestr("another.gto", raw)
    return data.getvalue()


class BoardText(unittest.TestCase):
    def test_group_bounds_and_threshold_before_rounding(self):
        unrelated = "G54D10*\nG01X380000Y480000D02*\nG01X390000Y510000D01*"
        strokes = LONG+"\n"+LINE
        points = [FIRST, SECOND]
        self.assertEqual(measure(archive(strokes, prefix=unrelated), points, 1000),
                         {"L8": 1000.0, "TP_A": 1227.8})
        short = archive(strokes.replace("192220", "192219"))
        self.assertEqual(measure(short, points, 0)["L8"], 999.99)
        with self.assertRaises(ValueError):
            measure(short, points, 1000)
        # The two disconnected strokes together define one group's outer bounds.
        split = LINE.replace("Y192220", "Y146000")+"\n"+LINE.replace("Y110000", "Y175000")
        self.assertEqual(measure(archive(split), [FIRST], 1000), {"L8": 1000.0})

    def test_missing_ambiguous_or_crossing_labels(self):
        for text, points in ((LINE, [FIRST, SECOND]), (LONG, [FIRST]),
                             (LINE, [FIRST, [*SECOND[:4], 1010, 1000, *SECOND[6:]]]),
                             (LINE.replace("X180000", "X540000"), [FIRST, SECOND]),
                             (LINE.replace("X110000", "X108889"), [FIRST])):
            with self.subTest(text=text, points=points), self.assertRaises(ValueError):
                measure(archive(text), points, 0)

    def test_reject_missing_artwork_and_invalid_sections(self):
        for data in (b"", b"invalid", archive(""), archive(LINE, missing=True),
                     archive(LINE, extra=True), archive(LINE, width="0.17779"),
                     archive(LINE, start=""), archive(LINE, end=""), archive(LINE, prefix=START),
                     archive(LINE+"\nG01X180000Y192220D03*"), archive("G36*\n"+LINE+"\nG37*"),
                     archive(LINE+"\nG02X110000Y192220I-35000J0D01*")):
            with self.assertRaises(ValueError):
                measure(data, [FIRST], 0)

    def test_reject_invalid_measurement_request(self):
        for points, minimum in (([], 0), ([FIRST, FIRST], 0), ([FIRST[:-1]], 0),
                                ([FIRST], False), ([FIRST], -1), ([FIRST], 1000.0)):
            with self.subTest(points=points, minimum=minimum), self.assertRaises(ValueError):
                measure(archive(LINE), points, minimum)
