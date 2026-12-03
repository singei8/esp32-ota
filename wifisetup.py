# -*- coding: utf-8 -*-
# ESP32 网页配网模式
#
# 上电时如果没有可连接 WiFi，或者用户从状态页触发配网：
#   1. ESP32 开启开放热点 ESP32-Setup
#   2. 手机连接该热点
#   3. 浏览器打开 http://192.168.4.1
#   4. 网页列出周围 WiFi，手机键盘输入密码
#   5. 连接成功后保存 wifi.json 并重启
#
# 本模块只在配网模式加载，不进入主程序。

import network
import socket
import time
import machine
from machine import Pin
import wifi_store

try:
    import ubinascii
except ImportError:
    import binascii as ubinascii

AP_SSID = "ESP32-Setup"
AUTO_CLOSE_MS = 3 * 60 * 1000


def _html_escape(s):
    return (s.replace("&", "&amp;")
             .replace("<", "&lt;")
             .replace(">", "&gt;")
             .replace('"', "&quot;"))


def _decode_ssid(ssid):
    if isinstance(ssid, str):
        return ssid
    try:
        return ssid.decode("utf-8")
    except Exception:
        try:
            return ssid.decode("gbk")
        except Exception:
            return ubinascii.hexlify(ssid).decode()


def _short_alias(ssid):
    try:
        text = _decode_ssid(ssid)
        if text and all(32 <= ord(c) < 127 for c in text):
            return text[:8]
    except Exception:
        pass
    try:
        h = ubinascii.hexlify(ssid).decode().upper()
        return "WIFI-" + h[-4:]
    except Exception:
        return "WIFI"


def _scan_options(sta):
    try:
        nets = sta.scan()
    except Exception as e:
        print("SETUP scan error:", e)
        return ""
    lines = []
    seen = set()
    for net in nets:
        try:
            ssid = net[0]
            if not ssid:
                continue
            h = ubinascii.hexlify(ssid).decode()
            if h in seen:
                continue
            seen.add(h)
            label = _decode_ssid(ssid) + "  " + str(net[3]) + "dBm"
            lines.append('<option value="%s">%s</option>' % (h, _html_escape(label)))
        except Exception:
            continue
    return "\n".join(lines)


def _page(sta, error=""):
    options = _scan_options(sta)
    err = ""
    if error:
        err = '<p class="err">%s</p>' % _html_escape(error)
    html = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ESP32 WiFi 设置</title>
