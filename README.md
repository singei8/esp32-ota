# ESP32 OTA GitHub Pages 文件站

这个目录用于 GitHub Pages 静态托管，给 ESP32 下载 OTA 文件。

## 文件说明

- `version.json`：ESP32 读取的版本清单
- `app.py`：实际业务程序（股票行情）
- `stockfont.py`：股票中文字库
- `st7735.py`：屏幕底层驱动
- `ili9163.py`：ILI9163C 初始化
- `heartbeat.py`：板载 LED 心跳
- `build_manifest.py`：本地生成 version.json
- `config.example.py`：WiFi 配置模板

## 重要安全说明

**不要把真实 `config.py` 上传到 GitHub。**

`app.py` 通过：

```python
from config import WIFI_SSID, WIFI_PASS
```

读取 WiFi 信息。  
真实 `config.py` 只放在 ESP32 设备上：

```python
WIFI_SSID = "你的WiFi名称"
WIFI_PASS = "你的WiFi密码"
```

## 生成版本清单

修改 `app.py` 等文件后，在本地运行：

```powershell
python build_manifest.py
```

或者指定版本号：

```powershell
python build_manifest.py 20261203-1
```

## 上传到 GitHub

1. 在 GitHub 新建一个公开仓库，例如 `esp32-ota`
2. 把本目录内容上传到仓库根目录
3. 进入仓库 Settings -> Pages
4. Source 选择 `Deploy from a branch`
5. Branch 选择 `main`，目录选择 `/ (root)`
6. 保存后等待 GitHub Pages 发布

发布后的地址类似：

```text
https://你的用户名.github.io/esp32-ota/version.json
```

## ESP32 端地址

把 OTA 基地址设置成：

```text
https://你的用户名.github.io/esp32-ota/
```

设备端再请求：

```text
https://你的用户名.github.io/esp32-ota/version.json
```

## 注意

- GitHub Pages 是公开的，任何人都能下载这些文件
- 不要把 WiFi 密码、Token、私钥写进 OTA 文件
- GitHub Pages 在国内访问可能不稳定
- ESP32 无 PSRAM，HTTPS 握手可能比较吃内存，先测试小文件
## 设备端文件

除了本目录里的 OTA 文件，ESP32 设备上还需要：

```text
main.py      启动器：检查 OTA，然后启动 app
ota.py       OTA 下载、校验、替换
config.py    WiFi 账号密码，绝对不要上传公开仓库
```

首次部署需要 USB 上传：

```text
st7735.py
ili9163.py
stockfont.py
heartbeat.py
app.py
ota.py
main.py
config.py
```

其中 `app.py` 以后可以通过 OTA 更新。

## 更新流程

1. 修改本目录的 `app.py`
2. 运行 `python build_manifest.py`
3. 把 `app.py` 和 `version.json` 上传到 GitHub
4. ESP32 开机或每 10 分钟检查一次
5. 发现新版本后自动下载、校验、替换、重启
## EC11 旋转编码器

接线：

```text
EC11 VCC -> 3V3
EC11 GND -> GND
EC11 C   -> GND
EC11 A   -> GPIO32
EC11 B   -> GPIO33
EC11 SW  -> GPIO25
```

操作：

- 旋转：上下切换选中股票
- 按压：确认当前选择，行底部显示绿色短线
- 右侧 8x8 色块：绿色联网正常，红色断网

设备端需要多上传一个：

```text
ec11.py
```

如果需要调整旋转方向，在 `ec11.py` 初始化时传 `reverse=True`，或在 `app.py` 中交换 A/B 接线定义。
## 当日分时图

股票列表界面：

- 旋转 EC11：切换选中股票
- 按压 EC11：进入当前股票的当日分时图

分时图界面：

- 显示股票名称、当前价、涨跌幅
- 显示最高价、最低价
- 灰色虚线：昨收价
- 折线：09:30～11:30、13:00～15:00 的分钟价格
- 白色竖线：编码器光标
- 底部显示光标对应的时间和价格
- 旋转 EC11：左右移动光标
- 按压 EC11：返回股票列表
- 每 30 秒自动刷新分时数据

数据源：

```text
http://web.ifzq.gtimg.cn/appstock/app/minute/query?code=sh600519
```
## 内存修复：shared.py

128x128 RGB565 整屏缓冲区需要 32768 字节连续内存。

为了避免 OTA 状态屏释放后出现内存碎片，新增：

```text
shared.py
```

它会在 `main.py` 启动时、OTA 状态屏初始化之前先申请整屏缓冲区，`app.py` 直接复用。

所以这个文件必须通过 USB 上传一次：

```text
main.py
shared.py
app.py
```

`shared.py` 不参与 OTA。
## 内存优化说明

截至版本 `20261202-234342`：

- `main.py` 在 OTA 前预申请 32KB 整屏缓冲区
- `app.py` 通过 `shared.py` 复用，不再第二次申请 32KB
- `app.py` 不再 import `ota`，避免 TLS/ussl/hashlib 模块长期占内存
- OTA 只在开机阶段检查；需要检查更新时重启 ESP32
- `main.py` 在启动 app 前释放 OTA 界面、字库、ussl/hashlib 等模块

因此本次必须 USB 上传：

```text
main.py
shared.py
app.py
```

以后普通 `app.py` 更新仍可走 OTA。
## 最新内存方案（20261202-234817）

`shared.py` 预分配方案已废弃，不需要再上传 `shared.py`。

最新方案：

- `main.py` 先完成 OTA 检查
- 释放 OTA 界面、字库、ussl/hashlib 等模块
- `app.py` 自己申请 32KB 整屏缓冲区
- 分时图代码移到 `stockchart.py`
- `app.py` 只在按压进入分时图时才 `import stockchart`
- 返回列表时卸载 stockchart，释放分时图内存

因此 USB 需要上传：

```text
main.py
app.py
stockchart.py
```

如果设备里还留着旧的 `shared.py`，可以删除，不影响新版本。

GitHub 需要上传：

```text
app.py
stockchart.py
version.json
```
## 分时数据源修正（20261202-235339）

腾讯分时接口 `web.ifzq.gtimg.cn` 会返回 302 跳转到 HTTPS，ESP32 的轻量 HTTP 客户端没有跟随跳转，所以界面显示 NO DATA。

现已改用东方财富 HTTP 接口：

```text
http://push2.eastmoney.com/api/qt/stock/trends2/get
```

数据字段：

- 时间
- 开盘
- 收盘
- 最高
- 最低
- 昨收
- 241 个当日分钟点

新版分时图使用 `stockchart.py` 解析该接口。