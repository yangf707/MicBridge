from __future__ import annotations

import ctypes
import multiprocessing
import socket
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QMessageBox

from src.config import load_config
from src.ui.main_window import MicBridgeWindow

_MUTEX_NAME = "Local\\MicBridge_SingleInstance_Mutex_v1"
_ERROR_ALREADY_EXISTS = 183
_MUTEX_HANDLE = None


def _acquire_single_instance() -> bool:
    global _MUTEX_HANDLE
    if sys.platform != "win32":
        return True
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    _MUTEX_HANDLE = handle
    if not handle:
        return True
    return ctypes.windll.kernel32.GetLastError() != _ERROR_ALREADY_EXISTS


def _set_app_user_model_id() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MicBridge.App.1")
        except Exception:
            pass


def _free_port(host: str) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def main() -> int:
    multiprocessing.freeze_support()
    _set_app_user_model_id()

    smoke_test = "--smoke-test" in sys.argv
    start_minimized = "--minimized" in sys.argv or "--tray" in sys.argv

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    filtered_args = [arg for arg in sys.argv if arg not in ("--smoke-test", "--minimized", "--tray")]
    app = QApplication(filtered_args)
    app.setApplicationName("MicBridge")
    app.setQuitOnLastWindowClosed(False)

    if not smoke_test and not _acquire_single_instance():
        QMessageBox.information(
            None,
            "MicBridge 已在运行",
            "检测到 MicBridge 已经在后台运行，请查看右下角系统托盘图标。",
        )
        return 0

    cfg = load_config()
    if smoke_test:
        cfg.https_port = _free_port("0.0.0.0")
        cfg.usb_port = _free_port("127.0.0.1")

    win = MicBridgeWindow(cfg, rotate_pin_if_enabled=not smoke_test)
    if smoke_test:
        from src.audio_engine import list_output_devices
        from src.server import WEB_DIR

        win.show()
        app.processEvents()
        ok = (
            (win.server.https_ready or cfg.usb_only_mode)
            and win.server.usb_ready
            and (cfg.usb_only_mode or not win.qr_label.pixmap().isNull())
            and (WEB_DIR / "index.html").is_file()
            and len(list_output_devices()) > 0
        )
        win._quit_app()
        return 0 if ok else 1

    if not start_minimized:
        win.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
