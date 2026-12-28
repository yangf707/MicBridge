# MicBridge

> 把你的手机变成电脑的无线 / USB 麦克风 —— 免安装手机 App，打开浏览器扫码即用。

**MicBridge** 是一款面向 Windows 的轻量化音频桥接工具，可将 Android 或 iPhone 手机采集的麦克风音频实时传输至电脑，配合免费虚拟声卡 **VB-Cable** 即可作为 Windows 系统级 **「输入设备（麦克风）」** 使用，直接用于微信、QQ、腾讯会议、Discord、OBS、游戏语音及 Windows 语音输入。

📖 **详细步骤请参阅**：[完整使用说明 (使用说明.md)](./使用说明.md) ｜ 📦 **安装包下载**：[GitHub Releases](https://github.com/yangf707/MicBridge/releases)

---

## 核心特性

- **免安装手机端（跨平台通用）**
  - 直接使用 Android / iPhone 手机浏览器即可开始传音，无需在手机安装任何第三方 App。
  - 基于 `AudioWorklet`（自动回退 `ScriptProcessorNode`）低延迟采集单声道 16-bit PCM 音频流。
  - 手机网页内置 **「通话清晰 / 原声唱歌 / 远距拾音」** 场景预设、断线自动重连、屏幕常亮保活、电脑与手机双向同步静音，以及一键 **「销毁配对」** 按钮（断开并作废当前配对码）。
- **Wi-Fi 与 Android USB 双连接模式**
  - **Wi-Fi 扫码直连**：自动生成本地 Root CA 与含本机动态 IP 的 HTTPS 证书，二维码内嵌 6 位安全配对码，手机端读取后自动抹除地址栏参数防泄露。
  - **Android USB 数据线直连**：集成 `adb reverse` 本地回环转发（`127.0.0.1:8765`），零 Wi-Fi 干扰、更低延迟且无需任何 HTTPS 证书提示；支持「仅 USB 安全模式」彻底关闭无线端口。
- **实时人声处理引擎 (DSP) 与 3 秒试音**
  - 连续分数相位重采样（自动适配 iPhone 44.1 kHz → 电脑 48 kHz）与线程安全抖动缓冲（30 / 60 / 120 ms，支持欠载平滑淡出与时钟漂移保护）。
  - 二阶 Butterworth 高通滤波（80 / 120 Hz）、低延迟 STFT 谱减降噪（轻度 / 标准 / 强力 / 关闭）、可选噪声门、输入增益调节（`-12 dB` ~ `+24 dB`）、软限幅防爆音、啸叫与削波检测、5 ms 无爆音静音斜坡。
  - 主界面内置 **「试音 3 秒」**：先采音 3 秒再回放到电脑耳机/扬声器，无需打通话即可确认音质且避免啸叫。
- **极简界面、极速启动与安全加固**
  - 浅色双卡片极简 GUI（无任何 cmd / Python 黑框），目录免解压极速启动，支持开机静默隐藏到托盘、全局静音快捷键与一键 **网络/防火墙/声卡诊断**。
  - Wi-Fi 默认仅绑定当前选中网卡（不暴露 VPN 网卡），具备 5 次错误锁定 120 秒防爆破、WebSocket `Origin`/`Host` 校验、防抢占会话锁定、每次启动自动换码及 HTTP 安全响应头。
  - 内置 **「一键安装驱动」**：新电脑无需提前下载 VB-Cable，点击后自动从官方源下载、安全解压并校验 Windows 数字签名后拉起安装。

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

### 1. 直接运行最新版 MicBridge（推荐）

1. 可直接下载 `main` 分支内的 **`MicBridge/`** 目录（或在仓库右上角 `Code → Download ZIP` 下载后运行里面的 `MicBridge\MicBridge.exe`），也可前往 [GitHub Releases](https://github.com/yangf707/MicBridge/releases) 下载 **`MicBridge.zip`**。
2. 双击运行 **`MicBridge.exe`**（免解压秒开、无命令行黑框；如需核对完整性可校验同目录 `SHA256SUMS.txt`）。
3. 如电脑尚未安装虚拟麦克风驱动，直接点击界面里的 **「一键安装驱动」**，软件会自动从 [VB-Cable 官网](https://vb-audio.com/Cable/) 下载、校验数字签名并拉起官方安装程序（装完重启一次电脑即可）。
4. 手机扫码打开页面（或用 Android 数据线走 USB 模式），点击 **「开始传输」**；可随时点击界面上的 **「试音 3 秒」** 验证收音效果。

> 详细安装、连接、软件配置与排错指南请看：[使用说明.md](./使用说明.md)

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

# 4. 打包免解压目录版（输出到 MicBridge\MicBridge.exe）
.\build_exe.ps1 -Version MicBridge
```

---

## 版本与分支说明

| 分支 / 版本 | 说明 | 包含安装包 |
| :--- | :--- | :--- |
| **`main`（MicBridge 最新版）** | 极简界面 + 一键安装驱动 + 安全加固 + 免解压秒开 + 试音与诊断 | 仓库 `MicBridge/` 目录（含 `MicBridge.exe`）与 [Release v1.4](https://github.com/yangf707/MicBridge/releases/tag/v1.4) |
| **`MicBridge1.3`** | 新增界面一键在线下载、签名校验与安装 VB-Cable 驱动 | `1.3.exe` 与 [Release v1.3](https://github.com/yangf707/MicBridge/releases/tag/v1.3) |
| **`MicBridge1.2`** | 重构为浅色极简双卡片界面与高级设置弹窗 | `1.2.exe` 与 [Release v1.2](https://github.com/yangf707/MicBridge/releases/tag/v1.2) |
| **`MicBridge1.1`** | 早期深色界面归档版本（单文件无黑框初版） | `1.1.exe` 与 [Release v1.1](https://github.com/yangf707/MicBridge/releases/tag/v1.1) |

---

## 目录结构

```text
MicBridge/
├── main.py                  # 程序入口（单实例互斥锁、DPI 适配、静默托盘参数 --minimized）
├── requirements.txt         # Python 运行依赖
├── build_exe.ps1            # PyInstaller 打包与 SHA256SUMS.txt 生成脚本
├── MicBridge.spec           # PyInstaller 打包配置（支持目录极速版与单文件版）
├── start.bat                # 快捷启动脚本
├── README.md                # 项目介绍文档
├── 使用说明.md               # 详细安装、连接、安全设置与排错指南
├── assets/                  # 应用图标资源
├── src/
│   ├── config.py            # 配置持久化 (~/.micbridge/config.json)、ACL 收紧与原生网卡枚举
│   ├── certs.py             # 本地 Root CA 与动态 IP SAN 证书签发
│   ├── dsp.py               # 高通滤波、STFT 谱减降噪、噪声门、软限幅、啸叫检测
│   ├── audio_engine.py      # 分数重采样、抖动缓冲、3 秒试音回放与 PortAudio 输出引擎
│   ├── server.py            # 加固版 aiohttp 双端口服务（防爆破、Origin 校验、防抢占、安全头）
│   ├── driver_installer.py  # VB-Cable 官方驱动自动下载、安全解压与 WinVerifyTrust 签名校验
│   ├── adb_helper.py        # Android ADB 探测、设备列表与 reverse 端口转发
│   ├── autostart.py         # Windows 开机静默自启 (HKCU Run)
│   ├── diagnostics.py       # 一键网络、防火墙、声卡与 ADB 环境诊断
│   ├── hotkey.py            # Windows 全局静音热键 (RegisterHotKey)
│   ├── icons.py             # 动态状态图标与二维码生成
│   ├── ui/                  # PyQt5 极简桌面界面、高级设置弹窗、诊断弹窗
│   └── web/                 # 手机浏览器采集前端（场景预设、销毁配对、AudioWorklet）
└── tests/                   # 单元测试（配置、DSP、引擎、安全服务、驱动安装器、自启与诊断）
```

---

## 技术栈

- **桌面端界面**：PyQt5、Pillow、qrcode
- **网络与安全**：aiohttp（HTTPS / WSS + Loopback HTTP）、cryptography（EC P-256 本地 CA 与动态 SAN 证书）、WinVerifyTrust Authenticode 校验
- **音频与信号处理**：sounddevice（PortAudio WASAPI/DirectSound）、NumPy（实时 DSP 链路）
- **打包分发**：PyInstaller（Windows GUI 免解压目录版）
