import functools
import http.server
import io
import socketserver
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from src.driver_installer import (
    download_and_prepare_vbcable,
    expected_setup_filename,
    is_trusted_vbcable_url,
    parse_latest_vbcable_zip_url,
    safe_extract_zip,
    verify_authenticode_signature,
)


class TestDriverInstaller(unittest.TestCase):
    def test_parse_latest_vbcable_zip_url_and_trust_check(self) -> None:
        html = """
        <a href="https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack43.zip">old</a>
        <a href="https://evil.example.com/Download_CABLE/VBCABLE_Driver_Pack99.zip">bad</a>
        <a href="https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack46.zip">new</a>
        """
        best = parse_latest_vbcable_zip_url(html)
        self.assertEqual(best, "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack46.zip")
        self.assertTrue(is_trusted_vbcable_url("https://vb-audio.com/Cable/"))
        self.assertTrue(is_trusted_vbcable_url("https://download.vb-audio.com/x.zip"))
        self.assertFalse(is_trusted_vbcable_url("http://download.vb-audio.com/x.zip"))
        self.assertFalse(is_trusted_vbcable_url("https://vb-audio.com.evil.org/x.zip"))

    def test_safe_extract_rejects_zipslip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bad_zip = base / "bad.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../../evil.txt", "boom")
            with self.assertRaises(ValueError):
                safe_extract_zip(bad_zip, base / "out")

    def test_download_and_prepare_from_mock_server(self) -> None:
        setup_name = expected_setup_filename()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(setup_name, b"MZ-dummy-installer")
        zip_bytes = buf.getvalue()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/pack.zip":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(zip_bytes)))
                    self.end_headers()
                    self.wfile.write(zip_bytes)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format, *args) -> None:
                return

        with socketserver.TCPServer(("127.0.0.1", 0), Handler) as srv:
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                events = []
                with tempfile.TemporaryDirectory() as tmp:
                    exe = download_and_prepare_vbcable(
                        dest_dir=Path(tmp) / "vbc",
                        page_url=f"http://127.0.0.1:{port}/missing",
                        fallback_url=f"http://127.0.0.1:{port}/pack.zip",
                        verify_signature=False,
                        on_progress=lambda stage, c, tot: events.append((stage, c, tot)),
                    )
                    self.assertTrue(exe.is_file())
                    self.assertEqual(exe.name, setup_name)
                    self.assertGreater(len(events), 0)
            finally:
                srv.shutdown()

    def test_authenticode_signature_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "unsigned.exe"
            fake.write_bytes(b"unsigned content")
            ok, msg = verify_authenticode_signature(fake)
            self.assertFalse(ok)
            self.assertIn("失败", msg)

        local_official = Path(__file__).resolve().parents[1] / "drivers" / "vbcable" / expected_setup_filename()
        if local_official.is_file():
            ok2, _ = verify_authenticode_signature(local_official)
            self.assertTrue(ok2)


if __name__ == "__main__":
    unittest.main()
