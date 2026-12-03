# -*- coding: utf-8 -*-
import stockcfg


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _unquote(s):
    out = bytearray()
    i = 0
    while i < len(s):
        c = s[i]
        if c == "+":
            out.append(32); i += 1
        elif c == "%" and i + 2 < len(s):
            try: out.append(int(s[i + 1:i + 3], 16))
            except Exception: pass
            i += 3
        else:
            out.append(ord(c)); i += 1
    return bytes(out).decode("utf-8")


def _form(body):
    d = {}
    for item in body.split("&"):
        if "=" in item:
            k, v = item.split("=", 1); d[k] = _unquote(v)
    return d


def _item(form):
    code = form.get("code", "").strip()
    market = form.get("market", "").strip().lower()
    name = form.get("name", "").strip()
    alias = form.get("alias", "").strip()
    if len(code) != 6 or not code.isdigit(): raise Exception("代码必须是6位数字")
    if market not in ("sh", "sz"): raise Exception("市场必须是SH或SZ")
    if not name: raise Exception("完整名称不能为空")
    if not alias: alias = name[:6]
    if len(alias) > 6: raise Exception("显示名称不能超过6个字符")
    return {"code": code, "market": market, "name": name, "alias": alias}


def page(msg=""):
    try:
        with open("stock.html", "r") as f:
            html = f.read()
    except Exception:
        html = "<html><body>stock.html missing</body></html>"
    zh = {
        "duplicate code": "重复的股票代码",
        "max 8 stocks": "最多只能保存8只",
        "added; restart to apply": "已添加，重启后生效",
        "edited; restart to apply": "已修改，重启后生效",
        "deleted; restart to apply": "已删除，重启后生效",
        "bad index": "股票索引无效",
        "keep at least one": "至少保留一只股票",
    }
    if msg:
        msg = zh.get(msg, msg)
    msg_html = '<div class="msg">' + _esc(msg) + '</div>' if msg else ""
    rows = []
    for idx, item in enumerate(stockcfg.load_raw()):
        sh = " selected" if item["market"] == "sh" else ""
        sz = " selected" if item["market"] == "sz" else ""
        rows.append(
            '<section class="stock"><div class="head">股票 ' + str(idx + 1) + '</div>'
            '<form method="post" action="/edit_stock">'
            '<input type="hidden" name="idx" value="' + str(idx) + '">'
            '<div class="grid">'
            '<label>代码<input name="code" inputmode="numeric" pattern="[0-9]*" maxlength="6" value="' + _esc(item["code"]) + '"></label>'
            '<label>市场<select name="market"><option value="sh"' + sh + '>SH</option><option value="sz"' + sz + '>SZ</option></select></label>'
            '<label class="full">完整名称<input name="name" maxlength="40" value="' + _esc(item["name"]) + '"></label>'
            '<label class="full">显示名称（最多6字符）<input name="alias" maxlength="6" value="' + _esc(item["alias"]) + '"></label>'
            '</div><button type="submit">保存修改</button></form>'
            '<a href="/del_stock?idx=' + str(idx) + '"><button class="del" type="button">删除这只股票</button></a>'
            '</section>'
        )
    return html.replace("__MSG__", msg_html).replace("__ROWS__", "".join(rows))


def handle(method, path, body):
    data = stockcfg.load_raw()
    if method == "POST" and path.startswith("/add_stock"):
        item = _item(_form(body.decode("utf-8")))
        for old in data:
            if old["code"] == item["code"] and old["market"] == item["market"]:
                return page("duplicate code")
        if len(data) >= 8: return page("max 8 stocks")
        data.append(item)
        stockcfg.save_raw(data)
        return page("added; restart to apply")
    if method == "POST" and path.startswith("/edit_stock"):
        form = _form(body.decode("utf-8"))
        try: idx = int(form.get("idx", "-1"))
        except Exception: idx = -1
        if idx < 0 or idx >= len(data): return page("bad index")
        item = _item(form)
        for j, old in enumerate(data):
            if j != idx and old["code"] == item["code"] and old["market"] == item["market"]:
                return page("duplicate code")
        data[idx] = item
        stockcfg.save_raw(data)
        return page("edited; restart to apply")
    if path.startswith("/del_stock"):
        try: idx = int(path.split("idx=", 1)[1].split("&", 1)[0])
        except Exception: idx = -1
        if idx < 0 or idx >= len(data): return page("bad index")
        if len(data) <= 1: return page("keep at least one")
        del data[idx]
        stockcfg.save_raw(data)
        return page("deleted; restart to apply")
    return page()