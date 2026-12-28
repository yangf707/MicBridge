import sys
import unittest

from src.autostart import build_autostart_command, is_autostart_enabled, set_autostart
from src.config import NetworkInterface
from src.diagnostics import run_diagnostics


class TestAutostartAndDiagnostics(unittest.TestCase):
    def test_autostart_registry_roundtrip(self) -> None:
        if sys.platform != "win32":
            return
        subkey = r"Software\MicBridge_UnitTest_Run"
        val_name = "MicBridgeTest"
        try:
            ok, _ = set_autostart(True, command='"C:\\Test\\MicBridge.exe" --minimized', subkey_path=subkey, value_name=val_name)
            self.assertTrue(ok)
            self.assertTrue(is_autostart_enabled(subkey_path=subkey, value_name=val_name))

            ok2, _ = set_autostart(False, subkey_path=subkey, value_name=val_name)
            self.assertTrue(ok2)
            self.assertFalse(is_autostart_enabled(subkey_path=subkey, value_name=val_name))
            self.assertIn("--minimized", build_autostart_command())
        finally:
            import winreg
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
            except OSError:
                pass

    def test_run_diagnostics_reports_items(self) -> None:
        iface = NetworkInterface(
            name="WLAN",
            ip="192.168.1.50",
            is_private=True,
            is_virtual=False,
            is_wifi=True,
            score=170,
        )
        items = run_diagnostics(
            iface=iface,
            https_port=8443,
            usb_port=8765,
            https_ready=True,
            usb_ready=True,
            wifi_enabled=True,
            current_device=None,
        )
        titles = [item.title for item in items]
        self.assertIn("监听服务状态", titles)
        self.assertIn("Wi-Fi 网卡检查", titles)
        self.assertIn("Windows 防火墙", titles)


if __name__ == "__main__":
    unittest.main()
