# -*- coding: utf-8 -*-
# 1.44 寸 128x128 ILI9163C TFT：A 股自选行情（OTA 版 app.py）
# 显示：宁德时代 300750 / 通信ETF国泰 515880 / 新凤鸣 603225
#
# 数据来源：腾讯行情接口 qt.gtimg.cn
# 上传：st7735.py、ili9163.py、stockfont.py、heartbeat.py、app.py；WiFi 配置放本地 config.py
# 接线：VCC=3.3V GND=GND CS=5 RESET=4 A0=27 SDA=23 SCK=18 LED=3.3V

# ===== 依赖模块 =====
# machine：GPIO、SPI、定时器等硬件接口
# time：延时和 millis 计时
# gc：手动回收内存，避免长时间运行后堆碎片
# framebuf：在内存里绘制 RGB565 图像，最后一次性发给屏幕
# network：连接 WiFi
# socket：自己实现轻量 HTTP 请求，避免依赖 urequests
from machine import Pin, SPI
import time
import gc
import framebuf
import network
import socket

from ili9163 import ILI9163
from stockfont import FONTS16, FONTS12

# 启动板载 LED 1Hz 心跳：亮 0.5 秒、灭 0.5 秒，用于判断程序是否仍在运行。
import heartbeat

# OTA 客户端：app 运行期间每 10 分钟检查一次更新。
import ota

# ===== WiFi 参数 =====
# 手机热点必须是 2.4GHz，ESP32 一般不支持 5GHz。
# WiFi 账号密码不放进公开 OTA 仓库，放在设备本地 config.py 中
from config import WIFI_SSID, WIFI_PASS

# ===== 屏幕和 SPI 参数 =====
# 这块 1.44 寸 ILI9163C 红板使用 SPI(2)，GPIO18=SCK，GPIO23=MOSI。
SPI_ID = 2
BAUD = 1_000_000       # SPI 时钟，单位 Hz；杜邦线环境先 1MHz 保证稳定
XSTART = 0             # 屏幕列偏移
YSTART = 32            # 红板 128x160 显存配置的行偏移
MADCTL = 0x08          # BGR + 旋转方向
INVERT = False         # 颜色反相开关

W = 128                # 屏幕宽度
H = 128                # 屏幕高度
HTTP_TIMEOUT = 8       # HTTP 连接/接收超时，单位秒
REFRESH_MS = 10000     # 行情刷新间隔，10000ms = 10秒

# ===== 内存缓冲区 =====
# 128x128 RGB565 一帧需要 128*128*2 = 32768 字节。
# 先 gc.collect() 再申请大块连续内存，减少堆碎片导致的 MemoryError。
gc.collect()
frame_buf = bytearray(W * H * 2)
fb = framebuf.FrameBuffer(frame_buf, W, H, framebuf.RGB565)

# 8x8 临时字符缓冲区，用于把内置字体放大绘制。
char_buf = bytearray(8 * 8 * 2)
char_fb = framebuf.FrameBuffer(char_buf, 8, 8, framebuf.RGB565)


def rgb565(r, g, b):
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


def fb_color(r, g, b):
    c = rgb565(r, g, b)
    return ((c & 0xFF) << 8) | (c >> 8)


# ===== 界面配色 =====
# 注意：这些颜色已经经过 fb_color() 字节交换，
# 因为 framebuf 的 RGB565 在 ESP32 上是小端存储，
# 而屏幕 SPI 需要高字节在前。
BG = fb_color(0, 2, 10)          # 页面背景
HEADER_BG = fb_color(0, 12, 26)  # 标题栏背景
ROW_BG1 = fb_color(4, 10, 20)    # 偶数行背景
ROW_BG2 = fb_color(2, 8, 16)     # 奇数行背景
NEON = fb_color(0, 220, 255)     # 霓虹青色
NEON_DIM = fb_color(0, 70, 115)  # 暗青色分割线
TEXT = fb_color(220, 240, 255)   # 主文字
DIM = fb_color(90, 120, 145)     # 次要文字
UP = fb_color(255, 70, 70)       # A 股上涨红色
DOWN = fb_color(0, 210, 120)     # A 股下跌绿色
FLAT = fb_color(180, 200, 220)   # 平盘颜色
WHITE = fb_color(255, 255, 255)
GREEN = DOWN                     # 联网状态点
RED = UP                         # 断网状态点

# ===== 自选股列表 =====
# 元组格式：(显示名称, 纯数字代码, 腾讯接口代码)
# 名称是本地硬编码的，因为腾讯接口返回的名称是 GBK 编码，
# ESP32 端直接解析数字字段，不依赖中文编码转换。
STOCKS = (
    ("宁德时代", "300750", "sz300750"),
    ("通信ETF国泰", "515880", "sh515880"),
    ("新凤鸣", "603225", "sh603225"),
    ("贵州茅台", "600519", "sh600519"),
)

