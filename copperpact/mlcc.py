"""Samsung MLCC public characteristic data and a charge-conserving bias model."""
from bisect import bisect_left
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request

from .sheet import ensure


def address(mpn):
    ensure(isinstance(mpn,str) and re.fullmatch(r"CL[0-9]{2}A[0-9]{3}[KM][A-Z0-9]{6}",mpn),
           "仅支持可核对的三星 X5R 料号")
    return "https://product.samsungsem.com/mlcc/"+mpn[:-1]+".do"


def points(data):
    # The public tables may be out of order. Keep pairs intact and reject duplicate X.
    p = sorted((float(r["x"]),float(r["y"])) for r in data)
    ensure(3<=len(p)<=2000 and all(math.isfinite(x) and math.isfinite(y) for x,y in p)
           and all(u[0]<v[0] for u,v in zip(p,p[1:])),"厂商曲线坐标无效")
    return p


def interp(p,x):
    ensure(p[0][0]<=x<=p[-1][0],"工作点超出特性曲线")
    i = max(1,bisect_left(p,(x,)))
    (x0,y0),(x1,y1) = p[i-1:i+1]
    return y0+(y1-y0)*(x-x0)/(x1-x0)


def parse(raw,mpn,nf):
    url = address(mpn)
    ensure(type(nf) is int and nf*1000==int(mpn[5:7])*10**int(mpn[7]),"料号与标称容量不符")
    ensure(0<len(raw)<=2000000,"器件页大小异常")
    s = raw.decode("utf8")
    caps = re.findall(r"<td>([\d.]+)uF</td>",s)
    ratings = re.findall(r"<td>([\d.]+)Vdc</td>",s)
    ensure(mpn in s and len(caps)==len(ratings)==1 and float(caps[0])*1000==nf,
           "三星资料缺少对应包装、容量或电压")
    rated = float(ratings[0])
    ensure(math.isfinite(rated) and 0<rated<=100,"额定电压异常")
    marker = "var datasheetData = "
    ensure(s.count(marker)==1,"未找到唯一的三星特性数据")
    charts,_ = json.JSONDecoder().raw_decode(s.split(marker)[1])
    def graph(name):
        g, = [v for v in charts if v["graphType"]==name]
        part, = g["selectPartsList"]
        ensure(part["partsName"]==mpn[:-1] and part["degC"]==25 and part["vdc"]==0
               and part["graphType"]==name,"料号或测量条件不符")
        return part
    bias = graph("DCBias")
    curve, = bias["chartList"]
    ensure(curve["asixYOption"]=="DeltaC" and bias["dsDcFre"] in (120,1000)
           and bias["dsDcSign"] in (0.5,1),"直流偏压坐标或测试条件不明")
    dc = points(curve["data"])
    ensure(dc[0]==(0,0) and dc[-1][0]==rated and all(-100<y<50 for _,y in dc),
           "直流偏压曲线端点或容量异常")
    resistance, = [d for d in graph("|Z|_R")["chartList"] if d.get("graphSubType")=="R"]
    esr = interp(points(resistance["data"]),1.0)
    ensure(0<esr<1,"1 MHz 典型串联电阻异常")
    return dict(mpn=mpn,nf=nf,rated_v=rated,url=url,sha256=sha256(raw).hexdigest(),
                hz=bias["dsDcFre"],signal_v=bias["dsDcSign"],esr_ohm=esr,
                dc=[[x,y] for x,y in dc])


def download(mpn):
    url = address(mpn)
    request = urllib.request.Request(url,headers={"User-Agent":"CopperPact/1.0"})
    try:
        with urllib.request.urlopen(request,timeout=12) as stream:
            ensure(stream.geturl()==url,"器件页发生重定向")
            return stream.read(2000001)
    except (urllib.error.URLError,TimeoutError) as exc:
        reason = getattr(exc,"reason",exc)
        if sys.platform!="win32" or not isinstance(reason,(ssl.SSLEOFError,TimeoutError)):
            raise
    # Use the OS TLS stack once on a dropped connection, never bypass a
    # certificate failure or inherit curl config, redirects or PATH overrides.
    exe = Path(os.environ["SystemRoot"])/"System32"/"curl.exe"
    ensure(exe.is_absolute() and exe.is_file(),"找不到系统 curl，请检查网络后重试")
    try:
        result = subprocess.run([str(exe),"-q","--silent","--fail","--max-time","25",
                                 "--max-filesize","2000000","--proto","=https",
                                 "--write-out","%{http_code}",url],stdin=subprocess.DEVNULL,
                                capture_output=True,timeout=30)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("厂商资料读取超时") from exc
    ensure(result.returncode==0 and result.stdout.endswith(b"200"),"厂商资料请求失败")
    return result.stdout[:-3]


def consult(folder,item,*,fetch=False):
    mpn = item["mpn"]
    address(mpn)
    path = Path(folder).resolve()/(mpn[:-1]+".html")
    ensure(path.resolve()==path,"资料路径异常")
    if not path.exists() and fetch:
        raw = download(mpn)
        parse(raw,mpn,item["nf"])
        with path.open("xb") as out:
            out.write(raw)
    ensure(path.is_file() and path.stat().st_size<=2000000,"缺少厂商特性页 "+mpn)
    return parse(path.read_bytes(),mpn,item["nf"])


def charge(info,voltage):
    """Integrate incremental C/Cnom, in volts. No extrapolation beyond the rated point."""
    dc = [tuple(p) for p in info["dc"]]
    pairs = [(x,y) for x,y in dc if x<voltage]+[(voltage,interp(dc,voltage))]
    return math.fsum((b-a)*(1+(u+v)/200) for (a,u),(b,v) in zip(pairs,pairs[1:]))


def branch(tag,node,info,target):
    # Q=Cnom * V(q). An offset source adds V(Q)-V(q) to the ideal capacitor.
    # Keep knots close to the regulated voltage to model the small-signal slope.
    ensure(0<target*1.15<info["rated_v"],"偏压模型无过冲余量")
    levels = [0.0]+[target*i/8 for i in range(1,8)]+[target*k for k in (.94,1,1.06,1.15)
              if target*k<info["rated_v"]]+[info["rated_v"]]
    data = [(charge(info,v),v) for v in levels]
    ensure(all(a[0]<b[0] for a,b in zip(data,data[1:])),"无效电荷曲线")
    table = "\r\n+ ".join(f"({q:.10g},{v-q:.10g})" for q,v in data)
    return (f"Edb{tag} {node} q{tag} TABLE {{V(q{tag})}} = {table}\r\n"
            f"C{tag} q{tag} 0 {info['nf']}n")
