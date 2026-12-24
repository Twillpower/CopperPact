"""Synthetic native records. The expected saved placements are independent literals."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from copperpact.sheet import prepare
from copperpact.stage_proof import infer, prove
from tests.test_sheet import fixture


def _raw(records):
    return "\n".join(json.dumps(dict(type=k,id=i))+"||"+json.dumps(v)+"|"
                     for k,i,v in records).encode()


def _doc(kind, uid, **meta):
    return [("DOCHEAD", uid, dict(docType=kind, uuid=uid)), ("META", "META", meta)]


def _scene(*, rail=False, title="scope", count=4):
    design, expected, library = fixture()
    design.update(name=title, layout=dict(sections=[["pair",[["first","other"]]]],
                                          rails={"A":"Power","B":"AnalogGround"} if rail else {}))
    shape = dict(pins=[[-20,0,"left"],[20,0,"right"]],body=[-10,-5,10,5])
    job = prepare(design, expected, library, shapes={"C1":shape})
    schematic = "Schematic1"
    index = dict(name="alpha",format="folder",default_sheet="table",profile=dict(
        boards={"b":dict(uuid="b",title="BD_alpha")},
        schematics={"s":dict(uuid="s",board="b",name=schematic)},
        sheets={"p":dict(uuid="p",title="P1",zIndex=1,schematic_uuid="s")},
        panels={"e":dict(uuid="e",title="Panel")},
        pcbs={"c":dict(uuid="c",title="PCB",board="b")}))
    files = {"Circuit.eprj3":json.dumps(index).encode(),
             "pcb/PCB.epcb2":_raw(_doc("PCB","c",title="PCB",board="b")),
             "panel/Panel.epan2":_raw(_doc("PANEL","e",title="Panel")),
             "sch/Schematic1/Schematic1.ecfg":_raw(_doc("SCH","s",title=schematic,board="b"))}

    def ref(name, uid):
        return json.dumps(dict(name=name,uuid=uid))

    props = {"Symbol":"sym","SymbolName":ref("port","sym"),"Footprint":"fp",
             "FootprintName":ref("land","fp"),"Supplier Part":"C1","Name":"pair"}
    rows = _doc("DEVICE", "table", attributes={"Symbol":"paper"})
    rows.extend(_doc("SYMBOL","paper",docType=20))
    rows.append(("PART","frame",{}))
    rows.extend(_doc("DEVICE","device",title="pair",attributes=props,source="a"*32+"|"+"0"*32))
    rows.extend(_doc("FOOTPRINT","fp",title="land",source="b"*32+"|"+"0"*32))
    rows.extend([("PAD","pad1",dict(num="1")),("PAD","pad2",dict(num="2"))])
    rows.extend(_doc("SYMBOL","sym",title="port",docType=2,source="c"*32+"|"+"0"*32))
    rows.append(("PART","body",dict(BBOX=[-10,-5,10,5])))
    for n,x,r in (("1",-20,0), ("2",20,180)):
        rows.append(("PIN",n,dict(x=x,y=0,rotation=r,partId="body",display=True,yAxisDirection="up")))
        for key in ("Pin Number","Pin Name"):
            rows.append(("ATTR",key+n,dict(parentId=n,key=key,value=n)))
    if rail:
        rows.extend(_doc("DEVICE","rail",title="rail",attributes={"Symbol":"up"}))
        rows.extend(_doc("SYMBOL","up",title="rail",docType=18))
        rows.extend([("PART","power",{}),("PIN","tap",dict(x=0,y=0,rotation=90,display=True))])
    rows.extend(_doc("SCH_PAGE","p",title="P1",schematic="s",zIndex=1))

    def attr(owner, key, value, **fields):
        rows.append(("ATTR",owner+key,dict(parentId=owner,key=key,value=value,keyVisible=False,
                                           locked=False,**fields)))

    def component(owner, part, x, y, device, symbol, z):
        rows.append(("COMPONENT",owner,dict(x=x,y=y,partId=part,rotation=0,isMirror=False,zIndex=z)))
        attr(owner,"Device",device)
        attr(owner,"Symbol",symbol)

    component("border","frame",0,0,"table","paper",None)
    x,y,u,v = (465,545,720,415) if rail else (475,535,700,425)
    rows.append(("RECT","rect",dict(dotX1=x,dotX2=u,dotY1=y,dotY2=v,rotation=0)))
    for i, (a,b,text) in enumerate(((x+12,y-17,"01   pair"),(35,790,title),(945,790,"原理图审查  /  禁止上电"))):
        rows.append(("TEXT",f"t{i}",dict(x=a,y=b,value=text,rotation=0,align="LEFT_BOTTOM")))
    for z, (owner, ref_name, x) in enumerate((("one","J7",545),("two","J9",640 if rail else 630)), 2):
        if count < z:
            continue
        component(owner,"body",x,470,"device","sym",z)
        attr(owner,"Unique ID","unique-"+owner)
        attr(owner,"Designator",ref_name,x=x-10,y=477 if rail else 453,rotation=0,
             align="LEFT_BOTTOM",valueVisible=True)
        attr(owner,"Name",None,x=x-10,y=453 if rail else 440,rotation=0,align=None,valueVisible=True)
    if count >= 4:
        rows.append(("WIRE","wire",dict(zIndex=4,locked=False)))
        lines = [(525,470,510,470),(510,470,510,485)] if rail else [(565,470,610,470)]
        for i,(x,y,u,v) in enumerate(lines):
            rows.append(("LINE",f"line{i}",dict(lineGroup="wire",startX=x,startY=y,endX=u,endY=v)))
        if rail:
            component("flag","power",510,485,"rail","up",5)
            attr("flag","Global Net Name","A",valueVisible=False)
            attr("flag","Name","A",valueVisible=True)
        else:
            attr("wire","NET","B",x=585,y=470,rotation=0,valueVisible=True)
    return job, files, rows


def _load(scene):
    job, files, rows = scene
    files["sch/Schematic1/P1.esch2"] = _raw(rows)
    return patch("copperpact.stage_proof.files_of",return_value=files)


class StageProofTests(TestCase):
    def test_partial_prefixes_and_renamed_drawing_are_read_only(self):
        for count in (1,2,3,4):
            for rail in (True,False):
                scene = _scene(title="new" if rail else "scope",count=count,rail=rail)
                job, files, _ = scene
                with self.subTest(count=count,rail=rail), _load(scene):
                    original = deepcopy(files)
                    self.assertEqual(infer("owned",job), count)
                    self.assertEqual(prove("owned",job,count),
                                     dict(page="p",ids=dict([("J7","one"),("J9","two")][:count-1])))
                    self.assertEqual(files,original)
                    for index in (None, True, 0, count+1):
                        with self.assertRaises(ValueError):
                            prove("owned",job,index)

    def test_oracle_extra_records_and_absent_components(self):
        for bad in ("extra","missing","oracle","page","replaced","pcb","skipped","reordered"):
            scene = _scene()
            job, files, rows = scene
            if bad == "extra":
                rows.append(("TEXT","extra",dict(value="hand",x=10,y=20,rotation=0,align="LEFT_BOTTOM")))
            elif bad == "missing":
                rows.pop()
            elif bad == "oracle":
                job["oracle"]["J7"]["pins"].reverse()
            elif bad == "page":
                rows.append(("DOCHEAD","new",dict(docType="SCH_PAGE",uuid="new")))
            elif bad == "replaced":
                files["Circuit.eprj3"] = files["Circuit.eprj3"].replace(b'alpha',b'other')
            elif bad == "pcb":
                files["pcb/PCB.epcb2"] += b'\n{"type":"EXTRA"}||{}|'
            elif bad == "skipped":
                rows[:] = [row for row in rows if not row[1].startswith("one")]
            elif bad == "reordered":
                job["parts"] = dict(reversed(list(job["parts"].items())))
            with self.subTest(bad=bad), _load(scene), self.assertRaises(ValueError):
                infer("owned",job)

    def test_changed_primitive_or_embedded_library_is_rejected(self):
        cases = [
            ("rect",dict(dotX2=722)), ("t1",dict(value="other")), ("one",dict(rotation=90)),
            ("one",dict(isMirror=True)), ("one",dict(x=546)), ("oneName",dict(valueVisible=False)),
            ("oneDesignator",dict(locked=True)), ("twoName",dict(x=300)),
            ("twoDesignator",dict(value="J7")), ("oneDevice",dict(value="unknown")),
            ("two",dict(zIndex=2)), ("one",dict(attrs={"Devices":'["foreign"]'})),
            ("pad1",dict(num="2")), ("1",dict(rotation=90)), ("2",dict(x=35)),
            ("Pin Name1",dict(value="2")), ("Pin Number2",dict(value="9")),
            ("body",dict(BBOX=[-11,-5,10,5])), ("wireNET",dict(value="A")),
            ("wireNET",dict(x=600)), ("wireNET",dict(keyVisible=True)),
            ("line0",dict(endY=465)), ("line0",dict(locked=True)),
            ("flag",dict(zIndex=6)), ("flag",dict(attrs={"DeviceName":"foreign"})),
            ("flagName",dict(keyVisible=True)),
            ("flag",dict(y=480)), ("flagName",dict(value="wrong")), ("tap",dict(rotation=270)),
        ]
        for key, update in cases:
            scene = _scene(rail=key.startswith("flag") or key=="tap")
            job, _, rows = scene
            item, = (v for _,k,v in rows if k==key)
            item.update(update)
            with self.subTest(key=key,update=update), _load(scene), self.assertRaises(ValueError):
                prove("owned",job,4)
