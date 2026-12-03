# -*- coding: utf-8 -*-
# 时钟页面
#
# 功能：
#   - 时、分、秒
#   - 南宁市各区的温度、湿度、AQI
#   - 旋转选择区，按压进入/确认地区
#   - 每 30 分钟刷新天气并重新对时
#
# 只在页面切到时钟页时由 app.py 按需 import，节省启动内存。

import time
import json
import gc
import machine
import socket

try:
    import ntptime
except ImportError:
    ntptime = None

from clockfont import FONTS

# 南宁市各区坐标（用于 Open-Meteo）
DISTRICTS = (
    ("良庆区", 22.756, 108.323),
    ("青秀区", 22.785, 108.383),
    ("兴宁区", 22.858, 108.366),
    ("江南区", 22.781, 108.273),
    ("西乡塘区", 22.839, 108.313),
    ("邕宁区", 22.758, 108.487),
    ("武鸣区", 23.158, 108.274),
)

REFRESH_MS = 30 * 60 * 1000
TZ_OFFSET = 8 * 3600
CFG_FILE = "clock_cfg.txt"
RTC_IS_LOCAL = False


def draw_cn(ctx, ch, x, y, color):
    """绘制一个 16x16 中文字。"""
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
    """返回本地时间；RTC 始终保存 UTC+8 本地时间。"""
    try:
        lt = time.localtime()
        if lt[0] < 2024:
            return None
        return lt
    except Exception:
        return None




class HttpTask:
    """非阻塞 HTTP GET，每次 step 只读一小块，避免卡住主循环。"""
    def __init__(self, host, path):
        self.host = host
        self.path = path
        self.sock = None
        self.buf = b""
        self.body = None
        self.done = False
        self.error = None
        self.started = 0

    def _connect(self):
        infos = socket.getaddrinfo(self.host, 80)
        addr = infos[0][-1]
        for info in infos:
            if info[0] == socket.AF_INET:
                addr = info[-1]
                break
        s = socket.socket()
        s.settimeout(2)
        s.connect(addr)
        req = ("GET " + self.path + " HTTP/1.0\r\n"
               + "Host: " + self.host + "\r\n"
               + "User-Agent: ESP32\r\n"
               + "Connection: close\r\n\r\n")
        s.send(req.encode())
        s.setblocking(False)
        self.sock = s
        self.started = time.ticks_ms()

    def step(self):
        if self.done:
            return True
        try:
            if self.sock is None:
                self._connect()
            try:
                chunk = self.sock.recv(256)
            except OSError:
                # 非阻塞 recv 的 EAGAIN 不是断开，等下一轮再读。
                if time.ticks_diff(time.ticks_ms(), self.started) > 15000:
                    self.error = "http timeout"
                    self.done = True
                    self.close()
                    return True
                return False
            if chunk:
                self.buf += chunk
            else:
                # 服务器关闭；如果没有 Content-Length，按已收内容结束
                head, sep, body = self.buf.partition(b"\r\n\r\n")
                if sep:
                    self.body = body
                    self.done = True
                else:
                    self.error = "bad http response"
                    self.done = True
                self.close()
                return True

            head, sep, body = self.buf.partition(b"\r\n\r\n")
            if not sep:
                return False
            length = None
            for line in head.split(b"\r\n"):
                if line.lower().startswith(b"content-length:"):
                    try:
                        length = int(line.split(b":", 1)[1].strip())
                    except Exception:
                        length = None
                    break
            if length is not None and len(body) >= length:
                self.body = body[:length]
                self.done = True
                self.close()
                return True
            return False
        except Exception as e:
            self.error = str(e)
            self.done = True
            self.close()
            return True

    def close(self):
        try:
            if self.sock is not None:
                self.sock.close()
        except Exception:
            pass
        self.sock = None


def _start_weather(ctx, state):
    name, lat, lon = DISTRICTS[state["district"]]
    path = ("/v1/forecast?latitude=" + str(lat)
            + "&longitude=" + str(lon)
            + "&current=temperature_2m,relative_humidity_2m"
            + "&timezone=Asia%2FShanghai")
    state["task"] = HttpTask("api.open-meteo.com", path)
    state["task_kind"] = "weather"


def _start_air(ctx, state):
    name, lat, lon = DISTRICTS[state["district"]]
    path = ("/v1/air-quality?latitude=" + str(lat)
            + "&longitude=" + str(lon)
            + "&current=pm2_5,pm10&timezone=Asia%2FShanghai")
    state["task"] = HttpTask("air-quality-api.open-meteo.com", path)
    state["task_kind"] = "air"


def _start_weather_fallback(ctx, state):
    state["task"] = HttpTask("wttr.in", "/Nanning?format=%t,%h")
    state["task_kind"] = "fallback"


