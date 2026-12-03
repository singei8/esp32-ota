# -*- coding: utf-8 -*-
# 1.44 寸 128x128 ILI9163C TFT：A 股自选行情（OTA 版 app.py）
# 显示：宁德时代 300750 / 通信ETF国泰 515880 / 新凤鸣 603225 / 贵州茅台 600519
#
# 数据来源：腾讯行情接口 qt.gtimg.cn
# 上传：st7735.py、ili9163.py、stockfont.py、heartbeat.py、ec11.py、app.py；WiFi 配置放本地 config.py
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
import sys

from ili9163 import ILI9163
from stockfont import FONTS16, FONTS12
from ec11 import EC11

# 启动板载 LED 1Hz 心跳：亮 0.5 秒、灭 0.5 秒，用于判断程序是否仍在运行。
import heartbeat

# 注意：app 运行期间不再 import ota。
# OTA 只在 main.py 开机阶段执行，避免 ussl/TLS 模块长期占用内存。
# 需要检查更新时重启 ESP32 即可。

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
CHART_REFRESH_MS = 30000  # 分时图刷新间隔，30秒

# ===== 内存缓冲区 =====
# 128x128 RGB565 一帧需要 128*128*2 = 32768 字节。
# 先 gc.collect() 再申请大块连续内存，减少堆碎片导致的 MemoryError。
gc.collect()

# app.py 自己申请整屏缓冲区。
# 现在 app 不再 import ota，启动时内存比之前宽裕。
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

# ===== 页面和分时图状态 =====
PAGE_NAMES = ("行情", "时钟", "更多")
page_index = 0       # 当前顶部页签
view_mode = 0        # 0=列表，1=分时图
chart_state = None   # stockchart 模块返回的状态字典
clock_state = None   # clockpage 模块返回的状态字典
clockpage = None     # 时钟页模块，按需加载
morepage = None      # 更多页二维码模块，按需加载
press_ignore_until = 0  # 按压锁，防止按键抖动造成刚进分时图又退出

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

# ===== EC11 旋转编码器 =====
# 接线：VCC=3.3V GND=GND C=GND A=GPIO32 B=GPIO33 SW=GPIO25
# 旋转用于切换选中的股票，按压用于确认。
encoder = EC11(pin_a=32, pin_b=33, pin_sw=25)

selected = 0       # 当前高亮的股票行
confirmed = -1     # 最近一次按压确认的股票行，-1 表示还没确认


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


def draw_header():
    """绘制顶部三个页签和联网状态块。"""
    fb.fill_rect(2, 2, 124, 17, HEADER_BG)

    for i, label in enumerate(PAGE_NAMES):
        x = 4 + i * 36
        color = NEON if i == page_index else DIM
        draw_cn16(label[0], x, 2, color)
        draw_cn16(label[1], x + 16, 2, color)
        if i == page_index:
            fb.hline(x, 18, 32, NEON)

    # 右上角 8x8 联网状态块：绿色正常，红色断网。
    fb.fill_rect(116, 5, 8, 8, GREEN if online else RED)
    fb.hline(2, 19, 124, NEON_DIM)


