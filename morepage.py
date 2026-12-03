# -*- coding: utf-8 -*-
# 更多页：直接显示用户提供的微信二维码
#
# qr.bin 格式：
#   第 1 字节：宽度 128
#   第 2 字节：高度 128
#   后续字节：1-bit 点阵，每字节 8 个点，1=绿色，0=白色
#
# 只有进入更多页时才加载本模块；离开后卸载。

def draw(ctx):
    fb = ctx["fb"]
    tft = ctx["tft"]
    W = ctx["W"]
    H = ctx["H"]
    WHITE = ctx["WHITE"]
    GREEN = ctx["GREEN"]

    # 全屏白底，二维码按 1-bit 点阵逐行画成绿色块。
    fb.fill_rect(0, 0, W, H, WHITE)

    try:
        with open("qr.bin", "rb") as f:
            data = f.read()
        w = data[0]
        h = data[1]
        bits = data[2:]
    except Exception as e:
        print("QR error:", e)
        fb.text("QR MISSING", 24, 60, ctx["DIM"])
        tft.show_buffer(0, 0, W, H, ctx["frame_buf"])
        return

    for row in range(h):
        col = 0
        while col < w:
            idx = row * w + col
            if bits[idx >> 3] & (0x80 >> (idx & 7)):
                start = col
                while col < w:
                    idx2 = row * w + col
                    if not (bits[idx2 >> 3] & (0x80 >> (idx2 & 7))):
                        break
                    col += 1
                fb.fill_rect(start, row, col - start, 1, GREEN)
            else:
                col += 1

    tft.show_buffer(0, 0, W, H, ctx["frame_buf"])