def _finish_weather(ctx, state, body):
    try:
        data = json.loads(body.decode())
        cur = data["current"]
        state["temp"] = cur.get("temperature_2m")
        state["hum"] = cur.get("relative_humidity_2m")
        if not state["synced"]:
            set_rtc_local(state, cur.get("time"))
        print("CLOCK WEATHER OK")
        state["dirty"] = True
        return True
    except Exception as e:
        print("CLOCK WEATHER error:", e)
        return False


def _finish_air(ctx, state, body):
    try:
        data = json.loads(body.decode())
        cur = data["current"]
        pm25 = cur.get("pm2_5")
        pm10 = cur.get("pm10")
        state["pm25"] = pm25
        state["pm10"] = pm10
        state["aqi"] = china_aqi(pm25, pm10)
        print("CLOCK AIR OK", pm25, pm10, state["aqi"])
        state["dirty"] = True
        return True
    except Exception as e:
        print("CLOCK AIR error:", e)
        return False


def _finish_fallback(ctx, state, body):
    try:
        parts = body.decode().strip().split(",")
        t = parts[0].replace("\u00b0C", "").replace("C", "").strip()
        h = parts[1].replace("%", "").strip()
        state["temp"] = float(t)
        state["hum"] = float(h)
        print("CLOCK WEATHER FALLBACK", state["temp"], state["hum"])
        state["dirty"] = True
        return True
    except Exception as e:
        print("CLOCK WEATHER fallback error:", e)
        return False


def _run_task(ctx, state):
    task = state.get("task")
    if task is None:
        return
    if not task.step():
        return

    kind = state.get("task_kind")
    body = task.body
    state["task"] = None
    state["task_kind"] = None

    if body is None:
        print("CLOCK HTTP empty:", kind, task.error)
        if kind == "weather":
            _start_weather_fallback(ctx, state)
        elif kind == "fallback":
            _start_air(ctx, state)
        else:
            state["last_update"] = time.ticks_ms()
            state["dirty"] = True
        return

    if kind == "weather":
        if not body or not _finish_weather(ctx, state, body):
            _start_weather_fallback(ctx, state)
        else:
            _start_air(ctx, state)
    elif kind == "fallback":
        _finish_fallback(ctx, state, body)
        _start_air(ctx, state)
    elif kind == "air":
        _finish_air(ctx, state, body)
        state["last_update"] = time.ticks_ms()
        state["dirty"] = True


def sync_time(state):
    """第一次和每 30 分钟调用一次 NTP 对时。"""
    global RTC_IS_LOCAL
    if ntptime is None:
        return False
    try:
        ntptime.settime()
        # NTP 设置的是 UTC，转换成 UTC+8 后写回 RTC，
        # 这样 local_now() 不需要每次再加 8 小时。
        lt = time.localtime(time.time() + TZ_OFFSET)
        machine.RTC().datetime((lt[0], lt[1], lt[2], lt[6],
                                lt[3], lt[4], lt[5], 0))
        state["synced"] = True
        print("CLOCK NTP OK")
        return True
    except Exception as e:
        print("CLOCK NTP error:", e)
        return False


def set_rtc_local(state, s):
    """用天气 API 的本地时间回填 RTC；NTP 不可用时作为后备。"""
    global RTC_IS_LOCAL
    if not s or len(s) < 16:
        return False
    try:
        yy = int(s[0:4])
        mo = int(s[5:7])
        dd = int(s[8:10])
        hh = int(s[11:13])
        mi = int(s[14:16])

        # Sakamoto 星期计算，0=周日
        tt = (0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4)
        y2 = yy
        if mo < 3:
            y2 -= 1
        wd = (y2 + y2 // 4 - y2 // 100 + y2 // 400
              + tt[mo - 1] + dd) % 7
        wd = (wd + 6) % 7
        machine.RTC().datetime((yy, mo, dd, wd, hh, mi, 0, 0))
        state["synced"] = True
        print("CLOCK RTC FROM WEATHER", s)
        return True
    except Exception as e:
        print("CLOCK RTC fallback error:", e)
        return False




IAQI_LEVELS = (0, 50, 100, 150, 200, 300, 400, 500)
PM25_BREAKS = (0, 35, 75, 115, 150, 250, 350, 500)
PM10_BREAKS = (0, 50, 150, 250, 350, 420, 500, 600)


def _iaqi(value, breaks):
    """按 HJ 633-2012 分段线性计算单项 IAQI。"""
    if value is None:
        return 0
    if value <= 0:
        return 0
    if value > breaks[-1]:
        return 500
    for i in range(1, len(breaks)):
        if value <= breaks[i]:
            lo = breaks[i - 1]
            hi = breaks[i]
            iao = IAQI_LEVELS[i - 1]
            iahi = IAQI_LEVELS[i]
            return int((iahi - iao) * (value - lo) / (hi - lo) + iao + 0.5)
    return 500


