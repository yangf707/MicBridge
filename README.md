# MicBridge

> 把你的手机变成电脑的无线 / USB 麦克风 —— 免安装手机 App，打开浏览器扫码即用。

**MicBridge** 是一款面向 Windows 的轻量化音频桥接工具，可将 Android 或 iPhone 手机采集的麦克风音频实时传输至电脑，配合免费虚拟声卡 **VB-Cable** 即可作为 Windows 系统级 **「输入设备（麦克风）」** 使用，直接用于微信、QQ、腾讯会议、Discord、OBS、游戏语音及 Windows 语音输入。

📖 **详细步骤请参阅**：[完整使用说明 (使用说明.md)](./使用说明.md) ｜ 📦 **安装包下载**：[GitHub Releases](https://github.com/yangf707/MicBridge/releases)

---

## 核心特性

- **免安装手机端（跨平台通用）**
  - 直接使用 Android / iPhone 手机浏览器即可开始传音，无需在手机安装任何第三方 App。
  - 基于 `AudioWorklet`（自动回退 `ScriptProcessorNode`）低延迟采集单声道 16-bit PCM 音频流。
  - 支持断线自动重连、屏幕常亮保活（Wake Lock）、电脑与手机双向同步静音状态。
- **Wi-Fi 与 Android USB 双连接模式**
  - **Wi-Fi 扫码直连**：自动生成本地 Root CA 与含本机动态 IP 的 HTTPS 证书（满足移动浏览器麦克风安全上下文要求），二维码内嵌 6 位安全配对码防未授权接入。
  - **Android USB 数据线直连**：集成 `adb reverse` 本地回环转发（`127.0.0.1:8765`），零 Wi-Fi 干扰、更低延迟且无需任何 HTTPS 证书提示。
- **实时人声处理引擎 (DSP)**
  - 连续分数相位重采样（自动适配 iPhone 44.1 kHz → 电脑 48 kHz）与线程安全抖动缓冲（30 / 60 / 120 ms，支持欠载平滑淡出与时钟漂移保护）。
  - 二阶 Butterworth 高通滤波（80 / 120 Hz），有效滤除碰麦低频震动与交流嗡声。
  - 低延迟 STFT 谱减降噪（轻度 / 标准 / 强力 / 关闭），抑制风扇、空调等环境底噪。
  - 可选噪声门、输入增益调节（`-12 dB` ~ `+24 dB`）、软限幅防爆音、啸叫风险与削波检测、5 ms 无爆音静音斜坡。
- **极简桌面控制体验**
  - 无黑框独立 GUI 程序（`Windows GUI` 子系统），使用原生 Windows API 查询网卡，零子进程闪烁。
  - 浅色双卡片极简界面（主界面仅保留扫码/USB 连接与音量控制，专业调节收敛至「高级设置」弹窗）。
  - 系统托盘常驻、多状态图标指示、可自定义 Windows 全局静音快捷键（自动避让冲突热键）。

---

## 工作原理

```text
┌─────────────────────┐        HTTPS / WSS (Wi-Fi)        ┌────────────────────────────────────┐
│  手机浏览器麦克风    │  ───────────────────────────────►  │  MicBridge (Windows GUI)           │
│  (Android / iPhone) │        或 HTTP / WS (USB ADB)      │  重采样 → 高通 → 降噪 → 增益/限幅    │
└─────────────────────┘                                   └─────────────────┬──────────────────┘
                                                                            │ 输出至 CABLE Input
                                                                            ▼
┌─────────────────────┐                                   ┌────────────────────────────────────┐
│ 微信/腾讯会议/OBS 等 │  ◄─── 选择麦克风输入设备 ────────── │  VB-Cable 虚拟声卡 (CABLE Output)   │
└─────────────────────┘                                   └────────────────────────────────────┘
```

---

## 快速开始

### 1. 直接运行打包程序（推荐）

1. 前往本仓库的 [Releases](https://github.com/yangf707/MicBridge/releases) 页面下载最新 **`1.2.exe`**（独立可执行文件，无需配置 Python 环境，无命令行黑框）。
2. 双击运行 **`1.2.exe`**。
3. 如软件提示未检测到虚拟麦克风驱动，请按提示下载并安装官方免费的 [VB-Cable](https://vb-audio.com/Cable/)（安装后需重启一次电脑）。
4. 手机与电脑在同一局域网下扫码打开页面（或用 Android 数据线走 USB 模式），点击 **「开始传输」** 即可。

> 详细图文步骤、iPhone / Android 证书处理、常见软件设置及排错请查看：[使用说明.md](./使用说明.md)

### 2. 从源码运行与自行打包

环境要求：Windows 10 / 11，Python 3.10+（已测试 Python 3.13）。

```powershell
# 1. 克隆仓库并安装依赖
git clone https://github.com/yangf707/MicBridge.git
cd MicBridge
pip install -r requirements.txt

# 2. 启动图形界面（无控制台窗口使用 pythonw）
pythonw main.py

# 3. 运行单元测试
python -m unittest discover -s tests -v

# 4. 自行打包为独立 .exe（输出到 1.2\1.2.exe）
.\build_exe.ps1 -Version 1.2
```

---

## 目录结构

```text
MicBridge/
├── main.py                  # 程序入口（单实例互斥锁、DPI 适配、启动主窗口）
├── requirements.txt         # Python 运行依赖
├── build_exe.ps1            # PyInstaller 单文件无控制台打包脚本
├── MicBridge.spec           # PyInstaller 打包配置
├── start.bat                # 快捷启动脚本
├── README.md                # 项目介绍文档
├── 使用说明.md               # 详细安装、连接与排错使用指南
├── assets/                  # 应用图标资源
├── src/
│   ├── config.py            # 配置持久化 (~/.micbridge/config.json) 与 Win32 原生网卡枚举
│   ├── certs.py             # 本地 Root CA 与动态 IP SAN 证书签发
│   ├── dsp.py               # 高通滤波、STFT 谱减降噪、噪声门、软限幅、啸叫检测
│   ├── audio_engine.py      # 分数重采样、抖动缓冲与 PortAudio/sounddevice 输出引擎
│   ├── server.py            # aiohttp 双端口服务（Wi-Fi HTTPS + USB 本地 HTTP）与 WebSocket
│   ├── adb_helper.py        # Android ADB 探测、设备列表与 reverse 端口转发
│   ├── hotkey.py            # Windows 全局静音热键 (RegisterHotKey)
│   ├── icons.py             # 动态状态图标与二维码生成
│   ├── ui/                  # PyQt5 极简桌面界面、音量条、高级设置弹窗
│   └── web/                 # 手机浏览器移动端采集前端 (HTML/CSS/JS/AudioWorklet)
└── tests/                   # 单元测试（配置、DSP、音频引擎、WebSocket 服务）
```

---

## 技术栈

- **桌面端界面**：PyQt5、Pillow、qrcode
- **网络与安全**：aiohttp（HTTPS / WSS + Loopback HTTP）、cryptography（EC P-256 本地 CA 与动态 SAN 证书）
- **音频与信号处理**：sounddevice（PortAudio WASAPI/DirectSound）、NumPy（实时 DSP 链路）
- **打包分发**：PyInstaller（Windows GUI 单文件打包）
