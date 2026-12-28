from __future__ import annotations

import io
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon, QImage, QPixmap

_STATE_COLORS = {
    "idle": ("#334155", "#CBD5E1"),
    "connected": ("#0D9488", "#ECFEFF"),
    "muted": ("#D97706", "#FFFBEB"),
    "warn": ("#DC2626", "#FEF2F2"),
}


def render_mic_image(state: str = "idle", size: int = 128) -> Image.Image:
    bg, fg = _STATE_COLORS.get(state, _STATE_COLORS["idle"])
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = size // 16
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=size // 4,
        fill=bg,
    )

    cx = size // 2
    cap_w = int(size * 0.24)
    cap_top = int(size * 0.20)
    cap_bot = int(size * 0.56)
    draw.rounded_rectangle(
        [cx - cap_w // 2, cap_top, cx + cap_w // 2, cap_bot],
        radius=cap_w // 2,
        fill=fg,
    )

    stroke = max(4, size // 16)
    arc_r = int(size * 0.24)
    arc_top = int(size * 0.34)
    draw.arc(
        [cx - arc_r, arc_top, cx + arc_r, arc_top + arc_r * 2 - int(size * 0.06)],
        start=0,
        end=180,
        fill=fg,
        width=stroke,
    )

    stem_top = arc_top + arc_r * 2 - int(size * 0.08)
    stem_bot = int(size * 0.80)
    draw.line([cx, stem_top, cx, stem_bot], fill=fg, width=stroke)
    base_w = int(size * 0.28)
    draw.line([cx - base_w // 2, stem_bot, cx + base_w // 2, stem_bot], fill=fg, width=stroke)

    if state == "muted":
        draw.line(
            [int(size * 0.23), int(size * 0.77), int(size * 0.77), int(size * 0.23)],
            fill="#FEF3C7",
            width=max(6, size // 14),
        )
    return img


def make_app_icon(state: str = "idle", size: int = 128) -> QIcon:
    img = render_mic_image(state=state, size=size)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    qimg = QImage.fromData(buf.getvalue(), "PNG")
    return QIcon(QPixmap.fromImage(qimg))


def export_app_ico(out_path: Path, state: str = "connected") -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = render_mic_image(state=state, size=256)
    img.save(
        out_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return out_path


def ensure_chevron_png(out_path: Path) -> Path:
    if out_path.is_file():
        return out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (24, 24), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.line([(6, 9), (12, 15), (18, 9)], fill="#64748B", width=3, joint="curve")
    img.save(out_path, format="PNG")
    return out_path


def make_qr_pixmap(url: str, size: int = 230) -> QPixmap:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    pil_img = qr.make_image(fill_color="#0F172A", back_color="#FFFFFF").convert("RGB")
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    qimg = QImage.fromData(buf.getvalue(), "PNG")
    pix = QPixmap.fromImage(qimg)
    return pix.scaled(size, size, Qt.KeepAspectRatio, Qt.FastTransformation)
