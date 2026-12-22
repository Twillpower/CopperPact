"""Synthetic component pages, independent charge and negative checks."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from copperpact import field_study as fs, mlcc, nonideal as ni, pspice
from copperpact.contract import digest


PART = "CL21A225KPFNNNE"


def page(mpn=PART):
    def graph(name,series,**params):
        record = dict(partsName=mpn[:-1],graphType=name,degC=25,vdc=0,chartList=[series],**params)
        return dict(graphType=name,selectPartsList=[record])
    def xy(rows):
        return [dict(x=str(x),y=str(y)) for x,y in rows]
    dc = graph("DCBias",dict(asixYOption="DeltaC",data=xy([(0,0),(10,-50),(4,-20)])),
               dsDcFre=1000,dsDcSign=1)
    z = graph("|Z|_R",dict(graphSubType="R",data=xy([(.5,.003),(1.5,.005),(8,.02)])))
    return (mpn+"<td>2.2uF</td><td>10Vdc</td>var datasheetData = "+json.dumps([z,dc])+";").encode()


def sample():
    return mlcc.parse(page(),PART,2200)


class Bias(unittest.TestCase):
    def test_both_curves(self):
        p = sample()
        self.assertAlmostEqual(p["esr_ohm"],.004)
        self.assertAlmostEqual(fs.effective(p,6),1.54)
        self.assertAlmostEqual(mlcc.charge(p,6),5.1)
        self.assertAlmostEqual(mlcc.charge(p,0),0)
        self.assertEqual(mlcc.charge(p,10),7.5)
        self.assertEqual(p["sha256"],sha256(page()).hexdigest())
        for v in (-1,10.1):
            with self.assertRaises(ValueError):
                mlcc.charge(p,v)

    def test_foreign_or_missing(self):
        for src,dst in [(b"DeltaC",b"cap"),(b'"x": "4"',b'"x": "10"'),(b'"y": "-20"',b'"y": "NaN"'),
                        (b"10Vdc",b"8Vdc"),(b"2.2uF",b"22uF"),(b"1000",b"1"),(b"25",b"85"),
                        (b'"y": "-50"',b'"y": "-120"')]:
            with self.subTest(src=src),self.assertRaises(ValueError):
                mlcc.parse(page().replace(src,dst),PART,2200)
        with self.assertRaises(ValueError):
            mlcc.parse(page(),PART,1000)
        with self.assertRaises(ValueError):
            mlcc.address("../../x.do")

    def test_changed_part_fetch_cache(self):
        other = "CL21A225KAQNNNE"
        item = dict(mpn=other,nf=2200)
        with tempfile.TemporaryDirectory() as folder,patch("urllib.request.urlopen") as opener:
            stream = opener.return_value.__enter__.return_value
            stream.geturl.return_value = mlcc.address(other)
            stream.read.return_value = page(other)
            result = mlcc.consult(folder,item,fetch=True)
            self.assertEqual(result,mlcc.consult(folder,item))
            self.assertEqual(opener.call_count,1)
            path = Path(folder)/(other[:-1]+".html")
            path.write_bytes(page())
            with self.assertRaises(ValueError):
                mlcc.consult(folder,item)

    def test_ngspice_secant_and_charge(self):
        deck = "\n".join(mlcc.branch(tag,node,sample(),6) for tag,node in
                         (("7","cap"),("8","near"))).replace("\r","").encode()
        self.assertEqual(ni.linearize(deck),b"C7 cap 0 1540n\nC8 near 0 1540n")
        self.assertEqual(ni.linearize(deck,charge=True),b"C7 cap 0 1870n\nC8 near 0 1870n")
        with self.assertRaises(ValueError):
            ni.linearize(deck.replace(b"q7",b"q9",1))

    def test_system_tls_retry_limited_to_interruption(self):
        import ssl
        from urllib.error import URLError
        with patch("urllib.request.urlopen") as fetch,patch("subprocess.run") as run, \
                patch("sys.platform","win32"),patch.dict("os.environ",{"SystemRoot":str(Path.cwd())}), \
                patch.object(Path,"is_file",return_value=True):
            fetch.side_effect=URLError(ssl.SSLCertVerificationError())
            with self.assertRaises(URLError):
                mlcc.download(PART)
            run.assert_not_called()
            fetch.side_effect=URLError(ssl.SSLEOFError())
            run.return_value.returncode=0
            run.return_value.stdout=page()+b"200"
            self.assertEqual(mlcc.download(PART),page())
            cmd=run.call_args.args[0]
            self.assertEqual((cmd[1],cmd[-1]),("-q",mlcc.address(PART)))
            self.assertIn("=https",cmd)
            self.assertFalse({"--insecure","-k","-L","--location"} & set(cmd))
            run.return_value.stdout=page()+b"302"
            with self.assertRaises(ValueError):
                mlcc.download(PART)


class Boundaries(unittest.TestCase):
    def test_corners(self):
        s = dict(in_mv=3000,max_mv=3300,ambient_c=25,available_ma=900)
        low = dict(zip(ni.PARAMS,[410,24,5,15,2,7]))
        high = dict(low,limit_ma=890)
        ni.settings(s,[low,high])
        for value in (False,-1,0,1e4,float("nan"),"x"):
            with self.assertRaises(ValueError):
                ni.settings(s,[low,dict(high,input_nh=value)])
        with self.assertRaises(ValueError):
            ni.settings(s,[low,dict(high,limit_ma=901)])
        with self.assertRaises(ValueError):
            ni.settings(s,[high])

    def test_knee(self):
        meta = {"cases":[{"corner":{"limit_ma":400}}]}
        fs.check_limits(meta,[dict(imax=-.4002,inrush_a=.4,charge_a=.399)])
        with self.assertRaises(ValueError):
            fs.check_limits(meta,[dict(imax=-.4,inrush_a=.4,charge_a=.401)])
        for a in (0,.2,.401):
            with self.assertRaises(ValueError):
                fs.check_limits(meta,[dict(imax=-a,inrush_a=.399,charge_a=.4)])

    def test_charge_replay(self):
        deck=(b"title\n.tran 100n 2.16m 0 100n uic\n.meas tran arise when v(out)=3 rise=1\n"
              b".meas tran bstart max v(b)\n.meas tran inrush min i(Vin) from=0 to=1100u\n.end\n")
        with patch.object(pspice,"adapted_deck",return_value=deck) as adapt:
            short=pspice.charge_deck(b"src","controls")
            adapt.assert_called_once_with(b"src","controls",startup=True,charge=True)
            self.assertIn(b".tran 100n 1.1m",short)
            self.assertNotIn(b"bstart",short)
            log="arise = 3.5e-4\ninrush = -0.33 at= 1e-4\n"
            result=pspice.charge_metrics(log,short)
            self.assertEqual((result["charge_us"],result["charge_a"]),(350,.33))
            fs.check_charge(b"src","controls",result)
            with self.assertRaises(ValueError):
                fs.check_charge(b"src","controls",dict(result,charge_sha256="changed"))
            for bad in (log*2,log.replace("-0.33","3"),log.replace("e-4","e-3"),""):
                with self.assertRaises(ValueError):
                    pspice.charge_metrics(bad,short)

    def test_decks(self):
        p = sample()
        parts = {k:p for k in ("cin","cout","parallel","ldoin","ldoout","filterin","filterout")}
        b = ("title\r\nRsrc vs vin 0.16\r\nRcoil vin li 0.3\r\n"
             "Resr out c 0.01\r\nResr2 out cpar 0.01\r\n"
             "C2 c 0 2200n\r\nC2par cpar 0 2200n\r\n"+
             "".join(f"C{t} {n} 0 2200n\r\n" for t,n in
                     (("1","vin"),("3","ic"),("4","oc"),("6","ci"),("7","co")))).encode()
        case=dict(circuit=sha256(b).hexdigest(),stamp="title",vin=3)
        config=dict(zip(ni.PARAMS,[410,24,5,15,2,7]))
        spec=dict(out_mv=6000,aux_mv=2400,third_mv=1800)
        deck,m=ni.apply_case(b,case,config,spec,parts)
        self.assertEqual((deck,m),ni.apply_case(b,case,{k:float(v) for k,v in config.items()},spec,parts))
        self.assertIn(b"C1 capin 0 1870n",deck)
        self.assertIn(b"MIN(0.41,V(vs,pad)/0.16)",deck)
        self.assertIn(b"Ltrace bus vin 5n",deck)
        self.assertIn(b"Cpad sw 0 7p",deck)
        self.assertEqual(deck.count(b"TABLE"),2)
        self.assertEqual(m["circuit"],sha256(deck).hexdigest())
        with self.assertRaises(ValueError):
            ni.apply_case(b+b" ",case,config,spec,parts)
        self.assertNotEqual(m["stamp"],ni.apply_case(b,case,dict(config,limit_ma=430),spec,parts)[1]["stamp"])

    def test_objectives_and_invalid_choice(self):
        baseline=dict(native_us=340,adapted_us=320,inrush_a=.7,adapted_peak_a=.8,
                      native_mv=25,adapted_mv=30,worst_mv=30,voltage_ok=True,charge_a=.75,charge_us=330)
        improved=dict(baseline,native_us=330,adapted_us=300,inrush_a=.65)
        self.assertTrue(fs.admissible(improved,baseline,38))
        self.assertFalse(fs.admissible(dict(improved,charge_a=.76),baseline,38))
        self.assertFalse(fs.admissible(dict(improved,charge_us=332),baseline,38))
        self.assertFalse(fs.admissible(baseline,baseline,38))
        self.assertFalse(fs.admissible(improved,baseline,29))
        self.assertFalse(fs.admissible(dict(improved,voltage_ok=False),baseline,38))
        quieter=dict(baseline,native_mv=20,adapted_mv=22,worst_mv=22)
        self.assertTrue(fs.admissible(quieter,baseline,38))
        self.assertFalse(fs.admissible(dict(quieter,adapted_peak_a=.85),baseline,38))
        for i in (True,-1,0,2):
            with self.assertRaises(ValueError):
                fs.choose({"candidates":[{},{"eligible":False}]},{"proposal":{"index":i}},{})

    def test_reject_mismatched_approval(self):
        row=dict(values=[2200,2200],nf=4400,unit_nf=2200,eligible=True,native_mv=8,adapted_mv=10,
                 native_us=200,adapted_us=150,inrush_a=.29,adapted_peak_a=.3,charge_a=.31,charge_us=185)
        data=dict(candidates=[dict(row,eligible=False),row],materials=dict(cout=sample(),parallel=sample()),
                  goal_mv=20,corners=[{},{}])
        spec=dict(out_mv=4400)
        decision=dict(proposal=dict(index=1),metrics=digest(fs.payload(data,spec)))
        self.assertEqual(fs.choose(data,decision,spec)["proposed_nf"],4400)
        with patch.object(fs,"propose",return_value=({"index":1,"reason":"两项通过"},"test")) as ask:
            plan,signed=fs.select("复核",data,spec,dict(required=["index","reason"]))
            self.assertEqual(signed["metrics"],decision["metrics"])
            self.assertEqual(plan["chosen"],1)
            self.assertEqual(json.loads(ask.call_args.args[0][1]),fs.payload(data,spec))
        changed=deepcopy(data)
        changed["corners"][0]["input_nh"]=9
        with self.assertRaises(ValueError):
            fs.choose(changed,decision,spec)

    def test_same_capacity_wrong_item(self):
        item=dict(nf=2200,mpn=PART,code="C123",device="a",name=PART,footprint="b",symbol="c")
        plan=dict(items=[item,{}],chosen=1,unit_nf=2200)
        fs.check_item(plan,item)
        for k in item:
            with self.subTest(k=k),self.assertRaises(ValueError):
                fs.check_item(plan,dict(item,**{k:"other"}))
        fs.check_item(dict(plan,items=[{},item],chosen=2),item)
