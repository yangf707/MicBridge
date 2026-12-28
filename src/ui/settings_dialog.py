from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..autostart import is_autostart_enabled
from ..diagnostics import run_diagnostics
from ..hotkey import HOTKEY_CHOICES
from .theme import build_light_qss

if TYPE_CHECKING:
    from .main_window import MicBridgeWindow


class DiagnosticsDialog(QDialog):
    """One-click connection, firewall, virtual mic, and ADB diagnostics."""

    def __init__(self, owner: "MicBridgeWindow") -> None:
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle("MicBridge · 连接与环境诊断")
        self.setMinimumSize(520, 420)
        self.resize(540, 450)
        self.setStyleSheet(build_light_qss())

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        self.cards_box = QVBoxLayout()
        self.cards_box.setSpacing(8)
        lay.addLayout(self.cards_box, 1)

        btn_row = QHBoxLayout()
        recheck_btn = QPushButton("重新检测")
        recheck_btn.clicked.connect(self.reload)
        btn_row.addWidget(recheck_btn)

        fw_btn = QPushButton("放行防火墙端口")
        fw_btn.clicked.connect(self._fix_firewall)
        btn_row.addWidget(fw_btn)

        sound_btn = QPushButton("打开声音设置")
        sound_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("ms-settings:sound")))
        btn_row.addWidget(sound_btn)

        btn_row.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("primaryBtn")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        self.reload()

    def _fix_firewall(self) -> None:
        self.owner.add_firewall_rule()
        self.reload()

    def reload(self) -> None:
        while self.cards_box.count():
            item = self.cards_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        results = run_diagnostics(
            iface=self.owner.current_iface,
            https_port=self.owner.cfg.https_port,
            usb_port=self.owner.cfg.usb_port,
            https_ready=self.owner.server.https_ready,
            usb_ready=self.owner.server.usb_ready,
            wifi_enabled=not self.owner.cfg.usb_only_mode,
            current_device=self.owner.engine.current_device,
            adb_custom_path=self.owner.cfg.adb_path,
        )

        badge_map = {
            "ok": ("mintBox", "#065F46", "正常"),
            "warn": ("amberBox", "#92400E", "注意"),
            "error": ("softBox", "#B91C1C", "异常"),
        }

        for res in results:
            obj_name, color, tag = badge_map.get(res.status, ("softBox", "#334155", "提示"))
            box = QFrame()
            box.setObjectName(obj_name)
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 9, 12, 9)
            bl.setSpacing(3)

            top = QHBoxLayout()
            t_lbl = QLabel(res.title)
            t_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
            top.addWidget(t_lbl)
            top.addStretch(1)
            s_lbl = QLabel(tag)
            s_lbl.setStyleSheet(f"font-weight: 700; font-size: 11px; color: {color};")
            top.addWidget(s_lbl)
            bl.addLayout(top)

            d_lbl = QLabel(res.detail)
            d_lbl.setWordWrap(True)
            d_lbl.setStyleSheet(f"color: {color}; font-size: 12px;")
            bl.addWidget(d_lbl)

            if res.hint:
                h_lbl = QLabel(f"建议：{res.hint}")
                h_lbl.setWordWrap(True)
                h_lbl.setObjectName("tinyText")
                bl.addWidget(h_lbl)

            self.cards_box.addWidget(box)
        self.cards_box.addStretch(1)


