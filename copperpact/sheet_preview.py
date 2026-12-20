"""Validate the editor's non-interlaced PNG before publishing a drawing report."""
from base64 import b64decode
from hashlib import sha256
from struct import unpack
import zlib

from .library import EdaError, require


_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_LIMIT = 32_000_000


def _validate(data):
    require(len(data) <= _LIMIT and data.startswith(_SIGNATURE), "PNG 文件头或大小异常")
    pos = len(_SIGNATURE)
    payload = bytearray()
    seen = set()
    previous = None
    while pos < len(data):
        require(len(data)-pos >= 12, "PNG 数据块中断")
        size, kind = unpack(">I4s", data[pos:pos+8])
        end = pos+8+size
        require(end+4 <= len(data), "PNG 数据块截断")
        require(zlib.crc32(data[pos+4:end]) == int.from_bytes(data[end:end+4], "big"),
                "PNG 数据块校验失败")
        block = data[pos+8:end]
        pos = end+4
        if not seen:
            require(kind == b"IHDR" and size == 13, "PNG 缺少图像头")
            w,h,depth,color,compression,filtering,interlace = unpack(">IIBBBBB", block)
            depths = {0:(1,2,4,8,16), 2:(8,16), 3:(1,2,4,8), 4:(8,16), 6:(8,16)}
            require(w and h and depth in depths.get(color,()) and not (compression or filtering or interlace),
                    "PNG 尺寸或编码不支持")
            channels = {0:1, 2:3, 3:1, 4:2, 6:4}[color]
            stride = 1 + (w*depth*channels+7)//8
            require(stride*h <= _LIMIT, "PNG 解码尺寸过大")
        elif kind == b"PLTE":
            require(kind not in seen and b"IDAT" not in seen and 0 < size <= 768 and size%3 == 0
                    and color not in (0,4), "PNG 调色板异常")
        elif kind == b"IDAT":
            require(previous == kind or kind not in seen, "PNG 图像数据不连续")
            payload.extend(block)
        elif kind == b"IEND":
            require(not size and pos == len(data) and payload and (color != 3 or b"PLTE" in seen),
                    "PNG 缺图像或结束块异常")
            decoder = zlib.decompressobj()
            rows = decoder.decompress(payload, stride*h+1)
            require(decoder.eof and not decoder.unused_data and len(rows) == stride*h
                    and all(x <= 4 for x in rows[::stride]), "PNG 扫描行损坏或不完整")
            return
        else:
            require(kind.isalpha() and kind[:1].islower(), "PNG 关键块异常")
        previous = kind
        seen.add(kind)
    raise EdaError("PNG 缺少结束块")


def save_preview(folder, encoded):
    try:
        require(type(encoded) is str and len(encoded) <= 4*((_LIMIT+2)//3), "预览缺失或过大")
        data = b64decode(encoded, validate=True)
        _validate(data)
        with (folder/"sheet.png").open("xb") as target:
            require(target.write(data) == len(data), "PNG 写入不完整")
    except (OSError, ValueError, zlib.error) as error:
        raise EdaError(f"预览导出失败 · {error}") from error
    return sha256(data).hexdigest()


def read_preview(folder):
    path = folder/"sheet.png"
    require(path.is_file() and path.resolve() == path and path.stat().st_nlink == 1,
            "缺少独立的原理图预览")
    with path.open("rb") as source:
        data = source.read(_LIMIT+1)
    try:
        _validate(data)
    except zlib.error as error:
        raise EdaError("PNG 压缩数据损坏") from error
    return data


def saved_preview(folder):
    return sha256(read_preview(folder)).hexdigest()
