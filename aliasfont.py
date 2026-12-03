# -*- coding: utf-8 -*-
# 自定义股票别名用的 12x12 中文备用字库。
#
# aliasfont.bin 格式：
#   2 字节：字符数量（little endian）
#   每条 28 字节：4 字节 Unicode 码点 + 24 字节 12x12 点阵
#   条目按 Unicode 码点排序，支持二分查找。
#
# 文件放在 Flash 中，不常驻 RAM。

import struct

FONT_FILE = "aliasfont.bin"


def _read_record(f, idx):
    f.seek(2 + idx * 28)
    rec = f.read(28)
    if len(rec) != 28:
        return None
    return struct.unpack("<I", rec[:4])[0], rec[4:]


def draw(fb, ch, x, y, color):
    """在 framebuf 上绘制一个备用中文字；找不到时画问号。"""
    try:
        cp = ord(ch)
        f = open(FONT_FILE, "rb")
        try:
            count = struct.unpack("<H", f.read(2))[0]
            lo = 0
            hi = count - 1
            glyph = None
            while lo <= hi:
                mid = (lo + hi) // 2
                rec = _read_record(f, mid)
                if rec is None:
                    break
                code, data = rec
                if code == cp:
                    glyph = data
                    break
                if code < cp:
                    lo = mid + 1
                else:
                    hi = mid - 1
        finally:
            f.close()
        if glyph is None:
            return False

        for row in range(12):
            left = glyph[row * 2]
            right = glyph[row * 2 + 1]
            for col in range(12):
                if col < 8:
                    on = left & (0x80 >> col)
                else:
                    on = right & (0x80 >> (col - 8))
                if on:
                    fb.pixel(x + col, y + row, color)
        return True
    except Exception:
        return False