from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import sys
from typing import Callable, Optional, Tuple

from PyQt5.QtCore import QAbstractNativeEventFilter, QCoreApplication

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

HOTKEY_CHOICES = [
    "Ctrl+Alt+M",
    "Ctrl+Shift+M",
    "Alt+M",
    "Ctrl+Alt+Space",
    "F8",
    "F9",
    "F10",
    "F12",
]

_VK_MAP = {
    "SPACE": 0x20,
    "F1": 0x70,
    "F2": 0x71,
    "F3": 0x72,
    "F4": 0x73,
    "F5": 0x74,
    "F6": 0x75,
    "F7": 0x76,
    "F8": 0x77,
    "F9": 0x78,
    "F10": 0x79,
    "F11": 0x7A,
    "F12": 0x7B,
}


def parse_hotkey(spec: str) -> Optional[Tuple[int, int]]:
    if not spec:
        return None
    parts = [p.strip().upper() for p in spec.split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    vk = 0
    for token in parts:
        if token in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif token == "ALT":
            mods |= MOD_ALT
        elif token == "SHIFT":
            mods |= MOD_SHIFT
        elif token in ("WIN", "META", "SUPER"):
            mods |= MOD_WIN
        elif len(token) == 1 and ("A" <= token <= "Z" or "0" <= token <= "9"):
            vk = ord(token)
        elif token in _VK_MAP:
            vk = _VK_MAP[token]
        else:
            return None
    if vk == 0:
        return None
    return mods | MOD_NOREPEAT, vk


class _WinHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, hotkey_id: int, callback: Callable[[], None]) -> None:
        super().__init__()
        self._hotkey_id = hotkey_id
        self._callback = callback

    def nativeEventFilter(self, event_type, message):  # type: ignore[override]
        if event_type == b"windows_generic_MSG" or event_type == b"windows_dispatcher_MSG":
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY and msg.wParam == self._hotkey_id:
                    self._callback()
                    return True, 0
            except Exception:
                pass
        return False, 0


class GlobalHotkeyManager:
    """Registers a system-wide mute hotkey on Windows."""

    HOTKEY_ID = 0xB107

    def __init__(self, callback: Callable[[], None]) -> None:
        self._callback = callback
        self._filter: Optional[_WinHotkeyFilter] = None
        self._registered = False
        self.current_spec = ""

    def register(self, spec: str) -> Tuple[bool, str]:
        self.unregister()
        if sys.platform != "win32":
            return False, "当前系统不支持 Windows 全局热键。"
        parsed = parse_hotkey(spec)
        if not parsed:
            return False, f"无效的快捷键格式：{spec}"
        mods, vk = parsed
        ok = ctypes.windll.user32.RegisterHotKey(None, self.HOTKEY_ID, mods, vk)
        if not ok:
            return False, f"快捷键 {spec} 已被其他程序占用，请换一个组合。"
        app = QCoreApplication.instance()
        if app is not None:
            self._filter = _WinHotkeyFilter(self.HOTKEY_ID, self._callback)
            app.installNativeEventFilter(self._filter)
        self._registered = True
        self.current_spec = spec
        return True, f"已注册全局静音快捷键：{spec}"

    def unregister(self) -> None:
        if sys.platform == "win32" and self._registered:
            try:
                ctypes.windll.user32.UnregisterHotKey(None, self.HOTKEY_ID)
            except Exception:
                pass
        app = QCoreApplication.instance()
        if app is not None and self._filter is not None:
            app.removeNativeEventFilter(self._filter)
        self._filter = None
        self._registered = False
        self.current_spec = ""
