"""Dark visual language for TransOverlay (palette, font and Qt stylesheet)."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

PALETTE = {
    "bg": "#0F121B",
    "surface": "#121722",
    "text": "#E8EEFC",
    "text_muted": "#8795AF",
    "accent": "#6D8DFF",
    "accent_2": "#8B6EFF",
    "ok": "#68DDA5",
    "warn": "#E8B263",
    "error": "#FF8C96",
}

APP_QSS = r"""
QWidget {
    color: #DCE4F4;
    selection-background-color: #3657B8;
    selection-color: #FFFFFF;
}

QToolTip {
    background-color: #1B2333;
    color: #EDF2FF;
    border: 1px solid #36435D;
    padding: 6px 8px;
    font-size: 12px;
}

/* ---------------------------------------------------------------- overlay */
QFrame#overlayCard {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #191E2D, stop:0.52 #121724, stop:1 #0D111B);
    border: 1px solid #2B344B;
    border-radius: 20px;
}
QLabel#brandName {
    color: #F7F9FF;
    font-size: 16px;
    font-weight: 700;
}
QLabel#brandTag {
    color: #8090AD;
    font-size: 10px;
    font-weight: 500;
}
QPushButton#iconButton {
    background: transparent;
    border: none;
    border-radius: 8px;
    padding: 5px;
}
QPushButton#iconButton:hover {
    background-color: #242C3E;
}
QPushButton#iconButton:pressed {
    background-color: #1A2131;
}
QPushButton#closeButton {
    background: transparent;
    border: none;
    border-radius: 8px;
    padding: 5px;
}
QPushButton#closeButton:hover {
    background-color: #3D2531;
}
QPushButton#closeButton:pressed {
    background-color: #2C1C24;
}
QPushButton#pillButton {
    background-color: #1A2030;
    border: 1px solid #2C364B;
    border-radius: 14px;
    padding: 5px 11px;
    color: #DCE5F7;
    font-size: 12px;
    font-weight: 500;
    text-align: left;
}
QPushButton#pillButton:hover {
    background-color: #222B3E;
    border-color: #3D4C6A;
}
QPushButton#pillButton:pressed {
    background-color: #192031;
}
QPushButton#pillButton::menu-indicator {
    image: none;
    width: 0px;
}
QPushButton#glassPillButton {
    background-color: rgba(8, 13, 24, 158);
    border: 1px solid rgba(255, 255, 255, 30);
    border-radius: 13px;
    padding: 4px 10px;
    color: #F0F5FF;
    font-size: 12px;
    font-weight: 500;
    text-align: left;
}
QPushButton#glassPillButton:hover {
    background-color: rgba(25, 38, 64, 205);
    border-color: rgba(180, 205, 255, 115);
}
QPushButton#glassPillButton:pressed {
    background-color: rgba(12, 20, 36, 200);
}
QPushButton#glassPillButton::menu-indicator {
    image: none;
    width: 0px;
}
QPushButton#glassPrimaryButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4E7FFF, stop:1 #7A5CFF);
    border: none;
    border-radius: 9px;
    padding: 2px 8px;
    color: #FFFFFF;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#glassPrimaryButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6290FF, stop:1 #8E72FF);
}
QPushButton#glassPrimaryButton:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #426FE6, stop:1 #6A50E6);
}
QPushButton#glassPrimaryButton:disabled {
    background: #25324C;
    color: #9BAED1;
}
QLabel#liveBrandName {
    color: #FFFFFF;
    font-size: 13px;
    font-weight: 700;
}
QLabel#liveStatusLabel {
    color: #D5E2F8;
    font-size: 12px;
    font-weight: 500;
}
QPlainTextEdit#sourceEdit {
    background-color: #0A0D15;
    border: 1px solid #222B3D;
    border-radius: 12px;
    color: #EEF3FE;
    font-size: 14px;
}
QPlainTextEdit#sourceEdit:focus {
    border: 1px solid #4765A5;
    background-color: #0B0F18;
}
QPlainTextEdit#resultEdit {
    background: transparent;
    border: none;
    color: #F5F8FF;
    font-size: 16px;
}
QPushButton#primaryButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4E7FFF, stop:1 #7A5CFF);
    border: none;
    border-radius: 10px;
    padding: 7px 16px;
    color: #FFFFFF;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#primaryButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6290FF, stop:1 #8E72FF);
}
QPushButton#primaryButton:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #426FE6, stop:1 #6A50E6);
}
QPushButton#primaryButton:disabled {
    background: #232B3E;
    color: #6C7A96;
}
QPushButton#secondaryButton {
    background-color: #1B2233;
    border: 1px solid #2E3A52;
    border-radius: 10px;
    padding: 7px 16px;
    color: #D7E1F5;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#secondaryButton:hover {
    background-color: #243049;
    border-color: #425371;
}
QPushButton#secondaryButton:pressed {
    background-color: #1A2234;
}
QPushButton#secondaryButton:disabled {
    color: #60708B;
    border-color: #263045;
}
QPushButton#ghostButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 4px 9px;
    color: #A8B4CC;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#ghostButton:hover {
    background-color: #202839;
    color: #E7EEFF;
}
QPushButton#ghostButton:pressed {
    background-color: #192030;
}
QPushButton#ghostButton:disabled {
    color: #5D6981;
}
QPushButton#linkButton {
    background: transparent;
    border: none;
    border-radius: 6px;
    color: #8FAEFF;
    font-size: 12px;
    padding: 4px 7px;
}
QPushButton#linkButton:hover {
    color: #B8CCFF;
    background-color: #1B2538;
}
QPushButton#linkButton:disabled {
    color: #5D6D8C;
}
QLabel#resultHeader {
    color: #96A5C0;
    font-size: 12px;
    font-weight: 600;
}
QLabel#directionChip {
    background-color: #1A2A45;
    color: #93B8FF;
    border-radius: 8px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 500;
}
QLabel#emptyLabel {
    color: #64718A;
    font-size: 13px;
    padding: 7px 0px;
}
QLabel#loadingLabel {
    color: #AAB9D5;
    font-size: 13px;
}
QLabel#hintLabel {
    color: #7E8CA6;
    font-size: 11px;
}
QLabel#footerLabel {
    color: #73819B;
    font-size: 11px;
}
QLabel#footerMetrics {
    color: #8A9AB8;
    font-size: 11px;
}
QFrame#divider {
    background-color: #1E2739;
    border: none;
    max-height: 1px;
    min-height: 1px;
}
QFrame#errorPanel {
    background-color: rgba(255, 100, 115, 9%);
    border: 1px solid rgba(255, 100, 115, 26%);
    border-radius: 12px;
}
QLabel#errorTitle {
    color: #FFD7DB;
    font-size: 13px;
    font-weight: 600;
}
QLabel#errorHint {
    color: #D9A6AD;
    font-size: 12px;
}

