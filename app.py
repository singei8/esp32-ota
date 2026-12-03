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

# 整屏缓冲区由 main.py 在导入 app 之前通过 sharedbuf 申请。
# 这样 app 代码本身不会先占住 32KB 连续内存。
from sharedbuf import frame_buf, fb

from ili9163 import ILI9163
from stockfont import FONTS16, FONTS12
from stockcfg import load_stocks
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

# 整屏缓冲区已在文件顶部、import 驱动之前申请。
# 128x128 RGB565 = 32768 字节。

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
# 启动时从 stocks.json 读取，最多 8 只；文件不存在则使用内置 4 只。
STOCKS = load_stocks()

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
netpage = None       # 网络页模块，按需加载
net_state = None
press_ignore_until = 0  # 按压锁，防止按键抖动造成刚进分时图又退出
last_wifi_try = 0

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
stock_offset = 0   # 当前显示的 4 行起始索引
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
        # 自设别名可能包含 stockfont 没有的字，使用 Flash 备用字库。
        try:
            import aliasfont
            aliasfont.draw(fb, ch, x, y, color)
        except Exception:
            pass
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
            # 优先使用内置字模；只有内置字模缺字时才加载备用字库。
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

    # 右上角状态块同时作为第四个页签；选中时加边框。
    if page_index == 3:
        fb.rect(112, 3, 12, 12, NEON)
    fb.fill_rect(116, 5, 8, 8, GREEN if online else RED)
    fb.hline(2, 19, 124, NEON_DIM)


def ensure_stock_visible():
    """保证 selected 落在当前 4 行窗口内。"""
    global stock_offset
    if selected < stock_offset:
        stock_offset = selected
    elif selected >= stock_offset + 4:
        stock_offset = selected - 3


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

    if page_index == 3:
        if net_state is not None and netpage is not None:
            netpage.draw(net_ctx, net_state)
        else:
            fb.text("WIFI PAGE", 24, 54, DIM)
        return

    # 最多 8 只，屏幕只显示 4 行；旋转到边界时滚动。
    for slot in range(4):
        i = stock_offset + slot
        if i >= len(STOCKS):
            break
        name, code, symbol = STOCKS[i]
        row_y = 22 + slot * 26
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
        # 显示带市场前缀的完整代码，例如 SZ300750 / SH600519。
        fb.text(symbol.upper(), 5, row_y + 13, DIM)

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
    """优先连接 wifi.json；失败后 30 秒内不重复发起连接。"""
    global last_wifi_try
    try:
        wlan.active(True)
        if wlan.isconnected():
            return True
        now = time.ticks_ms()
        if last_wifi_try and time.ticks_diff(now, last_wifi_try) < 30000:
            return False
        last_wifi_try = now
        import wifi_store
        return wifi_store.auto_connect(wlan, WIFI_SSID, WIFI_PASS)
    except Exception as e:
        print("WiFi error:", e)
    return wlan.isconnected()


def fetch_quotes():
    """请求当前股票列表行情；合并请求缺失时逐只补请求。"""
    global online
    if not wifi_connect():
        online = False
        return False
    try:
        import webclient
        symbols = ",".join(item[2] for item in STOCKS)
        print("QUOTE REQ", symbols)
        body = webclient.http_get_bytes("qt.gtimg.cn", "/q=" + symbols)
        q = parse_quotes(body)

        # 合并请求偶尔会漏掉某只（尤其新加的基金/ETF），逐只补一次。
        for item in STOCKS:
            code = item[1]
            symbol = item[2]
            if code not in q:
                try:
                    one = webclient.http_get_bytes("qt.gtimg.cn", "/q=" + symbol)
                    q.update(parse_quotes(one))
                except Exception as e:
                    print("QUOTE missing", symbol, e)

        if not q:
            raise OSError("empty quote data")
        QUOTES.update(q)
        online = True
        print("QUOTE GOT", len(q), "OF", len(STOCKS))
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

# OLED 状态屏独立初始化；没有接屏时不影响主程序。
statusoled = None
try:
    import statusoled as _oled
    if _oled.init():
        statusoled = _oled
        print("OLED ready")
