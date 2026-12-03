# -*- coding: utf-8 -*-
# 时钟页控制器：页面状态、编码器操作、网络任务调度。
# 依赖 clockdraw.py 和 clocknet.py。

import time
import clockdraw
import clocknet
from clockdraw import DISTRICTS
CFG_FILE = "clock_cfg.txt"
REFRESH_MS = 30 * 60 * 1000

def open_page(ctx):
    saved = 0
    try:
        with open(CFG_FILE, "r") as f:
            saved = int(f.read().strip())
        if saved < 0 or saved >= len(DISTRICTS):
            saved = 0
    except Exception:
        saved = 0
    state = {
        "district": saved,
        "selecting": False,
        "sel_index": 0,
        "offset": 0,
        "temp": None,
        "hum": None,
        "aqi": None,
        "pm25": None,
        "pm10": None,
        "last_update": 0,
        "weather_retry_at": 0,
        "last_sec": -1,
        "last_sync": 0,
        "synced": False,
        "task": None,
        "task_kind": None,
        "dirty": True,
    }
    clockdraw.draw_clock(ctx, state)
    clocknet._start_weather(ctx, state)
    return state

def draw(ctx, state):
    if state["selecting"]:
        clockdraw.draw_selection(ctx, state)
    else:
        clockdraw.draw_clock(ctx, state)

def is_selecting(state):
    return state["selecting"]

def on_rotate(ctx, state, steps):
    if not state["selecting"]:
        return
    state["sel_index"] = (state["sel_index"] + steps) % len(DISTRICTS)
    state["dirty"] = True
    clockdraw.draw_selection(ctx, state)

def on_press(ctx, state):
    if state["selecting"]:
        state["district"] = state["sel_index"]
        state["selecting"] = False
        try:
            with open(CFG_FILE, "w") as f:
                f.write(str(state["district"]))
        except Exception as e:
            print("CLOCK CFG save error:", e)
        state["last_update"] = 0
        state["dirty"] = True
        clockdraw.draw_clock(ctx, state)
        print("CLOCK DISTRICT", DISTRICTS[state["district"]][0])
    else:
        state["selecting"] = True
        state["sel_index"] = state["district"]
        state["dirty"] = True
        clockdraw.draw_selection(ctx, state)
        print("CLOCK SELECT MODE")

def update(ctx, state):
    now = time.ticks_ms()
    if state["selecting"]:
        return
    if state.get("task") is None:
        need_sync = (not state["synced"]
                     or time.ticks_diff(now, state["last_sync"]) > REFRESH_MS)
        if need_sync and (state["last_sync"] == 0
                          or time.ticks_diff(now, state["last_sync"]) > 60000):
            if clocknet.sync_time(state):
                state["last_sync"] = now
            else:
                state["last_sync"] = now
        if (state["last_update"] == 0
                or time.ticks_diff(now, state["last_update"]) > REFRESH_MS):
            clocknet._start_weather(ctx, state)
        elif (state["temp"] is None or state["hum"] is None) and                 time.ticks_diff(now, state["weather_retry_at"]) > 60000:
            state["weather_retry_at"] = now
            clocknet._start_weather(ctx, state)
    clocknet._run_task(ctx, state)
    lt = clockdraw.local_now()
    sec = -1 if lt is None else lt[5]
    if state["dirty"] or sec != state["last_sec"]:
        clockdraw.draw_clock(ctx, state)
        state["last_sec"] = sec
        state["dirty"] = False

def close(state):
    task = state.get("task")
    if task is not None:
        task.close()