/* --------------------------------------------------------------- settings */
QFrame#settingsCard {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #181D2B, stop:0.6 #111622, stop:1 #0D111A);
    border: 1px solid #2B354C;
    border-radius: 20px;
}
QLabel#dialogTitle {
    color: #F6F9FF;
    font-size: 20px;
    font-weight: 700;
}
QLabel#dialogSubtitle {
    color: #8592AC;
    font-size: 12px;
}
QLabel#dialogSection {
    color: #8FA9E8;
    font-size: 11px;
    font-weight: 700;
}
QFrame#sectionCard {
    background-color: #121824;
    border: 1px solid #212C40;
    border-radius: 14px;
}
QLabel#fieldLabel {
    color: #D8E2F5;
    font-size: 12px;
    font-weight: 600;
}
QLabel#fieldHelp {
    color: #7987A1;
    font-size: 11px;
}
QLabel#probeLabel {
    color: #8B9AB4;
    font-size: 11px;
}
QLabel#dialogError {
    color: #FF9DA5;
    font-size: 12px;
}
QLineEdit {
    background-color: #0C1018;
    border: 1px solid #273247;
    border-radius: 9px;
    padding: 8px 10px;
    color: #EAF0FD;
    font-size: 13px;
}
QLineEdit:hover {
    border-color: #34425C;
}
QLineEdit:focus {
    border-color: #5A7DE0;
    background-color: #0D111B;
}
QLineEdit:disabled {
    color: #5E6B82;
}
QKeySequenceEdit#hotkeyEdit {
    background-color: #0C1018;
    border: 1px solid #273247;
    border-radius: 9px;
    padding: 5px 8px;
    min-height: 22px;
}
QKeySequenceEdit#hotkeyEdit:focus {
    border-color: #5A7DE0;
}
QKeySequenceEdit#hotkeyEdit QLineEdit {
    background: transparent;
    border: none;
    padding: 3px 2px;
    font-size: 13px;
}
QCheckBox {
    color: #D3DEF2;
    font-size: 13px;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
}
QSlider {
    min-height: 22px;
}
QSlider::groove:horizontal {
    height: 4px;
    background-color: #263247;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4E7FFF, stop:1 #7A5CFF);
    border-radius: 2px;
}
QSlider::handle:horizontal {
    width: 16px;
    height: 16px;
    margin: -7px 0px;
    border-radius: 8px;
    background-color: #E4ECFF;
    border: 2px solid #5D7DFF;
}
QSlider::handle:horizontal:hover {
    background-color: #FFFFFF;
}

