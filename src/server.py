from __future__ import annotations

import asyncio
import json
import secrets
import struct
import sys
import threading
import time
import urllib.parse
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Deque, Dict, Optional, Set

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

MAX_WS_MSG_BYTES = 65536
MAX_UNAUTH_SOCKETS = 8
MAX_AUTH_FAILURES = 5
AUTH_WINDOW_S = 120.0
AUTH_LOCKOUT_S = 120.0
MAX_AUDIO_PACKETS_PER_SEC = 300

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store, max-age=0",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "connect-src 'self' ws: wss:; "
        "style-src 'self'; "
        "script-src 'self'; "
        "img-src 'self' data:;"
    ),
}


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


def _is_origin_allowed(origin: Optional[str], host_header: str, transport: str) -> bool:
    if not origin:
        return True
    try:
        parsed = urllib.parse.urlparse(origin)
    except Exception:
        return False
    expected_scheme = "https" if transport == "wifi" else "http"
    if parsed.scheme.lower() != expected_scheme:
        return False
    if not parsed.netloc or not host_header:
        return False
    return parsed.netloc.lower() == host_header.lower()


@web.middleware
async def _security_headers_middleware(request: web.Request, handler):
    resp = await handler(request)
    if not isinstance(resp, web.WebSocketResponse):
        for k, v in _SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
    return resp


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
    """Hardened dual-listener aiohttp server: HTTPS for LAN Wi-Fi + loopback HTTP for Android USB."""

    def __init__(
        self,
        engine: AudioEngine,
        *,
        certs_dir: Path,
        ips: list[str],
        https_port: int = 8443,
        usb_port: int = 8765,
        https_bind_host: str = "0.0.0.0",
        enable_wifi: bool = True,
        lock_active_session: bool = True,
        unauth_timeout_s: float = 15.0,
        pin: str = "000000",
        on_status_change: Optional[Callable[[ClientStatus], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        on_revoke_pin: Optional[Callable[[], None]] = None,
    ) -> None:
        self.engine = engine
        self.certs_dir = certs_dir
        self.ips = list(ips)
        self.https_port = https_port
        self.usb_port = usb_port
        self.https_bind_host = https_bind_host or "0.0.0.0"
        self.enable_wifi = bool(enable_wifi)
        self.lock_active_session = bool(lock_active_session)
        self.unauth_timeout_s = float(unauth_timeout_s)
        self._pin = pin
        self._on_status_change = on_status_change
        self._on_log = on_log
        self._on_revoke_pin = on_revoke_pin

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
        self._unauth_sockets: Set[web.WebSocketResponse] = set()
        self._https_ok = False
        self._usb_ok = False

        self._auth_failures: Dict[str, Deque[float]] = {}
        self._locked_until: Dict[str, float] = {}

    @property
    def pin(self) -> str:
        return self._pin

    def set_pin(self, pin: str) -> None:
        self._pin = pin

    def set_lock_active_session(self, locked: bool) -> None:
        self.lock_active_session = bool(locked)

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
        if self.enable_wifi:
            return True, f"HTTPS ({self.https_bind_host}:{self.https_port}) 与 USB (127.0.0.1:{self.usb_port}) 已启动。"
        return True, f"仅 USB 模式已启动 (127.0.0.1:{self.usb_port})，Wi-Fi 端口已关闭。"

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

    def reconfigure(self, *, ips: list[str], https_bind_host: str, enable_wifi: bool) -> tuple[bool, str]:
        self.stop()
        self.ips = list(ips)
        self.https_bind_host = https_bind_host or "0.0.0.0"
        self.enable_wifi = bool(enable_wifi)
        return self.start()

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
        app = web.Application(middlewares=[_security_headers_middleware])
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
            )

        return handler

    async def _handle_ca_cert(self, _request: web.Request) -> web.Response:
        if not self._ca_cert_path or not self._ca_cert_path.is_file():
            return web.Response(status=404, text="CA certificate not available")
        return web.Response(
            body=self._ca_cert_path.read_bytes(),
            content_type="application/x-x509-ca-cert",
            headers={"Content-Disposition": 'attachment; filename="MicBridge-CA.crt"'},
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

    def _is_ip_locked(self, ip: str, now: float) -> int:
        until = self._locked_until.get(ip, 0.0)
        if now < until:
            return max(1, int(until - now))
        return 0

    def _record_auth_failure(self, ip: str, now: float) -> int:
        dq = self._auth_failures.setdefault(ip, deque())
        while dq and (now - dq[0]) > AUTH_WINDOW_S:
            dq.popleft()
        dq.append(now)
        if len(dq) >= MAX_AUTH_FAILURES:
            dq.clear()
            self._locked_until[ip] = now + AUTH_LOCKOUT_S
            self._emit_log(f"安全提醒：来自 {ip} 的配对码连续失败 {MAX_AUTH_FAILURES} 次，已临时锁定 {int(AUTH_LOCKOUT_S)} 秒。")
            return int(AUTH_LOCKOUT_S)
        return 0

    def _clear_auth_failures(self, ip: str) -> None:
        self._auth_failures.pop(ip, None)
        self._locked_until.pop(ip, None)

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        transport = str(request.app[TRANSPORT_KEY])
        remote_ip = request.remote or "unknown"
        origin = request.headers.get("Origin")
        host_header = request.headers.get("Host", "")

        ws = web.WebSocketResponse(heartbeat=15.0, max_msg_size=MAX_WS_MSG_BYTES)
        await ws.prepare(request)

        if not _is_origin_allowed(origin, host_header, transport):
            self._emit_log(f"安全拦截：拒绝异常 Origin ({origin}) 的 WebSocket 请求。")
            await ws.close(code=4003, message=b"bad_origin")
            return ws

        if len(self._unauth_sockets) >= MAX_UNAUTH_SOCKETS:
            await ws.close(code=4009, message=b"too_many_pending")
            return ws

        self._sockets.add(ws)
        self._unauth_sockets.add(ws)

        ua_name = _friendly_device_name(request.headers.get("User-Agent", ""))
        token_query = request.query.get("token", "")
        authed = False
        sample_rate = 48000
        claimed_active = False
        timeout_task: Optional[asyncio.Task[None]] = None
        pkt_window_start = time.monotonic()
        pkt_window_count = 0

        async def _unauth_watchdog() -> None:
            await asyncio.sleep(self.unauth_timeout_s)
            if not authed and not ws.closed:
                await self._safe_send_text(ws, json.dumps({"type": "auth_timeout"}))
                await ws.close(code=4008, message=b"auth_timeout")

        timeout_task = asyncio.create_task(_unauth_watchdog())

        async def claim_slot(device_label: str) -> bool:
            nonlocal claimed_active
            prev = self._active_ws
            if prev is not None and prev is not ws and not prev.closed:
                if self.lock_active_session and self._status.connected and self._status.remote_ip and self._status.remote_ip != remote_ip:
                    self._emit_log(f"安全拦截：已有手机连接中，已拒绝来自 {remote_ip} 的抢占连接。")
                    await self._safe_send_text(
                        ws,
                        json.dumps({"type": "session_locked", "reason": "电脑端当前正在使用另一个麦克风会话，请先在电脑端断开。"}),
                    )
                    await ws.close(code=4003, message=b"session_locked")
                    return False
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
            return True

        try:
            now = time.monotonic()
            lock_secs = self._is_ip_locked(remote_ip, now)
            if lock_secs > 0:
                await self._safe_send_text(
                    ws,
                    json.dumps({"type": "auth_locked", "reason": f"错误次数过多，请 {lock_secs} 秒后再试。"}),
                )
                await ws.close(code=4008, message=b"rate_limited")
                return ws

            if token_query:
                if self._verify_pin(token_query):
                    authed = True
                    self._clear_auth_failures(remote_ip)
                    self._unauth_sockets.discard(ws)
                    if timeout_task:
                        timeout_task.cancel()
                    await self._safe_send_text(ws, json.dumps({"type": "auth_ok"}))
                    if not await claim_slot(ua_name):
                        return ws
                else:
                    locked = self._record_auth_failure(remote_ip, now)
                    if locked > 0:
                        await self._safe_send_text(
                            ws,
                            json.dumps({"type": "auth_locked", "reason": f"错误次数过多，请 {locked} 秒后再试。"}),
                        )
                        await ws.close(code=4008, message=b"rate_limited")
                        return ws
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
                        now = time.monotonic()
                        lock_secs = self._is_ip_locked(remote_ip, now)
                        if lock_secs > 0:
                            await self._safe_send_text(
                                ws,
                                json.dumps({"type": "auth_locked", "reason": f"错误次数过多，请 {lock_secs} 秒后再试。"}),
                            )
                            await ws.close(code=4008, message=b"rate_limited")
                            break

                        pin_try = str(data.get("pin", ""))
                        if self._verify_pin(pin_try):
                            authed = True
                            self._clear_auth_failures(remote_ip)
                            self._unauth_sockets.discard(ws)
                            if timeout_task:
                                timeout_task.cancel()
                            await self._safe_send_text(ws, json.dumps({"type": "auth_ok"}))
                            if not claimed_active:
                                if not await claim_slot(ua_name):
                                    break
                        else:
                            locked = self._record_auth_failure(remote_ip, now)
                            if locked > 0:
                                await self._safe_send_text(
                                    ws,
                                    json.dumps({"type": "auth_locked", "reason": f"错误次数过多，请 {locked} 秒后再试。"}),
                                )
                                await ws.close(code=4008, message=b"rate_limited")
                                break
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

                    elif mtype == "revoke":
                        self._emit_log("手机端已主动销毁本次配对授权。")
                        if self._on_revoke_pin:
                            self._on_revoke_pin()
                        await ws.close(code=4000, message=b"revoked_by_client")
                        break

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
                    now = time.monotonic()
                    if now - pkt_window_start >= 1.0:
                        pkt_window_start = now
                        pkt_window_count = 0
                    pkt_window_count += 1
                    if pkt_window_count > MAX_AUDIO_PACKETS_PER_SEC:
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
            if timeout_task and not timeout_task.done():
                timeout_task.cancel()
            self._unauth_sockets.discard(ws)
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

        # 1) HTTPS listener for LAN Wi-Fi (bind to selected adapter IP when enabled)
        if self.enable_wifi:
            try:
                ca_path, srv_cert, srv_key = ensure_certificates(self.certs_dir, self.ips)
                self._ca_cert_path = ca_path
                ssl_ctx = build_ssl_context(srv_cert, srv_key)
                https_app = self._build_app("wifi")
                https_runner = web.AppRunner(https_app, access_log=None)
                await https_runner.setup()
                https_site = web.TCPSite(
                    https_runner,
                    host=self.https_bind_host,
                    port=self.https_port,
                    ssl_context=ssl_ctx,
                )
                await https_site.start()
                runners.append(https_runner)
                self._https_ok = True
            except Exception as exc:
                errors.append(f"Wi-Fi HTTPS ({self.https_bind_host}:{self.https_port}) 启动失败：{exc}")
        else:
            self._https_ok = False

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

        if (self.enable_wifi and not self._https_ok and not self._usb_ok) or (not self.enable_wifi and not self._usb_ok):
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
