"""Independent limits with synthetic references and parameter changes."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from copperpact.electrical import assess


def sample(project="supply"):
    parts, values, rules = {}, {}, []

    def add(ref, *pins):
        parts[ref] = dict(code="C72", pins={str(i):p for i,p in enumerate(pins,1)})

    def resistor(ref, a, b, ohms):
        add(ref,a,b)
        values[ref] = dict(unit="ohm",nominal=ohms,initial_ppm=0,drift_ppm=0)

    def rule(name, kind, **kw):
        rules.append(dict(id=name,kind=kind,source="independent acceptance limits",**kw))

    for i,net in enumerate(["LEFT","RIGHT"],1):
        sense = net+"_S"
        a,b = "A"+str(i),"B"+str(i)
        resistor(a,net,sense,3000)
        resistor(b,sense,"NEG",1000)
        add("P"+str(i),net,net+"_READY")
        rule(net,"feedback",rail=net,sense=sense,top=a,bottom=b,reference_uv=[500000,500000],
             window_uv=[1999997,2000003],bias_na=1,**{"return":"NEG"})
    rule("detector","supervisor",rail="LEFT",falling_uv=[1700000,1800000],
         hysteresis_ppm=50000,operating_min_uv=1650000,reserve_uv=100000)
    rule("signal","logic",rail="RIGHT",high_ratio_ppm=800000,low_ratio_ppm=200000,
         low_max_uv=100000,high_min_uv=1650000)
    add("X9","LEFT","RIGHT","LEFT_READY","RIGHT_READY")
    for n in ("F8","F9"):
        add(n,"LEFT","NEG")
        values[n]=dict(unit="nF",nominal=50,initial_ppm=100000,drift_ppm=0)
    rule("ramp","sequence",up=["LEFT","RIGHT"],down=["RIGHT","LEFT"],required=["LEFT","RIGHT"],
         blank="F8",delays=["F9"],us_per_nf=10,timer_ppm=0,
         paths={"LEFT":[["X9.1","P1.1"],["X9.3","P1.2"]],"RIGHT":[["X9.2","P2.1"],["X9.4","P2.2"]]})
    resistor("Z1","IN","TAP",500)
    resistor("Z2","TAP","MID",500)
    resistor("Z3","MID","NEG",1000)
    resistor("Z4","OUTPUT","NEG",1000)
    add("Y1","MID","OUTPUT","IN")
    rule("input","divider",series="Z1",upper="Z2",lower="Z3",bleed="Z4",switch=["Y1.1","Y1.2"],
         full_scale_uv=3000000,switch_mohm=0,on_na=0,clamp_na=0,off_na=42,off_max_uv=50,
         range_uv=[1000000,1000000])
    rule("heat","dissipation",resistor="Z3",peak_uv=1000000,allowed_uw=1000)
    design=dict(schema="copperpact.folio.v1",project_id=project,parts=deepcopy(parts),name="supply",
                pages=[dict(name="Control",groups=[dict(title="DC",units=list(parts))])],links=[])
    spec=dict(schema="copperpact.electrical.v1",project_id=project,parts=parts,
              rules=rules,values=values,pending=["load step"])
    return spec,design


class Electrical(TestCase):
    def test_exact_corners_and_rename(self):
        spec,design = sample()
        old = deepcopy((spec,design))
        report = assess(spec,design)
        self.assertEqual(report["status"], "review_required")
        self.assertFalse(report["release_allowed"])
        self.assertEqual(report["conflicts"], [])
        self.assertEqual(report["checks"], assess(*sample("renamed"))["checks"])
        self.assertEqual((spec,design),old)
        rows = report["checks"]
        self.assertEqual(rows[0]["computed"],dict(minimum_uv=1999997,maximum_uv=2000003))
        self.assertEqual(rows[2]["computed"]["headroom_uv"],109997)
        self.assertEqual(rows[4]["computed"]["last_check_min_us"],1350)
        self.assertEqual(rows[4]["computed"]["last_disable_max_us"],550)
        self.assertEqual(rows[5]["computed"]["minimum_uv"],1000000)
        self.assertEqual(rows[5]["computed"]["unpowered_uv"],42)
        self.assertEqual(rows[6]["margins"]["power_uw"],0)

    def test_parameter_changes(self):
        for index, key, value, reason in [
                (0,"bias_na",2,"high_uv"),(2,"reserve_uv",110000,"release_uv"),
                (2,"operating_min_uv",1710000,"assert_uv"),(3,"low_max_uv",450000,"low_uv"),
                (3,"high_min_uv",1400000,"high_uv"),(4,"down",["LEFT","RIGHT"],"shutdown_order"),
                (5,"off_na",60,"unpowered_uv"),(5,"clamp_na",1,"low_uv"),
                (6,"peak_uv",1000001,"power_uw")]:
            spec,design = sample()
            spec["rules"][index][key]=value
            result = assess(spec,design)
            self.assertEqual(result["status"], "rejected")
            self.assertIn(reason,result["checks"][index]["failed"])
        spec,design=sample()
        spec["values"]["A2"]["drift_ppm"]=10
        self.assertEqual(assess(spec,design)["status"], "rejected")

    def test_wrong_device_or_net(self):
        for key in ("code","pins"):
            spec,design=sample()
            design["parts"]["P1"][key]={"1":"LEFT_READY","2":"LEFT"} if key=="pins" else "C71"
            self.assertIn("P1",assess(spec,design)["conflicts"][0])

    def test_invalid_inputs(self):
        for fn in (lambda s:s["rules"][4]["paths"].update(RIGHT=[["P2.1","X9.1"],["P2.2","X9.4"]]),
                   lambda s:s["rules"][4]["paths"].update(RIGHT=[["P2.1","X9.2"],["X9.2","P2.1"]]),
                   lambda s:s["rules"][4]["paths"].update(RIGHT=s["rules"][4]["paths"]["LEFT"]),
                   lambda s:s["rules"][5].update(switch=["Y1.1","Y1.3"]),
                   lambda s:s["rules"][0].update(top="A2"),
                   lambda s:s["values"]["A2"].update(nominal=False),
                   lambda s:s["values"]["A2"].update(drift_ppm=1000000),
                   lambda s:s["values"]["A2"].update(unit="nF"),
                   lambda s:s["rules"][0].update(reference_uv=[2,1]),
                   lambda s:s["rules"][4].update(delays=["F8"]),
                   lambda s:s["rules"][0].update(kind="other"),
                   lambda s:s["rules"][0].update(source="")):
            spec,design=sample()
            fn(spec)
            with self.assertRaises(ValueError):
                assess(spec,design)

    def test_native_value_cannot_be_substituted(self):
        spec,design=sample()
        actual={k:(v["nominal"],v["initial_ppm"]) for k,v in spec["values"].items()}
        actual["Z2"]=(501,0)
        with patch("copperpact.electrical._actual",return_value=(actual,"abc")):
            r=assess(spec,design,"user-provided")
        self.assertEqual(r["status"], "rejected")
        self.assertIn("Z2",r["conflicts"][0])

    def test_command_reports_failure_and_review_separately(self):
        from contextlib import redirect_stdout
        import io
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from copperpact.cli import main

        spec, design = sample("renamed")
        with TemporaryDirectory() as folder:
            rules = Path(folder) / "constraints.json"
            board = Path(folder) / "input.json"
            board.write_text(json.dumps(design), encoding="utf-8")
            for limit, code in ((1000, 5), (999, 1)):
                spec["rules"][-1]["allowed_uw"] = limit
                rules.write_text(json.dumps(spec), encoding="utf-8")
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(["electrical", str(rules), "--design", str(board), "--json"])
                self.assertEqual(rc, code)
                report = json.loads(out.getvalue())
                self.assertEqual(bool(report["conflicts"]), code == 1)
                self.assertFalse(report["release_allowed"])