QUOTES = {}       # 行情缓存：code -> {"price": 价格, "pct": 涨跌幅}
online = False    # 最近一次行情请求是否成功

# ===== 初始化硬件 SPI =====
# 只使用 MOSI 和 SCK，TFT 是单向显示，不需要 MISO。
spi = SPI(
    SPI_ID,
    baudrate=BAUD,
    polarity=0,
    phase=0,
    sck=Pin(18),
    mosi=Pin(23)
)

tft = ILI9163(
    spi,
    cs=Pin(5, Pin.OUT),
    dc=Pin(27, Pin.OUT),
    rst=Pin(4, Pin.OUT),
    width=W,
    height=H,
    xstart=XSTART,
    ystart=YSTART,
    madctl=MADCTL,
    invert=INVERT
)

# ===== 初始化屏幕 =====
# ILI9163 继承 st7735 的底层绘图函数；这里传入 SPI、CS、DC、RST。
tft.init()
tft.fill(0x0000)


def draw_cn16(ch, x, y, color):
    """绘制 16x16 中文标题字。

    每个字 32 字节：16 行，每行 2 字节。
    前 8 位是左半边，后 8 位是右半边，逐位点亮。
    """
    data = ch.encode("utf-8")
    if len(data) != 3:
        return
    code = (data[0] << 16) | (data[1] << 8) | data[2]
    glyph = FONTS16.get(code)
    if glyph is None:
        return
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


def draw_cn12(ch, x, y, color):
    """绘制 12x12 中文股票名称。

    每个字 24 字节：12 行，每行 2 字节。
    用 12x12 是为了让长名称也能放进 128 像素宽屏幕。
    """
    data = ch.encode("utf-8")
    if len(data) != 3:
        return
    code = (data[0] << 16) | (data[1] << 8) | data[2]
    glyph = FONTS12.get(code)
    if glyph is None:
        return
    for row in range(12):
        left = glyph[row * 2]
        right = glyph[row * 2 + 1]
        for col in range(12):
            if col < 8:
                on = left & (0x80 >> col)
            else:
                on = right & (0x80 >> (col - 8))
            if on:
                fb.pixel(x + col, y + row, color)


def draw_text_scaled(s, x, y, color, scale=1):
    """把内置 8x8 英文字体放大绘制。

    先把单字画到 8x8 临时 framebuf，再按 scale 复制成方块。
    """
    for i, ch in enumerate(s):
        char_fb.fill(0)
        char_fb.text(ch, 0, 0, color)
        for py in range(8):
            for px in range(8):
                if char_fb.pixel(px, py):
                    fb.fill_rect(
                        x + i * 8 * scale + px * scale,
                        y + py * scale,
                        scale, scale, color
                    )


def draw_mixed_name(name, x, y, color):
    """绘制中英文混合名称。

    中文用 12x12 点阵，英文/数字用 8x8 内置字体。
    这样通信ETF国泰里的 ETF 不会占 12 像素宽。
    """
    for ch in name:
        if ord(ch) < 128:
            fb.text(ch, x, y + 3, color)
            x += 8
        else:
            draw_cn12(ch, x, y, color)
            x += 12


def draw_arrow(x, y, up, color):
    """画涨跌箭头：True 向上，False 向下，None 平盘横线。"""
    if up:
        fb.line(x, y + 5, x + 2, y + 1, color)
        fb.line(x + 2, y + 1, x + 4, y + 5, color)
    elif up is False:
        fb.line(x, y + 1, x + 2, y + 5, color)
        fb.line(x + 2, y + 5, x + 4, y + 1, color)
    else:
        fb.hline(x, y + 3, 5, color)


def fill_circle(cx, cy, r, color):
    """用扫描线算法填充圆。

    当前固件没有 circle/ellipse，按 dy 计算 dx，再用 hline 填充。
    """
    if r <= 0:
        return
    for dy in range(-r, r + 1):
        dx = int((r * r - dy * dy) ** 0.5)
        fb.hline(cx - dx, cy + dy, 2 * dx + 1, color)


def fmt_price(p):
    """格式化价格：ETF 小于 1 元时保留 3 位小数，股票保留 2 位。"""
    if p < 1:
        return "%.3f" % p
    return "%.2f" % p


