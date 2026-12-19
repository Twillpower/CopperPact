"""Geometry-only regression for frame compaction on a fresh drawing."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from copperpact.compact import refine
from copperpact.placement import attributes, pins_at, text_width
from copperpact.routing import preview_routes
from tests.test_spacing import pair


class CompactTests(TestCase):
    def test_compacts_parallel_bus_without_losing_the_text_gutter(self):
        for net in ("S", "ECHO", "WIDE_SENSOR_PORT"):
            job = pair(names=(net,"A"))
            routes = preview_routes(job)
            self.assertEqual(len(routes),2)
            for w in routes:
                x,y,u,v = w["line"]
                self.assertEqual(y,v)
                self.assertGreaterEqual(abs(u-x),text_width(w["net"])+20)
            if net=="S":
                self.assertLess(abs(u-x),80)

    def test_centres_content_under_long_heading_and_keeps_grid(self):
        from copperpact.layout import compose
        job = pair()
        parts,shapes = job["parts"],job["page"]["shapes"]
        rows = [list(parts)]
        page = compose(parts,dict(sections=[["分区名称用于检验水平居中与可读性",rows]]),{},shapes=shapes)
        x,y,w,h = page["frames"][0]["box"]
        centres = [p["at"][0] for p in parts.values()]
        self.assertLess(abs(sum(centres)/2-(x+w/2)),15)
        for p in parts.values():
            shape = shapes[p["code"]]
            self.assertTrue(all(a%5==b%5==0 for a,b,_ in pins_at(p,shape)))
            for a,b in attributes(p,shape):
                self.assertTrue(x<a<x+w and y-h<b<y-30)

    def test_infeasible_trial_never_replaces_the_initial_layout(self):
        parts = pair()["parts"]
        old = deepcopy(parts)
        with patch("copperpact.compact.preview_routes",side_effect=ValueError("no route")):
            dims = refine(parts,[list(parts)],pair()["page"]["shapes"],{},310,220)
        self.assertEqual(dims,(310,220))
        self.assertEqual(parts,old)

    def test_renamed_equal_width_ports_keep_identical_geometry(self):
        a = pair(keys=("a","b"),names=("AG","ZT"))
        b = pair(keys=("out","in"),names=("GA","TZ"))
        self.assertEqual([x["at"] for x in a["parts"].values()],
                         [x["at"] for x in b["parts"].values()])
        self.assertEqual([w["line"] for w in preview_routes(a)],
                         [w["line"] for w in preview_routes(b)])
