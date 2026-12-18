"""Small line icons drawn at the current display scale with the PiNT palette."""
from functools import lru_cache

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .theme import current_theme


# All paths use a 24-unit view box.
_PATHS = {
    "vault": "M5 3H19Q21 3 21 5V19Q21 21 19 21H5Q3 21 3 19V5Q3 3 5 3Z M15 12a3 3 0 1 1-6 0a3 3 0 1 1 6 0 M12 9V7 M12 15V17 M15 12H17 M9 12H7",
    "terminal": "M4 5L11 12L4 19 M13 19H21",
    "serial": "M8 3V8 M16 3V8 M5 8H19V11A7 7 0 0 1 5 11Z M12 18V22",
    "recordings": "M3 11a9 9 0 1 1 2 7 M3 5V11H9 M12 7V12L15 14",
    "transfer": "M3 7H20L16 3 M21 17H4L8 21",
    "server": "M3 4H21V10H3Z M3 14H21V20H3Z M7 7H8 M7 17H8",
    "settings": "M9 5L10 2H14L15 5L17 6L20 6L22 10L20 12L20 14L21 16L18 20L15 19L14 22H10L9 19L6 20L3 16L4 14V12L2 10L4 6H7Z M16 12a4 4 0 1 1-8 0a4 4 0 1 1 8 0",
    "lock": "M6 10H18Q20 10 20 12V19Q20 21 18 21H6Q4 21 4 19V12Q4 10 6 10Z M7 10V7a5 5 0 0 1 10 0V10 M12 14V17",
    "shield": "M12 2L21 6V11Q21 18 12 22Q3 18 3 11V6Z M8.5 12L11 14.5L16 9.5",
    "export": "M12 15V3 M7 8L12 3L17 8 M4 13V19Q4 21 6 21H18Q20 21 20 19V13",
    "folder": "M3 6Q3 4 5 4H9L12 7H19Q21 7 21 9V18Q21 20 19 20H5Q3 20 3 18Z M3 10H21",
    "new_folder": "M3 6Q3 4 5 4H9L12 7H19Q21 7 21 9V18Q21 20 19 20H5Q3 20 3 18Z M12 11V17 M9 14H15",
    "file": "M5 3H14L19 8V21H5Z M14 3V8H19 M9 12H15 M9 16H13",
    "search": "M17 10a7 7 0 1 1-14 0a7 7 0 1 1 14 0 M15 15L21 21",
    "device": "M3 5H21V16H3Z M12 16V20 M8 20H16",
    "plus": "M5 12H19 M12 5V19",
    "edit": "M4 16L16 4Q18 2 20 4Q22 6 20 8L8 20L3 21Z M14 6L18 10",
    "delete": "M3 6H21 M9 6V3H15V6 M6 6L7 21H17L18 6 M10 10V17 M14 10V17",
    "back": "M21 12H4L11 5 M4 12L11 19",
    "up": "M12 21V4L5 11 M12 4L19 11",
    "open": "M10 4H4V20H20V14 M14 3H21V10 M21 3L11 13",
    "upload": "M12 16V3 M6 9L12 3L18 9 M4 17V21H20V17",
    "download": "M12 3V16 M6 10L12 16L18 10 M4 17V21H20V17",
    "refresh": "M20 10a8 8 0 1 0-1 6 M20 4V10H14",
    "copy": "M8 8H20V21H8Z M4 16H3V3H15V4",
}


@lru_cache(maxsize=192)
def _pixmap(name, colour, size):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path d="{_PATHS[name]}" fill="none" stroke="{colour}" stroke-width="1.8" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return pixmap


def icon(name, role="muted", size=18):
    theme = current_theme()
    return _themed_icon(theme, name, role, size)


@lru_cache(maxsize=160)
def _themed_icon(theme, name, role, size):
    result = QIcon(_pixmap(name, getattr(theme, role), size))
    result.addPixmap(_pixmap(name, theme.accent, size), QIcon.Normal, QIcon.On)
    result.addPixmap(_pixmap(name, theme.scroll, size), QIcon.Disabled)
    return result


def set_icon(control, name, role="muted", size=18):
    control.setProperty("pintIcon", name)
    control.setProperty("pintRole", role)
    control.setIconSize(QSize(size, size))
    control.setIcon(icon(name, role, size))
