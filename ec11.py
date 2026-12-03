# -*- coding: utf-8 -*-
# EC11 旋转编码器驱动
#
# 接线（模块丝印 B C A SW GND VCC）：
#   VCC -> 3.3V
#   GND -> GND
#   C   -> GND       编码器公共端
#   A   -> GPIO32
#   B   -> GPIO33
#   SW  -> GPIO25    按压开关，按下为低电平
#
# 说明：
#   - 模块自带上拉电阻时也能用，代码里仍然开启内部上拉，抗干扰更好
#   - 只支持 3.3V，不要把 VCC 接到 5V
#   - 默认 4 个正交跳变算一格；如果转一格跳两格，把 DETENT_TRANSITIONS 改成 2
#
# 使用：
#   enc = EC11()
#   while True:
#       enc.scan()
#       step = enc.get_delta()
#       if step:
#           print("rotate", step)
#       if enc.get_pressed():
#           print("pressed")
#       time.sleep_ms(5)

from machine import Pin
import time


class EC11:
    # 实测这块 EC11 一个机械定位对应 2 个正交状态跳变。
    # 之前设成 4 时需要转两格才动，所以改成 2。
    DETENT_TRANSITIONS = 2
    PRESS_LOCKOUT_MS = 350

    def __init__(self, pin_a=32, pin_b=33, pin_sw=25, reverse=False):
        """初始化 A/B 相和按压开关。

        reverse=True 时旋转方向反转，适合接线方向相反的情况。
        """
        self.pin_a = Pin(pin_a, Pin.IN, Pin.PULL_UP)
        self.pin_b = Pin(pin_b, Pin.IN, Pin.PULL_UP)
        self.pin_sw = Pin(pin_sw, Pin.IN, Pin.PULL_UP)

        # 用两位表示 A/B 状态：A<<1 | B
        self._last_state = self._read_state()
        self._quad = 0          # 当前累计的正交跳变数
        self._steps = 0         # 已完成的格数
        self._direction = -1 if reverse else 1

        # 按键消抖
        self._sw_stable = 1
        self._sw_last = 1
        self._sw_change = time.ticks_ms()
        self._pressed = False
        self._last_press_ms = 0
        self._press_start = 0
        self._long_sent = False
        self._long_pressed = False

    def _read_state(self):
        """读取 A/B 两相的当前电平。"""
        return (self.pin_a.value() << 1) | self.pin_b.value()

    def scan(self):
        """扫描一次编码器和按键；主循环里每 5ms 左右调用一次。"""
        state = self._read_state()
        prev = self._last_state

        if state != prev:
            # 正常的正交序列：
            # 正转：3 -> 1 -> 0 -> 2 -> 3
            # 反转：3 -> 2 -> 0 -> 1 -> 3
            if (prev, state) in ((3, 1), (1, 0), (0, 2), (2, 3)):
                self._quad += 1 * self._direction
            elif (prev, state) in ((3, 2), (2, 0), (0, 1), (1, 3)):
                self._quad -= 1 * self._direction
            # 其他跳变视为机械抖动，不计数

            self._last_state = state

            # 累计满一个机械定位后，输出一格
            if self._quad >= self.DETENT_TRANSITIONS:
                self._steps += 1
                self._quad = 0
            elif self._quad <= -self.DETENT_TRANSITIONS:
                self._steps -= 1
                self._quad = 0

        # 按键 30ms 消抖
        raw = self.pin_sw.value()
        if raw != self._sw_stable:
            self._sw_change = time.ticks_ms()
            self._sw_stable = raw
        elif time.ticks_diff(time.ticks_ms(), self._sw_change) >= 30:
            # 从高变低表示按下，只在按下的瞬间产生一次事件
            now = time.ticks_ms()
            if self._sw_stable == 0 and self._sw_last == 1:
                # 350ms 内不允许第二次短按，滤掉按键释放抖动。
                if time.ticks_diff(now, self._last_press_ms) >= self.PRESS_LOCKOUT_MS:
                    self._pressed = True
                    self._last_press_ms = now
                    self._press_start = now
                    self._long_sent = False
            elif (self._sw_stable == 0 and self._sw_last == 0
                  and not self._long_sent):
                if time.ticks_diff(now, self._press_start) >= 700:
                    self._long_pressed = True
                    self._long_sent = True
            self._sw_last = self._sw_stable

    def get_delta(self):
        """取出并清空累计的旋转格数。

        返回正数表示一个方向，负数表示另一个方向。
        """
        value = self._steps
        self._steps = 0
        return value

    def get_pressed(self):
        """取出并清空按压事件。"""
        value = self._pressed
        self._pressed = False
        return value