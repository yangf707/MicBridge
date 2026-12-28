from __future__ import annotations

import ctypes
import math
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from PyQt5.QtCore import QTimer, Qt, QUrl, pyqtSignal
from PyQt5.QtGui import QCloseEvent, QDesktopServices
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..adb_helper import AdbDevice, find_adb_executable, list_devices, open_url_on_device, setup_reverse
from ..audio_engine import AudioEngine, AudioOutputDevice, list_output_devices
from ..autostart import set_autostart
from ..config import (
    AppConfig,
    NetworkInterface,
    detect_local_interfaces,
    generate_pin,
    get_app_dir,
    save_config,
)
from ..driver_installer import (
    VBCABLE_PAGE_URL,
    download_and_prepare_vbcable,
    find_local_vbcable_setup,
    verify_authenticode_signature,
)
from ..hotkey import HOTKEY_CHOICES, GlobalHotkeyManager
from ..icons import make_app_icon, make_qr_pixmap
from ..server import ClientStatus, MicBridgeServer
from .settings_dialog import DiagnosticsDialog, SettingsDialog
from .theme import build_light_qss
from .widgets import LevelMeterWidget, apply_card_shadow

_NR_LABELS = {
    "off": "关闭",
    "light": "轻度",
    "standard": "标准",
    "strong": "强力",
}


