from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple


@dataclass
class AdbDevice:
    serial: str
    state: str
    model: str = ""

    @property
    def label(self) -> str:
        name = self.model or self.serial
        state_map = {
            "device": "已授权",
            "unauthorized": "待手机授权",
            "offline": "离线",
        }
        return f"{name}  ({state_map.get(self.state, self.state)})"


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def find_adb_executable(custom_path: str = "") -> Optional[str]:
    if custom_path and Path(custom_path).is_file():
        return custom_path
    in_path = shutil.which("adb")
    if in_path:
        return in_path

    candidates: List[Path] = []
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
    user_home = Path.home()
    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend(
        [
            exe_dir / "tools" / "platform-tools" / "adb.exe",
            exe_dir.parent / "tools" / "platform-tools" / "adb.exe",
            Path(__file__).resolve().parents[1] / "tools" / "platform-tools" / "adb.exe",
            Path(r"D:\MicBridge\tools\platform-tools\adb.exe"),
            Path(r"C:\platform-tools\adb.exe"),
            user_home / "platform-tools" / "adb.exe",
        ]
    )
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _run_adb(adb_path: str, args: List[str], timeout: float = 5.0) -> Tuple[bool, str]:
    try:
        proc = subprocess.run(
            [adb_path, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_creation_flags(),
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode == 0, out
    except subprocess.TimeoutExpired:
        return False, "ADB 命令超时，请检查 USB 连接或手机弹窗。"
    except OSError as exc:
        return False, f"无法启动 ADB：{exc}"


def list_devices(adb_path: str) -> Tuple[bool, List[AdbDevice], str]:
    ok, out = _run_adb(adb_path, ["devices", "-l"], timeout=5.0)
    if not ok:
        return False, [], out
    devices: List[AdbDevice] = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model_match = re.search(r"model:(\S+)", line)
        model = model_match.group(1).replace("_", " ") if model_match else ""
        devices.append(AdbDevice(serial=serial, state=state, model=model))
    return True, devices, ""


def setup_reverse(adb_path: str, serial: str, port: int) -> Tuple[bool, str]:
    args = ["-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}"]
    ok, out = _run_adb(adb_path, args, timeout=6.0)
    if ok:
        return True, f"已建立 USB 端口转发：手机 127.0.0.1:{port} -> 电脑 127.0.0.1:{port}"
    return False, out or "建立 USB 转发失败。"


def remove_reverse(adb_path: str, serial: str, port: int) -> Tuple[bool, str]:
    return _run_adb(adb_path, ["-s", serial, "reverse", "--remove", f"tcp:{port}"], timeout=4.0)


def open_url_on_device(adb_path: str, serial: str, url: str) -> Tuple[bool, str]:
    ok, out = _run_adb(
        adb_path,
        ["-s", serial, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url],
        timeout=6.0,
    )
    if ok:
        return True, "已在手机默认浏览器打开 MicBridge 页面。"
    return False, out or "未能唤起手机浏览器，请手动在手机浏览器输入链接。"