class SettingsDialog(QDialog):
    """Advanced audio processing, network, security, autostart, and diagnostics settings."""

    def __init__(self, owner: "MicBridgeWindow") -> None:
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle("MicBridge · 高级设置")
        self.setMinimumSize(560, 480)
        self.resize(580, 500)
        self.setStyleSheet(build_light_qss())

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        tabs = QTabWidget()
        tabs.setUsesScrollButtons(False)
        lay.addWidget(tabs, 1)

        tabs.addTab(self._build_audio_tab(), "人声与降噪")
        tabs.addTab(self._build_network_tab(), "网络与声卡")
        tabs.addTab(self._build_system_tab(), "安全、启动与日志")

        bottom = QHBoxLayout()
        diag_btn = QPushButton("一键网络诊断")
        diag_btn.clicked.connect(self.owner.open_diagnostics)
        bottom.addWidget(diag_btn)
        bottom.addStretch(1)
        close_btn = QPushButton("完成")
        close_btn.setObjectName("primaryBtn")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        lay.addLayout(bottom)

    @staticmethod
    def _select_data(combo: QComboBox, target) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == target:
                combo.setCurrentIndex(i)
                return

    # ------------------------------------------------------------------ Tab 1: Audio DSP
    def _build_audio_tab(self) -> QWidget:
        page = QWidget()
        vl = QVBoxLayout(page)
        vl.setContentsMargins(4, 12, 4, 4)
        vl.setSpacing(12)

        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(12)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 2)

        grid.addWidget(QLabel("高通滤波 (去除低频嗡声)"), 0, 0)
        self.hpf_combo = QComboBox()
        self.hpf_combo.addItem("关闭", 0)
        self.hpf_combo.addItem("80 Hz (推荐)", 80)
        self.hpf_combo.addItem("120 Hz (强去风噪)", 120)
        self._select_data(self.hpf_combo, self.owner.cfg.hpf_hz)
        self.hpf_combo.currentIndexChanged.connect(self._apply_dsp)
        grid.addWidget(self.hpf_combo, 0, 1)

        grid.addWidget(QLabel("实时降噪 (环境底噪抑制)"), 1, 0)
        self.nr_combo = QComboBox()
        self.nr_combo.addItem("关闭 (原声)", "off")
        self.nr_combo.addItem("轻度", "light")
        self.nr_combo.addItem("标准 (推荐)", "standard")
        self.nr_combo.addItem("强力", "strong")
        self._select_data(self.nr_combo, self.owner.cfg.noise_reduction)
        self.nr_combo.currentIndexChanged.connect(self._apply_dsp)
        grid.addWidget(self.nr_combo, 1, 1)

        grid.addWidget(QLabel("抖动缓冲 (延迟/稳定性)"), 2, 0)
        self.lat_combo = QComboBox()
        self.lat_combo.addItem("低延迟 30 ms (USB 推荐)", 30)
        self.lat_combo.addItem("均衡 60 ms (Wi-Fi 推荐)", 60)
        self.lat_combo.addItem("高稳定 120 ms (弱网)", 120)
        self._select_data(self.lat_combo, self.owner.cfg.target_latency_ms)
        self.lat_combo.currentIndexChanged.connect(self._apply_dsp)
        grid.addWidget(self.lat_combo, 2, 1)
        cl.addLayout(grid)

        self.gate_chk = QCheckBox("开启噪声门（不说话时自动压低背景沙沙声）")
        self.gate_chk.setChecked(self.owner.cfg.noise_gate)
        self.gate_chk.stateChanged.connect(self._apply_dsp)
        cl.addWidget(self.gate_chk)

        self.howl_chk = QCheckBox("开启啸叫风险检测（出现回传啸叫时提示警告）")
        self.howl_chk.setChecked(self.owner.cfg.howling_detect)
        self.howl_chk.stateChanged.connect(self._apply_dsp)
        cl.addWidget(self.howl_chk)

        vl.addWidget(card)
        vl.addStretch(1)
        return page

    def _apply_dsp(self) -> None:
        self.owner.apply_dsp_settings(
            hpf_hz=int(self.hpf_combo.currentData()),
            noise_reduction=str(self.nr_combo.currentData()),
            target_latency_ms=int(self.lat_combo.currentData()),
            noise_gate=self.gate_chk.isChecked(),
            howling_detect=self.howl_chk.isChecked(),
        )

    # ------------------------------------------------------------------ Tab 2: Network & Audio Device
    def _build_network_tab(self) -> QWidget:
        page = QWidget()
        vl = QVBoxLayout(page)
        vl.setContentsMargins(4, 12, 4, 4)
        vl.setSpacing(12)

        net_card = QFrame()
        net_card.setObjectName("card")
        nl = QVBoxLayout(net_card)
        nl.setContentsMargins(16, 14, 16, 14)
        nl.setSpacing(8)

        ip_hdr = QHBoxLayout()
        ip_title = QLabel("Wi-Fi 网卡与暴露控制")
        ip_title.setObjectName("cardTitle")
        ip_hdr.addWidget(ip_title)
        ip_hdr.addStretch(1)
        refresh_ip_btn = QPushButton("刷新网络")
        refresh_ip_btn.clicked.connect(self._reload_ips)
        ip_hdr.addWidget(refresh_ip_btn)
        nl.addLayout(ip_hdr)

        self.ip_combo = QComboBox()
        self._fill_ips()
        self.ip_combo.currentIndexChanged.connect(self._on_ip_selected)
        nl.addWidget(self.ip_combo)

        self.bind_selected_chk = QCheckBox("仅绑定当前选中网卡 IP（避免暴露到 VPN/虚拟网卡）")
        self.bind_selected_chk.setChecked(self.owner.cfg.bind_selected_ip_only)
        self.bind_selected_chk.stateChanged.connect(self._apply_network_security)
        nl.addWidget(self.bind_selected_chk)

        self.usb_only_chk = QCheckBox("仅 USB 安全模式（关闭 Wi-Fi 无线端口，不对外监听）")
        self.usb_only_chk.setChecked(self.owner.cfg.usb_only_mode)
        self.usb_only_chk.stateChanged.connect(self._apply_network_security)
        nl.addWidget(self.usb_only_chk)

        btn_row = QHBoxLayout()
        fw_btn = QPushButton("放行防火墙端口 (TCP 8443)")
        fw_btn.clicked.connect(self.owner.add_firewall_rule)
        btn_row.addWidget(fw_btn)

        cert_btn = QPushButton("打开 HTTPS 证书目录")
        cert_btn.clicked.connect(self.owner.open_certs_dir)
        btn_row.addWidget(cert_btn)
        nl.addLayout(btn_row)
        vl.addWidget(net_card)

        dev_card = QFrame()
        dev_card.setObjectName("card")
        dl = QVBoxLayout(dev_card)
        dl.setContentsMargins(16, 14, 16, 14)
        dl.setSpacing(8)

        dev_hdr = QHBoxLayout()
        dev_title = QLabel("虚拟声卡 / 输出设备")
        dev_title.setObjectName("cardTitle")
        dev_hdr.addWidget(dev_title)
        dev_hdr.addStretch(1)
        refresh_dev_btn = QPushButton("重新检测驱动")
        refresh_dev_btn.clicked.connect(self._reload_devices)
        dev_hdr.addWidget(refresh_dev_btn)
        dl.addLayout(dev_hdr)

        self.device_combo = QComboBox()
        self.device_combo.currentIndexChanged.connect(self._on_device_selected)
        dl.addWidget(self.device_combo)

        self.listen_test_chk = QCheckBox("测试模式：未安装虚拟声卡时临时允许输出到耳机/外放监听")
        self.listen_test_chk.setChecked(self.owner.listen_test_enabled)
        self.listen_test_chk.stateChanged.connect(self._on_listen_test_toggled)
        dl.addWidget(self.listen_test_chk)

        self._fill_devices()
        vl.addWidget(dev_card)
        vl.addStretch(1)
        return page

    def _fill_ips(self) -> None:
        self.ip_combo.blockSignals(True)
        self.ip_combo.clear()
        chosen = 0
        for i, iface in enumerate(self.owner.interfaces):
            self.ip_combo.addItem(iface.display_label, iface)
            if iface.ip == self.owner.current_ip:
                chosen = i
        self.ip_combo.setCurrentIndex(chosen)
        self.ip_combo.blockSignals(False)

    def _reload_ips(self) -> None:
        self.owner.refresh_interfaces()
        self._fill_ips()

    def _on_ip_selected(self) -> None:
        iface = self.ip_combo.currentData()
        if iface is not None:
            self.owner.select_interface(iface)

    def _apply_network_security(self) -> None:
        self.owner.apply_network_security(
            bind_selected_ip_only=self.bind_selected_chk.isChecked(),
            usb_only_mode=self.usb_only_chk.isChecked(),
        )

    def _fill_devices(self) -> None:
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        selectable = self.owner.selectable_audio_devices()
        if not selectable:
            self.device_combo.addItem("未检测到虚拟麦克风驱动（已停止外放）", None)
            self.device_combo.setCurrentIndex(0)
            self.device_combo.blockSignals(False)
            return
        cur = self.owner.engine.current_device
        chosen = 0
        for i, dev in enumerate(selectable):
            self.device_combo.addItem(dev.display_label, dev)
            if cur and dev.name == cur.name:
                chosen = i
        self.device_combo.setCurrentIndex(chosen)
        self.device_combo.blockSignals(False)

    def _reload_devices(self) -> None:
        self.owner.refresh_audio_devices()
        self._fill_devices()

    def _on_device_selected(self) -> None:
        dev = self.device_combo.currentData()
        if dev is not None:
            self.owner.activate_audio_device(dev)

    def _on_listen_test_toggled(self) -> None:
        self.owner.set_listen_test_enabled(self.listen_test_chk.isChecked())
        self._fill_devices()

    # ------------------------------------------------------------------ Tab 3: Security, Autostart & Log
    def _build_system_tab(self) -> QWidget:
        page = QWidget()
        vl = QVBoxLayout(page)
        vl.setContentsMargins(4, 12, 4, 4)
        vl.setSpacing(10)

        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 12, 16, 12)
        cl.setSpacing(8)

        hk_row = QHBoxLayout()
        hk_row.addWidget(QLabel("全局静音快捷键"))
        self.hotkey_combo = QComboBox()
        for hk in HOTKEY_CHOICES:
            self.hotkey_combo.addItem(hk, hk)
        self._select_data(self.hotkey_combo, self.owner.cfg.hotkey)
        self.hotkey_combo.currentIndexChanged.connect(
            lambda: self.owner.change_hotkey(str(self.hotkey_combo.currentData()))
        )
        hk_row.addWidget(self.hotkey_combo, 1)
        cl.addLayout(hk_row)

        self.autostart_chk = QCheckBox("开机自动启动（静默隐藏到右下角系统托盘）")
        self.autostart_chk.setChecked(is_autostart_enabled())
        self.autostart_chk.stateChanged.connect(
            lambda: self.owner.toggle_autostart(self.autostart_chk.isChecked())
        )
        cl.addWidget(self.autostart_chk)

        self.lock_session_chk = QCheckBox("防抢占锁定（已有手机连接时拒绝其他设备顶替）")
        self.lock_session_chk.setChecked(self.owner.cfg.lock_active_session)
        self.lock_session_chk.stateChanged.connect(
            lambda: self.owner.set_lock_active_session(self.lock_session_chk.isChecked())
        )
        cl.addWidget(self.lock_session_chk)

        self.rotate_pin_chk = QCheckBox("每次启动自动更换配对码（防旧截图/链接被重用）")
        self.rotate_pin_chk.setChecked(self.owner.cfg.auto_rotate_pin_on_start)
        self.rotate_pin_chk.stateChanged.connect(
            lambda: self.owner.set_auto_rotate_pin(self.rotate_pin_chk.isChecked())
        )
        cl.addWidget(self.rotate_pin_chk)

        self.tray_chk = QCheckBox("点击窗口关闭按钮时最小化到右下角系统托盘")
        self.tray_chk.setChecked(self.owner.cfg.minimize_to_tray)
        self.tray_chk.stateChanged.connect(
            lambda: self.owner.set_minimize_to_tray(self.tray_chk.isChecked())
        )
        cl.addWidget(self.tray_chk)

        action_row = QHBoxLayout()
        self.disconnect_btn = QPushButton("断开当前手机连接")
        self.disconnect_btn.setObjectName("dangerBtn")
        self.disconnect_btn.setEnabled(self.owner.server.get_status().connected)
        self.disconnect_btn.clicked.connect(self.owner.server.disconnect_client)
        action_row.addWidget(self.disconnect_btn)
        action_row.addStretch(1)
        cl.addLayout(action_row)
        vl.addWidget(card)

        log_lbl = QLabel("安全与运行日志")
        log_lbl.setObjectName("mutedText")
        vl.addWidget(log_lbl)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlainText("\n".join(self.owner.log_history))
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())
        vl.addWidget(self.log_view, 1)
        return page

    def append_log_line(self, line: str) -> None:
        if hasattr(self, "log_view"):
            self.log_view.append(line)
            sb = self.log_view.verticalScrollBar()
            sb.setValue(sb.maximum())
