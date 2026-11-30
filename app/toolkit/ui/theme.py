"""Dark graphite theme: quiet surfaces, one blue accent, and trim yellow for in/out points.
Spacing sits on a 4px grid."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from ..paths import data_dir

BG = "#111317"
SURFACE = "#1a1d23"
SURFACE_2 = "#232730"
HOVER = "#2b303a"
SURFACE_HOVER = "#1d2128"
BORDER = "#2a2f38"
BORDER_STRONG = "#3a404b"
TEXT = "#eceef2"
ICON = "#c9ced8"
MUTED = "#8b93a1"
FAINT = "#5d6470"
ACCENT = "#4c8dff"
ACCENT_FILL = "#2f6fe0"         # buttons with white text (4.5:1 contrast)
ACCENT_FILL_HOVER = "#3b7cf0"
TRIM_YELLOW = "#ffc531"
SUCCESS = "#3ccf8e"
DANGER = "#ff6b6b"


def _qss(arrow: str, check: str, arrow_w: str) -> str:
    return f"""
* {{ font-size: 10pt; }}
QWidget {{ color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG}; }}
QToolTip {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px 8px; border-radius: 6px; }}

QLabel[muted="true"] {{ color: {MUTED}; }}
QLabel[faint="true"] {{ color: {FAINT}; }}
QLabel#title {{ font-size: 15pt; font-weight: 600; }}
QLabel#h2 {{ font-size: 11pt; font-weight: 600; }}
QLabel#emptyTitle {{ font-size: 14pt; font-weight: 600; }}

/* inputs */
QLineEdit, QComboBox {{
    background: {SURFACE_2}; border: 1px solid transparent; border-radius: 8px; padding: 0 10px; min-height: 32px;
    selection-background-color: {ACCENT};
}}
QLineEdit:hover, QComboBox:hover {{ border-color: {BORDER}; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit#urlBox {{ font-size: 11.5pt; padding: 0 16px; min-height: 48px; border-radius: 12px; background: {SURFACE}; border: 1px solid {BORDER}; }}
QLineEdit#urlBox:focus {{ border-color: {ACCENT}; }}
QLineEdit#timeEdit {{ font-family: Consolas, 'Cascadia Mono', monospace; font-size: 11pt; min-width: 96px; max-width: 110px; qproperty-alignment: AlignCenter; }}
QAbstractSpinBox {{ background: {SURFACE_2}; border: 1px solid transparent; border-radius: 8px; padding: 0 8px; min-height: 32px; }}
QAbstractSpinBox QLineEdit {{ background: transparent; border: none; padding: 0; min-height: 0; }}
QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{ border: none; width: 24px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url({arrow}); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 4px;
                               selection-background-color: {HOVER}; outline: none; }}
QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 0 8px; border-radius: 4px; }}

/* buttons */
QPushButton, QToolButton {{
    background: {SURFACE_2}; border: none; border-radius: 8px; padding: 0 16px; min-height: 32px;
}}
QPushButton:hover, QToolButton:hover {{ background: {HOVER}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {SURFACE}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {FAINT}; background: {SURFACE}; }}
QPushButton#primary, QToolButton#primary {{ background: {ACCENT_FILL}; color: white; font-weight: 600; }}
QPushButton#primary:hover, QToolButton#primary:hover {{ background: {ACCENT_FILL_HOVER}; }}
QPushButton#primary:disabled, QToolButton#primary:disabled {{ background: #26324a; color: #7d889b; }}
QToolButton#primary::menu-button {{ border-left: 1px solid rgba(255,255,255,60); width: 26px; border-top-right-radius: 8px; border-bottom-right-radius: 8px; }}
QToolButton#primary::menu-arrow {{ image: url({arrow_w}); width: 14px; height: 14px; }}
QPushButton#big, QToolButton#big {{ min-height: 48px; border-radius: 12px; padding: 0 24px; font-size: 10.5pt; }}
QPushButton#ghost, QToolButton#ghost {{ background: transparent; color: {MUTED}; }}
QPushButton#ghost:hover, QToolButton#ghost:hover {{ background: {SURFACE_2}; color: {TEXT}; }}
QPushButton#link {{ background: transparent; color: {MUTED}; padding: 0 4px; min-height: 24px; text-align: left; }}
QPushButton#link:hover {{ color: {TEXT}; text-decoration: underline; }}
QToolButton#icon {{ background: transparent; padding: 0; min-height: 36px; min-width: 36px; border-radius: 10px; }}
QToolButton#icon:hover {{ background: {SURFACE_2}; }}
QToolButton#icon:checked {{ background: {ACCENT_FILL}; }}
QToolButton#small {{ background: transparent; padding: 0; min-height: 32px; min-width: 32px; border-radius: 8px; }}
QToolButton#small:hover {{ background: {SURFACE_2}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

/* segmented controls */
QPushButton#seg {{ background: transparent; color: {MUTED}; border-radius: 6px; min-height: 28px; padding: 0 12px; font-weight: 600; }}
QPushButton#seg:hover {{ color: {TEXT}; }}
QPushButton#seg:checked {{ background: {HOVER}; color: {TEXT}; }}
QFrame#segBox {{ background: {SURFACE}; border-radius: 8px; }}
QPushButton#nav {{ background: transparent; color: {MUTED}; border-radius: 8px; min-height: 32px; padding: 0 16px; font-weight: 600; font-size: 10.5pt; }}
QPushButton#nav:hover {{ color: {TEXT}; }}
QPushButton#nav:checked {{ background: {SURFACE_2}; color: {TEXT}; }}

