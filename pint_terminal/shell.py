"""Shared desktop navigation and view controls."""
from bisect import bisect_left
from html import escape
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate,
    QStyleOption, QStyleOptionViewItem, QVBoxLayout,
)

from .icons import icon, set_icon
from .theme import current_theme


def label(text, kind=None):
    result = QLabel(text)
    result.setTextFormat(Qt.PlainText)
    if kind:
        result.setObjectName(kind)
    return result


def literal(text):
    """Tooltips and message boxes would show text that looks like HTML as HTML, loading its images."""
    return f'<qt style="white-space:pre-wrap">{escape(text)}</qt>'


class StatusLabel(QLabel):
    """Shows up to two lines, so a long message cannot change the height of its row."""

    _FLAGS = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap

    def __init__(self, text=""):
        super().__init__(text)
        self.setTextFormat(Qt.PlainText)
        self.setObjectName("muted")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def sizeHint(self):
        return QSize(160, self.fontMetrics().lineSpacing() * 2 + 2)

    minimumSizeHint = sizeHint

    def shown_text(self):
        """The text as painted, ending in an ellipsis if it has been shortened."""
        area, metrics, text = self.contentsRect(), self.fontMetrics(), self.text()

        def too_tall(shown):
            return metrics.boundingRect(area, self._FLAGS, shown).height() > area.height()

        def shortened(end):
            return text[:end].rstrip() + "…"

        # A device can send a very long message. Two lines never hold this much.
        limit = 2000
        if len(text) <= limit and not too_tall(text):
            return text
        return shortened(bisect_left(range(1, min(len(text), limit) + 1), True,
                                     key=lambda end: too_tall(shortened(end))))

    def paintEvent(self, _event):
        option = QStyleOption()
        option.initFrom(self)
        self.style().drawItemText(QPainter(self), self.contentsRect(), self._FLAGS, option.palette,
                                  self.isEnabled(), self.shown_text(), self.foregroundRole())


def button(text, callback=None, primary=False, *, glyph=None, kind=None):
    result = QPushButton(text)
    if primary:
        result.setObjectName("primary")
    elif kind:
        result.setObjectName(kind)
    if glyph:
        role = "on_accent" if primary else "danger" if kind == "danger" else "muted"
        set_icon(result, glyph, role, 18 if kind == "nav" else 16)
    if callback:
        result.clicked.connect(callback)
    return result


def detail_rows(sections, note):
    """Format selectable vault metadata. Only the labels are application copy."""
    t = current_theme()
    result = []
    for heading, rows in sections:
        result.append(f'<p style="font-size:11px;color:{t.muted}"><b>{heading}</b></p>')
        result.append('<table width="100%" cellspacing="0" cellpadding="4">')
        for key, value in rows:
            result.append(f'<tr><td style="color:{t.muted}">{key}</td>'
                          f'<td align="right" style="color:{t.text}">{escape(str(value))}</td></tr>')
        result.append('</table>')
    if note:
        result.append(f'<p style="color:{t.muted}">{escape(note)}</p>')
    return "".join(result)


def divider():
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


def brand():
    row = QHBoxLayout()
    row.setSpacing(8)
    mark = QLabel()
    logo = QIcon(str(Path(__file__).resolve().parent / "assets" / "pint-terminal.png"))
    mark.setPixmap(logo.pixmap(QSize(44, 44), mark.devicePixelRatioF()))
    row.addWidget(mark)
    row.addWidget(label("PiNT Terminal", "brand"))
    row.addStretch()
    return row


