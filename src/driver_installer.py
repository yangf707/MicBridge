from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import platform
import re
import shutil
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .config import get_app_dir

VBCABLE_PAGE_URL = "https://vb-audio.com/Cable/"
VBCABLE_FALLBACK_ZIP_URL = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack46.zip"
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024

_ZIP_LINK_RE = re.compile(
    r"https://[^\s\"'<>]+?VBCABLE_Driver_Pack(\d+)[^\s\"'<>]*\.zip",
    re.IGNORECASE,
)


def expected_setup_filename() -> str:
    is_64 = "64" in platform.machine() or sys.maxsize > 2**32
    return "VBCABLE_Setup_x64.exe" if is_64 else "VBCABLE_Setup.exe"


def is_trusted_vbcable_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host == "vb-audio.com" or host.endswith(".vb-audio.com")


def parse_latest_vbcable_zip_url(html: str) -> Optional[str]:
    matches: List[Tuple[int, str]] = []
    for match in _ZIP_LINK_RE.finditer(html):
        url = match.group(0)
        if not is_trusted_vbcable_url(url):
            continue
        try:
            ver = int(match.group(1))
        except ValueError:
            ver = 0
        matches.append((ver, url))
    if not matches:
        return None
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def find_local_vbcable_setup(extra_roots: Optional[List[Path]] = None, caller_file: Optional[Path] = None) -> Optional[Path]:
    exe_name = expected_setup_filename()
    roots: List[Path] = [get_app_dir()]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        roots.extend([exe_dir, exe_dir.parent])
        if len(exe_dir.parents) >= 2:
            roots.append(exe_dir.parents[1])
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
    if caller_file is not None:
        resolved = caller_file.resolve()
        if len(resolved.parents) >= 3:
            roots.append(resolved.parents[2])
    roots.append(Path(__file__).resolve().parent.parent)
    if extra_roots:
        roots.extend(extra_roots)

    seen: set[Path] = set()
    for root in roots:
        if root in seen:
            continue
        seen.add(root)
        candidate = root / "drivers" / "vbcable" / exe_name
        if candidate.is_file():
            return candidate
    return None


