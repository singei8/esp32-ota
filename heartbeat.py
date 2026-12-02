# -*- coding: utf-8 -*-
# 板载 LED 心跳模块
#
# 作用：
#   程序运行期间，让开发板板载 LED 以 1Hz 闪烁。
#   亮 0.5 秒、灭 0.5 秒，一个完整周期是 1 秒。
#
# 原理：
#   使用 ESP32 的 hardware Timer 定时器，每 500ms 触发一次回调，
#   在回调里翻转 LED 电平。
#   因为使用定时器而不是主循环里的 time.sleep()，
#   所以即使主程序正在等待网络、刷新屏幕或执行长任务，
#   LED 仍然能继续闪烁，能比较可靠地表示程序还活着。
#
# 接线：
#   大多数经典 ESP32 DevKit 板载 LED 接在 GPIO2。
#   如果你的板子 LED 在别的 GPIO，修改 LED_PIN。
#
# 注意：
#   有些板子的 LED 是低电平点亮，需要把 LED_ACTIVE_LOW 改成 True。
#   如果是 WS2812 彩色灯，不是普通 GPIO LED，这个模块不适用。
#
# 使用：
#   在程序开头写：
#       import heartbeat
#   导入时会自动启动心跳，不需要再调用 start()。

from machine import Pin, Timer

# 板载 LED 的 GPIO。经典 ESP32 DevKit 通常是 2。
LED_PIN = 2

# False = 高电平点亮；True = 低电平点亮。
LED_ACTIVE_LOW = False

# 半周期。500ms 翻转一次，所以完整闪烁周期是 1 秒。
HALF_PERIOD_MS = 500

_led = None
_timer = None
_state = False


def _tick(timer):
    """定时器回调：翻转 LED 电平。

    参数 timer 是 MicroPython 传入的 Timer 对象，这里不需要使用。
    使用全局 _state 记录当前亮灭状态。
    """
    global _state
    _state = not _state

    if LED_ACTIVE_LOW:
        # 低电平点亮：state=True 时输出 0
        _led.value(0 if _state else 1)
    else:
        # 高电平点亮：state=True 时输出 1
        _led.value(1 if _state else 0)


def start():
    """启动 1Hz 心跳。

    重复调用不会重复创建定时器，避免多个定时器同时翻转 LED。
    """
    global _led, _timer
    if _timer is not None:
        return

    _led = Pin(LED_PIN, Pin.OUT)
    _timer = Timer(1)
    _timer.init(
        period=HALF_PERIOD_MS,
        mode=Timer.PERIODIC,
        callback=_tick
    )
    print("Heartbeat started on GPIO", LED_PIN)


def stop():
    """停止心跳，并把 LED 熄灭。调试时可以手动调用。"""
    global _timer
    if _timer is not None:
        _timer.deinit()
        _timer = None
    if _led is not None:
        _led.value(1 if LED_ACTIVE_LOW else 0)


# 导入模块时自动启动，主程序只需要 import heartbeat。
try:
    start()
except Exception as e:
    print("Heartbeat error:", e)