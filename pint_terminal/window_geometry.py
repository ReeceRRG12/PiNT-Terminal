"""Keep terminal windows reachable as the available displays change."""

from PySide6.QtCore import QEvent, QMargins, QRect, Qt, QTimer, Slot
from PySide6.QtWidgets import QApplication


def save_position(window) -> list[int]:
    """Save the normal client rectangle in Qt's logical pixels."""
    return list(window.normalGeometry().getRect())


def _fit(rect, areas, minimum, margins):
    def overlap(area):
        visible = area.intersected(rect)
        return visible.width() * visible.height()

    # Qt lists the primary screen first, so it wins if a display has gone.
    room = max(areas, key=overlap).marginsRemoved(margins)
    size = rect.size().boundedTo(room.size()).expandedTo(minimum)
    # Keep the title bar reachable even on a display smaller than the minimum.
    x = max(room.x(), min(rect.x(), room.x() + room.width() - size.width()))
    y = max(room.y(), min(rect.y(), room.y() + room.height() - size.height()))
    return QRect(x, y, size.width(), size.height())


def _place(window, rect):
    areas = [area for s in QApplication.screens() if (area := s.availableGeometry()).isValid()]
    if not areas:
        return
    handle = window.windowHandle()
    margins = handle.frameMargins() if handle else QMargins()
    target = _fit(rect, areas, window.minimumSize(), margins)
    if target != window.geometry():
        window.setGeometry(target)


class _DisplayWatcher(QTimer):
    """Coalesce display changes, leaving ordinary window moves to the user."""

    def __init__(self, window, fit_on_show):
        super().__init__(window)
        self.fit_on_show = fit_on_show
        self.setSingleShot(True)
        self.timeout.connect(self.check)
        self.pending = None
        window.installEventFilter(self)
        app = QApplication.instance()
        app.screenRemoved.connect(self.schedule)
        app.screenAdded.connect(self.observe)
        for screen in app.screens():
            self.observe(screen)

    def observe(self, screen):
        screen.availableGeometryChanged.connect(self.schedule)
        screen.geometryChanged.connect(self.schedule)
        screen.logicalDotsPerInchChanged.connect(self.schedule)

    @Slot()
    def schedule(self):
        self.start(150)

    def eventFilter(self, window, event):
        kind = event.type()
        if kind == QEvent.Show and (self.fit_on_show or self.pending is not None):
            # Frame margins are only reliable once the native window exists.
            self.fit_on_show = False
            self.start(0)
        elif kind in (QEvent.WindowStateChange, QEvent.DevicePixelRatioChange):
            self.schedule()
        elif kind in (QEvent.Move, QEvent.Resize) and self.isActive() and self.interval() > 0:
            self.schedule()
        return False

    @Slot()
    def check(self):
        window = self.parent()
        if window.isVisible() and not (window.isMinimized() or window.isMaximized() or window.isFullScreen()):
            rect = self.pending or window.geometry()
            self.pending = None
            _place(window, rect)


def watch_window(window, *, fit_on_show=False):
    """Keep one watcher per top-level window, destroyed with its parent."""
    return window.findChild(_DisplayWatcher, options=Qt.FindDirectChildrenOnly) or _DisplayWatcher(window, fit_on_show)


def restore_position(window, value):
    """Ignore malformed or implausible coordinates before converting to Qt ints."""
    watcher = watch_window(window)
    if (not isinstance(value, list) or len(value) != 4
            or any(type(n) is not int or abs(n) > 1_000_000 for n in value)
            or value[2] < 1 or value[3] < 1):
        return
    rect = QRect(*value)
    watcher.pending = None if window.isVisible() else rect
    _place(window, rect)
