# -*- coding: utf-8 -*-
# 本地 WiFi 配置存储
#
# wifi.json 示例：
# {
#   "695a...": {"alias": "HOME", "password": "upzak666"},
#   "e58a...": {"alias": "OFFICE", "password": "abc12345"}
# }
#
# key 是 SSID 原始 bytes 的十六进制，避免中文编码问题。

import json
import time
import time

try:
    import ubinascii
except ImportError:
    import binascii as ubinascii

STORE_FILE = "wifi.json"


def key(ssid):
    """把 SSID bytes/str 统一转成十六进制字符串。"""
    if isinstance(ssid, str):
        ssid = ssid.encode("utf-8")
    return ubinascii.hexlify(ssid).decode()


def load():
    """读取本地配置；不存在或损坏时返回空字典。"""
    try:
        with open(STORE_FILE, "r") as f:
            data = json.loads(f.read())
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def save(data):
    """保存配置到设备本地文件。"""
    try:
        with open(STORE_FILE, "w") as f:
            f.write(json.dumps(data))
        print("WIFI STORE saved", len(data))
        return True
    except Exception as e:
        print("WIFI STORE save error:", e)
        return False


def get(data, ssid):
    """按 SSID 读取 alias/password。"""
    return data.get(key(ssid))


def remember(ssid, password, alias):
    """连接成功后保存一条 WiFi。"""
    data = load()
    data[key(ssid)] = {"alias": alias, "password": password}
    save(data)
    return data
def auto_connect(wlan, fallback_ssid, fallback_password):
    """优先连接 wifi.json 中保存的网络，失败再用 config.py。"""
    data = load()
    print("WIFI STORE count", len(data))
    if data:
        try:
            # 清掉上一次未完成的连接，避免 "sta is connecting"。
            try:
                wlan.disconnect()
            except Exception:
                pass
            time.sleep(1)
            nets = wlan.scan()
            best_ssid = None
            best_pass = None
            best_rssi = -999
            for net in nets:
                item = get(data, net[0])
                if item and item.get("password"):
                    if net[3] > best_rssi:
                        best_rssi = net[3]
                        best_ssid = net[0]
                        best_pass = item.get("password")
            if best_ssid is not None:
                print("WIFI auto saved")
                try:
                    wlan.disconnect()
                except Exception:
                    pass
                time.sleep(1)
                wlan.connect(best_ssid, best_pass)
                for _ in range(15):
                    if wlan.isconnected():
                        return True
                    time.sleep(1)
        except Exception as e:
            print("WIFI saved error:", e)

    try:
        try:
            wlan.disconnect()
        except Exception:
            pass
        time.sleep(1)
        wlan.connect(fallback_ssid, fallback_password)
        for _ in range(20):
            if wlan.isconnected():
                return True
            time.sleep(1)
    except Exception as e:
        print("WIFI fallback error:", e)
    return wlan.isconnected()