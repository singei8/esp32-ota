# -*- coding: utf-8 -*-
# 网络状态页
#
# 只显示当前网络状态。
# 按压一次会让 ESP32 重启进入 ESP32-Setup 网页配网模式。
# 配网由 wifisetup.py 负责，本页不加载网页服务。

import time
import machine
import wifi_store


def _draw(ctx, state):
    fb = ctx["fb"]
    wlan = ctx["wlan"]
    W = ctx["W"]
    H = ctx["H"]

    fb.fill_rect(2, 20, W - 4, H - 22, ctx["BG"])
    fb.text("WIFI STATUS", 4, 22, ctx["NEON"])

    connected = wlan.isconnected()
    if connected:
        fb.text("STATE: CONNECTED", 4, 40, ctx["GREEN"])
    else:
        fb.text("STATE: OFFLINE", 4, 40, ctx["RED"])

    try:
        essid = wlan.config("essid")
        if isinstance(essid, bytes):
            essid = essid.decode()
        item = wifi_store.get(state["store"], essid)
        alias = item.get("alias", "WIFI") if item else "WIFI"
        fb.text("SSID: " + alias, 4, 56, ctx["TEXT"])
    except Exception:
        fb.text("SSID: --", 4, 56, ctx["TEXT"])

    try:
        ip = wlan.ifconfig()[0]
    except Exception:
        ip = "--"
    fb.text("IP: " + ip, 4, 72, ctx["TEXT"])

    fb.text("PRESS TO SETUP", 4, 96, ctx["NEON"])
    fb.text("192.168.4.1", 4, 110, ctx["DIM"])
    ctx["tft"].show_buffer(0, 0, W, H, ctx["frame_buf"])


def open_page(ctx):
    state = {
        "store": wifi_store.load(),
        "last_draw": 0,
    }
    _draw(ctx, state)
    return state


def draw(ctx, state):
    _draw(ctx, state)


def is_busy(state):
    return False


def on_rotate(ctx, state, steps):
    return


def on_press(ctx, state):
    """写 setup.flag，重启进入 ESP32-Setup 网页配网。"""
    print("WIFI setup requested")
    try:
        with open("setup.flag", "w") as f:
            f.write("1")
    except Exception as e:
        print("SETUP flag error:", e)
    time.sleep_ms(200)
    machine.reset()


def update(ctx, state):
    now = time.ticks_ms()
    if time.ticks_diff(now, state["last_draw"]) > 1000:
        state["last_draw"] = now
        _draw(ctx, state)