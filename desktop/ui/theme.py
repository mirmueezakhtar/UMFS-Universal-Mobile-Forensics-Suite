"""Dark graphite / navy theme with restrained electric-blue accents."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap

BG = "#0D121D"
SURFACE = "#131A28"
SURFACE_2 = "#192233"
SURFACE_3 = "#202B40"
BORDER = "#263149"
TEXT = "#E6EAF2"
MUTED = "#8A96AD"
ACCENT = "#2F7BFF"
ACCENT_HOVER = "#4A8DFF"
SUCCESS = "#2FBF71"
WARNING = "#E0A32E"
DANGER = "#E5484D"

STATUS_COLORS = {
    "available": SUCCESS, "authorized": SUCCESS, "success": SUCCESS, "completed": SUCCESS, "match": SUCCESS,
    "existing": SUCCESS, "open": SUCCESS,
    "requires_action": WARNING, "unauthorized": WARNING, "unpaired": WARNING, "partial": WARNING, "running": ACCENT,
    "pending": MUTED, "skipped": MUTED, "historical": ACCENT, "inferred": WARNING, "unverified": WARNING,
    "unavailable": DANGER, "not_supported": MUTED, "failed": DANGER, "mismatch": DANGER, "missing": DANGER,
    "offline": DANGER, "error": DANGER, "cancelled": MUTED, "deleted_remnant": "#B57BFF", "closed": MUTED,
}

ICON_FONT_FAMILIES = ("Segoe Fluent Icons", "Segoe MDL2 Assets")

# Segoe Fluent / MDL2 code points.
GLYPHS = {
    "dashboard": "", "new": "", "cases": "", "device": "", "acquire": "",
    "explorer": "", "contacts": "", "messages": "", "calls": "", "photos": "",
    "documents": "", "apps": "", "deleted": "", "timeline": "", "metadata": "",
    "search": "", "integrity": "", "reports": "", "audit": "", "settings": "",
    "lock": "", "refresh": "", "export": "", "check": "", "folder": "",
    "play": "", "stop": "", "link": "", "user": "",
}


def icon_font(size: int = 14) -> QFont | None:
    families = set(QFontDatabase.families())
    for fam in ICON_FONT_FAMILIES:
        if fam in families:
            f = QFont(fam)
            f.setPixelSize(size)
            return f
    return None


def glyph_icon(name: str, color: str = TEXT, size: int = 18) -> QIcon:
    font = icon_font(size)
    pm = QPixmap(size + 4, size + 4)
    pm.fill(Qt.transparent)
    if font is not None:
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(pm.rect(), Qt.AlignCenter, GLYPHS.get(name, ""))
        p.end()
    return QIcon(pm)


STYLESHEET = f"""
* {{ font-family: 'Segoe UI Variable Text', 'Segoe UI', sans-serif; font-size: 13px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#root {{ background: {BG}; }}
QWidget#page {{ background: {BG}; }}
QToolTip {{ background: {SURFACE_3}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}

QFrame#sidebar {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}
QLabel#brand {{ font-size: 20px; font-weight: 700; letter-spacing: 2px; }}
QLabel#brandSub {{ color: {MUTED}; font-size: 11px; }}
QLabel#navSection {{ color: {MUTED}; font-size: 10px; font-weight: 600; letter-spacing: 1px; padding: 10px 14px 2px 14px; }}
QPushButton#nav {{ text-align: left; padding: 7px 14px; border: none; border-radius: 6px; background: transparent;
                   color: #B8C2D6; margin: 0 8px; }}
QPushButton#nav:hover {{ background: {SURFACE_2}; color: {TEXT}; }}
QPushButton#nav:checked {{ background: rgba(47,123,255,0.16); color: {TEXT}; border-left: 3px solid {ACCENT}; }}

QFrame#topbar {{ background: {SURFACE}; border-bottom: 1px solid {BORDER}; }}
QLabel#pageTitle {{ font-size: 22px; font-weight: 650; }}
QLabel#pageSubtitle {{ color: {MUTED}; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#h2 {{ font-size: 15px; font-weight: 600; }}
QLabel#statValue {{ font-size: 28px; font-weight: 700; }}
QLabel#statLabel {{ color: {MUTED}; font-size: 11px; font-weight: 600; letter-spacing: 1px; }}
QLabel#warn {{ color: {WARNING}; }}
QLabel#danger {{ color: {DANGER}; }}
QLabel#ok {{ color: {SUCCESS}; }}

QFrame#card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#banner {{ background: rgba(224,163,46,0.10); border: 1px solid rgba(224,163,46,0.45); border-radius: 8px; }}
QFrame#infoBanner {{ background: rgba(47,123,255,0.10); border: 1px solid rgba(47,123,255,0.40); border-radius: 8px; }}

QPushButton {{ background: {SURFACE_3}; border: 1px solid {BORDER}; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ background: #27344D; border-color: #34425F; }}
QPushButton:pressed {{ background: #1C2638; }}
QPushButton:disabled {{ color: #59637A; background: {SURFACE_2}; border-color: {SURFACE_3}; }}
QPushButton#primary {{ background: {ACCENT}; border: 1px solid {ACCENT}; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#primary:disabled {{ background: #253A63; border-color: #253A63; color: #8FA3C8; }}
QPushButton#danger {{ background: transparent; border: 1px solid {DANGER}; color: {DANGER}; }}

QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QDateTimeEdit {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 8px;
    selection-background-color: {ACCENT}; }}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {SURFACE_2}; border: 1px solid {BORDER}; selection-background-color: {ACCENT}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid #3A4865; background: {SURFACE_2}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QTableView, QTreeView, QListWidget {{ background: {SURFACE}; alternate-background-color: #161E2E; border: 1px solid {BORDER};
    border-radius: 8px; gridline-color: {BORDER}; selection-background-color: rgba(47,123,255,0.35); selection-color: {TEXT}; }}
QHeaderView::section {{ background: {SURFACE_2}; color: {MUTED}; padding: 6px 8px; border: none;
    border-bottom: 1px solid {BORDER}; font-weight: 600; font-size: 11px; }}
QHeaderView {{ background: {SURFACE_2}; border: none; }}
QTableCornerButton::section {{ background: {SURFACE_2}; border: none; }}

QProgressBar {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 6px; height: 14px; text-align: center; font-size: 11px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2C3851; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #3A4867; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #2C3851; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollArea {{ border: none; background: transparent; }}
QSplitter::handle {{ background: {BORDER}; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; background: {SURFACE}; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 14px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {ACCENT}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding-top: 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; }}
QTextBrowser {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; }}
QMenu {{ background: {SURFACE_2}; border: 1px solid {BORDER}; }}
QMenu::item:selected {{ background: {ACCENT}; }}
QStatusBar {{ background: {SURFACE}; color: {MUTED}; border-top: 1px solid {BORDER}; }}
"""
