# -*- coding: utf-8 -*-
# 当日分时图模块
#
# 设计目的：
#   - 不在 app.py 启动时加载，只有按压进入分时图时才 import
#   - 降低启动时 bytecode 和模块内存占用
#   - 返回列表时可以从 sys.modules 移除，释放内存
#
# 数据源：
#   http://push2.eastmoney.com/api/qt/stock/trends2/get?...
#   使用 HTTP 接口，避免腾讯分时接口 302 到 HTTPS 后 app 无法处理。

import time
import socket
from array import array

PLOT_X = 22
PLOT_Y = 30
PLOT_W = 102
PLOT_H = 68
HOST = "push2.eastmoney.com"
_HOST_IP = None


def fmt_hhmm(t):
    """t 是 0930 这样的整数，转成 09:30。"""
    s = "%04d" % t
    return s[:2] + ":" + s[2:]


def chart_y(price, lo, hi):
    return PLOT_Y + PLOT_H - 1 - int((price - lo) * (PLOT_H - 1) / (hi - lo))


def _parse_row(row, times, prices):
    """解析一行：日期 时间,收盘价。"""
    c1 = row.find(b',')
    if c1 <= 0:
        return
    t = row[11:16].replace(b":", b"").decode()
    if t < "0930" or t > "1500":
        return
    if "1130" < t < "1300":
        return
    try:
        price = float(row[c1 + 1:])
    except Exception:
        return
    times.append(int(t))
    prices.append(price)


def fetch_minute(ctx, symbol):
    """用流式 HTTP 解析东方财富当日分时数据。

    不把整个 JSON 响应放进一个大 bytes，避免 17KB 级别的
    MemoryError；只保留一个很小的行缓冲区和时间/价格数组。
    """
    if symbol.startswith("sh"):
        secid = "1." + symbol[2:]
    else:
        secid = "0." + symbol[2:]

    path = (
        "/api/qt/stock/trends2/get?secid=" + secid
        + "&fields1=f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13"
        + "&fields2=f51,f53"
        + "&iscr=0&ndays=1"
    )
    host = HOST
    s = None
    global _HOST_IP
    try:
        # 第一次解析后缓存 IP，后续打开分时图不再重复 DNS。
        if _HOST_IP is None:
            infos = socket.getaddrinfo(host, 80)
            addr = infos[0][-1]
            for info in infos:
                if info[0] == socket.AF_INET:
                    addr = info[-1]
                    break
            _HOST_IP = addr
        addr = _HOST_IP

        s = socket.socket()
        s.settimeout(10)
        s.connect(addr)
        req = ("GET " + path + " HTTP/1.0\r\n"
               + "Host: " + host + "\r\n"
               + "User-Agent: ESP32\r\n"
               + "Connection: close\r\n\r\n")
        s.send(req.encode())

        # 先读 HTTP 头
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = s.recv(128)
            if not chunk:
                break
            head += chunk
        sep = head.find(b"\r\n\r\n")
        if sep < 0:
            raise OSError("bad http response")
        status = int(head[:head.find(b"\r\n")].split()[1])
        if status != 200:
            raise OSError("http status " + str(status))

        buf = bytearray(head[sep + 4:])
        # 用紧凑数组存 241 个点，避免 241 个字符串/float 对象占堆。
        times = array("H")
        prices = array("f")
        prev_close = 0.0
        state = 0  # 0找preClose 1找trends 2解析行
        pre_marker = b'"preClose":'
        trend_marker = b'"trends":["'

        while True:
            if state == 0:
                p = bytes(buf).find(pre_marker)
                if p >= 0:
                    p += len(pre_marker)
                    e = bytes(buf).find(b',', p)
                    if e >= 0:
                        prev_close = float(buf[p:e])
                        buf = buf[e + 1:]
                        state = 1
            elif state == 1:
                p = bytes(buf).find(trend_marker)
                if p >= 0:
                    buf = buf[p + len(trend_marker):]
                    state = 2
            else:
                while True:
                    sep2 = bytes(buf).find(b'","')
                    if sep2 < 0:
                        break
                    row = bytes(buf[:sep2])
                    buf = buf[sep2 + 3:]
                    _parse_row(row, times, prices)

            chunk = s.recv(256)
            if not chunk:
                break
            buf.extend(chunk)

        # 响应最后一行以 "] 结束
        if state == 2:
            end2 = bytes(buf).find(b'"]')
            if end2 > 0:
                _parse_row(bytes(buf[:end2]), times, prices)

        if len(prices) < 2:
            raise OSError("no minute data")

        # 128 像素屏幕最多画 102 个横向点，241 点没必要全保留。
        # 隔点采样到约 121 点，减少数组和绘图压力。
        if len(prices) > 130:
            t2 = array("H")
            p2 = array("f")
            i = 0
            while i < len(prices):
                t2.append(times[i])
                p2.append(prices[i])
                i += 2
            if t2[-1] != times[-1]:
                t2.append(times[-1])
                p2.append(prices[-1])
            times = t2
            prices = p2

        if prev_close <= 0:
            prev_close = prices[0]
        return times, prices, prev_close, prices[-1]
    except Exception as e:
        _HOST_IP = None
        print("MINUTE error:", e)
        return None
    finally:
        try:
            if s is not None:
                s.close()
        except Exception:
            pass



