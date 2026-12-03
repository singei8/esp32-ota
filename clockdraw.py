# -*- coding: utf-8 -*-
# 时钟页绘制模块：只负责画时间、地区、天气。
# 与网络请求、页面控制分离，修改绘制不会影响配网/股票模块。

import time
from clockfont import FONTS

DISTRICTS = (
    ("良庆区", 22.756, 108.323),
    ("青秀区", 22.785, 108.383),
    ("兴宁区", 22.858, 108.366),
    ("江南区", 22.781, 108.273),
    ("西乡塘区", 22.839, 108.313),
    ("邕宁区", 22.758, 108.487),
    ("武鸣区", 23.158, 108.274),
)
TZ_OFFSET = 8 * 3600
RTC_IS_LOCAL = False

def draw_cn(ctx, ch, x, y, color):
    data = ch.encode("utf-8")
    if len(data) != 3:
        return
    glyph = FONTS.get((data[0] << 16) | (data[1] << 8) | data[2])
    if glyph is None:
        return
    fb = ctx["fb"]
    for row in range(16):
        left = glyph[row * 2]
        right = glyph[row * 2 + 1]
        for col in range(16):
            if col < 8:
                on = left & (0x80 >> col)
            else:
                on = right & (0x80 >> (col - 8))
            if on:
                fb.pixel(x + col, y + row, color)

def local_now():
    try:
        lt = time.localtime()
        if lt[0] < 2024:
            return None
        return lt
    except Exception:
        return None

def draw_selection(ctx, state):
    fb = ctx["fb"]
    W = ctx["W"]
    H = ctx["H"]
    fb.fill_rect(2, 20, W - 4, H - 22, ctx["BG"])
    for i, ch in enumerate("选择地区"):
        draw_cn(ctx, ch, 32 + i * 16, 24, ctx["NEON"])
    visible = 4
    idx = state["sel_index"]
    offset = state["offset"]
    if idx < offset:
        offset = idx
    if idx >= offset + visible:
        offset = idx - visible + 1
    state["offset"] = offset
    for row in range(visible):
        i = offset + row
        if i >= len(DISTRICTS):
            break
        y = 46 + row * 20
        name = DISTRICTS[i][0]
        if i == idx:
            fb.fill_rect(2, y - 2, W - 4, 19, ctx["NEON_DIM"])
            color = ctx["WHITE"]
        else:
            color = ctx["TEXT"]
        for j, ch in enumerate(name):
            draw_cn(ctx, ch, 24 + j * 16, y, color)
    ctx["tft"].show_buffer(0, 0, W, H, ctx["frame_buf"])

def draw_clock(ctx, state):
    fb = ctx["fb"]
    W = ctx["W"]
    H = ctx["H"]
    fb.fill_rect(2, 20, W - 4, H - 22, ctx["BG"])
    lt = local_now()
    if lt is None:
        hh = mm = ss = 0
        time_s = "--:--"
        sec_s = "--"
    else:
        hh, mm, ss = lt[3], lt[4], lt[5]
        time_s = "%02d:%02d" % (hh, mm)
        sec_s = "%02d" % ss
    ctx["draw_scaled"](time_s, 4, 24, ctx["NEON"], 3)
    draw_cn(ctx, "秒", 72, 52, ctx["DIM"])
    ctx["draw_scaled"](sec_s, 92, 52, ctx["TEXT"], 2)
    draw_cn(ctx, "南", 4, 70, ctx["TEXT"])
    draw_cn(ctx, "宁", 20, 70, ctx["TEXT"])
    name = DISTRICTS[state["district"]][0]
    x = 38
    for ch in name:
        draw_cn(ctx, ch, x, 70, ctx["TEXT"])
        x += 16
    draw_cn(ctx, "温", 4, 88, ctx["DIM"])
    draw_cn(ctx, "度", 20, 88, ctx["DIM"])
    if state["temp"] is None:
        temp_s = "--"
    else:
        temp_s = "%.1fC" % state["temp"]
    fb.text(temp_s, 40, 90, ctx["TEXT"])
    draw_cn(ctx, "湿", 4, 104, ctx["DIM"])
    draw_cn(ctx, "度", 20, 104, ctx["DIM"])
    if state["hum"] is None:
        hum_s = "--"
    else:
        hum_s = "%d%%" % int(state["hum"])
    fb.text(hum_s, 40, 106, ctx["TEXT"])
    fb.text("AQI", 70, 106, ctx["DIM"])
    if state["aqi"] is None:
        aqi_s = "--"
        aqi_color = ctx["TEXT"]
    else:
        aqi_s = str(int(state["aqi"]))
        if state["aqi"] <= 50:
            aqi_color = ctx["GREEN"]
        elif state["aqi"] <= 100:
            aqi_color = ctx["FLAT"]
        else:
            aqi_color = ctx["RED"]
    fb.text(aqi_s, 96, 106, aqi_color)
    ctx["tft"].show_buffer(0, 0, W, H, ctx["frame_buf"])