<style>
body{margin:0;background:#071018;color:#e8fbff;font-family:-apple-system,"Segoe UI",sans-serif}
.card{max-width:420px;margin:28px auto;padding:22px;background:#0d1b2a;border-radius:18px}
h1{font-size:22px;color:#5ee7ff;margin:0 0 6px}p{color:#9fc4d8}
select,input,button{width:100%;box-sizing:border-box;margin:8px 0;padding:12px;border-radius:10px;border:1px solid #24465c;background:#102a3c;color:#fff;font-size:16px}
button{background:#00c8ff;color:#001018;font-weight:700;border:0}
.err{color:#ff6b6b;background:#2a1620;padding:10px;border-radius:8px}
small{color:#7fa7bb}
</style></head><body><main class="card">
<h1>ESP32 WiFi 设置</h1>
<p>连接热点：<b>ESP32-Setup</b><br>打开地址：<b>192.168.4.1</b></p>
__ERROR__
<form method="post" action="/save">
<label>选择 WiFi</label>
<select name="ssid" required>__OPTIONS__</select>
<label>密码（支持字母、数字和符号，8-63 位）</label>
<input type="password" name="pass" maxlength="63" minlength="8" autocomplete="new-password" placeholder="支持 !@#$%^&*() 等符号">
<label>显示别名（可选，最多 8 个 ASCII 字符）</label>
<input type="text" name="alias" maxlength="8" placeholder="HOME / OFFICE">
<button type="submit">保存并连接</button>
</form>
<p><small>连接成功后 ESP32 会自动重启并连接此 WiFi。</small></p>
<p><a href="/stocks" style="color:#5ee7ff">股票设置</a></p>
</main></body></html>"""
    return html.replace("__ERROR__", err).replace("__OPTIONS__", options)



def _send(conn, body, status="200 OK"):
    data = body.encode("utf-8")
    head = ("HTTP/1.0 " + status + "\r\n"
            + "Content-Type: text/html; charset=utf-8\r\n"
            + "Cache-Control: no-store\r\n"
            + "Content-Length: " + str(len(data)) + "\r\n"
            + "Connection: close\r\n\r\n")
    try:
        conn.send(head.encode("utf-8") + data)
    except Exception:
        pass


def _unquote(s):
    out = bytearray()
    i = 0
    while i < len(s):
        c = s[i]
        if c == "+":
            out.append(32)
            i += 1
        elif c == "%" and i + 2 < len(s):
            try:
                out.append(int(s[i + 1:i + 3], 16))
            except Exception:
                pass
            i += 3
        else:
            out.append(ord(c))
            i += 1
    return bytes(out).decode("utf-8")


def _parse_form(body):
    result = {}
    for item in body.split("&"):
        if "=" in item:
            k, v = item.split("=", 1)
            result[k] = _unquote(v)
    return result


def _handle(conn, sta):
    conn.settimeout(5)
    raw = b""
    try:
        while b"\r\n\r\n" not in raw:
            chunk = conn.recv(512)
            if not chunk:
                break
            raw += chunk
    except Exception:
        _send(conn, "<h1>请求超时</h1>", "408 Request Timeout")
        return

    head, sep, body = raw.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    if not lines:
        return
    try:
        parts = lines[0].split()
        method = parts[0].decode()
        path = parts[1].decode()
    except Exception:
        return

    if path == "/favicon.ico":
        _send(conn, "", "204 No Content")
        return

    if (path.startswith("/stocks") or path.startswith("/add_stock")
            or path.startswith("/edit_stock") or path.startswith("/del_stock")
            or path.startswith("/restart")):
        length = 0
        for line in lines[1:]:
            if line.lower().startswith(b"content-length:"):
                try:
                    length = int(line.split(b":", 1)[1].strip())
                except Exception:
                    length = 0
        try:
            while len(body) < length:
                chunk = conn.recv(512)
                if not chunk:
                    break
                body += chunk
        except Exception:
            pass
        if path.startswith("/restart"):
            _send(conn, "<h1>ESP32 restarting</h1>")
            time.sleep(1)
            machine.reset()
            return
        try:
            import stockweb
            _send(conn, stockweb.handle(method, path, body))
        except Exception as e:
            print("STOCK error:", e)
            _send(conn, "<h1>股票设置失败</h1><p>" + _html_escape(str(e)) + "</p>")
        return
    if method == "POST" and path.startswith("/save"):
        length = 0
        for line in lines[1:]:
            if line.lower().startswith(b"content-length:"):
                try:
                    length = int(line.split(b":", 1)[1].strip())
                except Exception:
                    length = 0
        try:
            while len(body) < length:
                chunk = conn.recv(512)
                if not chunk:
                    break
                body += chunk
        except Exception:
            pass
        try:
            form = _parse_form(body.decode("utf-8"))
            h = form.get("ssid", "")
            ssid = ubinascii.unhexlify(h)
            password = form.get("pass", "")
            alias = form.get("alias", "").strip()
            if not ssid:
                raise Exception("请选择 WiFi")
            if not alias:
                alias = _short_alias(ssid)
            print("SETUP connect", _decode_ssid(ssid), "alias", alias)
            try:
                sta.disconnect()
            except Exception:
                pass
            sta.connect(ssid, password)
            for _ in range(20):
                if sta.isconnected():
                    break
                time.sleep(1)
            if sta.isconnected():
                wifi_store.remember(ssid, password, alias)
                _send(conn, "<h1>配置成功</h1><p>ESP32 正在重启并连接 WiFi。</p>")
                time.sleep(2)
                machine.reset()
                return
            _send(conn, _page(sta, "连接失败，请检查密码后重试"))
        except Exception as e:
            print("SETUP save error:", e)
            _send(conn, _page(sta, str(e)))
        return

    _send(conn, _page(sta))


def run():
    """启动 AP + HTTP 服务器；配置成功后重启。"""
    ap = network.WLAN(network.AP_IF)
    sta = network.WLAN(network.STA_IF)

    # ESP32 必须在 active(True) 之前设置 SSID；
    # 如果先启动再 config，部分固件会继续广播默认 SSID 或根本不更新。
    try:
        ap.active(False)
    except Exception:
        pass
    try:
        ap.config(essid=AP_SSID, authmode=network.AUTH_OPEN, channel=6)
    except Exception as e:
        print("SETUP AP config error:", e)
    ap.active(True)
    sta.active(True)

    print("SETUP AP", ap.config("essid"), "IP", ap.ifconfig()[0])

    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("0.0.0.0", 80))
    server.listen(5)
    # 非阻塞 accept：没有手机请求时也能持续扫描编码器按压。
    # setblocking(True) 在部分 MicroPython 上会让 accept 一直等，导致按键无反应。
    server.setblocking(False)
    button = Pin(25, Pin.IN, Pin.PULL_UP)
    last_activity = time.ticks_ms()

    while True:
        if button.value() == 0:
            time.sleep_ms(60)
            if button.value() == 0:
                print("SETUP stop by encoder")
                break

        conn = None
        try:
            conn, addr = server.accept()
        except OSError:
            pass

        if conn is not None:
            print("SETUP request", addr)
            try:
                _handle(conn, sta)
                last_activity = time.ticks_ms()
            except Exception as e:
                print("SETUP handle error:", e)
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        if time.ticks_diff(time.ticks_ms(), last_activity) > AUTO_CLOSE_MS:
            print("SETUP auto close: no activity")
            break

        time.sleep_ms(20)

    try:
        server.close()
    except Exception:
        pass
    try:
        ap.active(False)
    except Exception:
        pass
    try:
        sta.active(False)
    except Exception:
        pass
    print("SETUP AP closed, rebooting to app")
    # 配网取消后不要在同一轮继续加载 app：
    # AP/HTTP/wifisetup 模块占着内存，直接加载 app 会 32KB 分配失败。
    # 写 skip_setup.flag 后重启，下一次 main 跳过配网检查，干净启动 app。
    try:
        with open("skip_setup.flag", "w") as f:
            f.write("1")
    except Exception:
        pass
    time.sleep(1)
    machine.reset()
