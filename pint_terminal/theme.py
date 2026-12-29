"""PiNT colour schemes for the desktop shell and terminal."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Theme:
    name: str
    window: str
    sidebar: str
    panel: str
    raised: str
    border: str
    text: str
    muted: str
    accent: str
    on_accent: str
    selection: str
    console: str
    scroll: str
    danger: str
    light: bool = False


THEMES = {
    "pint": Theme("PiNT Midnight", "#0E1621", "#101B29", "#152233", "#1D2D41", "#2A3C51",
                  "#F1F5FB", "#A3B4C9", "#58DCCA", "#062A2A", "#194044", "#0A121D", "#49607A", "#FF989F"),
    "iris": Theme("Iris", "#171522", "#1C192A", "#241F35", "#302B44", "#403856",
                  "#F5F1FF", "#BCB3D3", "#BBA1FF", "#29194D", "#433364", "#110F1C", "#675C88", "#FF99AF"),
    "ember": Theme("Ember", "#1B191A", "#211E1E", "#2A2524", "#372F2D", "#4A403C",
                   "#FFF5EB", "#C8B7AB", "#FFB36B", "#341C08", "#513826", "#141313", "#74645A", "#FF9B9B"),
    "daylight": Theme("Daylight", "#F3F6FA", "#E9EFF6", "#FFFFFF", "#E7EEF6", "#CCD7E4",
                      "#15263A", "#51647B", "#1363BE", "#FFFFFF", "#D6E8FF", "#FDFEFF", "#96AAC3", "#B02D42", True),
}
DEFAULT_THEME = "pint"


def current_theme() -> Theme:
    app = QApplication.instance()
    return THEMES.get(app.property("pintTheme") if app else None, THEMES[DEFAULT_THEME])


def apply_theme(app, name=DEFAULT_THEME):
    """Apply colours without replacing the active style or resetting widget fonts on a switch."""
    if not app.property("pintTheme"):
        app.setStyle("Fusion")
        font = QFont("Helvetica Neue" if sys.platform == "darwin" else "Segoe UI")
        font.setPixelSize(14)
        app.setFont(font)
    app.setProperty("pintTheme", name if name in THEMES else DEFAULT_THEME)
    theme = current_theme()
    palette = QPalette()
    for role, colour in [
        (QPalette.Window, theme.window), (QPalette.WindowText, theme.text),
        (QPalette.Base, theme.panel), (QPalette.AlternateBase, theme.sidebar),
        (QPalette.Text, theme.text), (QPalette.Button, theme.raised),
        (QPalette.ButtonText, theme.text), (QPalette.Highlight, theme.selection),
        (QPalette.HighlightedText, theme.text), (QPalette.ToolTipBase, theme.panel),
        (QPalette.ToolTipText, theme.text), (QPalette.PlaceholderText, theme.muted),
        (QPalette.Link, theme.accent), (QPalette.Mid, theme.border),
    ]:
        palette.setColor(role, QColor(colour))
    app.setPalette(palette)
    app.setStyleSheet(stylesheet(theme))


def stylesheet(t: Theme):
    assets = (Path(__file__).resolve().parent / "assets").as_posix()
    hover = QColor(t.accent).darker(114) if t.light else QColor(t.accent).lighter(111)
    return f"""
    QWidget {{ color: {t.text}; }}
    QMainWindow, QDialog {{ background: {t.window}; }}
    QLabel {{ background: transparent; }}
    QLabel#eyebrow {{ color: {t.accent}; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
    QLabel#heading {{ color: {t.muted}; font-size: 11px; font-weight: 600; letter-spacing: 1px; }}
    QLabel#title {{ font-size: 27px; font-weight: 700; }}
    QLabel#muted, QLabel#caption {{ color: {t.muted}; }}
    QLabel#caption {{ font-size: 12px; }}
    QLabel#section {{ font-size: 16px; font-weight: 600; }}
    QLabel#detailTitle {{ font-size: 21px; font-weight: 650; }}
    QLabel#brand {{ font-size: 19px; font-weight: 700; }}
    QLabel#emblem {{ background: {t.selection}; border-radius: 11px; }}
    QLabel#workspaceName {{ font-weight: 600; }}
    QFrame#sidebar {{ background: {t.sidebar}; border-right: 1px solid {t.border}; }}
    QFrame#divider {{ background: {t.border}; }}
    QFrame#indicator {{ background: {t.accent}; border-radius: 2px; }}
    QFrame#panel {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 12px; }}
    QPushButton {{ background: {t.raised}; border: 1px solid {t.border}; border-radius: 8px;
                  padding: 8px 12px; min-height: 19px; font-size: 13px; font-weight: 550; }}
    QPushButton:hover {{ border-color: {t.scroll}; }}
    QPushButton:focus {{ border-color: {t.accent}; }}
    QPushButton:pressed {{ background: {t.selection}; }}
    QPushButton#primary {{ background: {t.accent}; color: {t.on_accent}; border-color: {t.accent}; font-weight: 650; }}
    QPushButton#primary:hover {{ background: {hover.name()}; }}
    QPushButton#primary:focus {{ border-color: {t.text}; }}
    QPushButton#primary:pressed {{ background: {t.muted}; }}
    QPushButton#danger {{ color: {t.danger}; background: transparent; }}
    QPushButton#danger:hover {{ border-color: {t.danger}; }}
    QPushButton:disabled, QPushButton#danger:disabled, QPushButton#primary:disabled {{
        color: {t.muted}; background: {t.sidebar}; border-color: {t.border};
    }}
    QPushButton#nav, QPushButton#quiet {{ text-align: left; border: 1px solid transparent;
        background: transparent; padding: 10px 13px; color: {t.muted}; font-size: 14px; }}
    QPushButton#quiet {{ font-size: 13px; padding: 7px 13px; }}
    QPushButton#nav:hover, QPushButton#quiet:hover {{ color: {t.text}; background: {t.raised}; }}
    QPushButton#nav:checked {{ color: {t.accent}; background: {t.selection}; font-weight: 600; }}
    QPushButton#nav:focus, QPushButton#quiet:focus {{ border-color: {t.scroll}; }}
    QLineEdit, QComboBox, QSpinBox {{ background: {t.panel}; border: 1px solid {t.border};
        border-radius: 8px; min-height: 19px; padding: 8px 10px; selection-background-color: {t.selection}; }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {t.accent}; }}
    QComboBox::drop-down {{ border: 0; width: 28px; }}
    QComboBox::down-arrow {{ image: url("{assets}/chevron.svg"); width: 16px; height: 16px; }}
    QSpinBox::up-button, QSpinBox::down-button {{ width: 22px; border: 0; background: {t.raised}; }}
    QSpinBox::up-button {{ border-top-right-radius: 7px; }}
    QSpinBox::up-arrow {{ image: url("{assets}/chevron-up.svg"); width: 12px; height: 12px; }}
    QSpinBox::down-arrow {{ image: url("{assets}/chevron.svg"); width: 12px; height: 12px; }}
    QSpinBox::down-button {{ border-bottom-right-radius: 7px; }}
    QComboBox QAbstractItemView, QMenu {{ background-color: {t.panel}; border: 1px solid {t.border};
        selection-background-color: {t.selection}; selection-color: {t.text}; padding: 4px; }}
    QMenu::item {{ padding: 8px 16px; }}
    QMenu::item:selected {{ background: {t.selection}; }}
    QPlainTextEdit, QTextEdit#releaseNotes {{ background: {t.console}; border: 1px solid {t.border}; border-radius: 9px; padding: 10px; }}
    QAbstractScrollArea#terminal {{ background: {t.console}; border: 2px solid {t.console}; }}
    QTableWidget, QTreeWidget {{ background: {t.panel}; alternate-background-color: {t.panel};
        border: 1px solid {t.border}; border-radius: 10px; gridline-color: {t.border};
        selection-background-color: {t.selection}; selection-color: {t.text}; outline: 0; }}
    QTableWidget::item, QTreeWidget::item {{ padding: 6px 8px; border-bottom: 1px solid {t.border}; }}
    QTreeWidget::item:hover, QTableWidget::item:hover {{ background: {t.raised}; }}
    QTreeWidget::item:selected, QTableWidget::item:selected {{ background: {t.selection}; color: {t.text}; }}
    QTreeWidget:focus, QTableWidget:focus {{ border-color: {t.scroll}; }}
    QHeaderView {{ background: {t.panel}; border: 0; }}
    QHeaderView::section {{ background: {t.raised}; color: {t.muted}; border: 0;
        border-bottom: 1px solid {t.border}; padding: 10px 8px; font-size: 11px; font-weight: 600; }}
    QHeaderView::section:horizontal:first {{ border-top-left-radius: 8px; }}
    QHeaderView::section:horizontal:last {{ border-top-right-radius: 8px; }}
    QTabBar::close-button {{ image: url("{assets}/close.svg"); width: 16px; height: 16px; border-radius: 4px; }}
    QTabBar::close-button:hover {{ background-color: {t.border}; }}
    QTabWidget::pane {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 8px; }}
    QTabBar::tab {{ background: {t.panel}; color: {t.muted}; padding: 10px 16px; margin-right: 4px;
        border-top-left-radius: 8px; border-top-right-radius: 8px; border-bottom: 2px solid transparent; }}
    QTabBar::tab:selected {{ background: {t.selection}; color: {t.accent}; border-bottom: 2px solid {t.accent}; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; border: 0; }}
    QScrollBar::handle:vertical {{ background: {t.scroll}; border-radius: 4px; min-height: 24px; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    QSplitter::handle {{ background: transparent; }}
    QSplitter#sessions::handle {{ background: {t.border}; border: 3px solid {t.window}; }}
    QSplitter#sessions::handle:hover {{ background: {t.accent}; }}
    QPushButton#compact {{ padding: 4px 7px; border-radius: 6px; font-size: 12px; }}
    QLabel#sessionBadge {{ color: {t.muted}; background: {t.raised}; font-size: 12px;
                          font-weight: 700; border-radius: 5px; padding: 5px; }}
    QLabel#sessionBadge[active="true"] {{ color: {t.on_accent}; background: {t.accent}; }}
    QAbstractScrollArea#terminal:focus {{ border: 2px solid {t.accent}; }}
    QLabel#sessionAddress {{ font-size: 13px; min-height: 34px; }}
    QProgressBar {{ border: 0; border-radius: 4px; background: {t.raised}; height: 8px; }}
    QProgressBar::chunk {{ border-radius: 4px; background: {t.accent}; }}
    QStatusBar {{ background: {t.sidebar}; color: {t.muted}; font-size: 12px; border-top: 1px solid {t.border}; padding: 3px 10px; }}
    QStatusBar::item {{ border: 0; }}
    QCheckBox {{ spacing: 9px; }}
    QToolTip {{ color: {t.text}; background: {t.panel}; border: 1px solid {t.border}; padding: 6px; }}
    """
