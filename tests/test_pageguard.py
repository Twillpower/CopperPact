"""Independent page fragments for checking the boundary of a native edit."""
import json
import unittest
from unittest.mock import patch

from copperpact.pageguard import page_state, raw_state


def row(kind, ident, **values):
    header = dict(type=kind, id=ident, ticket=1)
    return json.dumps(header) + "||" + json.dumps(values, ensure_ascii=False) + "|"


def page(*rows):
    return "\n".join([row("DOCHEAD", "hdr", docType="SCH_PAGE", uuid="target"), *rows]).encode()


class PageGuardTests(unittest.TestCase):
    def test_group_by_native_owner_regardless_of_record_order(self):
        records = [
            row("ATTR", "note", parentId="s", key="Remark", value="手动"),
            row("LINE", "s", lineGroup="w", strokeWidth=2),
            row("WIRE", "w", locked=False),
            row("COMPONENT", "c", x=11),
            row("ATTR", "value", parentId="c", key="Name", value="A"),
            row("ATTR", "nc", parentId="c-pin7", key="NO_CONNECT", x=4),
        ]
        expected = raw_state(page(*records), "target")
        self.assertEqual(expected.keys(), {"w", "c"})
        reordered = page(*reversed(records)).replace(b'"ticket": 1', b'"ticket": 8')
        self.assertEqual(raw_state(reordered, "target"), expected)
        for index, owner in enumerate(("w", "w", "w", "c", "c", "c")):
            changed = records.copy()
            changed[index] = changed[index][:-2] + ', "color":"red"}|'
            other = raw_state(page(*changed), "target")
            self.assertEqual({k for k in expected if other[k] != expected[k]}, {owner})

    def test_all_standalone_records_and_styles_are_protected(self):
        rows = [row("TEXT", "t", value="提示||手写", fontSize=8),
                row("RECT", "r", text={"fillColor": "blue"}),
                row("COMPONENT", "f", rotation=90),
                row("ATTR", "name", parentId="f", key="Name", value="rail"),
                row("OTHER", "y", groupId="f", locked=True)]
        original = raw_state(page(*rows), "target")
        self.assertEqual(original.keys(), {"t", "r", "f", "y"})
        for k, a, b in (("t", b"8", b"9"), ("r", b"blue", b"red"),
                        ("f", b"rail", b"aux"), ("y", b"true", b"false")):
            changed = raw_state(page(*rows).replace(a, b), "target")
            self.assertEqual({i for i in original if changed[i] != original[i]}, {k})
        self.assertNotIn("t", raw_state(page(*rows[1:]), "target"))
        self.assertNotEqual(raw_state(page(*rows).replace(b'"name"', b'"new"'), "target"), original)

    def test_only_matching_page_and_live_records(self):
        other = row("DOCHEAD", "h", docType="SYMBOL", uuid="target")
        library = (other + "\n" + row("TEXT", "t", value="lib") + "\n").encode()
        source = page(row("TEXT", "t", value="图页"))
        full = library + source + b'\n{"type":"LINE","id":"retired"}|||\n' + library
        with patch("copperpact.pageguard.files_of", return_value={"a.esch2": full}):
            self.assertEqual(page_state("folder", "target"), raw_state(source, "target"))

    def test_replaced_device_retires_one_temporary_group(self):
        part = '{"type":"COMPONENT","ticket":8,"id":"temporary"}|||'
        attr = '{"type":"ATTR","ticket":8,"id":"temp-name"}|||'
        live = row("COMPONENT","real",x=7)
        expected = raw_state(page(live),"target")
        self.assertEqual(raw_state(page(attr,live,part),"target"),expected)
        self.assertEqual(raw_state(page(live,part,attr[:-1]),"target"),expected)
        self.assertNotEqual(raw_state(page(part,attr),"target"),expected)
        for records in [(attr,), (part,), (part,attr,attr), (part,attr.replace("8","9")),
                        (part,attr.replace("temp-name","real")), (part,attr,part.replace("temporary","other"))]:
            with self.subTest(records=records),self.assertRaises(ValueError):
                raw_state(page(live,*records),"target")

    def test_retired_attribute_is_bound_to_the_only_retained_owner(self):
        live = [row("COMPONENT","c"),row("ATTR","n",key="Name",parentId="c"),
                row("ATTR","ref",key="Designator",parentId="c")]
        retired = '{"type":"ATTR","ticket":1,"id":"old"}|||'
        clean = raw_state(page(*live),"target")
        changed = raw_state(page(retired,*live),"target")
        self.assertEqual(changed.keys(),clean.keys())
        self.assertNotEqual(changed["c"],clean["c"])
        self.assertEqual(changed,raw_state(page(*live,retired),"target"))
        for rows in (live[:-1],live+[row("COMPONENT","other")],live+[row("TEXT","t")],
                     live+[row("ATTR","v",key="Other",parentId="missing")],
                     live+[row("ATTR","v",key="Name",parentId="c")]):
            with self.assertRaises(ValueError):
                raw_state(page(retired,*rows),"target")

    def test_ambiguous_records_stop_comparison(self):
        text = row("TEXT", "t", value="same")
        for data in (page(text, text), page(text) + b"\n" + page(text),
                     page(row("ATTR", "a", parentId="missing")),
                     page(row("ATTR", "a", parentId="b"), row("ATTR", "b", parentId="a")),
                     page(row("WIRE", "")), page('{"type":"TEXT","id":"t"}||{"x":1,"x":2}|'),
                     page('{"type":"TEXT","id":"t"}|||'), page(text).replace(b"target", b"other")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                raw_state(data, "target")
