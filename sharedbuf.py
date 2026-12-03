# -*- coding: utf-8 -*-
# 共享整屏 framebuf：必须在加载 app 代码之前申请。
# 128x128 RGB565 = 32768 字节。

import gc
import framebuf

gc.collect()
frame_buf = bytearray(128 * 128 * 2)
fb = framebuf.FrameBuffer(frame_buf, 128, 128, framebuf.RGB565)