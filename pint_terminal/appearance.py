"""Local appearance preferences and live previews for the desktop shell."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QButtonGroup, QCheckBox, QDialog, QGridLayout,
    QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from .theme import DEFAULT_THEME, THEMES, apply_theme, current_theme
from . import __version__
from .shell import button, divider, label
from .update_ui import LAUNCH_KEY, UpdateDialog, checks_enabled


PASTE_KEY = "terminal/askBeforePaste"


def saved_theme(settings):
    value = settings.value("appearance/theme", DEFAULT_THEME)
    return value if isinstance(value, str) and value in THEMES else DEFAULT_THEME


def reduced_motion(settings):
    # Older Qt Essentials builds do not expose the system motion preference.
    accessibility = getattr(QApplication.styleHints(), "accessibility", None)
    hints = accessibility() if accessibility else None
    system = hasattr(hints, "motionPreference") and hints.motionPreference() == Qt.MotionPreference.ReducedMotion
    return settings.value("appearance/reduceMotion", system, type=bool) if settings else system


class SchemeButton(QAbstractButton):
    """A checkable colour scheme with a miniature PiNT window."""
    def __init__(self, key):
        super().__init__()
        self.key = key
        self.setText(THEMES[key].name)
        self.setCheckable(True)
        self.setAccessibleName(self.text())
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self):
        return QSize(240, 132)

    def paintEvent(self, event):
        active = current_theme()
        sample = THEMES[self.key]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        def block(x, y, w, h, colour, radius=2):
            painter.setBrush(QColor(colour))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(QRectF(x, y, w, h), radius, radius)

        w, h = self.width(), self.height()
        outline = active.accent if self.isChecked() or self.hasFocus() else (
            active.muted if self.underMouse() else active.border)
        painter.setPen(QPen(QColor(outline), 2 if self.isChecked() else 1))
        painter.setBrush(QColor(active.panel))
        painter.drawRoundedRect(QRectF(2, 2, w - 4, h - 4), 12, 12)
        block(12, 12, w - 24, h - 56, sample.window, 6)
        block(17, 17, 54, h - 66, sample.raised, 4)
        block(23, 24, 21, 4, sample.text)
        block(22, 37, 44, 12, sample.selection, 3)
        block(26, 41, 27, 4, sample.accent)
        for y in (56, 67):
            block(26, y, 32, 3, sample.muted)
        block(82, 23, 45, 6, sample.text)
        block(w - 58, 21, 36, 10, sample.accent, 3)
        block(79, 38, w - 100, h - 90, sample.console, 4)
        for y, length, colour in ((45, 52, sample.accent), (55, 84, sample.text), (65, 68, sample.muted)):
            block(88, y, length, 4, colour)
        painter.setPen(QColor(active.text))
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(15, h - 37, w - 55, 26, Qt.AlignLeft | Qt.AlignVCenter, self.text())
        painter.setPen(QPen(QColor(outline), 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(w - 33, h - 32, 16, 16)
        if self.isChecked():
            block(w - 29, h - 28, 8, 8, active.accent, 4)
        painter.end()


class SettingsDialog(QDialog):
    appearance_changed = Signal()

    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Settings")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        title = QLabel("Appearance")
        title.setObjectName("title")
        layout.addWidget(title)
        note = QLabel("Changes apply immediately to all workspaces on this computer." if settings
                      else "Demo changes last until you close PiNT.")
        note.setObjectName("muted")
        layout.addWidget(note)
        self.group = QButtonGroup(self)
        grid = QGridLayout()
        grid.setSpacing(10)
        for i, (key, theme) in enumerate(THEMES.items()):
            choice = SchemeButton(key)
            self.group.addButton(choice)
            choice.setChecked(current_theme() == theme)
            grid.addWidget(choice, i // 2, i % 2)
        self.group.buttonClicked.connect(self.choose_theme)
        layout.addLayout(grid)
        self.reduce_motion = QCheckBox("Reduce motion")
        self.reduce_motion.setChecked(reduced_motion(settings) if settings else parent.reduce_motion)
        self.reduce_motion.toggled.connect(self.change_motion)
        layout.addWidget(self.reduce_motion)
        layout.addWidget(divider())
        layout.addWidget(label("Terminal sessions", "section"))
        self.ask_paste = QCheckBox("Ask before pasting several lines")
        self.ask_paste.setChecked(parent.ask_before_paste)
        self.ask_paste.toggled.connect(self.change_paste)
        layout.addWidget(self.ask_paste)
        layout.addWidget(divider())
        updates = QHBoxLayout()
        updates.addWidget(label("Software updates", "section"))
        updates.addStretch()
        updates.addWidget(label(f"Installed   {__version__}", "muted"))
        layout.addLayout(updates)
        self.check_on_launch = QCheckBox("Check for updates on launch")
        self.check_on_launch.setChecked(checks_enabled(settings))
        self.check_on_launch.setEnabled(settings is not None)
        self.check_on_launch.toggled.connect(self.change_checks)
        layout.addWidget(self.check_on_launch)
        controls = QHBoxLayout()
        self.check_updates = button("Check for updates", self.check_now)
        controls.addWidget(self.check_updates)
        controls.addStretch()
        done = QPushButton("Done")
        done.setObjectName("primary")
        done.setDefault(True)
        done.clicked.connect(self.accept)
        controls.addWidget(done)
        layout.addLayout(controls)

    def change_paste(self, checked):
        self.parent().ask_before_paste = checked
        if self.settings:
            self.settings.setValue(PASTE_KEY, checked)

    def change_checks(self, checked):
        if self.settings is not None:
            self.settings.setValue(LAUNCH_KEY, checked)
            if not checked and self.parent().update_notice:
                self.parent().update_notice.dismiss()

    def check_now(self):
        if self.parent().update_notice:
            self.parent().update_notice.dismiss()
        UpdateDialog(self).open()

    def choose_theme(self, button):
        if self.settings:
            self.settings.setValue("appearance/theme", button.key)
        apply_theme(QApplication.instance(), button.key)
        self.appearance_changed.emit()

    def change_motion(self, checked):
        if self.settings:
            self.settings.setValue("appearance/reduceMotion", checked)
        self.appearance_changed.emit()
