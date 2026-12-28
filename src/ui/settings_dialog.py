from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt5.QtCore import Qt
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

from ..hotkey import HOTKEY_CHOICES
from .theme import build_light_qss

if TYPE_CHECKING:
    from .main_window import MicBridgeWindow


class SettingsDialog(QDialog):
    """Advanced audio processing, network, shortcut, and diagnostics settings."""

    def __init__(self, owner: "MicBridgeWindow") -> None:
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle("MicBridge · 高级设置")
        self.setMinimumSize(540, 440)
        self.resize(560, 460)
        self.setStyleSheet(build_light_qss())

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        tabs = QTabWidget()
        tabs.setUsesScrollButtons(False)
        lay.addWidget(tabs, 1)

        tabs.addTab(self._build_audio_tab(), "人声与降噪")
        tabs.addTab(self._build_network_tab(), "网络与声卡")
        tabs.addTab(self._build_system_tab(), "快捷键与日志")

        bottom = QHBoxLayout()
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

        self.howl_chk = QCheckBox("开启啸叫风险检测（出现回传啸叫时弹窗/状态提示）")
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
        nl.setSpacing(10)

        ip_hdr = QHBoxLayout()
        ip_title = QLabel("Wi-Fi 网卡地址")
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
        dl.setSpacing(10)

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

    # ------------------------------------------------------------------ Tab 3: Hotkey & Log
    def _build_system_tab(self) -> QWidget:
        page = QWidget()
        vl = QVBoxLayout(page)
        vl.setContentsMargins(4, 12, 4, 4)
        vl.setSpacing(12)

        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(10)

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

        log_lbl = QLabel("运行日志")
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
