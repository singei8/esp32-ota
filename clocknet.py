import time
import json
import machine
import socket
try:
    import ntptime
except ImportError:
    ntptime = None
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
RTC_IS_LOCAL = False
PM25_BREAKS = (0, 35, 75, 115, 150, 250, 350, 500)
PM10_BREAKS = (0, 50, 150, 250, 350, 420, 500, 600)
IAQI_LEVELS = (0, 50, 100, 150, 200, 300, 400, 500)
class HttpTask:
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
                if time.ticks_diff(time.ticks_ms(), self.started) > 15000:
                    self.error = "http timeout"
                    self.done = True
                    self.close()
                    return True
                return False
            if chunk:
                self.buf += chunk
            else:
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
    global RTC_IS_LOCAL
    if ntptime is None:
        return False
    try:
        ntptime.settime()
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
    global RTC_IS_LOCAL
    if not s or len(s) < 16:
        return False
    try:
        yy = int(s[0:4])
        mo = int(s[5:7])
        dd = int(s[8:10])
        hh = int(s[11:13])
        mi = int(s[14:16])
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
def _iaqi(value, breaks):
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
    values = []
    if pm25 is not None:
        values.append(_iaqi(pm25, PM25_BREAKS))
    if pm10 is not None:
        values.append(_iaqi(pm10, PM10_BREAKS))
    if not values:
        return None
    return max(values)
