# -*- coding: utf-8 -*-
# 生成 OTA 版本清单 version.json。
#
# 作用：
#   1. 计算 OTA 文件的 SHA256 和大小
#   2. 生成 ESP32 端要读取的版本清单
#
# 用法：
#   python build_manifest.py
#   python build_manifest.py 20261203-1
#
# 不传版本号时，使用当前时间生成版本号。

import hashlib
import json
import os
import sys
import datetime

BASE = os.path.dirname(os.path.abspath(__file__))

# 需要参与 OTA 的文件。config.py 不放在这里，因为它包含 WiFi 密码。
FILES = [
    "app.py",
    "stockfont.py",
    "st7735.py",
    "ili9163.py",
    "heartbeat.py",
    "ec11.py",
    "stockchart.py",
    "clockfont.py",
    "clockx.py",
    "clockdraw.py",
    "clocknet.py",
    "morepage.py",
    "netpage.py",
    "wifi_store.py",
    "wifisetup.py",
    "webclient.py",
    "sharedbuf.py",
    "statusoled.py",
    "stockcfg.py",
    "stockweb.py",
    "stock.html",
    "aliasfont.py",
    "aliasfont.bin",
]


def sha256_file(path):
    """分块计算文件 SHA256，避免一次读入整个文件。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def main():
    if len(sys.argv) > 1:
        version = sys.argv[1]
    else:
        version = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")

    files = []
    for name in FILES:
        path = os.path.join(BASE, name)
        if not os.path.exists(path):
            raise SystemExit("missing file: " + name)
        files.append({
            "name": name,
            "size": os.path.getsize(path),
            "sha256": sha256_file(path),
        })

    manifest = {
        "version": version,
        "files": files,
    }

    out = os.path.join(BASE, "version.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print("written:", out)
    print("version:", version)
    for item in files:
        print(item["name"], item["size"], item["sha256"])


if __name__ == "__main__":
    main()