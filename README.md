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