def draw_placeholder(cn1, cn2, sub):
    """绘制时钟页和第三个预留页的占位界面。"""
    draw_cn16(cn1, 48, 44, NEON)
    draw_cn16(cn2, 64, 44, NEON)
    fb.text(sub, (W - len(sub) * 8) // 2, 72, DIM)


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

    draw_header()

    # 非行情页先画占位内容，不再绘制股票行。
    if page_index == 1:
        if clock_state is not None and clockpage is not None:
            clockpage.draw(clock_ctx, clock_state)
        else:
            draw_placeholder("时", "钟", "CLOCK PAGE")
        return
    if page_index == 2:
        if morepage is not None:
            morepage.draw(more_ctx)
        else:
            draw_placeholder("更", "多", "QR PAGE")
        return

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

        # 编码器选中的行画白色边框；按压确认后在行底部加绿色短线。
        if i == selected:
            fb.hline(2, row_y, 124, WHITE)
            fb.hline(2, row_y + 24, 124, WHITE)
            fb.vline(2, row_y, 25, WHITE)
            fb.vline(125, row_y, 25, WHITE)
        if i == confirmed:
            fb.fill_rect(6, row_y + 22, 18, 2, GREEN)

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

# 分时图模块需要的绘图环境和数据源。
# 只有按压进入分时图时才 import stockchart，减少启动内存。
chart_ctx = {
    "fb": fb,
    "tft": tft,
    "frame_buf": frame_buf,
    "W": W,
    "H": H,
    "BG": BG,
    "NEON": NEON,
    "NEON_DIM": NEON_DIM,
    "TEXT": TEXT,
    "DIM": DIM,
    "UP": UP,
    "DOWN": DOWN,
    "FLAT": FLAT,
    "WHITE": WHITE,
    "draw_name": draw_mixed_name,
    "fmt_price": fmt_price,
    "fill_circle": fill_circle,
    "http_get": http_get_bytes,
    "stocks": STOCKS,
    "quotes": QUOTES,
}

clock_ctx = {
    "fb": fb,
    "tft": tft,
    "frame_buf": frame_buf,
    "W": W,
    "H": H,
    "BG": BG,
    "NEON": NEON,
    "NEON_DIM": NEON_DIM,
    "TEXT": TEXT,
    "DIM": DIM,
    "UP": UP,
    "DOWN": DOWN,
    "FLAT": FLAT,
    "WHITE": WHITE,
    "GREEN": GREEN,
    "RED": RED,
    "draw_scaled": draw_text_scaled,
    "http_get": http_get_bytes,
}


more_ctx = {
    "fb": fb,
    "tft": tft,
    "frame_buf": frame_buf,
    "W": W,
    "H": H,
    "BG": BG,
    "WHITE": WHITE,
    "GREEN": GREEN,
    "TEXT": TEXT,
    "DIM": DIM,
}


def close_more():
    """离开更多页时卸载二维码模块。"""
    global morepage
    try:
        del morepage
    except Exception:
        pass
    morepage = None
    sys.modules.pop("morepage", None)
    gc.collect()


def close_clock():
    """离开时钟页时卸载时钟模块，释放内存。"""
    global clock_state, clockpage
    clock_state = None
    try:
        del clockpage
    except Exception:
        pass
    clockpage = None
    sys.modules.pop("clockpage", None)
    sys.modules.pop("clockfont", None)
    gc.collect()


def close_chart():
    """退出分时图并卸载 stockchart，释放内存。"""
    global view_mode, chart_state, stockchart, press_ignore_until
    view_mode = 0
    chart_state = None
    press_ignore_until = time.ticks_ms() + 400
    try:
        del stockchart
    except Exception:
        pass
    sys.modules.pop("stockchart", None)
    gc.collect()


# ===== 主循环 =====
# 单层滚动：旋转会在 行情股票 -> 时钟 -> 更多 之间连续滚动。
# 不再使用长按；顶部页签和当前页面始终同步。
while True:
    encoder.scan()
    now = time.ticks_ms()
    pressed = encoder.get_pressed()
    if time.ticks_diff(now, press_ignore_until) < 0:
        pressed = False
    steps = encoder.get_delta()

    if view_mode == 1:
        # 分时图：旋转移光标，短按返回行情列表。
        if steps and chart_state is not None:
            stockchart.move_cursor(chart_ctx, chart_state, steps)

        if pressed:
            close_chart()
            print("BACK TO LIST")
            show_ui()

        if chart_state is not None:
            stockchart.maybe_refresh(chart_ctx, chart_state)

    else:
        if page_index == 0:
            # 行情页：旋转股票，按压分时图。
            if steps:
                new_selected = selected + steps
                if new_selected < 0:
                    page_index = 2
                    selected = 0
                elif new_selected >= len(STOCKS):
                    page_index = 1
                    selected = 0
                else:
                    selected = new_selected
                show_ui()

            if pressed:
                confirmed = selected
                print("OPEN CHART", STOCKS[selected][0])
                try:
                    gc.collect()
                    import stockchart
                    chart_state = stockchart.open_chart(chart_ctx, selected)
                    view_mode = 1
                    press_ignore_until = time.ticks_ms() + 800
                except Exception as e:
                    print("CHART error:", e)
                    view_mode = 0
                    chart_state = None
                    show_ui()

            # 只有仍在行情列表时才刷新股票。
            if (view_mode == 0 and page_index == 0
                    and time.ticks_diff(time.ticks_ms(), last_fetch) > REFRESH_MS):
                fetch_quotes()
                show_ui()
                last_fetch = time.ticks_ms()

        elif page_index == 1:
            # 时钟页：第一次进入时按需加载；旋转翻页，戴按压进入/确认地区。
            if clock_state is None:
                try:
                    gc.collect()
                    import clockpage
                    clock_state = clockpage.open_page(clock_ctx)
                except Exception as e:
                    print("CLOCK error:", e)
                    clock_state = None

            if clock_state is not None:
                if clockpage.is_selecting(clock_state):
                    if steps:
                        clockpage.on_rotate(clock_ctx, clock_state, steps)
                    if pressed:
                        clockpage.on_press(clock_ctx, clock_state)
                else:
                    if steps:
                        if steps > 0:
                            page_index = 2
                        else:
                            page_index = 0
                            selected = len(STOCKS) - 1
                        close_clock()
                        show_ui()
                    elif pressed:
                        clockpage.on_press(clock_ctx, clock_state)
                    if clock_state is not None:
                        clockpage.update(clock_ctx, clock_state)

        else:
            # 更多页：首次进入才加载二维码模块。
            if morepage is None:
                try:
                    gc.collect()
                    import morepage
                    morepage.draw(more_ctx)
                except Exception as e:
                    print("QR PAGE error:", e)

            if steps:
                close_more()
                if steps > 0:
                    page_index = 0
                    selected = 0
                else:
                    page_index = 1
                show_ui()
            elif pressed:
                close_more()
                page_index = 0
                selected = 0
                press_ignore_until = time.ticks_ms() + 300
                show_ui()

    time.sleep_ms(5)