def verify_authenticode_signature(path: Path) -> Tuple[bool, str]:
    """Verify Windows Authenticode signature via wintrust.dll (WinVerifyTrust)."""
    if sys.platform != "win32":
        return True, "非 Windows 平台跳过签名校验"
    if not path.is_file():
        return False, "安装文件不存在"

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wt.DWORD),
            ("Data2", wt.WORD),
            ("Data3", wt.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class WINTRUST_FILE_INFO(ctypes.Structure):
        _fields_ = [
            ("cbStruct", wt.DWORD),
            ("pcwszFilePath", wt.LPCWSTR),
            ("hFile", wt.HANDLE),
            ("pgKnownSubject", ctypes.POINTER(GUID)),
        ]

    class WINTRUST_DATA(ctypes.Structure):
        _fields_ = [
            ("cbStruct", wt.DWORD),
            ("pPolicyCallbackData", ctypes.c_void_p),
            ("pSIPClientData", ctypes.c_void_p),
            ("dwUIChoice", wt.DWORD),
            ("fdwRevocationChecks", wt.DWORD),
            ("dwUnionChoice", wt.DWORD),
            ("pFile", ctypes.POINTER(WINTRUST_FILE_INFO)),
            ("dwStateAction", wt.DWORD),
            ("hWVTStateData", wt.HANDLE),
            ("pwszURLReference", wt.LPCWSTR),
            ("dwProvFlags", wt.DWORD),
            ("dwUIContext", wt.DWORD),
            ("pSignatureSettings", ctypes.c_void_p),
        ]

    action_verify_v2 = GUID(
        0x00AAC56B,
        0xCD44,
        0x11D0,
        (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE),
    )

    fi = WINTRUST_FILE_INFO(ctypes.sizeof(WINTRUST_FILE_INFO), str(path), None, None)
    wd = WINTRUST_DATA()
    wd.cbStruct = ctypes.sizeof(WINTRUST_DATA)
    wd.dwUIChoice = 2  # WTD_UI_NONE
    wd.fdwRevocationChecks = 0  # WTD_REVOKE_NONE
    wd.dwUnionChoice = 1  # WTD_CHOICE_FILE
    wd.pFile = ctypes.pointer(fi)
    wd.dwStateAction = 1  # WTD_STATEACTION_VERIFY

    wintrust = ctypes.windll.wintrust
    res = wintrust.WinVerifyTrust(None, ctypes.byref(action_verify_v2), ctypes.byref(wd))
    wd.dwStateAction = 2  # WTD_STATEACTION_CLOSE
    wintrust.WinVerifyTrust(None, ctypes.byref(action_verify_v2), ctypes.byref(wd))

    if res == 0:
        return True, "官方数字签名校验通过"
    return False, f"安装程序数字签名校验失败 (0x{res & 0xFFFFFFFF:08X})"


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            member_path = (dest_resolved / member.filename).resolve()
            if dest_resolved not in member_path.parents and member_path != dest_resolved:
                raise ValueError(f"压缩包包含不安全路径：{member.filename}")
        zf.extractall(dest_resolved)


def _fetch_official_zip_url(ssl_ctx: ssl.SSLContext, page_url: str, fallback_url: str) -> str:
    try:
        req = urllib.request.Request(page_url, headers={"User-Agent": "MicBridge/1.3"})
        with urllib.request.urlopen(req, timeout=8, context=ssl_ctx) as resp:
            if is_trusted_vbcable_url(resp.geturl()):
                html = resp.read(512 * 1024).decode("utf-8", errors="replace")
                parsed = parse_latest_vbcable_zip_url(html)
                if parsed:
                    return parsed
    except Exception:
        pass
    return fallback_url


def download_and_prepare_vbcable(
    *,
    dest_dir: Optional[Path] = None,
    page_url: str = VBCABLE_PAGE_URL,
    fallback_url: str = VBCABLE_FALLBACK_ZIP_URL,
    ssl_ctx: Optional[ssl.SSLContext] = None,
    verify_signature: bool = True,
    on_progress: Optional[Callable[[str, int, int], None]] = None,
) -> Path:
    """Download official VB-Cable zip, verify HTTPS domain + zip safety + Authenticode, and return setup exe."""
    target_dir = dest_dir or (get_app_dir() / "drivers" / "vbcable")
    target_dir.mkdir(parents=True, exist_ok=True)
    ctx = ssl_ctx or ssl.create_default_context()

    if on_progress:
        on_progress("正在获取官方驱动地址...", 0, 0)

    zip_url = _fetch_official_zip_url(ctx, page_url, fallback_url)
    if not is_trusted_vbcable_url(zip_url) and zip_url != fallback_url:
        raise ValueError(f"不受信任的下载地址：{zip_url}")

    part_path = target_dir / "VBCABLE_Driver_Pack.zip.part"
    zip_path = target_dir / "VBCABLE_Driver_Pack.zip"

    try:
        req = urllib.request.Request(zip_url, headers={"User-Agent": "MicBridge/1.3"})
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            final_url = resp.geturl()
            if page_url == VBCABLE_PAGE_URL and not is_trusted_vbcable_url(final_url):
                raise ValueError(f"重定向到非官方域名：{final_url}")
            total_hdr = resp.headers.get("Content-Length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
            if total > MAX_DOWNLOAD_BYTES:
                raise ValueError("驱动压缩包体积异常，已中止下载。")

            downloaded = 0
            with part_path.open("wb") as fp:
                while True:
                    chunk = resp.read(32768)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > MAX_DOWNLOAD_BYTES:
                        raise ValueError("驱动下载超出大小限制。")
                    fp.write(chunk)
                    if on_progress:
                        on_progress("正在下载 VB-Cable 驱动...", downloaded, total)

        part_path.replace(zip_path)
    except Exception:
        if part_path.exists():
            part_path.unlink(missing_ok=True)
        raise

    if on_progress:
        on_progress("正在解压驱动包...", 100, 100)

    safe_extract_zip(zip_path, target_dir)

    setup_exe = target_dir / expected_setup_filename()
    if not setup_exe.is_file():
        raise FileNotFoundError(f"解压后未找到安装程序：{setup_exe.name}")

    if verify_signature:
        if on_progress:
            on_progress("正在校验官方数字签名...", 100, 100)
        sig_ok, sig_msg = verify_authenticode_signature(setup_exe)
        if not sig_ok:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise RuntimeError(sig_msg)

    return setup_exe
