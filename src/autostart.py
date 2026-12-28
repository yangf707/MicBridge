from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Tuple

if sys.platform == "win32":
    import winreg
else:
    winreg = None  # type: ignore[assignment]

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_VALUE_NAME = "MicBridge"


def build_autostart_command() -> str:
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return f'"{exe}" --minimized'

    main_py = Path(__file__).resolve().parent.parent / "main.py"
    py = Path(sys.executable).resolve()
    pythonw = py.with_name("pythonw.exe")
    if not pythonw.is_file():
        found = shutil.which("pythonw")
        if found:
            pythonw = Path(found)
        else:
            pythonw = py
    return f'"{pythonw}" "{main_py}" --minimized'


def is_autostart_enabled(subkey_path: str = RUN_KEY_PATH, value_name: str = APP_VALUE_NAME) -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart(
    enabled: bool,
    *,
    command: str | None = None,
    subkey_path: str = RUN_KEY_PATH,
    value_name: str = APP_VALUE_NAME,
) -> Tuple[bool, str]:
    if winreg is None:
        return False, "当前系统不支持 Windows 开机自启。"
    try:
        if enabled:
            cmd = command or build_autostart_command()
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey_path) as key:
                winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, cmd)
            return True, "已开启开机静默自启（登录后自动隐藏到系统托盘）。"

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, value_name)
        except FileNotFoundError:
            pass
        return True, "已关闭开机自动启动。"
    except OSError as exc:
        return False, f"修改开机自启失败：{exc}"