def draw_ui():
    """绘制完整行情界面。

    顺序：背景 -> 边框/标题 -> 三行股票 -> 价格和涨跌幅。
    """
    fb.fill_rect(0, 0, W, H, BG)

    # 画 2px 霓虹边框：上下左右各一条暗青色线。
    fb.fill_rect(0, 0, W, 2, NEON_DIM)
    fb.fill_rect(0, H - 2, W, 2, NEON_DIM)
    fb.fill_rect(0, 0, 2, H, NEON_DIM)
    fb.fill_rect(W - 2, 0, 2, H, NEON_DIM)

    # 标题栏：股票行情四个 16x16 中文字，右上角显示 LIVE/OFF。
    fb.fill_rect(2, 2, 124, 17, HEADER_BG)
    # 本次 OTA 测试的小改动：标题从股票行情改为自选行情。
    draw_cn16("自", 4, 2, TEXT)
    draw_cn16("选", 20, 2, TEXT)
    draw_cn16("行", 36, 2, TEXT)
    draw_cn16("情", 52, 2, TEXT)
    fill_circle(86, 9, 2, GREEN if online else RED)
    fb.text("LIVE" if online else "OFF", 92, 6, GREEN if online else RED)
    fb.hline(2, 19, 124, NEON_DIM)

    # 三行股票：每行高 34px，从 y=22 开始排列。
    for i, item in enumerate(STOCKS):
        name, code, symbol = item
        # 四行紧凑布局：每行 26px，四个股票正好放进 128px 高度。
        row_y = 22 + i * 26
        bg = ROW_BG1 if (i % 2 == 0) else ROW_BG2
        fb.fill_rect(2, row_y, 124, 25, bg)

        # 从行情缓存取数据；没有数据时显示 --，但保留布局。
        q = QUOTES.get(code)
        if q:
            # A 股习惯：红涨绿跌，平盘用灰蓝色。
            pct = q["pct"]
            if pct > 0:
                color = UP
                up = True
            elif pct < 0:
                color = DOWN
                up = False
            else:
                color = FLAT
                up = None
        else:
            pct = 0.0
            color = DIM
            up = None

        # 左侧 3px 色条用涨跌颜色，快速表达方向。
        fb.fill_rect(2, row_y, 3, 25, color)
        draw_mixed_name(name, 5, row_y + 1, TEXT)
        fb.text(code, 5, row_y + 13, DIM)

        if q:
            # 价格右对齐：每个 8x8 字符宽 8px。
            price_s = fmt_price(q["price"])
            px = 126 - len(price_s) * 8
            fb.text(price_s, px, row_y + 1, TEXT)

            # 涨跌幅也右对齐；箭头放在文字左侧。
            pct_s = "%+.1f%%" % pct
            tx = 126 - len(pct_s) * 8
            ax = tx - 6
            if ax < 70:
                ax = 70
            draw_arrow(ax, row_y + 13, up, color)
            fb.text(pct_s, tx, row_y + 13, color)
        else:
            # 网络失败或还没拿到数据时的占位显示。
            fb.text("--", 110, row_y + 1, DIM)
            fb.text("--", 110, row_y + 13, DIM)

        fb.hline(4, row_y + 25, 120, NEON_DIM)


def show_ui():
    """绘制 UI 并整屏刷新。

    只在启动和数据更新时调用，不是每帧刷新。
    """
    draw_ui()
    tft.show_buffer(0, 0, W, H, frame_buf)


def draw_boot(msg):
    """绘制启动/联网状态画面，msg 显示当前阶段。"""
    fb.fill_rect(0, 0, W, H, BG)
    fb.fill_rect(0, 0, W, 2, NEON_DIM)
    fb.fill_rect(0, H - 2, W, 2, NEON_DIM)
    fb.fill_rect(0, 0, 2, H, NEON_DIM)
    fb.fill_rect(W - 2, 0, 2, H, NEON_DIM)
    draw_text_scaled("STOCK", 24, 28, NEON, 2)
    fb.text("A-SHARE QUOTE", 8, 52, DIM)
    fb.text(msg, 8, 82, TEXT)
    fb.text("qt.gtimg.cn", 8, 104, DIM)
    tft.show_buffer(0, 0, W, H, frame_buf)
wlan = network.WLAN(network.STA_IF)


def decode_chunked(data):
    """解析 HTTP chunked 响应体。

    每段前面是十六进制长度，后面是数据。
    """
    out = bytearray()
    while data:
        pos = data.find(b"\r\n")
        if pos < 0:
            break
        line = data[:pos].split(b";")[0]
        try:
            size = int(line.decode(), 16)
        except Exception:
            break
        if size == 0:
            break
        start = pos + 2
        out.extend(data[start:start + size])
        data = data[start + size + 2:]
    return bytes(out)


