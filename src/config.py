from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import secrets
import socket
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List


def _restrict_dir_acl(path: Path) -> None:
    if sys.platform != "win32":
        return
    marker = path / ".acl_ok"
    if marker.exists():
        return
    user = os.environ.get("USERNAME", "")
    if not user:
        return
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F"],
            capture_output=True,
            timeout=3,
            creationflags=creationflags,
        )
        if proc.returncode == 0:
            marker.write_text("1", encoding="utf-8")
    except Exception:
        pass


def get_app_dir() -> Path:
    custom = os.environ.get("MICBRIDGE_HOME")
    if custom:
        path = Path(custom)
        path.mkdir(parents=True, exist_ok=True)
        return path
    path = Path.home() / ".micbridge"
    path.mkdir(parents=True, exist_ok=True)
    _restrict_dir_acl(path)
    return path


def generate_pin() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


@dataclass
class AppConfig:
    https_port: int = 8443
    usb_port: int = 8765
    pin: str = field(default_factory=generate_pin)
    preferred_ip: str = ""
    output_device_name: str = ""
    output_hostapi: str = ""
    gain_db: float = 0.0
    muted: bool = False
    hpf_hz: int = 80
    noise_reduction: str = "standard"
    noise_gate: bool = False
    howling_detect: bool = True
    target_latency_ms: int = 60
    hotkey: str = "Ctrl+Shift+M"
    minimize_to_tray: bool = True
    adb_path: str = ""
    bind_selected_ip_only: bool = True
    usb_only_mode: bool = False
    lock_active_session: bool = True
    auto_rotate_pin_on_start: bool = True
    autostart: bool = False

    def clamp(self) -> None:
        self.https_port = int(min(max(self.https_port, 1024), 65535))
        self.usb_port = int(min(max(self.usb_port, 1024), 65535))
        if not re.fullmatch(r"\d{6}", str(self.pin)):
            self.pin = generate_pin()
        self.gain_db = float(min(max(self.gain_db, -12.0), 24.0))
        if self.hpf_hz not in (0, 80, 120):
            self.hpf_hz = 80
        if self.noise_reduction not in ("off", "light", "standard", "strong"):
            self.noise_reduction = "standard"
        if self.target_latency_ms not in (30, 60, 120):
            self.target_latency_ms = 60


def config_path(base_dir: Path | None = None) -> Path:
    return (base_dir or get_app_dir()) / "config.json"


def load_config(base_dir: Path | None = None) -> AppConfig:
    path = config_path(base_dir)
    if not path.exists():
        cfg = AppConfig()
        save_config(cfg, base_dir)
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        valid_fields = AppConfig.__dataclass_fields__.keys()
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        cfg = AppConfig(**filtered)
        cfg.clamp()
        return cfg
    except Exception:
        cfg = AppConfig()
        save_config(cfg, base_dir)
        return cfg


def save_config(cfg: AppConfig, base_dir: Path | None = None) -> None:
    cfg.clamp()
    path = config_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(asdict(cfg), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)


@dataclass
class NetworkInterface:
    name: str
    ip: str
    is_private: bool
    is_virtual: bool
    is_wifi: bool
    score: int

    @property
    def display_label(self) -> str:
        tags: List[str] = []
        if self.is_wifi:
            tags.append("Wi-Fi")
        if self.is_virtual:
            tags.append("虚拟/VPN")
        elif not self.is_private:
            tags.append("公网/校园网")
        suffix = f" [{' · '.join(tags)}]" if tags else ""
        return f"{self.ip}  ({self.name}{suffix})"


_VIRTUAL_PATTERNS = (
    "atrust",
    "sangfor",
    "vmware",
    "virtualbox",
    "vbox",
    "vethernet",
    "hyper-v",
    "wsl",
    "loopback",
    "tap",
    "tun",
    "tailscale",
    "zerotier",
    "hamachi",
    "radmin",
    "vpn",
    "clash",
    "mihomo",
    "sing-box",
    "wireguard",
    "openvpn",
    "bluetooth",
    "蓝牙",
    "pseudo",
    "teredo",
    "isatap",
    "npcap",
)

_WIFI_PATTERNS = ("wi-fi", "wifi", "wlan", "wireless", "无线")