def draw_loading(ctx, state):
    fb = ctx["fb"]
    tft = ctx["tft"]
    W = ctx["W"]
    H = ctx["H"]
    fb.fill_rect(0, 0, W, H, ctx["BG"])
    fb.fill_rect(0, 0, W, 2, ctx["NEON_DIM"])
    fb.fill_rect(0, H - 2, W, 2, ctx["NEON_DIM"])
    fb.fill_rect(0, 0, 2, H, ctx["NEON_DIM"])
    fb.fill_rect(W - 2, 0, 2, H, ctx["NEON_DIM"])
    ctx["draw_name"](state["name"], 4, 2, ctx["TEXT"])
    fb.text("MINUTE", 8, 48, ctx["NEON"])
    fb.text("LOADING...", 20, 66, ctx["DIM"])
    tft.show_buffer(0, 0, W, H, ctx["frame_buf"])


def draw_chart(ctx, state):
    fb = ctx["fb"]
    tft = ctx["tft"]
    W = ctx["W"]
    H = ctx["H"]
    TEXT = ctx["TEXT"]
    DIM = ctx["DIM"]
    WHITE = ctx["WHITE"]
    NEON_DIM = ctx["NEON_DIM"]
    UP = ctx["UP"]
    DOWN = ctx["DOWN"]
    FLAT = ctx["FLAT"]
    BG = ctx["BG"]
    draw_name = ctx["draw_name"]
    fmt_price = ctx["fmt_price"]
    fill_circle = ctx["fill_circle"]

    fb.fill_rect(0, 0, W, H, BG)
    fb.fill_rect(0, 0, W, 2, NEON_DIM)
    fb.fill_rect(0, H - 2, W, 2, NEON_DIM)
    fb.fill_rect(0, 0, 2, H, NEON_DIM)
    fb.fill_rect(W - 2, 0, 2, H, NEON_DIM)

    draw_name(state["name"], 4, 2, TEXT)

    prices = state["prices"]
    times = state["times"]
    current = state["current"]
    prev = state["prev"]

    if prev > 0:
        pct = (current - prev) * 100.0 / prev
    else:
        pct = 0.0
    if pct > 0:
        pct_color = UP
    elif pct < 0:
        pct_color = DOWN
    else:
        pct_color = FLAT

    price_s = fmt_price(current)
    fb.text(price_s, 126 - len(price_s) * 8, 2, TEXT)
    pct_s = "%+.1f%%" % pct
    fb.text(pct_s, 126 - len(pct_s) * 8, 11, pct_color)

    if not prices:
        fb.text("NO DATA", 32, 62, DIM)
        tft.show_buffer(0, 0, W, H, ctx["frame_buf"])
        return

    hi = max(prices)
    lo = min(prices)
    if prev > 0:
        if prev > hi:
            hi = prev
        if prev < lo:
            lo = prev
    if hi - lo < 0.01:
        hi = lo + 0.01
    pad = (hi - lo) * 0.08
    hi += pad
    lo -= pad

    fb.text("H%.1f" % hi, 4, 20, DIM)
    fb.text("L%.1f" % lo, 68, 20, DIM)
    fb.rect(PLOT_X, PLOT_Y, PLOT_W, PLOT_H, NEON_DIM)

    # 昨收虚线
    if prev > 0:
        py = chart_y(prev, lo, hi)
        x = PLOT_X
        while x < PLOT_X + PLOT_W:
            fb.hline(x, py, 2, DIM)
            x += 4

    if current > prev:
        line_color = UP
    elif current < prev:
        line_color = DOWN
    else:
        line_color = FLAT

    n = len(prices)
    last_x = None
    last_y = None
    for i in range(n):
        x = PLOT_X + int(i * (PLOT_W - 1) / (n - 1))
        y = chart_y(prices[i], lo, hi)
        if last_x is not None:
            fb.line(last_x, last_y, x, y, line_color)
        last_x = x
        last_y = y
    if last_x is not None:
        fill_circle(last_x, last_y, 2, line_color)

    ci = state["cursor"]
    if ci < 0:
        ci = 0
    if ci >= n:
        ci = n - 1
    cx = PLOT_X + int(ci * (PLOT_W - 1) / (n - 1))
    fb.vline(cx, PLOT_Y, PLOT_H, WHITE)
    info = fmt_hhmm(times[ci]) + " " + fmt_price(prices[ci])
    fb.text(info, (W - len(info) * 8) // 2, 101, TEXT)

    fb.text("09:30", PLOT_X, 113, DIM)
    fb.text("15:00", PLOT_X + PLOT_W - 40, 113, DIM)
    tft.show_buffer(0, 0, W, H, ctx["frame_buf"])


def open_chart(ctx, index):
    symbol = ctx["stocks"][index][2]
    state = {
        "name": ctx["stocks"][index][0],
        "symbol": symbol,
        "times": [],
        "prices": [],
        "prev": 0.0,
        "current": 0.0,
        "cursor": 0,
        "last_fetch": time.ticks_ms(),
    }
    draw_loading(ctx, state)
    result = fetch_minute(ctx, symbol)
    if result is not None:
        state["times"], state["prices"], state["prev"], state["current"] = result
        state["cursor"] = len(state["prices"]) - 1
    state["last_fetch"] = time.ticks_ms()
    draw_chart(ctx, state)
    return state


def move_cursor(ctx, state, steps):
    n = len(state["prices"])
    if n == 0:
        return
    state["cursor"] += steps
    if state["cursor"] < 0:
        state["cursor"] = 0
    if state["cursor"] >= n:
        state["cursor"] = n - 1
    draw_chart(ctx, state)


def maybe_refresh(ctx, state):
    if time.ticks_diff(time.ticks_ms(), state["last_fetch"]) > 30000:
        result = fetch_minute(ctx, state["symbol"])
        if result is not None:
            state["times"], state["prices"], state["prev"], state["current"] = result
            if state["cursor"] >= len(state["prices"]):
                state["cursor"] = len(state["prices"]) - 1
        state["last_fetch"] = time.ticks_ms()
        draw_chart(ctx, state)