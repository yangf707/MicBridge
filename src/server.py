from __future__ import annotations

import asyncio
import json
import secrets
import struct
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Set

from aiohttp import WSMsgType, web

from .audio_engine import AudioEngine
from .certs import build_ssl_context, ensure_certificates

def _resolve_web_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "src" / "web"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parent / "web"


WEB_DIR = _resolve_web_dir()

_STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/worklet.js": ("worklet.js", "application/javascript; charset=utf-8"),
}

HEADER_FMT = "<II"  # uint32 seq, uint32 client_ts_ms
HEADER_SIZE = struct.calcsize(HEADER_FMT)
TRANSPORT_KEY = web.AppKey("transport", str)


def _friendly_device_name(user_agent: str) -> str:
    ua = user_agent.lower()
    os_name = "手机浏览器"
    if "iphone" in ua:
        os_name = "iPhone"
    elif "ipad" in ua:
        os_name = "iPad"
    elif "android" in ua:
        os_name = "Android"
    elif "windows" in ua:
        os_name = "Windows"
    elif "macintosh" in ua:
        os_name = "Mac"

    browser = ""
    if "micromessenger" in ua:
        browser = "微信内置"
    elif "edga" in ua or "edg/" in ua:
        browser = "Edge"
    elif "chrome" in ua or "crios" in ua:
        browser = "Chrome"
    elif "firefox" in ua or "fxios" in ua:
        browser = "Firefox"
    elif "safari" in ua:
        browser = "Safari"
    return f"{os_name} {browser}".strip()


@dataclass
class ClientStatus:
    connected: bool = False
    transport: str = ""  # "wifi" | "usb"
    remote_ip: str = ""
    device_name: str = ""
    sample_rate: int = 0
    client_muted: bool = False
    rtt_ms: float = 0.0
    packets_received: int = 0
    packets_lost: int = 0
    connected_at: float = 0.0


