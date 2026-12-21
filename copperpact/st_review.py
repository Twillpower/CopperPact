"""Read-only research on ST rectifier families outside the design allowlist."""
from decimal import Decimal
from hashlib import sha256
import re

from .ldo_index import fetch
from .logic_manual import read_pdf
from .sheet import ensure


def parse(family,pages):
    ensure(re.fullmatch("STPS[A-Z0-9]{3,12}",family) and 3<=len(pages)<=60,"需要 STPS 系列手册")
    pages = [" ".join(p.split()) for p in pages]
    cover = pages[0]
    ensure("www.st.com" in cover and "STMicroelectronics" in cover and
           "Schottky rectifier" in cover,"手册封面厂商或器件类型不符")
    def single(pattern,source):
        hits = [(i+1,m) for i,p in enumerate(source) for m in re.findall(pattern,p)]
        ensure(len(hits)==1,"ST 表格不完整或存在歧义")
        return hits[0]
    _,edition = single(family+r" Datasheet (DS\d+ - Rev \d+) -",pages[:1])
    _,(amps,volts) = single(r"Product status "+family+
                            r" Product summary Symbol Value IF\(AV\) (\d+) A VRRM (\d+) V",pages[:1])
    p,v = single(r"VRRM Repetitive peak reverse voltage (\d+) V",pages[:3])
    _,current = single(r"IF\(AV\) Average forward current(.+?) IFSM ",[pages[p-1]])
    ensure(volts==v and "Absolute ratings" in pages[p-1] and
           re.findall(r"\b(\d+(?:\.\d+)?) A\b",current)==[amps],"ST 额定值表与摘要不符")
    q,vf = single(r"Forward voltage drop Tj = 25 °C IF = "+amps+r" A - (\d+\.\d+) V",pages[:4])
    ensure("Min. Typ. Max. Unit" in pages[q-1] and "Pulse test" in pages[q-1],
           "ST 静态测试表头或脉冲条件不明")
    order,_ = single(r"Order code Marking Package Weight Base qty\. Delivery mode",pages)
    codes = re.findall(r"\b("+family+r"[A-Z0-9]{1,6})\s+\S+\s+(SMA Flat Notch|SMA|SMB|DO-41|SOD123Flat)\s+"
                       r"(?=[\d.]+ (?:m?g)\b)",pages[order-1])
    ensure(codes and len(dict(codes))==len(codes),"缺少唯一匹配的订货号与封装")
    return dict(manufacturer="ST",family=family,edition=edition,amps=int(amps),volts=int(volts),
                vf_mv=float(Decimal(vf)*1000),orders=dict(codes),pages=dict(rating=p,forward=q,orders=order),
                release_allowed=False)


def review(family,folder=None):
    ensure(re.fullmatch("STPS[A-Z0-9]{3,12}",family),"请输入 STPS 系列名")
    file = family.lower()+".pdf"
    url = "https://www.st.com/resource/en/datasheet/"+file
    data = fetch(folder,url,file,5000000)
    return dict(parse(family,read_pdf(data,ordered=False)),url=url,sha256=sha256(data).hexdigest())


def lookup(chat,text):
    ensure(chat.online,"查阅手册需要 --datasheets")
    match = re.fullmatch(r"(?:请)?查阅\s*ST\s+(STPS[A-Z0-9]{3,12})\s*手册[。]?",text.strip().upper())
    ensure(match,"请按「查阅 ST 系列名 手册」输入")
    doc = review(match[1],chat.ti_assets)
    pages = doc["pages"]
    chat.revise()
    chat.view = dict(review=doc)
    chat.history.append(dict(role="user",text=text))
    orders = "、".join(f"{part} {package}" for part,package in doc["orders"].items())
    chat.note(f"只读手册 · ST {doc['family']} · {doc['edition']}\n"
              f"第 {pages['rating']} 页，重复峰值反向电压 {doc['volts']} V，额定平均电流 {doc['amps']} A。"
              f"第 {pages['forward']} 页，25 ℃、{doc['amps']} A 脉冲压降上限 {doc['vf_mv']:g} mV。\n"
              f"第 {pages['orders']} 页，可解析的订货项有 {orders}。尚未验证引脚、热设计或模型。\n"
              f"{doc['url']}\nSHA-256 {doc['sha256']}")
