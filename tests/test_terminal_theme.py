"""Render a single live terminal in both light and dark appearance."""

from collections import Counter
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtWidgets import QApplication

from pint_terminal import terminal
from pint_terminal.theme import THEMES
from pint_terminal.recordings import RecordStore
from pint_terminal.models import Host


def test_live_terminal_recolours_without_changing_data_or_selection(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    store = RecordStore(tmp_path / "preview.sqlite", b"x" * 32)
    session = store.start_session(Host(name="Preview", address="192.0.2.1"))
    widget = terminal.TerminalWidget(store, session)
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
        assert cells[0]["reverse"] and cells[6]["data"] == "X", cells[:7]
        for theme in THEMES.values():
            inks = terminal.LIGHT_ANSI_TEXT if theme.light else terminal.ANSI_COLOURS
            monkeypatch.setattr(terminal, "current_theme", lambda current=theme: current)
            palette = widget.palette()
            palette.setColor(QPalette.Base, QColor(theme.console))
            widget.setPalette(palette)
            app.processEvents()
            assert not widget._last_error, widget._last_error
            assert widget._top_line == 0 and widget.screen.cursor.x == 7
            # Render at a known device pixel ratio and verify each whole cell.
            # A single pixel can land on a glyph or an antialiased edge.
            image = QImage(widget.viewport().size(), QImage.Format_ARGB32)
            image.fill(0)
            widget.viewport().render(image)
            width, height = widget._cell_width, widget._cell_height
            top = widget._padding

            def sample(column):
                x = widget._padding + column * width
                pixels = Counter(image.pixel(i, j) for i in range(x, x + width)
                                 for j in range(top, top + height))
                return QColor.fromRgba(pixels.most_common(1)[0][0])

            print("Terminal raster", image.size(), "cell", width, height,
                  "samples", [sample(i).name() for i in range(9)])
            assert sample(0) == QColor(theme.text)
            assert sample(1) == QColor(inks["red"])
            assert sample(2) == QColor("#123456")
            assert sample(3) == QColor(terminal.ANSI_COLOURS["green"])
            assert sample(4) == QColor("white")
            assert sample(5) == QColor("black")
            assert sample(6) == QColor(theme.selection)
            assert sample(8) == QColor(theme.console)
            cursor_x = widget._padding + 7 * width
            cursor_y = top + height // 2
            assert image.pixelColor(cursor_x, cursor_y) == QColor(theme.accent)
            assert widget.screen.cells(0) == cells
            assert widget.selected_text() == "X"
    finally:
        widget.close()
        widget.deleteLater()
        store.close()
        app.processEvents()