/* pills on cards */
QPushButton#pill {{ background: transparent; border: 1px solid {BORDER}; border-radius: 8px; min-height: 32px; padding: 0 12px; color: {MUTED}; }}
QPushButton#pill:hover {{ border-color: {BORDER_STRONG}; color: {TEXT}; }}
QPushButton#pill:checked {{ background: rgba(76,141,255,0.14); border-color: rgba(76,141,255,0.55); color: {TEXT}; }}
QPushButton#trimPill {{ background: transparent; border: 1px solid {BORDER}; border-radius: 8px; min-height: 32px; padding: 0 12px; color: {MUTED}; }}
QPushButton#trimPill:hover {{ border-color: #6b5a24; color: {TRIM_YELLOW}; }}
QPushButton#trimPill[active="true"] {{ background: rgba(255,197,49,0.12); border-color: rgba(255,197,49,0.55); color: {TRIM_YELLOW}; }}
QComboBox#cardCombo {{ background: transparent; border: 1px solid {BORDER}; min-height: 32px; }}
QComboBox#cardCombo:hover {{ border-color: {BORDER_STRONG}; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 4px; border: 1px solid {BORDER_STRONG}; background: {SURFACE}; }}
QCheckBox::indicator:checked {{ background: {ACCENT_FILL}; border-color: {ACCENT_FILL}; image: url({check}); }}
QRadioButton {{ spacing: 8px; }}
QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 8px; border: 1px solid {BORDER_STRONG}; background: {SURFACE}; }}
QRadioButton::indicator:checked {{ background: {ACCENT}; border: 4px solid {SURFACE_2}; }}

QProgressBar {{ background: {SURFACE_2}; border: none; border-radius: 2px; max-height: 4px; min-height: 4px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
QProgressBar[state="done"]::chunk {{ background: {SUCCESS}; }}

QFrame#card {{ background: {SURFACE}; border: 1px solid transparent; border-radius: 12px; }}
QFrame#card:hover {{ border-color: {BORDER}; }}
QFrame#banner {{ background: rgba(76,141,255,0.12); border: 1px solid rgba(76,141,255,0.35); border-radius: 12px; }}
QFrame#helpBanner {{ background: rgba(255,197,49,0.10); border: 1px solid rgba(255,197,49,0.40); border-radius: 12px; }}
QFrame#toast {{ background: {HOVER}; border: 1px solid {BORDER_STRONG}; border-radius: 12px; }}
QFrame#sep {{ background: {BORDER}; max-height: 1px; min-height: 1px; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2f3540; border-radius: 3px; min-height: 32px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {BORDER_STRONG}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #2f3540; border-radius: 3px; min-width: 32px; }}

QTableWidget {{ background: transparent; border: none; gridline-color: transparent; outline: none;
               selection-background-color: rgba(76,141,255,0.18); selection-color: {TEXT}; }}
QTableWidget::item {{ padding: 0 12px; border-bottom: 1px solid {SURFACE}; }}
QHeaderView::section {{ background: transparent; color: {FAINT}; border: none; border-bottom: 1px solid {BORDER};
                        padding: 8px 12px; font-weight: 600; font-size: 9pt; }}
QGroupBox {{ border: none; border-top: 1px solid {BORDER}; margin-top: 32px; padding: 16px 0 0 0; font-weight: 600; font-size: 10.5pt; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 0; top: 2px; padding: 0; color: {TEXT}; }}
QSlider::groove:horizontal {{ height: 4px; background: {SURFACE_2}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {SURFACE_2}; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }}
QMenu {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 10px; padding: 4px; }}
QMenu::item {{ padding: 8px 24px 8px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {HOVER}; }}
QMenu::item:disabled {{ color: {FAINT}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}
QMenu::icon {{ padding-left: 6px; }}
QStatusBar {{ color: {MUTED}; }}
QTextBrowser {{ background: transparent; border: none; }}
"""


def apply(app: QApplication) -> None:
    from . import icons
    app.setStyle("Fusion")
    pal = QPalette()
    for role, col in [
        (QPalette.Window, BG), (QPalette.WindowText, TEXT), (QPalette.Base, SURFACE_2),
        (QPalette.AlternateBase, SURFACE), (QPalette.Text, TEXT), (QPalette.Button, SURFACE_2),
        (QPalette.ButtonText, TEXT), (QPalette.Highlight, ACCENT_FILL), (QPalette.HighlightedText, "#ffffff"),
        (QPalette.ToolTipBase, SURFACE_2), (QPalette.ToolTipText, TEXT), (QPalette.PlaceholderText, FAINT),
        (QPalette.Link, ACCENT),
    ]:
        pal.setColor(role, QColor(col))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(FAINT))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(FAINT))
    app.setPalette(pal)
    f = QFont("Segoe UI")
    f.setPointSizeF(10)
    f.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(f)

    # small images the stylesheet needs (1x + @2x for high-DPI screens)
    ui = data_dir() / "ui"
    ui.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, colour, fname in (("chevron-down", MUTED, "chevron-down"), ("check", "#ffffff", "check"),
                                ("chevron-down", "#ffffff", "chevron-white")):
        size = 14 if name == "chevron-down" else 16
        p1 = ui / f"{fname}.png"
        icons.pixmap(name, colour, size, 1.0).save(str(p1))
        icons.pixmap(name, colour, size, 2.0).save(str(ui / f"{fname}@2x.png"))
        paths[fname] = p1.as_posix()
    app.setStyleSheet(_qss(paths["chevron-down"], paths["check"], paths["chevron-white"]))