def china_aqi(pm25, pm10):
    """用 PM2.5/PM10 估算中国 AQI，取两项 IAQI 最大值。

    注意：中国标准正式 AQI 使用 24 小时平均浓度；
    Open-Meteo 提供的是当前小时值，所以这里是近似值。
    """
    values = []
    if pm25 is not None:
        values.append(_iaqi(pm25, PM25_BREAKS))
    if pm10 is not None:
        values.append(_iaqi(pm10, PM10_BREAKS))
    if not values:
        return None
    return max(values)




def open_page(ctx):
    """进入时钟页：先立即显示时间，网络刷新放到 update 里分步做。"""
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
    # 先画时间；网络任务由 update 轮询，不阻塞旋转切换页面。
    draw_clock(ctx, state)
    _start_weather(ctx, state)
    return state



def draw_selection(ctx, state):
    """绘制地区列表；只显示 4 行，避免超出屏幕。"""
    fb = ctx["fb"]
    W = ctx["W"]
    H = ctx["H"]
    fb.fill_rect(2, 20, W - 4, H - 22, ctx["BG"])

    # 标题：选择地区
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
    """绘制时钟、地区、温度、湿度、AQI。"""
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

    # 地区：南宁 + 当前区
    draw_cn(ctx, "南", 4, 70, ctx["TEXT"])
    draw_cn(ctx, "宁", 20, 70, ctx["TEXT"])
    name = DISTRICTS[state["district"]][0]
    x = 38
    for ch in name:
        draw_cn(ctx, ch, x, 70, ctx["TEXT"])
        x += 16

    # 温度
    draw_cn(ctx, "温", 4, 88, ctx["DIM"])
    draw_cn(ctx, "度", 20, 88, ctx["DIM"])
    if state["temp"] is None:
        temp_s = "--"
    else:
        temp_s = "%.1fC" % state["temp"]
    fb.text(temp_s, 40, 90, ctx["TEXT"])

    # 湿度
    draw_cn(ctx, "湿", 4, 104, ctx["DIM"])
    draw_cn(ctx, "度", 20, 104, ctx["DIM"])
    if state["hum"] is None:
        hum_s = "--"
    else:
        hum_s = "%d%%" % int(state["hum"])
    fb.text(hum_s, 40, 106, ctx["TEXT"])

    # AQI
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


def draw(ctx, state):
    """按当前状态选择绘制时钟或地区列表。"""
    if state["selecting"]:
        draw_selection(ctx, state)
    else:
        draw_clock(ctx, state)


def is_selecting(state):
    return state["selecting"]


def on_rotate(ctx, state, steps):
    """地区选择模式：旋转切换区。"""
    if not state["selecting"]:
        return
    state["sel_index"] = (state["sel_index"] + steps) % len(DISTRICTS)
    state["dirty"] = True
    draw_selection(ctx, state)


def on_press(ctx, state):
    """第一次按压进入地区选择，第二次按压确认并刷新数据。"""
    if state["selecting"]:
        state["district"] = state["sel_index"]
        state["selecting"] = False
        try:
            with open(CFG_FILE, "w") as f:
                f.write(str(state["district"]))
        except Exception as e:
            print("CLOCK CFG save error:", e)
        state["last_update"] = 0
        state["stage"] = 1
        state["dirty"] = True
        # 先显示新区名字和旧数据，下一轮 update 再请求天气。
        draw_clock(ctx, state)
        print("CLOCK DISTRICT", DISTRICTS[state["district"]][0])
    else:
        state["selecting"] = True
        state["sel_index"] = state["district"]
        state["dirty"] = True
        draw_selection(ctx, state)
        print("CLOCK SELECT MODE")


def update(ctx, state):
    """主循环调用：轮询非阻塞 HTTP 任务，并每秒刷新时钟。"""
    now = time.ticks_ms()

    if state["selecting"]:
        return

    # 没有网络任务时才做 NTP，避免任务和 NTP 同时阻塞。
    if state.get("task") is None:
        need_sync = (not state["synced"]
                     or time.ticks_diff(now, state["last_sync"]) > REFRESH_MS)
        if need_sync and (state["last_sync"] == 0
                          or time.ticks_diff(now, state["last_sync"]) > 60000):
            if sync_time(state):
                state["last_sync"] = now
            else:
                state["last_sync"] = now

        if (state["last_update"] == 0
                or time.ticks_diff(now, state["last_update"]) > REFRESH_MS):
            _start_weather(ctx, state)
        elif (state["temp"] is None or state["hum"] is None) and                 time.ticks_diff(now, state["weather_retry_at"]) > 60000:
            state["weather_retry_at"] = now
            _start_weather(ctx, state)

    # 每次只推进一小块 HTTP 数据，主循环仍然能扫描编码器。
    _run_task(ctx, state)

    lt = local_now()
    sec = -1 if lt is None else lt[5]
    if state["dirty"] or sec != state["last_sec"]:
        draw_clock(ctx, state)
        state["last_sec"] = sec
        state["dirty"] = False


def close(state):
    """离开时钟页时关闭未完成的 HTTP 任务。"""
    task = state.get("task")
    if task is not None:
        task.close()