class Sidebar(QFrame):
    page_requested = Signal(int)

    def __init__(self, main):
        super().__init__()
        self.setObjectName("sidebar")
        self.setFixedWidth(216)
        side = QVBoxLayout(self)
        side.setContentsMargins(14, 20, 14, 14)
        side.setSpacing(5)
        side.addLayout(brand())
        self.group = QButtonGroup(self)
        self.group.idClicked.connect(self.page_requested)
        for i, (title, glyph) in enumerate([
            ("Vault", "vault"), ("Terminal sessions", "terminal"), ("Recordings", "recordings"),
            ("File transfer", "transfer"), ("TFTP host", "server"),
        ]):
            if i in (0, 3):
                side.addSpacing(21)
                section = label("WORKSPACE" if i == 0 else "NETWORK", "heading")
                section.setContentsMargins(13, 0, 0, 5)
                side.addWidget(section)
            nav = button(title, glyph=glyph, kind="nav")
            nav.setCheckable(True)
            self.group.addButton(nav, i)
            side.addWidget(nav)
        self.marker = QFrame(self)
        self.marker.setObjectName("indicator")
        self.marker.setFixedSize(4, 22)
        self.marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.slide = QPropertyAnimation(self.marker, b"pos", self)
        self.slide.setDuration(175)
        self.slide.setEasingCurve(QEasingCurve.OutCubic)
        side.addStretch()
        self.settings = button("Settings", main.show_settings, glyph="settings", kind="nav")
        side.addWidget(self.settings)
        side.addSpacing(4)
        side.addWidget(divider())
        side.addSpacing(8)
        workspace = QHBoxLayout()
        workspace.setContentsMargins(10, 0, 3, 0)
        self.shield = QLabel()
        workspace.addWidget(self.shield)
        names = QVBoxLayout()
        names.setSpacing(2)
        name = main.workspace.path.stem
        title = label("", "workspaceName")
        title.setText(title.fontMetrics().elidedText(name, Qt.ElideMiddle, 134))
        title.setToolTip(name)
        names.addWidget(title)
        names.addWidget(label("Encrypted workspace", "caption"))
        workspace.addLayout(names, 1)
        side.addLayout(workspace)
        side.addSpacing(6)
        side.addWidget(button("Export workspace", main.export_workspace, glyph="export", kind="quiet"))
        side.addWidget(button("Lock && close", main.close, glyph="lock", kind="quiet"))
        self.refresh_icons()

    def refresh_icons(self):
        self.shield.setPixmap(icon("shield", "accent", 22).pixmap(QSize(22, 22), self.devicePixelRatioF()))

    def select(self, index, animate):
        target = self.group.button(index)
        target.setChecked(True)
        destination = QPoint(target.x(), target.geometry().center().y() - self.marker.rect().center().y())
        self.slide.stop()
        if animate and self.isVisible() and destination != self.marker.pos():
            self.slide.setStartValue(self.marker.pos())
            self.slide.setEndValue(destination)
            self.slide.start()
        else:
            self.marker.move(destination)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.group.checkedId() >= 0:
            self.select(self.group.checkedId(), False)


class FileDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        glyph = index.data(Qt.UserRole + 1)
        if glyph:
            option.icon = icon(glyph, "accent" if glyph == "folder" else "muted", 16)
            option.decorationSize = QSize(16, 16)
            option.features |= QStyleOptionViewItem.HasDecoration


class ProtocolDelegate(QStyledItemDelegate):
    """Keep protocol labels compact while preserving native row selection."""
    def sizeHint(self, option, index):
        return QSize(102, super().sizeHint(option, index).height())

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        if not text:
            return
        t = current_theme()
        colour = QColor(t.accent if text in ("SSH", "SFTP") else t.muted)
        tint = QColor(colour)
        tint.setAlpha(32)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont(opt.font)
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        rect = opt.rect.adjusted(8, 0, 0, 0)
        rect.setSize(QSize(max(48, painter.fontMetrics().horizontalAdvance(text) + 18), 22))
        rect.moveTop(opt.rect.top() + (opt.rect.height() - rect.height()) // 2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(tint)
        painter.drawRoundedRect(rect, 6, 6)
        painter.setPen(colour)
        painter.drawText(rect, Qt.AlignCenter, text)
        painter.restore()