class MicBridgeServer:
    """Dual-listener aiohttp server: HTTPS for LAN Wi-Fi + loopback HTTP for Android USB."""

    def __init__(
        self,
        engine: AudioEngine,
        *,
        certs_dir: Path,
        ips: list[str],
        https_port: int = 8443,
        usb_port: int = 8765,
        pin: str = "000000",
        on_status_change: Optional[Callable[[ClientStatus], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.engine = engine
        self.certs_dir = certs_dir
        self.ips = list(ips)
        self.https_port = https_port
        self.usb_port = usb_port
        self._pin = pin
        self._on_status_change = on_status_change
        self._on_log = on_log

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._started_event = threading.Event()
        self._start_error: Optional[str] = None
        self._stop_event: Optional[asyncio.Event] = None

        self._active_ws: Optional[web.WebSocketResponse] = None
        self._status = ClientStatus()
        self._expected_seq: Optional[int] = None
        self._ca_cert_path: Optional[Path] = None
        self._sockets: Set[web.WebSocketResponse] = set()
        self._https_ok = False
        self._usb_ok = False

    @property
    def pin(self) -> str:
        return self._pin

    def set_pin(self, pin: str) -> None:
        self._pin = pin

    @property
    def ca_cert_path(self) -> Optional[Path]:
        return self._ca_cert_path

    @property
    def https_ready(self) -> bool:
        return self._https_ok

    @property
    def usb_ready(self) -> bool:
        return self._usb_ok

    def get_status(self) -> ClientStatus:
        return ClientStatus(**self._status.__dict__)

    def _emit_log(self, msg: str) -> None:
        if self._on_log:
            self._on_log(msg)

    def _emit_status(self) -> None:
        if self._on_status_change:
            self._on_status_change(self.get_status())

    def start(self, timeout: float = 8.0) -> tuple[bool, str]:
        if self._thread and self._thread.is_alive():
            return True, "服务已在运行。"
        self._started_event.clear()
        self._start_error = None
        self._thread = threading.Thread(target=self._run_thread, name="MicBridgeServer", daemon=True)
        self._thread.start()
        self._started_event.wait(timeout=timeout)
        if self._start_error:
            return False, self._start_error
        return True, f"HTTPS 端口 {self.https_port}，USB 端口 {self.usb_port} 已启动。"

    def stop(self) -> None:
        loop = self._loop
        stop_ev = self._stop_event
        if loop and stop_ev and not loop.is_closed():
            loop.call_soon_threadsafe(stop_ev.set)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=4.0)
        self._thread = None
        self._loop = None
        self._stop_event = None
        self._https_ok = False
        self._usb_ok = False

    def broadcast_mute_state(self, muted: bool, output_device: str = "") -> None:
        loop = self._loop
        ws = self._active_ws
        if loop and not loop.is_closed() and ws is not None and not ws.closed:
            payload = json.dumps({"type": "state", "muted": bool(muted), "output_device": output_device})
            asyncio.run_coroutine_threadsafe(self._safe_send_text(ws, payload), loop)

    def disconnect_client(self) -> None:
        loop = self._loop
        ws = self._active_ws
        if loop and not loop.is_closed() and ws is not None and not ws.closed:
            asyncio.run_coroutine_threadsafe(ws.close(code=4000, message=b"disconnected_by_pc"), loop)

    async def _safe_send_text(self, ws: web.WebSocketResponse, text: str) -> None:
        try:
            if not ws.closed:
                await ws.send_str(text)
        except Exception:
            pass

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._stop_event = asyncio.Event()
        try:
            loop.run_until_complete(self._serve())
        except Exception as exc:
            self._start_error = f"启动服务失败：{exc}"
            self._started_event.set()
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            loop.close()

    def _build_app(self, transport: str) -> web.Application:
        app = web.Application()
        app[TRANSPORT_KEY] = transport

        for route, (filename, ctype) in _STATIC_FILES.items():
            app.router.add_get(route, self._make_static_handler(filename, ctype))
        app.router.add_get("/ca.crt", self._handle_ca_cert)
        app.router.add_get("/api/info", self._handle_info)
        app.router.add_get("/ws/audio", self._handle_ws)
        return app

    def _make_static_handler(self, filename: str, content_type: str):
        async def handler(_request: web.Request) -> web.Response:
            path = WEB_DIR / filename
            if not path.is_file():
                return web.Response(status=404, text="Not Found")
            data = path.read_bytes()
            return web.Response(
                body=data,
                content_type=content_type.split(";")[0],
                charset="utf-8",
                headers={"Cache-Control": "no-store, max-age=0"},
            )

        return handler

    async def _handle_ca_cert(self, _request: web.Request) -> web.Response:
        if not self._ca_cert_path or not self._ca_cert_path.is_file():
            return web.Response(status=404, text="CA certificate not available")
        return web.Response(
            body=self._ca_cert_path.read_bytes(),
            content_type="application/x-x509-ca-cert",
            headers={
                "Content-Disposition": 'attachment; filename="MicBridge-CA.crt"',
                "Cache-Control": "no-store",
            },
        )

    async def _handle_info(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "app": "MicBridge",
                "transport": request.app[TRANSPORT_KEY],
                "requiresPin": True,
                "protocol": 1,
            }
        )

    def _verify_pin(self, candidate: str) -> bool:
        if not candidate:
            return False
        return secrets.compare_digest(candidate.strip(), self._pin.strip())

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=15.0, max_msg_size=2 * 1024 * 1024)
        await ws.prepare(request)
        self._sockets.add(ws)

        transport = str(request.app[TRANSPORT_KEY])
        remote_ip = request.remote or ""
        ua_name = _friendly_device_name(request.headers.get("User-Agent", ""))

        token_query = request.query.get("token", "")
        authed = self._verify_pin(token_query)
        sample_rate = 48000
        claimed_active = False

        async def claim_slot(device_label: str) -> None:
            nonlocal claimed_active
            prev = self._active_ws
            if prev is not None and prev is not ws and not prev.closed:
                try:
                    await prev.close(code=4001, message=b"replaced")
                except Exception:
                    pass
            self._active_ws = ws
            claimed_active = True
            self._expected_seq = None
            self.engine.reset_stream_state()
            self._status = ClientStatus(
                connected=True,
                transport=transport,
                remote_ip=remote_ip,
                device_name=device_label or ua_name,
                sample_rate=sample_rate,
                connected_at=time.time(),
            )
            self._emit_log(f"手机已连接 ({'USB' if transport == 'usb' else 'Wi-Fi'})：{self._status.device_name}")
            self._emit_status()
            await self._safe_send_text(
                ws,
                json.dumps(
                    {
                        "type": "state",
                        "muted": self.engine.muted,
                        "output_device": self.engine.current_device.name if self.engine.current_device else "",
                    }
                ),
            )

        try:
            if authed:
                await self._safe_send_text(ws, json.dumps({"type": "auth_ok"}))
                await claim_slot(ua_name)
            elif token_query:
                await self._safe_send_text(
                    ws,
                    json.dumps({"type": "auth_fail", "reason": "链接已过期或配对码错误，请输入电脑端当前 6 位配对码。"}),
                )

            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    mtype = data.get("type")

                    if mtype == "auth":
                        pin_try = str(data.get("pin", ""))
                        if self._verify_pin(pin_try):
                            authed = True
                            await self._safe_send_text(ws, json.dumps({"type": "auth_ok"}))
                            if not claimed_active:
                                await claim_slot(ua_name)
                        else:
                            await self._safe_send_text(
                                ws,
                                json.dumps({"type": "auth_fail", "reason": "配对码不正确，请核对电脑端显示的 6 位数字。"}),
                            )
                        continue

                    if not authed:
                        await self._safe_send_text(ws, json.dumps({"type": "auth_required"}))
                        continue

                    if mtype == "hello":
                        sr = int(data.get("sampleRate", 48000))
                        if 8000 <= sr <= 96000:
                            sample_rate = sr
                            self._status.sample_rate = sr
                        label = str(data.get("deviceName", "")).strip()
                        if label:
                            self._status.device_name = label[:40]
                        elif ua_name:
                            self._status.device_name = ua_name
                        self._emit_status()

                    elif mtype == "client_mute":
                        self._status.client_muted = bool(data.get("muted", False))
                        self._emit_status()

                    elif mtype == "ping":
                        client_t = data.get("t", 0)
                        client_rtt = data.get("rtt", None)
                        if isinstance(client_rtt, (int, float)) and 0 <= client_rtt < 5000:
                            self._status.rtt_ms = float(client_rtt)
                        snap = self.engine.snapshot()
                        await self._safe_send_text(
                            ws,
                            json.dumps(
                                {
                                    "type": "pong",
                                    "t": client_t,
                                    "level": round(snap.rms, 4),
                                    "peak": round(snap.peak, 4),
                                    "muted": snap.muted,
                                    "clipping": snap.clipping,
                                    "howling": snap.howling,
                                    "buffer_ms": round(snap.buffer_ms, 1),
                                }
                            ),
                        )

                elif msg.type == WSMsgType.BINARY:
                    if not authed or self._active_ws is not ws:
                        continue
                    raw = msg.data
                    if len(raw) <= HEADER_SIZE:
                        continue
                    seq, _client_ts = struct.unpack_from(HEADER_FMT, raw, 0)
                    pcm_bytes = raw[HEADER_SIZE:]

                    if self._expected_seq is not None and seq > self._expected_seq:
                        gap = seq - self._expected_seq
                        if gap < 500:
                            self._status.packets_lost += gap
                    self._expected_seq = seq + 1
                    self._status.packets_received += 1

                    self.engine.ingest_pcm_int16(pcm_bytes, sample_rate)

                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            self._sockets.discard(ws)
            if self._active_ws is ws:
                self._active_ws = None
                self.engine.reset_stream_state()
                self._status = ClientStatus(connected=False)
                self._expected_seq = None
                self._emit_log("手机连接已断开。")
                self._emit_status()

        return ws

    async def _serve(self) -> None:
        runners: list[web.AppRunner] = []
        errors: list[str] = []

        # 1) HTTPS listener for LAN Wi-Fi
        try:
            ca_path, srv_cert, srv_key = ensure_certificates(self.certs_dir, self.ips)
            self._ca_cert_path = ca_path
            ssl_ctx = build_ssl_context(srv_cert, srv_key)
            https_app = self._build_app("wifi")
            https_runner = web.AppRunner(https_app, access_log=None)
            await https_runner.setup()
            https_site = web.TCPSite(https_runner, host="0.0.0.0", port=self.https_port, ssl_context=ssl_ctx)
            await https_site.start()
            runners.append(https_runner)
            self._https_ok = True
        except Exception as exc:
            errors.append(f"Wi-Fi HTTPS 端口 {self.https_port} 启动失败：{exc}")

        # 2) Loopback HTTP listener for Android USB (adb reverse)
        try:
            usb_app = self._build_app("usb")
            usb_runner = web.AppRunner(usb_app, access_log=None)
            await usb_runner.setup()
            usb_site = web.TCPSite(usb_runner, host="127.0.0.1", port=self.usb_port)
            await usb_site.start()
            runners.append(usb_runner)
            self._usb_ok = True
        except Exception as exc:
            errors.append(f"USB 本地端口 {self.usb_port} 启动失败：{exc}")

        if not self._https_ok and not self._usb_ok:
            self._start_error = "\n".join(errors) or "无法启动任何监听端口。"
            self._started_event.set()
            return

        if errors:
            self._emit_log("；".join(errors))
        self._started_event.set()

        assert self._stop_event is not None
        await self._stop_event.wait()

        for ws in list(self._sockets):
            try:
                await ws.close(code=1001, message=b"server_shutdown")
            except Exception:
                pass
        for runner in runners:
            await runner.cleanup()