def http_get_bytes(host, path):
    """发送极简 HTTP/1.0 GET，返回响应体 bytes。

    自己控制超时，不依赖 urequests；腾讯行情返回 GBK，
    这里只解析数字字段，所以不需要中文解码。
    """
    last = None
    # 最多尝试 2 次：手机热点/DNS 偶发失败时能自动重试。
    for attempt in range(2):
        try:
            # DNS 解析后优先选择 IPv4，ESP32 对 IPv4 更稳定。
            infos = socket.getaddrinfo(host, 80)
            addr = infos[0][-1]
            for info in infos:
                if info[0] == socket.AF_INET:
                    addr = info[-1]
                    break

            s = socket.socket()
            # 8 秒超时，防止网络异常时主程序永远卡住。
            s.settimeout(HTTP_TIMEOUT)
            chunks = []
            try:
                s.connect(addr)
                # 使用 HTTP/1.0 并关闭连接，服务器发完会主动断开。
                req = ("GET " + path + " HTTP/1.0\r\n"
                       + "Host: " + host + "\r\n"
                       + "User-Agent: ESP32\r\n"
                       + "Referer: http://finance.qq.com/\r\n"
                       + "Connection: close\r\n\r\n")
                s.send(req.encode())
                # 循环接收，直到服务器关闭连接或超时。
                while True:
                    try:
                        chunk = s.recv(1024)
                    except OSError:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
            finally:
                s.close()

            # 把 HTTP 头和正文分开；正文才是行情文本。
            raw = b"".join(chunks)
            head, sep, body = raw.partition(b"\r\n\r\n")
            if not sep:
                raise OSError("bad http response")
            # 某些代理会返回 chunked 编码，需要先解码。
            if b"transfer-encoding: chunked" in head.lower():
                body = decode_chunked(body)
            print("QUOTE HTTP OK", len(body))
            return body
        except Exception as e:
            last = e
            print("QUOTE HTTP retry", e)
            time.sleep(1)
    raise last


def parse_quotes(body):
    """解析腾讯行情文本。

    每行以 ~ 分隔：parts[2]=代码，parts[3]=现价，parts[32]=涨跌幅。
    名称字段是 GBK，不解析，使用本地硬编码名称。
    """
    result = {}
    # 响应可能是 GBK，但这里只按字节处理数字字段，避开中文解码。
    for line in body.split(b"\n"):
        start = line.find(b'="')
        end = line.rfind(b'";')
        if start < 0 or end <= start:
            continue
        # 腾讯接口用 ~ 分隔字段，至少 33 个字段才包含涨跌幅。
        parts = line[start + 2:end].split(b"~")
        if len(parts) < 33:
            continue
        try:
            # parts[2]=代码，parts[3]=现价，parts[32]=涨跌幅百分比。
            code = parts[2].decode()
            price = float(parts[3].decode())
            pct = float(parts[32].decode())
        except Exception:
            continue
        result[code] = {"price": price, "pct": pct}
    return result


def wifi_connect():
    """连接 WiFi；最多等待 20 秒，避免死等。"""
    try:
        wlan.active(True)
        if wlan.isconnected():
            return True
        wlan.connect(WIFI_SSID, WIFI_PASS)
        for _ in range(20):
            if wlan.isconnected():
                return True
            time.sleep(1)
    except Exception as e:
        print("WiFi error:", e)
    return wlan.isconnected()


def fetch_quotes():
    """请求并更新三只股票行情；失败时保留旧数据。"""
    global online
    if not wifi_connect():
        online = False
        return False
    try:
        body = http_get_bytes(
            "qt.gtimg.cn",
            "/q=sz300750,sh515880,sh603225,sh600519"
        )
        q = parse_quotes(body)
        if not q:
            raise OSError("empty quote data")
        QUOTES.update(q)
        online = True
        gc.collect()
        return True
    except Exception as e:
        print("Quote error:", e)
        online = False
        return False


# ===== 启动流程 =====
# 先显示启动画面，再连 WiFi 和拉取行情，避免黑屏等待。
draw_boot("WiFi CONNECT...")
if wifi_connect():
    draw_boot("QUOTE SYNC...")
    fetch_quotes()
else:
    draw_boot("WiFi ERROR")
    time.sleep(2)

# 首次数据到手后绘制完整界面。
show_ui()
last_fetch = time.ticks_ms()
last_ota = time.ticks_ms()

# ===== 主循环 =====
# 每 10 秒拉一次行情；其余时间只 sleep，不占用 SPI。
while True:
    if time.ticks_diff(time.ticks_ms(), last_fetch) > REFRESH_MS:
        fetch_quotes()
        show_ui()
        last_fetch = time.ticks_ms()
    time.sleep(1)