except Exception as e:
    print("OLED init skip:", e)
    statusoled = None

# 分时图模块需要的绘图环境和数据源。
# 只有按压进入分时图时才 import stockchart，减少启动内存。



def close_net():
    """离开网络页时卸载 netpage，释放界面内存。"""
    global net_state, netpage
    net_state = None
    try:
        del netpage
    except Exception:
        pass
    netpage = None
    sys.modules.pop("netpage", None)
    gc.collect()


ui_ctx = {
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
    "draw_name": draw_mixed_name,
    "draw_scaled": draw_text_scaled,
    "fmt_price": fmt_price,
    "fill_circle": fill_circle,
    "http_get": None,
    "stocks": STOCKS,
    "quotes": QUOTES,
    "fb_color": fb_color,
    "wlan": wlan,
}

chart_ctx = ui_ctx
clock_ctx = ui_ctx
more_ctx = ui_ctx
net_ctx = ui_ctx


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
    try:
        if clock_state is not None and clockpage is not None:
            clockpage.close(clock_state)
    except Exception:
        pass
    clock_state = None
    try:
        del clockpage
    except Exception:
        pass
    clockpage = None
    sys.modules.pop("clockx", None)
    sys.modules.pop("clockdraw", None)
    sys.modules.pop("clocknet", None)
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


def update_status_oled():
    """每秒刷新一次独立 OLED；失败不影响主界面。"""
    if statusoled is None:
        return
    try:
        page = "CHART" if view_mode == 1 else (
            "QUOTE" if page_index == 0 else
            "CLOCK" if page_index == 1 else
            "MORE" if page_index == 2 else "NET")
        try:
            connected = wlan.isconnected()
            ip = wlan.ifconfig()[0] if connected else "--"
            rssi = wlan.status("rssi") if connected else 0
        except Exception:
            connected = False
            ip = "--"
            rssi = 0
        temp = None
        hum = None
        if clock_state is not None:
            temp = clock_state.get("temp")
            hum = clock_state.get("hum")
        statusoled.tick(connected, ip, rssi, gc.mem_free(),
                        time.ticks_ms() // 1000, page, online, temp, hum)
    except Exception as e:
        print("OLED tick error:", e)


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
                    page_index = 3
                    selected = 0
                    stock_offset = 0
                elif new_selected >= len(STOCKS):
                    page_index = 1
                    selected = 0
                    stock_offset = 0
                else:
                    selected = new_selected
                    ensure_stock_visible()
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
                    import clockx as clockpage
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
                            stock_offset = max(0, len(STOCKS) - 4)
                        close_clock()
                        show_ui()
                    elif pressed:
                        clockpage.on_press(clock_ctx, clock_state)
                    if clock_state is not None:
                        clockpage.update(clock_ctx, clock_state)

        elif page_index == 2:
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
                    page_index = 3
                else:
                    page_index = 1
                show_ui()
            elif pressed:
                close_more()
                page_index = 0
                selected = 0
                stock_offset = 0
                press_ignore_until = time.ticks_ms() + 300
                show_ui()

        else:
            # 网络页：状态块作为第四个页签。
            if net_state is None:
                try:
                    gc.collect()
                    import netpage
                    net_state = netpage.open_page(net_ctx)
                except Exception as e:
                    print("NET error:", e)
                    net_state = None

            if net_state is not None:
                if netpage.is_busy(net_state):
                    if steps:
                        netpage.on_rotate(net_ctx, net_state, steps)
                    if pressed:
                        netpage.on_press(net_ctx, net_state)
                    netpage.update(net_ctx, net_state)
                else:
                    if steps:
                        close_net()
                        if steps > 0:
                            page_index = 0
                            selected = 0
                            stock_offset = 0
                        else:
                            page_index = 2
                        show_ui()
                    elif pressed:
                        netpage.on_press(net_ctx, net_state)
                    if net_state is not None:
                        netpage.update(net_ctx, net_state)

    update_status_oled()
    time.sleep_ms(5)
