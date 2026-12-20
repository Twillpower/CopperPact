"""Fictitious tables with distinct pin columns and deliberately invalid variants."""
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

from copperpact.part_review import parse, review
from copperpact.assistant import Conversation

PAGES = [
    "XYZ801P SABC321D – MAY 2030",
    "Pin Functions PIN TYPE DESCRIPTION NAME DGA DGB "
    "IN 1 6 I a GND 2 3 — b EN 3 4 I c OUT 5 1 O d NC 4 2, 5 — e",
    "Absolute Maximum Ratings VIN 0 10 V IOUT 0 2 A "
    "Recommended Operating Conditions MIN NOM MAX UNIT VIN Input voltage 1.6 5.2 V "
    "IOUT Output current 0 0.65 A 5.4 Thermal Information VIN 0 30 V",
    "XYZ80131PDGBR Active Production WSON (DGB) | 6 "
    "XYZ80131PDGAR Active Production SOT (DGA) | 5",
]


class Review(unittest.TestCase):
    def test_columns_and_limits(self):
        r = parse(PAGES, "XYZ801P", "DGB")
        self.assertEqual(r["numbered_pins"], dict(zip("123456", ["OUT","NC","GND","EN","NC","IN"])))
        self.assertEqual(r["vin_mv"], [1600, 5200])
        self.assertEqual(r["max_output_ma"], 650)
        self.assertEqual(r["pages"], dict(edition=1, pins=2, operating=3))
        self.assertEqual(r["active_order_pages"], {"XYZ80131PDGBR":4})
        self.assertFalse(r["model_allowed"] or r["write_allowed"])
        self.assertEqual(parse(PAGES,"XYZ801P","DGA")["numbered_pins"]["1"], "IN")

    def test_inconsistent(self):
        for old,new in [("6 I","5 I"),("0.65 A","650 µA"),("MIN NOM","ABS NOM"),
                        ("DGA DGB","DGB DGB"),("5.2 V","5.2 V VIN 2 5 V"),
                        ("DGB) | 6","DGB) | 5")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                parse([p.replace(old,new) for p in PAGES],"XYZ801P","DGB")
        with self.assertRaises(ValueError):
            parse(PAGES,"XYZ801P","DGB","XYZ80131PDGAR")

    @patch("copperpact.part_review.ti_pages",return_value=(PAGES,dict(sha256="d"*64)))
    def test_chat_is_read_only(self, fetch):
        chat = Conversation(online=True, model_calls=1)
        def ask(text):
            chat.advance(dict(action="send",revision=chat.revision,model="codex",text=text))
        ask("查阅 TI XYZ801P DGB 手册")
        self.assertEqual(chat.remaining, 1)
        self.assertIsNone(chat.job)
        self.assertNotIn("approval",chat.state())
        self.assertIn("650 mA",chat.history[-1]["text"])
        with self.assertRaises(ValueError):
            ask("查阅 TI ../file DGB 手册")
        fetch.assert_called_once_with("XYZ801P",ordered=False)

    def test_truncated(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"broken.pdf"
            path.write_bytes(b"%PDF-1.5")
            with self.assertRaisesRegex(ValueError,"不完整"):
                review("XYZ801P","DGB",pdf=path)