class MicBridgeWindow(QMainWindow):
    _status_signal = pyqtSignal(object)
    _log_signal = pyqtSignal(str)
    _driver_progress_signal = pyqtSignal(str, int, int)
    _driver_done_signal = pyqtSignal(bool, str)
    _revoke_signal = pyqtSignal()

    def __init__(self, cfg: AppConfig, *, rotate_pin_if_enabled: bool = True) -> None:
        super().__init__()
        self.cfg = cfg
        self._quitting = False
        self._tray_notified_once = False
        self._last_tray_state = ""
        self._driver_installing = False

        if rotate_pin_if_enabled and cfg.auto_rotate_pin_on_start:
            cfg.pin = generate_pin()
            save_config(cfg)

        self.interfaces: List[NetworkInterface] = detect_local_interfaces()
        self._current_iface: NetworkInterface = self._pick_initial_iface()
        self._devices: List[AudioOutputDevice] = []
        self._listen_test_enabled = False
        self._adb_devices: List[AdbDevice] = []
        self._adb_path: Optional[str] = find_adb_executable(cfg.adb_path)
        self.log_history: List[str] = []
        self._settings_dlg: Optional[SettingsDialog] = None

        self.engine = AudioEngine()
        self.engine.set_muted(cfg.muted)
        self.engine.update_dsp_params(
            hpf_hz=cfg.hpf_hz,
            noise_reduction=cfg.noise_reduction,
            noise_gate_enabled=cfg.noise_gate,
            howling_detect_enabled=cfg.howling_detect,
            gain_db=cfg.gain_db,
            target_latency_ms=cfg.target_latency_ms,
        )

        bind_host = self._current_iface.ip if cfg.bind_selected_ip_only else "0.0.0.0"
        self.server = MicBridgeServer(
            self.engine,
            certs_dir=get_app_dir() / "certs",
            ips=[iface.ip for iface in self.interfaces],
            https_port=cfg.https_port,
            usb_port=cfg.usb_port,
            https_bind_host=bind_host,
            enable_wifi=not cfg.usb_only_mode,
            lock_active_session=cfg.lock_active_session,
            pin=cfg.pin,
            on_status_change=lambda st: self._status_signal.emit(st),
            on_log=lambda msg: self._log_signal.emit(msg),
            on_revoke_pin=lambda: self._revoke_signal.emit(),
        )

        self._hotkey = GlobalHotkeyManager(self.toggle_mute)
        self._status_signal.connect(self._on_client_status)
        self._log_signal.connect(self._append_log)
        self._driver_progress_signal.connect(self._on_driver_progress)
        self._driver_done_signal.connect(self._on_driver_done)
        self._revoke_signal.connect(self._regenerate_pin)

        self._build_ui()
        self._setup_tray()
        self._update_mute_button()
        self._update_wifi_qr()
        self._update_summary_line()
        self.refresh_audio_devices()
        self._start_services()
        self._register_initial_hotkey(cfg.hotkey)
        self._refresh_adb_devices(quiet=True)

        if cfg.usb_only_mode:
            self.conn_tabs.setCurrentIndex(1)

        self._meter_timer = QTimer(self)
        self._meter_timer.setInterval(50)
        self._meter_timer.timeout.connect(self._tick_ui)
        self._meter_timer.start()

    @property
    def current_iface(self) -> NetworkInterface:
        return self._current_iface

    @property
    def current_ip(self) -> str:
        return self._current_iface.ip

    @property
    def listen_test_enabled(self) -> bool:
        return self._listen_test_enabled

    def _pick_initial_iface(self) -> NetworkInterface:
        if self.cfg.preferred_ip:
            for iface in self.interfaces:
                if iface.ip == self.cfg.preferred_ip:
                    return iface
        return self.interfaces[0]

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        self.setWindowTitle("MicBridge")
        self.setWindowIcon(make_app_icon("connected"))
        self.resize(830, 525)
        self.setMinimumSize(790, 500)
        self.setStyleSheet(build_light_qss())

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(20, 16, 20, 18)
        outer.setSpacing(14)

        # ---------------- Minimal Header Bar ----------------
        header = QHBoxLayout()
        header.setSpacing(10)

        self.header_icon = QLabel()
        self.header_icon.setPixmap(make_app_icon("connected", 64).pixmap(28, 28))
        header.addWidget(self.header_icon)

        title = QLabel("MicBridge")
        title.setObjectName("appTitle")
        header.addWidget(title)

        self.conn_pill = QLabel("等待连接")
        self.conn_pill.setObjectName("statusPill")
        header.addWidget(self.conn_pill)

        header.addStretch(1)

        self.mic_status_btn = QPushButton("⚠ 未安装虚拟麦克风")
        self.mic_status_btn.setObjectName("micStatusBtn")
        self.mic_status_btn.setProperty("ready", "false")
        self.mic_status_btn.setCursor(Qt.PointingHandCursor)
        self.mic_status_btn.clicked.connect(self._on_mic_status_clicked)
        header.addWidget(self.mic_status_btn)

        diag_btn = QPushButton("诊断")
        diag_btn.setObjectName("pillBtn")
        diag_btn.setCursor(Qt.PointingHandCursor)
        diag_btn.clicked.connect(self.open_diagnostics)
        header.addWidget(diag_btn)

        settings_btn = QPushButton("高级设置")
        settings_btn.setObjectName("pillBtn")
        settings_btn.setCursor(Qt.PointingHandCursor)
        settings_btn.clicked.connect(self._open_settings)
        header.addWidget(settings_btn)

        outer.addLayout(header)

        # ---------------- Two Balanced White Cards ----------------
        cards_row = QHBoxLayout()
        cards_row.setSpacing(16)
        outer.addLayout(cards_row, 1)

        # Left Card: Connect Phone
        left_card = QFrame()
        left_card.setObjectName("card")
        left_card.setFixedWidth(346)
        apply_card_shadow(left_card)
        ll = QVBoxLayout(left_card)
        ll.setContentsMargins(18, 16, 18, 16)
        ll.setSpacing(10)

        left_title = QLabel("1. 连接手机")
        left_title.setObjectName("cardTitle")
        ll.addWidget(left_title)

        self.conn_tabs = QTabWidget()
        self.conn_tabs.setUsesScrollButtons(False)
        ll.addWidget(self.conn_tabs, 1)

        # Tab 1: Wi-Fi QR
        wifi_tab = QWidget()
        wl = QVBoxLayout(wifi_tab)
        wl.setContentsMargins(0, 8, 0, 0)
        wl.setSpacing(8)
        wl.setAlignment(Qt.AlignTop)

        qr_wrap = QHBoxLayout()
        qr_wrap.addStretch(1)
        self.qr_label = QLabel()
        self.qr_label.setAlignment(Qt.AlignCenter)
        self.qr_label.setFixedSize(198, 198)
        qr_wrap.addWidget(self.qr_label)
        qr_wrap.addStretch(1)
        wl.addLayout(qr_wrap)

        self.scan_hint_label = QLabel("用手机相机或浏览器扫码即可使用")
        self.scan_hint_label.setObjectName("mutedText")
        self.scan_hint_label.setAlignment(Qt.AlignCenter)
        wl.addWidget(self.scan_hint_label)

        self.net_hint_label = QLabel("")
        self.net_hint_label.setObjectName("tinyText")
        self.net_hint_label.setAlignment(Qt.AlignCenter)
        self.net_hint_label.setWordWrap(True)
        self.net_hint_label.setStyleSheet("color: #B45309; font-size: 11px;")
        wl.addWidget(self.net_hint_label)

        wl.addStretch(1)

        pin_row = QHBoxLayout()
        pin_row.setSpacing(6)
        pin_lbl = QLabel("配对码")
        pin_lbl.setObjectName("mutedText")
        pin_row.addWidget(pin_lbl)

        self.pin_value_label = QLabel(self.cfg.pin)
        self.pin_value_label.setObjectName("pinBadge")
        pin_row.addWidget(self.pin_value_label)

        regen_btn = QPushButton("换码")
        regen_btn.setObjectName("ghostBtn")
        regen_btn.setCursor(Qt.PointingHandCursor)
        regen_btn.clicked.connect(self._regenerate_pin)
        pin_row.addWidget(regen_btn)

        pin_row.addStretch(1)

        self.copy_wifi_btn = QPushButton("复制链接")
        self.copy_wifi_btn.setCursor(Qt.PointingHandCursor)
        self.copy_wifi_btn.clicked.connect(lambda: self._copy_text(self._wifi_url(), "已复制 Wi-Fi 链接"))
        pin_row.addWidget(self.copy_wifi_btn)
        wl.addLayout(pin_row)

        self.conn_tabs.addTab(wifi_tab, "扫码连接")

        # Tab 2: Android USB
        usb_tab = QWidget()
        ul = QVBoxLayout(usb_tab)
        ul.setContentsMargins(0, 10, 0, 0)
        ul.setSpacing(10)

        step_box = QFrame()
        step_box.setObjectName("softBox")
        sb_lay = QVBoxLayout(step_box)
        sb_lay.setContentsMargins(12, 10, 12, 10)
        sb_lay.setSpacing(4)
        step_lbl = QLabel(
            "Android 数据线直连（无 Wi-Fi 延迟、免证书）：\n"
            "1. 手机开启「USB 调试」并允许此电脑\n"
            "2. 下方选中手机后点击「一键连接手机」"
        )
        step_lbl.setObjectName("mutedText")
        step_lbl.setWordWrap(True)
        sb_lay.addWidget(step_lbl)
        ul.addWidget(step_box)

        self.adb_status_label = QLabel("")
        self.adb_status_label.setObjectName("tinyText")
        self.adb_status_label.setWordWrap(True)
        ul.addWidget(self.adb_status_label)

        dev_row = QHBoxLayout()
        self.adb_combo = QComboBox()
        dev_row.addWidget(self.adb_combo, 1)
        refresh_adb_btn = QPushButton("刷新")
        refresh_adb_btn.clicked.connect(lambda: self._refresh_adb_devices(quiet=False))
        dev_row.addWidget(refresh_adb_btn)
        ul.addLayout(dev_row)

        self.usb_connect_btn = QPushButton("一键连接手机")
        self.usb_connect_btn.setObjectName("primaryBtn")
        self.usb_connect_btn.setMinimumHeight(38)
        self.usb_connect_btn.setCursor(Qt.PointingHandCursor)
        self.usb_connect_btn.clicked.connect(self._one_click_usb_connect)
        ul.addWidget(self.usb_connect_btn)

        ul.addStretch(1)

        usb_tools = QHBoxLayout()
        usb_tools.setSpacing(6)
        pick_adb_btn = QPushButton("设置 adb")
        pick_adb_btn.setObjectName("ghostBtn")
        pick_adb_btn.clicked.connect(self._choose_adb_path)
        usb_tools.addWidget(pick_adb_btn)

        dl_adb_btn = QPushButton("下载工具")
        dl_adb_btn.setObjectName("ghostBtn")
        dl_adb_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://developer.android.com/tools/releases/platform-tools"))
        )
        usb_tools.addWidget(dl_adb_btn)

        usb_tools.addStretch(1)

        copy_usb_btn = QPushButton("复制地址")
        copy_usb_btn.setObjectName("ghostBtn")
        copy_usb_btn.clicked.connect(lambda: self._copy_text(self._usb_url(), "已复制 USB 本地链接"))
        usb_tools.addWidget(copy_usb_btn)
        ul.addLayout(usb_tools)

        self.conn_tabs.addTab(usb_tab, "USB 连接")
        cards_row.addWidget(left_card)

        # Right Card: Mic Control
        right_card = QFrame()
        right_card.setObjectName("card")
        apply_card_shadow(right_card)
        rl = QVBoxLayout(right_card)
        rl.setContentsMargins(20, 16, 20, 16)
        rl.setSpacing(14)

        right_title = QLabel("2. 麦克风控制")
        right_title.setObjectName("cardTitle")
        rl.addWidget(right_title)

        # Driver status box (install prompt OR ready confirmation)
        self.driver_warn_box = QFrame()
        self.driver_warn_box.setObjectName("amberBox")
        dw_lay = QHBoxLayout(self.driver_warn_box)
        dw_lay.setContentsMargins(12, 10, 12, 10)
        dw_lay.setSpacing(10)
        self.driver_warn_text = QLabel("需要安装虚拟麦克风驱动，才能被微信 / 会议选作输入设备。")
        self.driver_warn_text.setWordWrap(True)
        self.driver_warn_text.setStyleSheet("color: #92400E; font-size: 12px;")
        dw_lay.addWidget(self.driver_warn_text, 1)
        self.install_driver_btn = QPushButton("一键安装驱动")
        self.install_driver_btn.setObjectName("primaryBtn")
        self.install_driver_btn.setCursor(Qt.PointingHandCursor)
        self.install_driver_btn.clicked.connect(self._install_or_download_vbcable)
        dw_lay.addWidget(self.install_driver_btn)
        redetect_btn = QPushButton("刷新")
        redetect_btn.clicked.connect(self.refresh_audio_devices)
        dw_lay.addWidget(redetect_btn)
        rl.addWidget(self.driver_warn_box)

        self.driver_ready_box = QFrame()
        self.driver_ready_box.setObjectName("mintBox")
        dr_lay = QHBoxLayout(self.driver_ready_box)
        dr_lay.setContentsMargins(12, 9, 12, 9)
        dr_lay.setSpacing(8)
        self.driver_ready_text = QLabel("系统麦克风已就绪：请在软件中选择「CABLE Output」")
        self.driver_ready_text.setWordWrap(True)
        self.driver_ready_text.setStyleSheet("color: #065F46; font-size: 12px; font-weight: 600;")
        dr_lay.addWidget(self.driver_ready_text, 1)
        sound_btn = QPushButton("声音设置")
        sound_btn.setCursor(Qt.PointingHandCursor)
        sound_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("ms-settings:sound")))
        dr_lay.addWidget(sound_btn)
        rl.addWidget(self.driver_ready_box)

        # Meter block
        meter_box = QFrame()
        meter_box.setObjectName("softBox")
        mb_lay = QVBoxLayout(meter_box)
        mb_lay.setContentsMargins(14, 12, 14, 12)
        mb_lay.setSpacing(8)

        meter_hdr = QHBoxLayout()
        ml_lbl = QLabel("实时收音音量")
        ml_lbl.setObjectName("mutedText")
        meter_hdr.addWidget(ml_lbl)

        self.audition_btn = QPushButton("试音 3 秒")
        self.audition_btn.setObjectName("ghostBtn")
        self.audition_btn.setStyleSheet("font-size: 12px; padding: 2px 8px;")
        self.audition_btn.setCursor(Qt.PointingHandCursor)
        self.audition_btn.clicked.connect(self._on_audition_clicked)
        meter_hdr.addWidget(self.audition_btn)

        meter_hdr.addStretch(1)

        self.alert_label = QLabel("")
        self.alert_label.setStyleSheet("color: #DC2626; font-size: 12px; font-weight: 600;")
        self.alert_label.hide()
        meter_hdr.addWidget(self.alert_label)

        self.db_readout = QLabel("待机")
        self.db_readout.setStyleSheet("color: #475569; font-family: Consolas; font-size: 12px; font-weight: 600;")
        meter_hdr.addWidget(self.db_readout)
        mb_lay.addLayout(meter_hdr)

        self.meter = LevelMeterWidget()
        mb_lay.addWidget(self.meter)
        rl.addWidget(meter_box)

        # Mute button
        self.mute_btn = QPushButton()
        self.mute_btn.setObjectName("muteBtn")
        self.mute_btn.setMinimumHeight(44)
        self.mute_btn.setCursor(Qt.PointingHandCursor)
        self.mute_btn.clicked.connect(self.toggle_mute)
        rl.addWidget(self.mute_btn)

        # Gain slider
        gain_box = QVBoxLayout()
        gain_box.setSpacing(4)
        gain_top = QHBoxLayout()
        gain_lbl = QLabel("麦克风音量增益")
        gain_lbl.setObjectName("mutedText")
        gain_top.addWidget(gain_lbl)
        gain_top.addStretch(1)
        self.gain_val_label = QLabel(f"{self.cfg.gain_db:+.1f} dB")
        self.gain_val_label.setStyleSheet("font-weight: 700; color: #0F766E; font-family: Consolas;")
        gain_top.addWidget(self.gain_val_label)
        reset_gain_btn = QPushButton("归零")
        reset_gain_btn.setObjectName("ghostBtn")
        reset_gain_btn.clicked.connect(lambda: self.gain_slider.setValue(0))
        gain_top.addWidget(reset_gain_btn)
        gain_box.addLayout(gain_top)

        self.gain_slider = QSlider(Qt.Horizontal)
        self.gain_slider.setRange(-120, 240)
        self.gain_slider.setValue(int(round(self.cfg.gain_db * 10)))
        self.gain_slider.valueChanged.connect(self._on_gain_changed)
        gain_box.addWidget(self.gain_slider)
        rl.addLayout(gain_box)

        rl.addStretch(1)

        # Minimal summary footer
        foot_row = QHBoxLayout()
        self.summary_label = QLabel("")
        self.summary_label.setObjectName("tinyText")
        foot_row.addWidget(self.summary_label, 1)

        more_btn = QPushButton("降噪与安全设置 ›")
        more_btn.setObjectName("ghostBtn")
        more_btn.setCursor(Qt.PointingHandCursor)
        more_btn.clicked.connect(self._open_settings)
        foot_row.addWidget(more_btn)
        rl.addLayout(foot_row)

        cards_row.addWidget(right_card, 1)

    # ------------------------------------------------------------------ Tray
    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(make_app_icon("idle"), self)
        self.tray.setToolTip("MicBridge · 等待连接")
        menu = QMenu()

        show_act = QAction("显示主界面", self)
        show_act.triggered.connect(self._restore_from_tray)
        menu.addAction(show_act)

        self.tray_mute_act = QAction("静音", self)
        self.tray_mute_act.triggered.connect(self.toggle_mute)
        menu.addAction(self.tray_mute_act)

        copy_act = QAction("复制扫码链接", self)
        copy_act.triggered.connect(lambda: self._copy_text(self._wifi_url(), "已复制 Wi-Fi 链接"))
        menu.addAction(copy_act)

        menu.addSeparator()
        quit_act = QAction("退出 MicBridge", self)
        quit_act.triggered.connect(self._quit_app)
        menu.addAction(quit_act)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_app(self) -> None:
        self._quitting = True
        self._meter_timer.stop()
        self._hotkey.unregister()
        self.server.stop()
        self.engine.stop_output()
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event: QCloseEvent) -> None:  # type: ignore[override]
        if not self._quitting and self.cfg.minimize_to_tray and QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide()
            if not self._tray_notified_once:
                self._tray_notified_once = True
                self.tray.showMessage(
                    "MicBridge 已最小化到托盘",
                    f"后台继续运行中，按 {self.cfg.hotkey} 可随时静音。",
                    QSystemTrayIcon.Information,
                    2500,
                )
            return
        self._quit_app()
        event.accept()

    # ------------------------------------------------------------------ Helpers
    def _wifi_url(self) -> str:
        return f"https://{self._current_iface.ip}:{self.cfg.https_port}/?token={self.cfg.pin}"

    def _usb_url(self) -> str:
        return f"http://127.0.0.1:{self.cfg.usb_port}/?token={self.cfg.pin}"

    def _append_log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        self.log_history.append(line)
        if len(self.log_history) > 200:
            self.log_history = self.log_history[-200:]
        if self._settings_dlg is not None:
            self._settings_dlg.append_log_line(line)

    def _copy_text(self, text: str, note: str) -> None:
        QApplication.clipboard().setText(text)
        self._append_log(note)

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self)
        self._settings_dlg = dlg
        dlg.exec_()
        self._settings_dlg = None

    def open_diagnostics(self) -> None:
        dlg = DiagnosticsDialog(self)
        dlg.exec_()

    def _on_mic_status_clicked(self) -> None:
        has_vb = any(d.is_vb_cable for d in self._devices)
        if has_vb:
            QDesktopServices.openUrl(QUrl("ms-settings:sound"))
        else:
            self._install_or_download_vbcable()

    def _on_audition_clicked(self) -> None:
        st = self.server.get_status()
        if not st.connected:
            QMessageBox.information(
                self,
                "本地试音提示",
                "请先用手机扫码或 USB 连接并在手机端点击「开始传输」，然后再点「试音 3 秒」。\n"
                "（程序会先采音 3 秒再回放到电脑耳机/扬声器，避免产生啸叫。）",
            )
            return
        ok, msg = self.engine.start_audition(3.0)
        if ok:
            self._append_log("开始采音 3 秒用于本地试听回放...")
        else:
            self._append_log(msg)

    def _update_summary_line(self) -> None:
        st = self.server.get_status()
        snap = self.engine.snapshot()
        nr = _NR_LABELS.get(self.cfg.noise_reduction, "标准")
        mode_tag = "仅 USB · " if self.cfg.usb_only_mode else ""
        if st.connected:
            rtt = f"{st.rtt_ms:.0f} ms" if st.rtt_ms > 0 else "-- ms"
            self.summary_label.setText(f"{mode_tag}降噪：{nr} · 延迟：{rtt} · 缓冲 {snap.buffer_ms:.0f} ms")
        else:
            self.summary_label.setText(f"{mode_tag}降噪：{nr} · 缓冲：{self.cfg.target_latency_ms} ms")

    # ------------------------------------------------------------------ Network & Server
    def refresh_interfaces(self) -> None:
        self.interfaces = detect_local_interfaces()
        self._current_iface = self._pick_initial_iface()
        self._apply_listener_config()
        self._update_wifi_qr()
        self._append_log("已刷新本机网络地址。")

    def select_interface(self, iface: NetworkInterface) -> None:
        self._current_iface = iface
        self.cfg.preferred_ip = iface.ip
        save_config(self.cfg)
        self._apply_listener_config()
        self._update_wifi_qr()

    def apply_network_security(self, *, bind_selected_ip_only: bool, usb_only_mode: bool) -> None:
        self.cfg.bind_selected_ip_only = bool(bind_selected_ip_only)
        self.cfg.usb_only_mode = bool(usb_only_mode)
        save_config(self.cfg)
        self._apply_listener_config()
        self._update_wifi_qr()
        self._update_summary_line()

    def _apply_listener_config(self) -> None:
        bind_host = self._current_iface.ip if self.cfg.bind_selected_ip_only else "0.0.0.0"
        ok, msg = self.server.reconfigure(
            ips=[iface.ip for iface in self.interfaces],
            https_bind_host=bind_host,
            enable_wifi=not self.cfg.usb_only_mode,
        )
        self._append_log(msg)
        if not ok:
            QTimer.singleShot(150, lambda: QMessageBox.warning(self, "服务切换失败", msg))

    def _update_wifi_qr(self) -> None:
        if self.cfg.usb_only_mode:
            self.qr_label.clear()
            self.qr_label.setText("当前为「仅 USB 安全模式」\nWi-Fi 无线端口已关闭")
            self.qr_label.setStyleSheet("color: #64748B; background: #F8FAFC; border: 1px dashed #CBD5E1; border-radius: 12px;")
            self.scan_hint_label.setText("如需恢复扫码，请在「高级设置 → 网络与声卡」关闭仅 USB 模式")
            self.copy_wifi_btn.setEnabled(False)
            self.net_hint_label.hide()
            return

        self.qr_label.setStyleSheet("")
        self.copy_wifi_btn.setEnabled(True)
        url = self._wifi_url()
        self.qr_label.setPixmap(make_qr_pixmap(url, size=192))
        self.scan_hint_label.setText("用手机相机或浏览器扫码即可使用")

        if self._current_iface.is_virtual:
            self.net_hint_label.setText("当前为虚拟/VPN 网卡，若连不上请点右上角「诊断」或切到 USB。")
            self.net_hint_label.show()
        elif not self._current_iface.is_private:
            self.net_hint_label.setText("当前为公网/校园网地址，若不在同一 Wi-Fi 请改用热点或「USB 连接」。")
            self.net_hint_label.show()
        else:
            self.net_hint_label.hide()

    def _regenerate_pin(self) -> None:
        new_pin = generate_pin()
        self.cfg.pin = new_pin
        save_config(self.cfg)
        self.server.set_pin(new_pin)
        self.pin_value_label.setText(new_pin)
        self._update_wifi_qr()
        self._append_log("已生成新的配对码。")

    def _start_services(self) -> None:
        ok, msg = self.server.start()
        self._append_log(msg)
        if not ok:
            hint = f"{msg}\n\n提示：如果旧版 MicBridge 仍在右下角托盘运行，请先右键托盘图标选择「退出 MicBridge」后再打开新版。"
            QTimer.singleShot(150, lambda: QMessageBox.warning(self, "服务启动失败", hint))

    def add_firewall_rule(self) -> None:
        if sys.platform != "win32":
            return
        port = self.cfg.https_port
        args = (
            f'advfirewall firewall add rule name="MicBridge HTTPS {port}" '
            f"dir=in action=allow protocol=TCP localport={port} profile=private,domain"
        )
        res = ctypes.windll.shell32.ShellExecuteW(None, "runas", "netsh", args, None, 1)
        if res > 32:
            self._append_log(f"已请求添加防火墙放行规则（TCP {port}）。")
        else:
            self._append_log("未完成防火墙规则添加。")

    def open_certs_dir(self) -> None:
        certs_dir = get_app_dir() / "certs"
        certs_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(certs_dir)))

    # ------------------------------------------------------------------ Audio Devices
    @staticmethod
    def _local_vbcable_setup() -> Optional[Path]:
        return find_local_vbcable_setup(caller_file=Path(__file__))

    def _launch_vbcable_installer(self, setup_exe: Path) -> None:
        if sys.platform != "win32":
            QDesktopServices.openUrl(QUrl(VBCABLE_PAGE_URL))
            return
        ok_sig, sig_msg = verify_authenticode_signature(setup_exe)
        if not ok_sig:
            self._append_log(sig_msg)
            QMessageBox.warning(self, "驱动签名校验失败", f"{sig_msg}\n\n请改用官网手动下载。")
            QDesktopServices.openUrl(QUrl(VBCABLE_PAGE_URL))
            return
        res = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            str(setup_exe),
            None,
            str(setup_exe.parent),
            1,
        )
        if res > 32:
            self._append_log(f"已启动 {setup_exe.name}，请在安装窗口点击 Install Driver，装完重启电脑。")
            QMessageBox.information(
                self,
                "即将完成驱动安装",
                "已打开 VB-Cable 安装程序：\n\n"
                "1. 在弹出的安装窗口中点击「Install Driver」\n"
                "2. 安装完成后请重启一次电脑\n"
                "3. 重启后打开 MicBridge 即可直接作为系统麦克风使用",
            )
        else:
            self._append_log("用户取消了驱动安装管理员授权。")

    def _install_or_download_vbcable(self) -> None:
        if self._driver_installing:
            return
        setup_exe = self._local_vbcable_setup()
        if setup_exe is not None:
            ok_sig, _ = verify_authenticode_signature(setup_exe)
            if ok_sig:
                self._launch_vbcable_installer(setup_exe)
                return

        self._driver_installing = True
        self.install_driver_btn.setEnabled(False)
        self.install_driver_btn.setText("准备下载...")
        self.mic_status_btn.setEnabled(False)
        self.mic_status_btn.setText("正在下载驱动...")
        self._append_log("开始从 VB-Audio 官网下载 VB-Cable 驱动包...")

        def _worker() -> None:
            try:
                exe = download_and_prepare_vbcable(
                    on_progress=lambda stage, cur, tot: self._driver_progress_signal.emit(stage, cur, tot)
                )
                self._driver_done_signal.emit(True, str(exe))
            except Exception as exc:
                self._driver_done_signal.emit(False, str(exc))

        threading.Thread(target=_worker, name="VBCableDownloader", daemon=True).start()

    def _on_driver_progress(self, stage: str, cur: int, tot: int) -> None:
        if tot > 0 and cur < tot:
            pct = int(cur * 100 / tot)
            self.install_driver_btn.setText(f"下载中 {pct}%")
            self.driver_warn_text.setText(f"{stage} ({cur / 1048576:.1f} / {tot / 1048576:.1f} MB)")
        else:
            self.install_driver_btn.setText("准备中...")
            self.driver_warn_text.setText(stage)

    def _on_driver_done(self, ok: bool, payload: str) -> None:
        self._driver_installing = False
        self.install_driver_btn.setEnabled(True)
        self.mic_status_btn.setEnabled(True)
        self.refresh_audio_devices()
        if ok:
            self._append_log("VB-Cable 官方驱动下载并校验完成。")
            self._launch_vbcable_installer(Path(payload))
        else:
            self._append_log(f"VB-Cable 自动下载失败：{payload}")
            choice = QMessageBox.question(
                self,
                "自动下载失败",
                f"无法自动下载 VB-Cable 官方驱动：\n{payload}\n\n是否改用浏览器打开官网手动下载？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if choice == QMessageBox.Yes:
                QDesktopServices.openUrl(QUrl(VBCABLE_PAGE_URL))

    def selectable_audio_devices(self) -> List[AudioOutputDevice]:
        has_vb = any(d.is_vb_cable for d in self._devices)
        if has_vb or self._listen_test_enabled:
            return list(self._devices)
        return [d for d in self._devices if not d.is_physical_speaker]

    def set_listen_test_enabled(self, enabled: bool) -> None:
        self._listen_test_enabled = bool(enabled)
        self.refresh_audio_devices()

    def refresh_audio_devices(self) -> None:
        self._devices = list_output_devices()
        has_vb = any(d.is_vb_cable for d in self._devices)
        setup_exe = self._local_vbcable_setup()

        self.driver_ready_box.setVisible(has_vb)
        self.driver_warn_box.setVisible(not has_vb)

        self.mic_status_btn.setProperty("ready", "true" if has_vb else "false")
        self.mic_status_btn.style().unpolish(self.mic_status_btn)
        self.mic_status_btn.style().polish(self.mic_status_btn)
        if has_vb:
            self.mic_status_btn.setText("● 虚拟麦克风就绪")
        elif not self._driver_installing:
            self.mic_status_btn.setText("⚠ 安装虚拟麦克风")
            self.install_driver_btn.setText("一键安装驱动")
            if setup_exe is not None:
                self.driver_warn_text.setText("未检测到虚拟麦克风驱动。点击右侧安装（装完需重启一次电脑），之后点刷新即可。")
            else:
                self.driver_warn_text.setText("未检测到虚拟麦克风驱动。点击右侧将自动从官网下载并安装（装完需重启电脑）。")

        selectable = self.selectable_audio_devices()
        if not selectable:
            self.engine.stop_output()
            return

        chosen = 0
        for i, dev in enumerate(selectable):
            if self.cfg.output_device_name and dev.name == self.cfg.output_device_name:
                chosen = i
                break
        if has_vb and not any(d.name == self.cfg.output_device_name and d.is_vb_cable for d in selectable):
            for i, dev in enumerate(selectable):
                if dev.is_vb_cable:
                    chosen = i
                    break
        self.activate_audio_device(selectable[chosen])

    def activate_audio_device(self, dev: AudioOutputDevice) -> None:
        ok, msg = self.engine.start_output(dev)
        self._append_log(msg)
        if not dev.is_physical_speaker:
            self.cfg.output_device_name = dev.name
            self.cfg.output_hostapi = dev.hostapi
            save_config(self.cfg)
        if dev.is_physical_speaker and ok:
            self.driver_warn_box.show()
            self.driver_warn_text.setText(f"当前正在通过「{dev.name}」监听输出，请佩戴耳机防啸叫。")
        if not ok:
            QMessageBox.warning(self, "音频设备错误", msg)

    # ------------------------------------------------------------------ DSP / Controls & Security
    def toggle_mute(self) -> None:
        new_muted = not self.engine.muted
        self.engine.set_muted(new_muted)
        self.cfg.muted = new_muted
        save_config(self.cfg)
        dev_name = self.engine.current_device.name if self.engine.current_device else ""
        self.server.broadcast_mute_state(new_muted, dev_name)
        self._update_mute_button()
        self._append_log("已静音。" if new_muted else "已取消静音。")

    def _update_mute_button(self) -> None:
        muted = self.engine.muted
        self.mute_btn.setProperty("muted", "true" if muted else "false")
        self.mute_btn.style().unpolish(self.mute_btn)
        self.mute_btn.style().polish(self.mute_btn)
        hk = self.cfg.hotkey
        if hasattr(self, "tray_mute_act"):
            self.tray_mute_act.setText(f"{'取消静音' if muted else '静音'} ({hk})")
        if muted:
            self.mute_btn.setText(f"已静音 · 点击恢复 ({hk})")
        else:
            self.mute_btn.setText(f"点击静音 ({hk})")

    def _on_gain_changed(self, value: int) -> None:
        db = value / 10.0
        self.cfg.gain_db = db
        self.gain_val_label.setText(f"{db:+.1f} dB")
        self.engine.update_dsp_params(gain_db=db)
        save_config(self.cfg)

    def apply_dsp_settings(
        self,
        *,
        hpf_hz: int,
        noise_reduction: str,
        target_latency_ms: int,
        noise_gate: bool,
        howling_detect: bool,
    ) -> None:
        self.cfg.hpf_hz = hpf_hz
        self.cfg.noise_reduction = noise_reduction
        self.cfg.target_latency_ms = target_latency_ms
        self.cfg.noise_gate = noise_gate
        self.cfg.howling_detect = howling_detect
        save_config(self.cfg)
        self.engine.update_dsp_params(
            hpf_hz=hpf_hz,
            noise_reduction=noise_reduction,
            noise_gate_enabled=noise_gate,
            howling_detect_enabled=howling_detect,
            target_latency_ms=target_latency_ms,
        )
        self._update_summary_line()

    def _register_initial_hotkey(self, preferred: str) -> None:
        ok, msg = self._hotkey.register(preferred)
        if ok:
            self.cfg.hotkey = preferred
            save_config(self.cfg)
            self._update_mute_button()
            self._update_summary_line()
            self._append_log(msg)
            return
        for candidate in HOTKEY_CHOICES:
            if candidate == preferred:
                continue
            ok2, _ = self._hotkey.register(candidate)
            if ok2:
                self.cfg.hotkey = candidate
                save_config(self.cfg)
                self._update_mute_button()
                self._update_summary_line()
                self._append_log(f"快捷键 {preferred} 已被占用，已自动切换为 {candidate}。")
                return
        self._append_log(msg)

    def change_hotkey(self, spec: str) -> None:
        ok, msg = self._hotkey.register(spec)
        if ok:
            self.cfg.hotkey = spec
            save_config(self.cfg)
            self._update_mute_button()
            self._update_summary_line()
            self._append_log(msg)
        else:
            QMessageBox.information(self, "快捷键提示", msg)

    def set_minimize_to_tray(self, enabled: bool) -> None:
        self.cfg.minimize_to_tray = bool(enabled)
        save_config(self.cfg)

    def set_lock_active_session(self, locked: bool) -> None:
        self.cfg.lock_active_session = bool(locked)
        self.server.set_lock_active_session(locked)
        save_config(self.cfg)

    def set_auto_rotate_pin(self, rotate: bool) -> None:
        self.cfg.auto_rotate_pin_on_start = bool(rotate)
        save_config(self.cfg)

    def toggle_autostart(self, enabled: bool) -> None:
        ok, msg = set_autostart(enabled)
        self._append_log(msg)
        if ok:
            self.cfg.autostart = bool(enabled)
            save_config(self.cfg)
        else:
            QMessageBox.warning(self, "开机自启设置失败", msg)

    # ------------------------------------------------------------------ ADB USB
    def _choose_adb_path(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 adb.exe",
            "",
            "adb.exe (adb.exe);;所有文件 (*.*)",
        )
        if not path:
            return
        self._adb_path = path
        self.cfg.adb_path = path
        save_config(self.cfg)
        self._refresh_adb_devices(quiet=False)

    def _refresh_adb_devices(self, *, quiet: bool) -> None:
        self._adb_path = find_adb_executable(self.cfg.adb_path)
        self.adb_combo.clear()
        if not self._adb_path:
            self.adb_status_label.setText("未找到 adb.exe，请先点击下方「下载工具」或「设置 adb」。")
            self.adb_combo.addItem("未配置 adb.exe", None)
            self.usb_connect_btn.setEnabled(False)
            return

        self.adb_status_label.setText("已就绪，请用数据线连接手机并允许 USB 调试")
        ok, devs, err = list_devices(self._adb_path)
        self._adb_devices = devs
        if not ok:
            self.adb_status_label.setText(f"ADB 检测失败：{err}")
            self.adb_combo.addItem("检测失败", None)
            self.usb_connect_btn.setEnabled(False)
            return

        if not devs:
            self.adb_combo.addItem("未检测到手机（请检查数据线与调试授权）", None)
            self.usb_connect_btn.setEnabled(False)
            if not quiet:
                self._append_log("未检测到开启 USB 调试的 Android 手机。")
            return

        for d in devs:
            self.adb_combo.addItem(d.label, d)
        self.usb_connect_btn.setEnabled(any(d.state == "device" for d in devs))

    def _one_click_usb_connect(self) -> None:
        if not self._adb_path:
            return
        dev: Optional[AdbDevice] = self.adb_combo.currentData()
        if dev is None or dev.state != "device":
            QMessageBox.information(self, "手机未就绪", "请确认手机已连接数据线并在手机端勾选「允许 USB 调试」。")
            return
        ok, msg = setup_reverse(self._adb_path, dev.serial, self.cfg.usb_port)
        self._append_log(msg)
        if not ok:
            QMessageBox.warning(self, "USB 转发失败", msg)
            return
        ok2, msg2 = open_url_on_device(self._adb_path, dev.serial, self._usb_url())
        self._append_log(msg2)

    # ------------------------------------------------------------------ Live Updates
    def _on_client_status(self, st: ClientStatus) -> None:
        if self._settings_dlg is not None and hasattr(self._settings_dlg, "disconnect_btn"):
            self._settings_dlg.disconnect_btn.setEnabled(st.connected)

    def _set_pill_state(self, pill: QLabel, text: str, state: str) -> None:
        pill.setText(text)
        if pill.property("state") != state:
            pill.setProperty("state", state)
            pill.style().unpolish(pill)
            pill.style().polish(pill)

    def _tick_ui(self) -> None:
        snap = self.engine.snapshot()
        st = self.server.get_status()

        self.meter.update_levels(snap.rms, snap.peak, snap.muted, snap.clipping)
        if snap.muted:
            self.db_readout.setText("静音中")
        elif not st.connected:
            self.db_readout.setText("待机")
        elif snap.rms <= 1e-4:
            self.db_readout.setText("-∞ dB")
        else:
            db = max(-60.0, 20.0 * math.log10(snap.rms))
            self.db_readout.setText(f"{db:.1f} dB")

        aud_state, aud_rem, aud_err = self.engine.audition_status()
        if aud_err:
            self._append_log(aud_err)
        if aud_state == "recording":
            self.audition_btn.setEnabled(False)
            self.audition_btn.setText(f"采音 {aud_rem:.1f}s")
        elif aud_state == "playing":
            self.audition_btn.setEnabled(False)
            self.audition_btn.setText("试音回放中...")
        else:
            self.audition_btn.setEnabled(True)
            self.audition_btn.setText("试音 3 秒")

        if snap.howling:
            self.alert_label.setText(f"⚠ 啸叫风险 ({snap.howling_freq_hz:.0f} Hz)")
            self.alert_label.show()
        elif snap.clipping:
            self.alert_label.setText("⚠ 音量过载")
            self.alert_label.show()
        else:
            self.alert_label.hide()

        if st.connected:
            mode = "USB" if st.transport == "usb" else "Wi-Fi"
            if snap.muted or st.client_muted:
                label = f"已静音 · {mode}"
                state = "muted"
            else:
                label = f"已连接 · {st.device_name} ({mode})"
                state = "live"
            self._set_pill_state(self.conn_pill, label, state)
            tray_state = "warn" if (snap.howling or snap.clipping) else ("muted" if (snap.muted or st.client_muted) else "connected")
            tooltip = f"MicBridge · {label}"
        else:
            self._set_pill_state(self.conn_pill, "等待手机连接", "idle")
            tray_state = "muted" if snap.muted else "idle"
            tooltip = "MicBridge · 等待手机连接"

        self._update_summary_line()

        if tray_state != self._last_tray_state:
            self._last_tray_state = tray_state
            icon = make_app_icon(tray_state)
            self.tray.setIcon(icon)
            self.setWindowIcon(icon)
            self.header_icon.setPixmap(make_app_icon(tray_state, 64).pixmap(28, 28))
        self.tray.setToolTip(tooltip)
