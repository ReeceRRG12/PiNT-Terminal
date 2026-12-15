"""Render a single live terminal in both light and dark appearance."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from pint_terminal import terminal
from pint_terminal.theme import THEMES


def test_live_terminal_recolours_without_changing_data_or_selection(monkeypatch):
    app = QApplication.instance() or QApplication([])
    widget = terminal.TerminalWidget(SimpleNamespace(line_count=lambda _: 0), "preview")
    widget.resize(360, 160)
    widget.show()
    app.processEvents()
    try:
        widget.set_connected(True)
        # Reverse video on spaces gives a solid sample of the foreground ink,
        # independent of platform fonts and antialiasing.
        widget.feed("\x1b[7m \x1b[31m \x1b[38;2;18;52;86m \x1b[32;40m \x1b[39m \x1b[47m \x1b[0mX")
        widget._selection_start, widget._selection_end = (0, 6), (0, 7)
        cells = widget.screen.cells(0)
        for theme in THEMES.values():
            inks = terminal.LIGHT_ANSI_TEXT if theme.light else terminal.ANSI_COLOURS
            monkeypatch.setattr(terminal, "current_theme", lambda current=theme: current)
            palette = widget.palette()
            palette.setColor(QPalette.Base, QColor(theme.console))
            widget.setPalette(palette)
            app.processEvents()
            image = widget.viewport().grab().toImage()
            scale = image.devicePixelRatio()

            def sample(column):
                x = widget._padding + column * widget._cell_width + 1
                return image.pixelColor(int(x * scale), int((widget._padding + 1) * scale))

            assert sample(0) == QColor(theme.text)
            assert sample(1) == QColor(inks["red"])
            assert sample(2) == QColor("#123456")
            assert sample(3) == QColor(terminal.ANSI_COLOURS["green"])
            assert sample(4) == QColor("white")
            assert sample(5) == QColor("black")
            assert sample(6) == QColor(theme.selection)
            assert sample(8) == QColor(theme.console)
            cursor_x = int((widget._padding + 7 * widget._cell_width) * scale)
            cursor_y = int((widget._padding + widget._cell_height // 2) * scale)
            assert image.pixelColor(cursor_x, cursor_y) == QColor(theme.accent)
            assert widget.screen.cells(0) == cells
            assert widget.selected_text() == "X"
    finally:
        widget.close()
        widget.deleteLater()
        app.processEvents()
