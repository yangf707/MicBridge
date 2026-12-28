from ..config import get_app_dir
from ..icons import ensure_chevron_png


def build_light_qss() -> str:
    chevron_path = ensure_chevron_png(get_app_dir() / "ui_chevron_down.png").as_posix()
    return LIGHT_QSS_TEMPLATE.replace("__CHEVRON__", chevron_path)


LIGHT_QSS_TEMPLATE = """
QMainWindow, QDialog, QWidget#root {
    background-color: #F3F5F9;
    color: #0F172A;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QLabel {
    color: #0F172A;
    background: transparent;
}

QLabel#appTitle {
    font-size: 20px;
    font-weight: 700;
    color: #0F172A;
}

QLabel#cardTitle {
    font-size: 15px;
    font-weight: 700;
    color: #0F172A;
}

QLabel#mutedText {
    color: #64748B;
    font-size: 12px;
}

QLabel#tinyText {
    color: #64748B;
    font-size: 11px;
}

QLabel#pinBadge {
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 2px;
    color: #0F766E;
    background: #ECFDF5;
    border: 1px solid #A7F3D0;
    border-radius: 8px;
    padding: 4px 10px;
    font-family: Consolas, "Microsoft YaHei UI", monospace;
}

QLabel#statusPill {
    font-size: 12px;
    font-weight: 600;
    border-radius: 13px;
    padding: 4px 12px;
    background: #E2E8F0;
    color: #475569;
}

QLabel#statusPill[state="live"] {
    background: #DCFCE7;
    color: #15803D;
}

QLabel#statusPill[state="muted"] {
    background: #FEF3C7;
    color: #B45309;
}

QLabel#statusPill[state="warn"] {
    background: #FEE2E2;
    color: #B91C1C;
}

QFrame#card {
    background-color: #FFFFFF;
    border: 1px solid #E5E9F2;
    border-radius: 16px;
}

QFrame#softBox {
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
}

QFrame#mintBox {
    background-color: #ECFDF5;
    border: 1px solid #A7F3D0;
    border-radius: 12px;
}

QFrame#amberBox {
    background-color: #FFFBEB;
    border: 1px solid #FDE68A;
    border-radius: 12px;
}

QTabWidget::pane {
    border: none;
    background: transparent;
}

QTabBar {
    background: #EEF2F6;
    border-radius: 10px;
    padding: 3px;
}

QTabBar::tab {
    background: transparent;
    color: #64748B;
    padding: 6px 20px;
    margin: 2px;
    border-radius: 8px;
    font-weight: 600;
    min-width: 90px;
}

QTabBar::tab:selected {
    background: #FFFFFF;
    color: #0F172A;
    border: 1px solid #E2E8F0;
}

QPushButton {
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #D5DCE6;
    border-radius: 9px;
    padding: 6px 14px;
    font-weight: 600;
}

QPushButton:hover:enabled {
    background-color: #F8FAFC;
    border-color: #94A3B8;
}

QPushButton:pressed:enabled {
    background-color: #EEF2F6;
}

QPushButton:disabled {
    color: #94A3B8;
    background: #F1F5F9;
    border-color: #E2E8F0;
}

QPushButton#primaryBtn {
    background-color: #0D9488;
    color: #FFFFFF;
    border: 1px solid #0D9488;
}

QPushButton#primaryBtn:hover:enabled {
    background-color: #0F766E;
    border-color: #0F766E;
}

QPushButton#ghostBtn {
    background-color: transparent;
    color: #0D9488;
    border: none;
    padding: 4px 8px;
}

QPushButton#ghostBtn:hover:enabled {
    background-color: #F0FDFA;
    border-radius: 6px;
}

QPushButton#pillBtn {
    background-color: #FFFFFF;
    color: #334155;
    border: 1px solid #DCE3ED;
    border-radius: 14px;
    padding: 5px 13px;
    font-size: 12px;
}

QPushButton#pillBtn:hover:enabled {
    background-color: #F8FAFC;
    border-color: #94A3B8;
}

QPushButton#micStatusBtn[ready="true"] {
    background-color: #ECFDF5;
    color: #0F766E;
    border: 1px solid #A7F3D0;
    border-radius: 14px;
    padding: 5px 13px;
    font-size: 12px;
}

QPushButton#micStatusBtn[ready="false"] {
    background-color: #FFFBEB;
    color: #B45309;
    border: 1px solid #FDE68A;
    border-radius: 14px;
    padding: 5px 13px;
    font-size: 12px;
}

QPushButton#muteBtn {
    background-color: #F1F5F9;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 12px;
    font-size: 14px;
    font-weight: 700;
    padding: 10px 18px;
}

QPushButton#muteBtn:hover:enabled {
    background-color: #E2E8F0;
}

QPushButton#muteBtn[muted="true"] {
    background-color: #FEF3C7;
    color: #B45309;
    border: 1px solid #F59E0B;
}

QPushButton#dangerBtn {
    background-color: #FEF2F2;
    color: #DC2626;
    border: 1px solid #FECACA;
}

QPushButton#dangerBtn:hover:enabled {
    background-color: #FEE2E2;
}

QComboBox {
    background-color: #F8FAFC;
    color: #0F172A;
    border: 1px solid #D5DCE6;
    border-radius: 9px;
    padding: 5px 28px 5px 10px;
    min-height: 24px;
}

QComboBox:hover {
    border-color: #94A3B8;
    background-color: #FFFFFF;
}

QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 26px;
    border: none;
}

QComboBox::down-arrow {
    image: url("__CHEVRON__");
    width: 12px;
    height: 12px;
}

QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #0F172A;
    selection-background-color: #ECFDF5;
    selection-color: #0F766E;
    border: 1px solid #CBD5E1;
    outline: none;
}

QSlider::groove:horizontal {
    height: 6px;
    background: #E2E8F0;
    border-radius: 3px;
}

QSlider::sub-page:horizontal {
    background: #0D9488;
    border-radius: 3px;
}

QSlider::handle:horizontal {
    background: #FFFFFF;
    border: 2px solid #0D9488;
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 9px;
}

QCheckBox {
    color: #334155;
    spacing: 8px;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 5px;
    border: 1px solid #CBD5E1;
    background: #FFFFFF;
}

QCheckBox::indicator:checked {
    background: #0D9488;
    border-color: #0D9488;
}

QLineEdit {
    background: #F8FAFC;
    color: #0F172A;
    border: 1px solid #D5DCE6;
    border-radius: 8px;
    padding: 6px 10px;
    font-family: Consolas, "Courier New", monospace;
    font-size: 12px;
}

QTextEdit {
    background: #F8FAFC;
    color: #475569;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    font-size: 11px;
    padding: 6px;
}
"""
