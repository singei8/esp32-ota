# -*- coding: utf-8 -*-
# SSD1306 128x64 I2C status display, page buffer only (128 bytes).
# SCL=GPIO22, SDA=GPIO21.

import time
import framebuf
from machine import Pin, I2C

W = 128
ADDR = 0x3C
linebuf = bytearray(128)
linefb = framebuf.FrameBuffer(linebuf, 128, 8, framebuf.MONO_VLSB)
i2c = I2C(0, scl=Pin(22), sda=Pin(21), freq=400000)
enabled = False
_last = 0


def _cmd(data):
    i2c.writeto(ADDR, b"\x00" + bytes(data))


def _send_page(n):
    _cmd([0xB0 | n, 0x00, 0x10])
    i2c.writeto(ADDR, b"\x40" + bytes(linebuf))


def init():
    global enabled
    try:
        found = i2c.scan()
        print("OLED I2C", found)
        if ADDR not in found:
            return False
        _cmd([
            0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40,
            0x8D, 0x14, 0x20, 0x00, 0xA1, 0xC8, 0xDA, 0x12,
            0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6,
            0x2E, 0xAF,
        ])
        linebuf[:] = b"\x00" * 128
        for n in range(8):
            _send_page(n)
        enabled = True
        return True
    except Exception as e:
        print("OLED init error:", e)
        enabled = False
        return False


def _line(text, n):
    linefb.fill(0)
    linefb.text(text[:16], 0, 0, 1)
    _send_page(n)


def update(wifi_ok, ip, rssi, heap, uptime, page, quote_ok, temp, hum):
    if not enabled:
        return
    _line("ESP32 STATUS", 0)
    _line(("WIFI OK " + str(rssi)) if wifi_ok else "WIFI OFF", 1)
    _line("IP " + str(ip)[:13], 2)
    _line("HEAP " + str(heap // 1024) + "K", 3)
    _line("UP " + _fmt(uptime), 4)
    _line("PAGE " + str(page)[:11], 5)
    _line("QUOTE " + ("OK" if quote_ok else "ERR"), 6)
    _line("T%.0f H%.0f" % (temp, hum if hum is not None else 0) if temp is not None else "CLOCK --/--", 7)


def _fmt(sec):
    sec = int(sec)
    return "%02d:%02d:%02d" % (sec // 3600, (sec // 60) % 60, sec % 60)


def tick(wifi_ok, ip, rssi, heap, uptime, page, quote_ok, temp, hum):
    global _last
    now = time.ticks_ms()
    if time.ticks_diff(now, _last) < 1000:
        return
    _last = now
    try:
        update(wifi_ok, ip, rssi, heap, uptime, page, quote_ok, temp, hum)
    except Exception as e:
        print("OLED update error:", e)