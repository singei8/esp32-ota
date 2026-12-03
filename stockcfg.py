# -*- coding: utf-8 -*-
# 股票列表本地配置：最多 8 只。
#
# stocks.json 示例：
# [
#   {"code":"300750","market":"sz","name":"宁德时代","alias":"宁德"}
# ]

import json

STORE_FILE = "stocks.json"

DEFAULT_RAW = [
    {"code": "300750", "market": "sz", "name": "宁德时代", "alias": "宁德"},
    {"code": "515880", "market": "sh", "name": "通信ETF国泰", "alias": "通信ETF"},
    {"code": "603225", "market": "sh", "name": "新凤鸣", "alias": "新凤鸣"},
    {"code": "600519", "market": "sh", "name": "贵州茅台", "alias": "茅台"},
]


def _clean(item):
    try:
        code = str(item.get("code", "")).strip()
        market = str(item.get("market", "")).strip().lower()
        name = str(item.get("name", "")).strip()
        alias = str(item.get("alias", "")).strip()
        if len(code) != 6 or not code.isdigit():
            return None
        if market not in ("sh", "sz"):
            return None
        if not name:
            return None
        if not alias:
            alias = name[:6]
        if len(alias) > 6:
            alias = alias[:6]
        return {"code": code, "market": market, "name": name, "alias": alias}
    except Exception:
        return None


def load_raw():
    """读取原始股票配置；损坏或为空时回退默认 4 只。"""
    try:
        with open(STORE_FILE, "r") as f:
            data = json.loads(f.read())
        out = []
        for item in data:
            clean = _clean(item)
            if clean is not None:
                out.append(clean)
            if len(out) >= 8:
                break
        if out:
            return out
    except Exception:
        pass
    return [dict(x) for x in DEFAULT_RAW]


def save_raw(data):
    """保存股票配置，最多 8 只。"""
    clean = []
    for item in data[:8]:
        c = _clean(item)
        if c is not None:
            clean.append(c)
    if not clean:
        return False
    try:
        with open(STORE_FILE, "w") as f:
            f.write(json.dumps(clean))
        return True
    except Exception as e:
        print("STOCKCFG save error:", e)
        return False


def load_stocks():
    """返回 app 绘制需要的 (alias, code, symbol)。"""
    out = []
    for item in load_raw():
        out.append((item["alias"], item["code"], item["market"] + item["code"]))
    return out