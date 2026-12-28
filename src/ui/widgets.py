from __future__ import annotations

import math

from PyQt5.QtCore import Qt, QRectF
from PyQt5.QtGui import QColor, QLinearGradient, QPainter, QPen
from PyQt5.QtWidgets import QGraphicsDropShadowEffect, QWidget


def apply_card_shadow(widget: QWidget) -> None:
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(20)
    shadow.setOffset(0, 4)
    shadow.setColor(QColor(15, 23, 42, 16))
    widget.setGraphicsEffect(shadow)


class LevelMeterWidget(QWidget):
    """Minimal rounded pill VU meter with smooth decay and peak hold."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rms_db = -60.0
        self._peak_db = -60.0
        self._peak_hold_db = -60.0
        self._hold_ticks = 0
        self._muted = False
        self._clipping = False
        self.setFixedHeight(20)

    @staticmethod
    def _lin_to_db(val: float) -> float:
        if val <= 1e-4:
            return -60.0
        return max(-60.0, min(0.0, 20.0 * math.log10(val)))

    def update_levels(self, rms: float, peak: float, muted: bool, clipping: bool) -> None:
        target_rms = -60.0 if muted else self._lin_to_db(rms)
        target_peak = -60.0 if muted else self._lin_to_db(peak)

        self._rms_db = target_rms if target_rms > self._rms_db else self._rms_db * 0.78 + target_rms * 0.22
        self._peak_db = target_peak if target_peak > self._peak_db else self._peak_db * 0.80 + target_peak * 0.20

        if self._peak_db >= self._peak_hold_db:
            self._peak_hold_db = self._peak_db
            self._hold_ticks = 22
        else:
            if self._hold_ticks > 0:
                self._hold_ticks -= 1
            else:
                self._peak_hold_db = max(-60.0, self._peak_hold_db - 1.2)

        self._muted = muted
        self._clipping = clipping and not muted
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        w = float(self.width())
        bar_y = 3.0
        bar_h = 14.0
        radius = 7.0

        p.setPen(QPen(QColor("#E2E8F0"), 1))
        p.setBrush(QColor("#EEF2F6"))
        p.drawRoundedRect(QRectF(0.5, bar_y, w - 1.0, bar_h), radius, radius)

        norm_rms = max(0.0, min(1.0, (self._rms_db + 60.0) / 60.0))
        if norm_rms > 0.006:
            fill_w = max(8.0, (w - 4.0) * norm_rms)
            grad = QLinearGradient(2.0, 0.0, w - 2.0, 0.0)
            if self._muted:
                grad.setColorAt(0.0, QColor("#F59E0B"))
                grad.setColorAt(1.0, QColor("#D97706"))
            else:
                grad.setColorAt(0.0, QColor("#14B8A6"))
                grad.setColorAt(0.65, QColor("#10B981"))
                grad.setColorAt(0.86, QColor("#F59E0B"))
                grad.setColorAt(1.0, QColor("#EF4444"))
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(2.0, bar_y + 2.0, fill_w, bar_h - 4.0), 5.0, 5.0)

        norm_hold = max(0.0, min(1.0, (self._peak_hold_db + 60.0) / 60.0))
        if norm_hold > 0.015:
            px = 2.0 + (w - 6.0) * norm_hold
            tick_color = QColor("#EF4444") if self._clipping else QColor("#0F172A")
            p.setPen(QPen(tick_color, 2.0))
            p.drawLine(int(px), int(bar_y + 3), int(px), int(bar_y + bar_h - 3))
