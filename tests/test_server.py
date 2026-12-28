import asyncio
import json
import socket
import ssl
import struct
import tempfile
import unittest
from pathlib import Path

import aiohttp
import numpy as np
from cryptography import x509

from src.audio_engine import AudioEngine
from src.server import HEADER_FMT, MicBridgeServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TestServer(unittest.TestCase):
    def test_https_usb_and_websocket_flow(self) -> None:
        https_port = _free_port()
        usb_port = _free_port()
        pin = "654321"
        engine = AudioEngine()
        engine.update_dsp_params(noise_reduction="off", hpf_hz=0)
        revoked = []

        with tempfile.TemporaryDirectory() as tmp:
            srv = MicBridgeServer(
                engine,
                certs_dir=Path(tmp) / "certs",
                ips=["127.0.0.1", "192.168.10.20"],
                https_port=https_port,
                usb_port=usb_port,
                unauth_timeout_s=0.6,
                pin=pin,
                on_revoke_pin=lambda: revoked.append(True),
            )
            ok, msg = srv.start()
            self.assertTrue(ok, msg)
            try:
                assert srv.ca_cert_path is not None
                ca_cert = x509.load_pem_x509_certificate(srv.ca_cert_path.read_bytes())
                self.assertIn("MicBridge Local Root CA", ca_cert.subject.rfc4514_string())

                leaf_cert = x509.load_pem_x509_certificate((Path(tmp) / "certs" / "server.pem").read_bytes())
                san = leaf_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
                self.assertIn("192.168.10.20", [str(ip) for ip in san.get_values_for_type(x509.IPAddress)])

                asyncio.run(self._exercise_clients(srv, engine, https_port, usb_port, pin, revoked))
            finally:
                srv.stop()

    async def _exercise_clients(
        self,
        srv: MicBridgeServer,
        engine: AudioEngine,
        https_port: int,
        usb_port: int,
        pin: str,
        revoked: list,
    ) -> None:
        assert srv.ca_cert_path is not None
        ssl_ctx = ssl.create_default_context(cafile=str(srv.ca_cert_path))

        async with aiohttp.ClientSession() as session:
            # 1) HTTPS static files + security headers + CA download + API info
            async with session.get(f"https://127.0.0.1:{https_port}/", ssl=ssl_ctx) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
                self.assertEqual(resp.headers.get("Referrer-Policy"), "no-referrer")
                self.assertIn("default-src 'self'", resp.headers.get("Content-Security-Policy", ""))
                html = await resp.text()
                self.assertIn("MicBridge", html)

            async with session.get(f"https://127.0.0.1:{https_port}/ca.crt", ssl=ssl_ctx) as resp:
                self.assertEqual(resp.status, 200)
                body = await resp.read()
                self.assertIn(b"BEGIN CERTIFICATE", body)

            async with session.get(f"http://127.0.0.1:{usb_port}/api/info") as resp:
                self.assertEqual(resp.status, 200)
                info = await resp.json()
                self.assertEqual(info["transport"], "usb")

            # 2) Bad Origin rejected
            async with session.ws_connect(
                f"http://127.0.0.1:{usb_port}/ws/audio?token={pin}",
                headers={"Origin": "https://evil.example.com"},
            ) as ws:
                closed = await ws.receive()
                self.assertEqual(closed.type, aiohttp.WSMsgType.CLOSE)
                self.assertEqual(ws.close_code, 4003)

            # 3) Unauthenticated idle timeout closes connection
            async with session.ws_connect(f"http://127.0.0.1:{usb_port}/ws/audio") as ws:
                msg = await ws.receive_json()
                self.assertEqual(msg["type"], "auth_timeout")

            # 4) Valid USB WebSocket stream + ping/pong + mute broadcast + client revoke
            async with session.ws_connect(f"http://127.0.0.1:{usb_port}/ws/audio?token={pin}") as ws:
                m_ok = await ws.receive_json()
                self.assertEqual(m_ok["type"], "auth_ok")
                m_state = await ws.receive_json()
                self.assertEqual(m_state["type"], "state")

                await ws.send_json({"type": "hello", "sampleRate": 48000, "deviceName": "Test Pixel"})
                t = np.arange(1024, dtype=np.float32) / 48000.0
                pcm = (0.35 * np.sin(2.0 * np.pi * 440.0 * t) * 32767.0).astype("<i2").tobytes()
                frame = struct.pack(HEADER_FMT, 1, 1234) + pcm
                await ws.send_bytes(frame)

                await ws.send_json({"type": "ping", "t": 100.0, "rtt": 12.0})
                pong = await ws.receive_json()
                self.assertEqual(pong["type"], "pong")
                self.assertGreater(pong["level"], 0.1)

                st = srv.get_status()
                self.assertTrue(st.connected)
                self.assertEqual(st.transport, "usb")
                self.assertEqual(st.device_name, "Test Pixel")
                self.assertEqual(st.packets_received, 1)

                engine.set_muted(True)
                srv.broadcast_mute_state(True, "Test Dev")
                pushed = await ws.receive_json()
                self.assertEqual(pushed["type"], "state")
                self.assertTrue(pushed["muted"])

                # Revoke session from phone
                await ws.send_json({"type": "revoke"})
                close_msg = await ws.receive()
                self.assertEqual(close_msg.type, aiohttp.WSMsgType.CLOSE)
                self.assertTrue(len(revoked) >= 1)

            # 5) Rate limit after 5 failed PIN attempts
            for idx in range(5):
                async with session.ws_connect(f"https://127.0.0.1:{https_port}/ws/audio?token=000000", ssl=ssl_ctx) as ws:
                    msg = await ws.receive_json()
                    expected = "auth_locked" if idx == 4 else "auth_fail"
                    self.assertEqual(msg["type"], expected)

            # 6th attempt while locked should be blocked immediately
            async with session.ws_connect(f"https://127.0.0.1:{https_port}/ws/audio?token={pin}", ssl=ssl_ctx) as ws:
                msg = await ws.receive_json()
                self.assertEqual(msg["type"], "auth_locked")


if __name__ == "__main__":
    unittest.main()