/* ---------------------------------------------------------------- chrome */
QMenu {
    background-color: #171D2B;
    border: 1px solid #303B52;
    padding: 6px;
}
QMenu::item {
    background-color: transparent;
    color: #DCE5F5;
    padding: 7px 26px 7px 12px;
    border-radius: 6px;
    font-size: 13px;
}
QMenu::item:selected {
    background-color: #283653;
    color: #FFFFFF;
}
QMenu::item:disabled {
    color: #66748E;
}
QMenu::separator {
    height: 1px;
    background-color: #2A354A;
    margin: 5px 8px;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px 0px;
}
QScrollBar::handle:vertical {
    background-color: #303D55;
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background-color: #425475;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    background: transparent;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    height: 0px;
}
QComboBox {
    background-color: #0C1018;
    border: 1px solid #273247;
    border-radius: 8px;
    padding: 5px 10px;
    color: #E8EEFC;
    font-size: 13px;
    min-height: 22px;
}
QComboBox:hover {
    border-color: #3B4D6D;
}
QComboBox:focus {
    border-color: #5A7DE0;
}
QComboBox:disabled {
    color: #5E6B82;
}
QComboBox QAbstractItemView {
    background-color: #171D2B;
    color: #DCE5F5;
    border: 1px solid #303B52;
    selection-background-color: #283653;
    selection-color: #FFFFFF;
    outline: none;
}
"""


def build_palette() -> QPalette:
    palette = QPalette()
    bg = QColor("#0F121B")
    text = QColor("#E8EEFC")
    palette.setColor(QPalette.ColorRole.Window, bg)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, QColor("#0C1018"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#151B28"))
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.Button, QColor("#1B2233"))
    palette.setColor(QPalette.ColorRole.ButtonText, text)
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#FFFFFF"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#426BE0"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1B2333"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#EDF2FF"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#5D6A82"))
    palette.setColor(QPalette.ColorRole.Link, QColor("#8FAEFF"))
    palette.setColor(QPalette.ColorRole.Light, QColor("#2D3850"))
    palette.setColor(QPalette.ColorRole.Midlight, QColor("#232D41"))
    palette.setColor(QPalette.ColorRole.Mid, QColor("#1C2436"))
    palette.setColor(QPalette.ColorRole.Dark, QColor("#0A0D15"))
    palette.setColor(QPalette.ColorRole.Shadow, QColor("#000000"))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#59667E"))
    return palette


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setPalette(build_palette())
    font = QFont("Microsoft YaHei UI", 10)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)
    app.setStyleSheet(APP_QSS)
