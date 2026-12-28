from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from typing import List, Optional

from .adb_helper import find_adb_executable, list_devices
from .audio_engine import AudioOutputDevice, is_vb_cable_input, list_output_devices
from .config import NetworkInterface

try:
    import sounddevice as sd
except Exception:
    sd = None  # type: ignore[assignment]


@dataclass
class DiagnosticItem:
    title: str
    status: str  # "ok" | "warn" | "error"
    detail: str
    hint: str = ""


def check_firewall_rule(port: int) -> tuple[str, str]:
    if sys.platform != "win32":
        return "ok", "非 Windows 系统跳过防火墙规则检查"
    rule_name = f"MicBridge HTTPS {port}"
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4,
            creationflags=creationflags,
        )
        if proc.returncode == 0 and rule_name.lower() in proc.stdout.lower():
            return "ok", f"已存在防火墙放行规则「{rule_name}」（TCP {port}）"
        return "warn", f"未检测到放行规则「{rule_name}」，局域网手机可能被 Windows 防火墙拦截"
    except Exception as exc:
        return "warn", f"无法查询防火墙状态：{exc}"


def _default_input_device_name() -> str:
    if sd is None:
        return ""
    try:
        idx = sd.default.device[0]
        if idx is None or idx < 0:
            return ""
        info = sd.query_devices(idx)
        return str(info.get("name", ""))
    except Exception:
        return ""


def run_diagnostics(
    *,
    iface: NetworkInterface,
    https_port: int,
    usb_port: int,
    https_ready: bool,
    usb_ready: bool,
    wifi_enabled: bool,
    current_device: Optional[AudioOutputDevice],
    adb_custom_path: str = "",
) -> List[DiagnosticItem]:
    items: List[DiagnosticItem] = []

    # 1. Server ports
    if not wifi_enabled:
        items.append(
            DiagnosticItem(
                title="监听服务状态",
                status="ok" if usb_ready else "error",
                detail=f"当前为「仅 USB 模式」，本地端口 127.0.0.1:{usb_port} {'正常' if usb_ready else '未就绪'}",
                hint="" if usb_ready else "请检查是否有旧版进程占用了 8765 端口。",
            )
        )
    elif https_ready and usb_ready:
        items.append(
            DiagnosticItem(
                title="监听服务状态",
                status="ok",
                detail=f"Wi-Fi HTTPS ({https_port}) 与 USB ({usb_port}) 均正常运行",
            )
        )
    else:
        items.append(
            DiagnosticItem(
                title="监听服务状态",
                status="error",
                detail=f"HTTPS: {'正常' if https_ready else '未启动'} · USB: {'正常' if usb_ready else '未启动'}",
                hint="请确认没有旧版 MicBridge 在右下角托盘占用端口。",
            )
        )

    # 2. Selected network adapter
    if wifi_enabled:
        if iface.is_virtual:
            items.append(
                DiagnosticItem(
                    title="Wi-Fi 网卡检查",
                    status="warn",
                    detail=f"当前选中虚拟/VPN 网卡：{iface.ip} ({iface.name})",
                    hint="手机通常无法连入 VPN 虚拟网卡，请切换为物理 Wi-Fi / 以太网或改用 USB。",
                )
            )
        elif not iface.is_private:
            items.append(
                DiagnosticItem(
                    title="Wi-Fi 网卡检查",
                    status="warn",
                    detail=f"当前选中公网/校园网 IP：{iface.ip} ({iface.name})",
                    hint="若手机连的不是同一网段 Wi-Fi，建议电脑开热点或使用「USB 连接」。",
                )
            )
        else:
            items.append(
                DiagnosticItem(
                    title="Wi-Fi 网卡检查",
                    status="ok",
                    detail=f"当前使用局域网地址：{iface.ip} ({iface.name})",
                )
            )

        fw_status, fw_detail = check_firewall_rule(https_port)
        items.append(
            DiagnosticItem(
                title="Windows 防火墙",
                status=fw_status,
                detail=fw_detail,
                hint="如果手机扫码一直转圈打不开，请点击下方「放行防火墙端口」。" if fw_status != "ok" else "",
            )
        )

    # 3. Virtual mic & Windows default input
    outputs = list_output_devices()
    has_vb = any(d.is_vb_cable for d in outputs)
    if not has_vb:
        items.append(
            DiagnosticItem(
                title="VB-Cable 虚拟声卡",
                status="error",
                detail="未检测到 VB-Cable 驱动（CABLE Input）",
                hint="请在主界面点击「一键安装驱动」完成安装并重启电脑。",
            )
        )
    elif current_device and is_vb_cable_input(current_device.name):
        default_in = _default_input_device_name()
        if "cable output" in default_in.lower():
            items.append(
                DiagnosticItem(
                    title="虚拟麦克风输入",
                    status="ok",
                    detail=f"已输出至 CABLE Input，且 Windows 默认输入已是「{default_in}」",
                )
            )
        else:
            items.append(
                DiagnosticItem(
                    title="虚拟麦克风输入",
                    status="warn",
                    detail=f"驱动已就绪，但 Windows 当前默认麦克风仍为「{default_in or '系统默认'}」",
                    hint="请在 Windows 声音设置或微信/会议软件中把麦克风改为「CABLE Output」。",
                )
            )
    else:
        items.append(
            DiagnosticItem(
                title="虚拟麦克风输入",
                status="warn",
                detail="已安装 VB-Cable，但当前输出未指向 CABLE Input",
                hint="请在「网络与声卡」页将输出设备选为 CABLE Input。",
            )
        )

    # 4. ADB check
    adb_exe = find_adb_executable(adb_custom_path)
    if not adb_exe:
        items.append(
            DiagnosticItem(
                title="Android USB (ADB)",
                status="warn",
                detail="未配置 adb.exe（如只用 Wi-Fi 可忽略）",
                hint="使用 USB 连接时，请在「USB 连接」页下载 Platform Tools 并选择 adb.exe。",
            )
        )
    else:
        ok_adb, devs, err = list_devices(adb_exe)
        if not ok_adb:
            items.append(DiagnosticItem("Android USB (ADB)", "warn", f"ADB 调用异常：{err}"))
        elif not devs:
            items.append(DiagnosticItem("Android USB (ADB)", "ok", "ADB 已就绪（当前未插 USB 调试手机）"))
        else:
            auth = [d for d in devs if d.state == "device"]
            if auth:
                items.append(DiagnosticItem("Android USB (ADB)", "ok", f"已连接 {len(auth)} 台授权设备：{auth[0].model or auth[0].serial}"))
            else:
                items.append(
                    DiagnosticItem(
                        title="Android USB (ADB)",
                        status="warn",
                        detail="检测到手机但尚未授权 USB 调试",
                        hint="请在手机屏幕勾选「一律允许使用这台计算机进行调试」并确定。",
                    )
                )

    return items