def _is_rfc1918(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        a, b = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    return (
        a == 10
        or (a == 192 and b == 168)
        or (a == 172 and 16 <= b <= 31)
    )


def _score_interface(name: str, ip: str) -> tuple[bool, bool, bool, int]:
    low = name.lower()
    is_private = _is_rfc1918(ip)
    is_virtual = any(p in low for p in _VIRTUAL_PATTERNS)
    is_wifi = any(p in low for p in _WIFI_PATTERNS)

    score = 0
    if not is_virtual:
        score += 100
    if is_private:
        score += 40
    if is_wifi:
        score += 20
    if ip.startswith("192.168."):
        score += 10
    elif ip.startswith("172.") and is_private:
        score += 5
    return is_private, is_virtual, is_wifi, score


def rank_interfaces(pairs: List[tuple[str, str]]) -> List[NetworkInterface]:
    seen: set[str] = set()
    result: List[NetworkInterface] = []
    for name, ip in pairs:
        if not ip or ip in seen or ip.startswith("127.") or ip.startswith("169.254."):
            continue
        seen.add(ip)
        is_private, is_virtual, is_wifi, score = _score_interface(name, ip)
        result.append(
            NetworkInterface(
                name=name,
                ip=ip,
                is_private=is_private,
                is_virtual=is_virtual,
                is_wifi=is_wifi,
                score=score,
            )
        )
    result.sort(key=lambda item: (-item.score, item.ip))
    return result


def _win32_ipv4_interfaces() -> List[tuple[str, str]]:
    """Query active Windows IPv4 adapters via iphlpapi without spawning a subprocess."""
    af_inet = 2
    flags = 0x0002 | 0x0004 | 0x0008  # SKIP_ANYCAST | SKIP_MULTICAST | SKIP_DNS_SERVER
    err_overflow = 111
    oper_up = 1

    class SOCKADDR_IN(ctypes.Structure):
        _fields_ = [
            ("sin_family", ctypes.c_ushort),
            ("sin_port", ctypes.c_ushort),
            ("sin_addr", ctypes.c_ubyte * 4),
            ("sin_zero", ctypes.c_char * 8),
        ]

    class SOCKET_ADDRESS(ctypes.Structure):
        _fields_ = [("lpSockaddr", ctypes.c_void_p), ("iSockaddrLength", ctypes.c_int)]

    class IP_ADAPTER_UNICAST_ADDRESS(ctypes.Structure):
        pass

    IP_ADAPTER_UNICAST_ADDRESS._fields_ = [
        ("Length", wt.ULONG),
        ("Flags", wt.DWORD),
        ("Next", ctypes.POINTER(IP_ADAPTER_UNICAST_ADDRESS)),
        ("Address", SOCKET_ADDRESS),
    ]

    class IP_ADAPTER_ADDRESSES(ctypes.Structure):
        pass

    IP_ADAPTER_ADDRESSES._fields_ = [
        ("Length", wt.ULONG),
        ("IfIndex", wt.DWORD),
        ("Next", ctypes.POINTER(IP_ADAPTER_ADDRESSES)),
        ("AdapterName", ctypes.c_char_p),
        ("FirstUnicastAddress", ctypes.POINTER(IP_ADAPTER_UNICAST_ADDRESS)),
        ("FirstAnycastAddress", ctypes.c_void_p),
        ("FirstMulticastAddress", ctypes.c_void_p),
        ("FirstDnsServerAddress", ctypes.c_void_p),
        ("DnsSuffix", wt.LPWSTR),
        ("Description", wt.LPWSTR),
        ("FriendlyName", wt.LPWSTR),
        ("PhysicalAddress", ctypes.c_ubyte * 8),
        ("PhysicalAddressLength", wt.DWORD),
        ("Flags", wt.DWORD),
        ("Mtu", wt.DWORD),
        ("IfType", wt.DWORD),
        ("OperStatus", ctypes.c_int),
    ]

    pairs: List[tuple[str, str]] = []
    iphlpapi = ctypes.windll.iphlpapi
    buf_len = wt.ULONG(16384)
    buf = ctypes.create_string_buffer(buf_len.value)
    ret = iphlpapi.GetAdaptersAddresses(af_inet, flags, None, ctypes.byref(buf), ctypes.byref(buf_len))
    if ret == err_overflow:
        buf = ctypes.create_string_buffer(buf_len.value)
        ret = iphlpapi.GetAdaptersAddresses(af_inet, flags, None, ctypes.byref(buf), ctypes.byref(buf_len))
    if ret != 0:
        return pairs

    ptr = ctypes.cast(buf, ctypes.POINTER(IP_ADAPTER_ADDRESSES))
    while ptr:
        ad = ptr.contents
        if ad.OperStatus == oper_up:
            u = ad.FirstUnicastAddress
            while u:
                ua = u.contents
                if ua.Address.lpSockaddr:
                    sin = ctypes.cast(ua.Address.lpSockaddr, ctypes.POINTER(SOCKADDR_IN)).contents
                    if sin.sin_family == af_inet:
                        ip = socket.inet_ntop(af_inet, bytes(sin.sin_addr))
                        pairs.append((ad.FriendlyName or "网络接口", ip))
                u = ua.Next
        ptr = ad.Next
    return pairs


def detect_local_interfaces() -> List[NetworkInterface]:
    pairs: List[tuple[str, str]] = []
    if sys.platform == "win32":
        try:
            pairs = _win32_ipv4_interfaces()
        except Exception:
            pairs = []

    if not pairs:
        try:
            host_ips = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
            for info in host_ips:
                pairs.append(("本机网络", info[4][0]))
        except OSError:
            pass
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                pairs.append(("默认路由", s.getsockname()[0]))
        except OSError:
            pass

    ranked = rank_interfaces(pairs)
    if not ranked:
        return [
            NetworkInterface(
                name="本地回环",
                ip="127.0.0.1",
                is_private=True,
                is_virtual=True,
                is_wifi=False,
                score=0,
            )
        ]
    return ranked
