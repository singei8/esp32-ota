# -*- coding: utf-8 -*-
# 极简 HTTP 客户端：只在需要行情/网页数据时加载。

import time
import socket

HTTP_TIMEOUT = 8


def decode_chunked(data):
    """解析 HTTP chunked 响应体。"""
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
    """发送 HTTP/1.0 GET，返回响应体 bytes；最多重试 2 次。"""
    last = None
    for attempt in range(2):
        try:
            infos = socket.getaddrinfo(host, 80)
            addr = infos[0][-1]
            for info in infos:
                if info[0] == socket.AF_INET:
                    addr = info[-1]
                    break
            s = socket.socket()
            s.settimeout(HTTP_TIMEOUT)
            chunks = []
            try:
                s.connect(addr)
                req = ("GET " + path + " HTTP/1.0\r\n"
                       + "Host: " + host + "\r\n"
                       + "User-Agent: ESP32\r\n"
                       + "Referer: http://finance.qq.com/\r\n"
                       + "Connection: close\r\n\r\n")
                s.send(req.encode())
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
            raw = b"".join(chunks)
            head, sep, body = raw.partition(b"\r\n\r\n")
            if not sep:
                raise OSError("bad http response")
            if b"transfer-encoding: chunked" in head.lower():
                body = decode_chunked(body)
            print("QUOTE HTTP OK", len(body))
            return body
        except Exception as e:
            last = e
            print("QUOTE HTTP retry", e)
            time.sleep(1)
    raise last