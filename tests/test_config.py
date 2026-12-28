import tempfile
import unittest
from pathlib import Path

from src.config import AppConfig, load_config, rank_interfaces, save_config


class TestConfig(unittest.TestCase):
    def test_save_load_and_clamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = AppConfig(gain_db=99.0, hpf_hz=999, noise_reduction="invalid", target_latency_ms=5, pin="abc")
            save_config(cfg, base)
            loaded = load_config(base)
            self.assertEqual(loaded.gain_db, 24.0)
            self.assertEqual(loaded.hpf_hz, 80)
            self.assertEqual(loaded.noise_reduction, "standard")
            self.assertEqual(loaded.target_latency_ms, 60)
            self.assertRegex(loaded.pin, r"^\d{6}$")

    def test_rank_interfaces_prefers_physical_over_vpn(self) -> None:
        ranked = rank_interfaces(
            [
                ("aTrustVNIC", "10.63.12.45"),
                ("以太网", "210.43.57.155"),
                ("WLAN", "192.168.1.25"),
                ("Loopback", "127.0.0.1"),
                ("LinkLocal", "169.254.10.1"),
            ]
        )
        self.assertEqual([r.ip for r in ranked], ["192.168.1.25", "210.43.57.155", "10.63.12.45"])
        self.assertTrue(ranked[0].is_wifi)
        self.assertFalse(ranked[0].is_virtual)
        self.assertFalse(ranked[1].is_private)
        self.assertTrue(ranked[2].is_virtual)


if __name__ == "__main__":
    unittest.main()
