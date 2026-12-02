# -*- coding: utf-8 -*-
# ILI9163C 1.44 寸 128x128 SPI TFT 驱动
# 复用 st7735.py 里的底层画线/填充/文字函数，只替换初始化命令。
#
# 你照片里的红板：
#   1.44' SPI 128*128 V1.1
#   黑色排针，红色 PCB
# 这种板子常见控制器是 ILI9163C，不是 ST7735S。
#
# 这种红板有些是 128x160 显存配置，所以需要 ystart=32 做行偏移。

import time
from st7735 import ST7735


class ILI9163(ST7735):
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
        time.sleep_ms(500)
        self._cmd(0x11)                 # SLPOUT
        time.sleep_ms(120)

        self._cmd(0x3A, b"\x05")        # COLMOD: 16-bit
        self._cmd(0x26, b"\x02")        # Gamma curve 3
        self._cmd(0xF2, b"\x01")        # Gamma adjustment enable
        self._cmd(0x13)                 # Normal display mode

        self._cmd(0xB6, b"\xFF\x06")    # Display function
        self._cmd(0xB1, b"\x08\x02")    # Frame rate
        self._cmd(0xB4, b"\x07")        # Display inversion control

        self._cmd(0xC0, b"\x0A\x02")    # Power control 1
        self._cmd(0xC1, b"\x02")        # Power control 2
        self._cmd(0xC5, b"\x50\x63")    # VCOM control
        self._cmd(0xC7, b"\x00")        # VCOM offset

        self._cmd(0x36, bytes((self.madctl,)))  # MADCTL
        self._cmd(0x21 if self.invert else 0x20)  # INVON / INVOFF

        # 初始窗口；实际绘制时还会按 xstart/ystart 重新设置
        self._cmd(0x2A, b"\x00\x00\x00\x7F")
        self._cmd(0x2B, b"\x00\x00\x00\x7F")

        self._cmd(0x29)                 # DISPON
        time.sleep_ms(120)
        self.fill(0x0000)