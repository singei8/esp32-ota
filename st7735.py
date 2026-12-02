# -*- coding: utf-8 -*-
# 极简 ST7735 / ST7735S MicroPython 驱动
# 适配常见的 1.44 寸 128x128 SPI TFT（8 针：VCC GND CS RESET A0 SDA SCK LED）
#
# 说明：
#   A0  = DC（命令/数据选择）
#   SDA = MOSI
#   SCK = SPI 时钟
#   LED = 背光，通常接 3.3V
#
# 这个驱动只实现测试和基础绘图所需的命令，占用内存较小。

import time
import struct
import framebuf


class ST7735:
    def __init__(self, spi, cs, dc, rst, width=128, height=128,
                 xstart=2, ystart=3, madctl=0xC8, invert=False):
        self.spi = spi
        self.cs = cs
        self.dc = dc
        self.rst = rst
        self.width = width
        self.height = height
        self.xstart = xstart
        self.ystart = ystart
        self.madctl = madctl
        self.invert = invert

        # 8x8 字符缓存，用来借用 MicroPython 自带字体
        self.char_buf = bytearray(8 * 8 * 2)
        self.char_fb = framebuf.FrameBuffer(
            self.char_buf, 8, 8, framebuf.RGB565
        )

    @staticmethod
    def rgb(r, g, b):
        """把 RGB888 转成 RGB565。"""
        return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)

    @staticmethod
    def _color_bytes(color):
        return bytes((color >> 8, color & 0xFF))

    @staticmethod
    def _fb_color(color):
        # framebuf 的 RGB565 在 ESP32 上按小端存储，这里交换字节
        return ((color & 0xFF) << 8) | (color >> 8)

    def _cmd(self, cmd, data=None):
        self.cs.value(0)
        self.dc.value(0)
        self.spi.write(bytes((cmd,)))
        if data:
            self.dc.value(1)
            self.spi.write(data)
        self.cs.value(1)

    def _write_pixels(self, data):
        self.cs.value(0)
        self.dc.value(1)
        self.spi.write(data)
        self.cs.value(1)

    def _set_window(self, x0, y0, x1, y1):
        self._cmd(0x2A, struct.pack(">HH",
                                    x0 + self.xstart, x1 + self.xstart))
        self._cmd(0x2B, struct.pack(">HH",
                                    y0 + self.ystart, y1 + self.ystart))
        self._cmd(0x2C)

    def init(self):
        self.cs.value(1)
        if self.rst is not None:
            self.rst.value(1)
            time.sleep_ms(20)
            self.rst.value(0)
            time.sleep_ms(20)
            self.rst.value(1)
            time.sleep_ms(120)

        self._cmd(0x01)                 # SWRESET
        time.sleep_ms(150)
        self._cmd(0x11)                 # SLPOUT
        time.sleep_ms(500)

        self._cmd(0xB1, b"\x01\x2C\x2D")                 # FRMCTR1
        self._cmd(0xB2, b"\x01\x2C\x2D")                 # FRMCTR2
        self._cmd(0xB3, b"\x01\x2C\x2D\x01\x2C\x2D")     # FRMCTR3
        self._cmd(0xB4, b"\x07")                         # INVCTR
        self._cmd(0xC0, b"\xA2\x02\x84")                 # PWCTR1
        self._cmd(0xC1, b"\xC5")                         # PWCTR2
        self._cmd(0xC2, b"\x0A\x00")                     # PWCTR3
        self._cmd(0xC3, b"\x8A\x2A")                     # PWCTR4
        self._cmd(0xC4, b"\x8A\xEE")                     # PWCTR5
        self._cmd(0xC5, b"\x0E")                         # VMCTR1

        self._cmd(0x21 if self.invert else 0x20)         # INVON / INVOFF

        self._cmd(0x36, bytes((self.madctl,)))            # MADCTL
        self._cmd(0x3A, b"\x05")                         # COLMOD: 16bit

        self._cmd(0xE0, bytes((                          # GMCTRP1
            0x0F, 0x1A, 0x0F, 0x18, 0x2F, 0x28, 0x20, 0x22,
            0x1F, 0x1B, 0x23, 0x37, 0x00, 0x07, 0x02, 0x10
        )))
        self._cmd(0xE1, bytes((                          # GMCTRN1
            0x0F, 0x1B, 0x0F, 0x17, 0x33, 0x2C, 0x29, 0x2E,
            0x30, 0x30, 0x39, 0x3F, 0x00, 0x07, 0x03, 0x10
        )))

        self._cmd(0x13)                 # NORON
        time.sleep_ms(10)
        self._cmd(0x29)                 # DISPON
        time.sleep_ms(120)
        self.fill(0x0000)

    def fill(self, color):
        line = self._color_bytes(color) * self.width
        self._set_window(0, 0, self.width - 1, self.height - 1)
        self.cs.value(0)
        self.dc.value(1)
        for _ in range(self.height):
            self.spi.write(line)
        self.cs.value(1)

    def fill_rect(self, x, y, w, h, color):
        if w <= 0 or h <= 0:
            return
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(self.width - 1, x + w - 1)
        y1 = min(self.height - 1, y + h - 1)
        if x0 > x1 or y0 > y1:
            return

        line = self._color_bytes(color) * (x1 - x0 + 1)
        self._set_window(x0, y0, x1, y1)
        self.cs.value(0)
        self.dc.value(1)
        for _ in range(y1 - y0 + 1):
            self.spi.write(line)
        self.cs.value(1)

    def pixel(self, x, y, color):
        if x < 0 or x >= self.width or y < 0 or y >= self.height:
            return
        self._set_window(x, y, x, y)
        self._write_pixels(self._color_bytes(color))

    def hline(self, x, y, w, color):
        self.fill_rect(x, y, w, 1, color)

    def vline(self, x, y, h, color):
        self.fill_rect(x, y, 1, h, color)

    def rect(self, x, y, w, h, color):
        if w <= 0 or h <= 0:
            return
        self.hline(x, y, w, color)
        self.hline(x, y + h - 1, w, color)
        self.vline(x, y, h, color)
        self.vline(x + w - 1, y, h, color)

    def show_buffer(self, x, y, w, h, buf):
        """把一块 RGB565 缓冲区一次性发送到屏幕。"""
        if w <= 0 or h <= 0:
            return
        self._set_window(x, y, x + w - 1, y + h - 1)
        self._write_pixels(buf)
    def show_buffer_rect(self, buf, stride, x, y, w, h):
        """从整块 RGB565 缓冲区中发送一个矩形，避免每帧分配大临时缓冲区。"""
        if w <= 0 or h <= 0:
            return
        self._set_window(x, y, x + w - 1, y + h - 1)
        self.cs.value(0)
        self.dc.value(1)
        view = memoryview(buf)
        for row in range(h):
            start = ((y + row) * stride + x) * 2
            self.spi.write(view[start:start + w * 2])
        self.cs.value(1)
    def char(self, x, y, ch, fg, bg):
        if x >= self.width or y >= self.height:
            return
        if x + 8 <= 0 or y + 8 <= 0:
            return

        self.char_fb.fill(self._fb_color(bg))
        self.char_fb.text(ch, 0, 0, self._fb_color(fg))

        visible_w = min(8, self.width - x)
        visible_h = min(8, self.height - y)
        if visible_w <= 0 or visible_h <= 0:
            return

        self._set_window(x, y, x + visible_w - 1, y + visible_h - 1)
        self.cs.value(0)
        self.dc.value(1)
        for row in range(visible_h):
            start = row * 16
            self.spi.write(self.char_buf[start:start + visible_w * 2])
        self.cs.value(1)

    def text(self, x, y, s, fg, bg):
        for i, ch in enumerate(s):
            cx = x + i * 8
            if cx >= self.width:
                break
            self.char(cx, y, ch, fg, bg)