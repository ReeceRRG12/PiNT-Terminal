"""Offscreen checks of terminal behaviour, persistence and bounded rendering."""

import json
import os
import random
import sqlite3
import sys
import tempfile
import unicodedata
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QInputMethodEvent, QKeyEvent, QWheelEvent
from PySide6.QtWidgets import QApplication

from pint_terminal.terminal import DiskScreen, TerminalStream, TerminalWidget, key_sequence


class SQLiteRows:
    """A real disk store to verify that the renderer does not retain history."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS rows (session TEXT, ordinal INTEGER, cells TEXT, PRIMARY KEY(session, ordinal))")
        self.read_sizes = []

    def append_line(self, session, cells):
        self.db.execute("INSERT INTO rows VALUES (?, ?, ?)", (session, self.line_count(session), json.dumps(cells)))

    def append_lines(self, session, rows):
        for cells, wrapped, continues in rows:
            cells = [cell._asdict() for cell in cells]
            if wrapped:
                cells[-1]["wrap"] = True
            if continues and cells:
                cells[0]["cont"] = True
            self.append_line(session, cells)

    def line_count(self, session):
        return self.db.execute("SELECT COUNT(*) FROM rows WHERE session = ?", (session,)).fetchone()[0]

    def read_lines(self, session, start, limit):
        self.read_sizes.append(limit)
        return [json.loads(row[0]) for row in self.db.execute("SELECT cells FROM rows WHERE session = ? AND ordinal >= ? ORDER BY ordinal LIMIT ?", (session, start, limit))]

    def close(self):
        self.db.commit()
        self.db.close()


def line_text(cells):
    return "".join(cell["data"] for cell in cells).rstrip()


class TerminalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.directory.name, "history.sqlite3")
        self.store = SQLiteRows(self.path)
        self.widget = TerminalWidget(self.store, "session")

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()
        self.store.close()
        self.directory.cleanup()

    def focus_terminal(self):
        self.widget.show()
        self.widget.activateWindow()
        self.widget.setFocus()
        self.app.processEvents()
        self.assertTrue(self.widget.accepts_input())

    def test_thousands_of_rows_survive_and_render_only_a_page(self):
        self.widget.screen.resize(lines=4, columns=24)
        for number in range(12_000):
            self.widget.feed(f"row {number:05d}\r\n")
        self.assertEqual(self.widget.history_count, 11_997)
        self.assertEqual(line_text(self.store.read_lines("session", 0, 1)[0]), "row 00000")
        self.assertEqual(line_text(self.store.read_lines("session", 11_996, 1)[0]), "row 11996")
        self.assertLessEqual(len(self.widget.screen.buffer), 4)
        self.widget.resize(500, 250)
        self.widget.show()
        self.app.processEvents()
        self.store.read_sizes.clear()
        self.widget.scroll_to_line(10)
        self.widget.grab()
        self.assertTrue(self.store.read_sizes)
        self.assertLessEqual(max(self.store.read_sizes), self.widget._visible_rows() + 1)

    def test_history_can_be_reopened_without_replaying_output(self):
        self.widget.screen.resize(lines=2, columns=20)
        self.widget.feed("saved first\r\nsaved second\r\nlast")
        self.store.db.commit()
        other = SQLiteRows(self.path)
        try:
            reopened = TerminalWidget(other, "session")
            self.assertEqual(reopened.history_count, 1)
            self.assertEqual(line_text(reopened._rows(0, 1)[0]), "saved first")
            reopened.close()
            reopened.deleteLater()
        finally:
            other.close()

    def test_escape_sequences_colours_cursor_and_replies(self):
        replies = []
        self.widget.input_ready.connect(replies.append)
        self.widget.feed("\x1b[31;1mred\x1b[0m\r\n\x1b[2;5H!\x1b[6n")
        self.assertEqual(self.widget.screen.buffer[0][0].fg, "red")
        self.assertTrue(self.widget.screen.buffer[0][0].bold)
        self.assertEqual(self.widget.screen.buffer[1][4].data, "!")
        self.assertEqual(replies[-1], "\x1b[2;6R")

    def test_alternate_screen_does_not_pollute_history_and_restores_cursor(self):
        self.widget.screen.resize(lines=3, columns=20)
        self.widget.feed("shell> ")
        before = self.widget.screen.display[:]
        self.widget.feed("\x1b[?1049h")
        self.assertTrue(self.widget.screen.alternate)
        self.widget.feed("".join(f"redraw {n}\r\n" for n in range(100)))
        self.assertEqual(self.widget.history_count, 0)
        self.widget.feed("\x1b[?1049l")
        self.assertEqual(self.widget.screen.display, before)
        self.assertEqual(self.widget.screen.cursor.x, 7)
        self.assertFalse(self.widget.screen.alternate)

    def test_partial_scrolling_region_is_not_normal_history(self):
        self.widget.screen.resize(lines=5, columns=20)
        self.widget.feed("\x1b[2;4r\x1b[4;1H" + "inner\r\n" * 10)
        self.assertEqual(self.widget.history_count, 0)
        self.widget.feed("\x1b[r\x1b[5;1Hbottom\r\n")
        self.assertEqual(self.widget.history_count, 1)

    def test_clear_preserves_normal_screen_and_scroll_up_is_supported(self):
        self.widget.screen.resize(lines=3, columns=20)
        self.widget.feed("one\r\ntwo\x1b[2J\x1b[H")
        self.assertEqual(self.widget.history_count, 2)
        self.assertEqual([line_text(r) for r in self.store.read_lines("session", 0, 2)], ["one", "two"])
        self.widget.feed("three\x1b[S")
        self.assertEqual(line_text(self.store.read_lines("session", 2, 1)[0]), "three")

    def test_copy_selection_can_cross_disk_and_live_screen(self):
        self.widget.screen.resize(lines=2, columns=20)
        self.widget.feed("alpha\r\nbeta\r\ngamma")
        self.widget._selection_start = (0, 2)
        self.widget._selection_end = (2, 3)
        self.assertEqual(self.widget.selected_text(), "pha\nbeta\ngam")
        self.widget.copy_selection()
        self.assertEqual(self.app.clipboard().text(), "pha\nbeta\ngam")

    def finish_find(self):
        for _ in range(1000):
            if not self.widget._find_timer.isActive():
                return
            self.app.processEvents()
        self.fail("Terminal search did not finish")

    def test_select_all_includes_disk_history_and_live_output(self):
        self.widget.screen.resize(lines=2, columns=20)
        for number in range(600):
            self.widget.feed(f"row {number}\r\n")
        self.widget.feed("last 界")
        self.store.read_sizes.clear()
        self.widget.select_all()
        self.assertEqual(self.store.read_sizes, [])
        expected = "\n".join([f"row {number}" for number in range(600)] + ["last 界"])
        self.assertEqual(self.widget.selected_text(), expected)
        self.assertLessEqual(max(self.store.read_sizes), 256)
        self.widget.copy_selection()
        self.assertEqual(self.app.clipboard().text(), expected)

    def test_select_all_and_find_shortcuts_do_not_send_remote_input(self):
        self.focus_terminal()
        emitted, requests = [], []
        self.widget.set_connected(True)
        self.widget.input_ready.connect(emitted.append)
        self.widget.find_requested.connect(lambda: requests.append(True))
        self.widget.feed("select this")
        for platform in ("darwin", "win32"):
            with patch("pint_terminal.terminal.sys.platform", platform):
                for key in (Qt.Key.Key_A, Qt.Key.Key_F):
                    self.widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.ControlModifier))
        self.assertEqual(emitted, [])
        self.assertEqual(requests, [True, True])
        self.assertEqual(self.widget.selected_text(), "select this")
        with patch("pint_terminal.terminal.sys.platform", "darwin"):
            for key in (Qt.Key.Key_A, Qt.Key.Key_F):
                self.widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.MetaModifier))
        self.assertEqual(emitted, ["\x01", "\x06"])

    def test_find_searches_older_history_in_bounded_batches_and_wraps(self):
        self.widget.screen.resize(lines=2, columns=30)
        for number in range(650):
            self.widget.feed(f"row {number} {'needle' if number == 4 else 'other'}\r\n")
        self.widget.feed("live NEEDLE")
        self.store.read_sizes.clear()
        statuses = []
        self.widget.find_status.connect(statuses.append)
        self.widget.find_text("needle")
        self.finish_find()
        self.assertEqual(self.widget._selection_start, (4, 6))
        self.assertEqual(self.widget.selected_text(), "needle")
        self.widget.find_text("needle")
        self.finish_find()
        self.assertEqual(self.widget._selection_start, (650, 5))
        self.assertEqual(self.widget.selected_text(), "NEEDLE")
        self.widget.find_text("needle")
        self.finish_find()
        self.assertEqual(self.widget._selection_start, (4, 6))
        self.assertEqual(statuses[-1], "Match (wrapped)")
        self.widget.find_text("needle", backwards=True)
        self.finish_find()
        self.assertEqual(self.widget._selection_start, (650, 5))
        self.assertEqual(statuses[-1], "Match (wrapped)")
        self.assertLessEqual(max(self.store.read_sizes), 256)

    def test_find_maps_unicode_matches_to_terminal_columns(self):
        self.widget.feed("界 café 界")
        self.widget.find_text("CAFÉ")
        self.finish_find()
        self.assertEqual(self.widget._selection(), ((0, 3), (0, 7)))
        self.assertEqual(self.widget.selected_text(), "café")
        self.widget.find_text("界")
        self.finish_find()
        self.assertEqual(self.widget._selection(), ((0, 0), (0, 2)))
        self.widget.find_text("界")
        self.finish_find()
        self.assertEqual(self.widget._selection(), ((0, 8), (0, 10)))
        self.assertEqual(self.widget.selected_text(), "界")

    def test_find_previous_and_next_with_multiple_matches_on_one_row(self):
        self.widget.feed("one one ONE")
        self.widget.find_text("one", backwards=True)
        self.finish_find()
        self.assertEqual(self.widget._selection_start, (0, 8))
        self.widget.find_text("one", backwards=True)
        self.finish_find()
        self.assertEqual(self.widget._selection_start, (0, 4))
        self.widget.find_text("one")
        self.finish_find()
        self.assertEqual(self.widget._selection_start, (0, 8))
        self.widget.find_text("one")
        self.finish_find()
        self.assertEqual(self.widget._selection_start, (0, 0))

    def test_find_treats_regex_syntax_literally_and_reports_no_matches(self):
        statuses = []
        self.widget.find_status.connect(statuses.append)
        self.widget.feed("[x].* literal")
        self.widget.find_text("[x].*")
        self.finish_find()
        self.assertEqual(self.widget.selected_text(), "[x].*")
        self.widget.find_text("absent")
        self.finish_find()
        self.assertEqual(statuses[-1], "No matches")
        self.assertIsNone(self.widget._find_match)
        self.widget.find_text("")
        self.assertEqual(statuses[-1], "")
        self.assertFalse(self.widget._find_timer.isActive())

    def test_alternate_screen_find_and_select_all_exclude_normal_history(self):
        self.widget.screen.resize(lines=2, columns=30)
        self.widget.feed("normal history\r\nnormal live\r\n")
        self.widget.find_text("normal")
        self.widget.feed("\x1b[?1049halternate")
        self.assertFalse(self.widget._find_timer.isActive())
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "alternate")
        self.widget.find_text("normal")
        self.finish_find()
        self.assertIsNone(self.widget._find_match)
        self.widget.find_text("alternate")
        self.finish_find()
        self.assertEqual(self.widget.selected_text(), "alternate")
        self.widget.feed("\x1b[?1049l")
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "normal history\nnormal live")

    def test_cancelled_find_does_not_replace_selection(self):
        self.widget.feed("first second")
        self.widget._selection_start, self.widget._selection_end = (0, 0), (0, 5)
        self.widget.find_text("second")
        self.widget.cancel_find()
        self.app.processEvents()
        self.assertEqual(self.widget.selected_text(), "first")
        self.widget.find_text("second")
        self.widget.find_text("first")
        self.finish_find()
        self.assertEqual(self.widget.selected_text(), "first")

    def test_input_and_bracketed_paste_only_when_connected(self):
        self.focus_terminal()
        emitted = []
        self.widget.input_ready.connect(emitted.append)
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a")
        self.widget.keyPressEvent(event)
        self.assertEqual(emitted, [])
        self.widget.set_connected(True)
        self.widget.keyPressEvent(event)
        self.assertEqual(emitted[-1], "a")
        self.widget.feed("\x1b[?2004h")
        self.app.clipboard().setText("first\nsecond")
        self.widget.paste()
        self.assertEqual(emitted[-1], "\x1b[200~first\nsecond\x1b[201~")

    def test_key_mappings(self):
        def key(code, modifiers=Qt.KeyboardModifier.NoModifier, text="", app=False):
            return key_sequence(QKeyEvent(QEvent.Type.KeyPress, code, modifiers, text), app)
        control = Qt.KeyboardModifier.MetaModifier if sys.platform == "darwin" else Qt.KeyboardModifier.ControlModifier
        self.assertEqual(key(Qt.Key.Key_C, control), "\x03")
        self.assertEqual(key(Qt.Key.Key_Up), "\x1b[A")
        self.assertEqual(key(Qt.Key.Key_Up, app=True), "\x1bOA")
        self.assertEqual(key(Qt.Key.Key_Right, control), "\x1b[1;5C")
        self.assertEqual(key(Qt.Key.Key_F5), "\x1b[15~")
        self.assertEqual(key(Qt.Key.Key_Backtab), "\x1b[Z")
        self.assertEqual(key(Qt.Key.Key_Return), "\r")
        self.assertEqual(key(Qt.Key.Key_Backspace), "\x7f")

    def test_windows_altgr_printable_keys_reach_the_session_unchanged(self):
        self.focus_terminal()
        emitted = []
        self.widget.input_ready.connect(emitted.append)
        self.widget.set_connected(True)
        altgr = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        cases = [
            (Qt.Key.Key_Q, altgr, "@"),
            (Qt.Key.Key_At, altgr, "@"),
            (Qt.Key.Key_BracketLeft, altgr, "["),
            (Qt.Key.Key_BracketRight, altgr, "]"),
            (Qt.Key.Key_Backslash, altgr, "\\"),
            (Qt.Key.Key_C, altgr | Qt.KeyboardModifier.ShiftModifier, "Ć"),
            (Qt.Key.Key_BracketLeft, Qt.KeyboardModifier.GroupSwitchModifier | Qt.KeyboardModifier.AltModifier, "["),
        ]
        with patch("pint_terminal.terminal.sys.platform", "win32"):
            for key, modifiers, text in cases:
                with self.subTest(key=key, text=text):
                    event = QKeyEvent(QEvent.Type.KeyPress, key, modifiers, text)
                    QApplication.sendEvent(self.widget, event)
                    self.assertEqual(emitted[-1], text)
        self.assertEqual(emitted, [text for _, _, text in cases])

    def test_windows_control_and_alt_shortcuts_are_preserved(self):
        with patch("pint_terminal.terminal.sys.platform", "win32"):
            control = Qt.KeyboardModifier.ControlModifier
            alt = Qt.KeyboardModifier.AltModifier
            self.assertEqual(key_sequence(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C, control, "\x03")), "\x03")
            self.assertEqual(key_sequence(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C, control | alt, "\x03")), "\x03")
            self.assertEqual(key_sequence(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, control | alt)), "\x1b[1;7D")
            self.assertEqual(key_sequence(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_X, alt, "x")), "\x1bx")

    def test_macos_control_and_option_are_not_treated_as_altgr(self):
        with patch("pint_terminal.terminal.sys.platform", "darwin"):
            control = Qt.KeyboardModifier.MetaModifier
            option = Qt.KeyboardModifier.AltModifier
            self.assertEqual(key_sequence(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C, control, "\x03")), "\x03")
            self.assertEqual(key_sequence(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Q, control | option, "@")), "\x11")
            for key, text in ((Qt.Key.Key_NumberSign, "#"), (Qt.Key.Key_2, "€"), (Qt.Key.Key_E, "é")):
                self.assertEqual(key_sequence(QKeyEvent(QEvent.Type.KeyPress, key, option, text)), text)
            self.assertEqual(key_sequence(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, option)), "\x1b[1;3D")
            self.assertEqual(key_sequence(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backspace, option)), "\x1b\x7f")

    def test_row_navigation_is_not_capped_by_qt_integer_range(self):
        self.widget._history_count = 3_000_000_000
        self.widget._update_range()
        self.widget.scroll_to_line(2_900_000_005)
        self.assertEqual(self.widget._top_line, 2_900_000_005)
        self.assertEqual(self.widget.verticalScrollBar().maximum(), 2_147_483_647)

    def test_default_trailing_blanks_are_not_stored(self):
        self.widget.screen.resize(lines=2, columns=80)
        self.widget.feed("short\r\nnext\r\n")
        self.assertEqual(len(self.store.read_lines("session", 0, 1)[0]), 5)

    def test_history_failure_is_exposed(self):
        errors = []
        self.widget.failed.connect(errors.append)
        self.widget.screen.resize(lines=2, columns=20)
        self.store.append_line = lambda *_: (_ for _ in ()).throw(OSError("disk full"))
        self.widget.feed("one\r\ntwo\r\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("disk full", errors[0])
        self.assertEqual(self.widget.history_count, 0)

    def test_resize_keeps_prompt_and_moves_cursor_with_scrolled_rows(self):
        self.widget.screen.resize(lines=5, columns=20)
        self.widget.feed("one\r\ntwo\r\nthree")
        self.widget.screen.resize(lines=3)
        self.assertEqual([r.rstrip() for r in self.widget.screen.display], ["one", "two", "three"])
        self.assertEqual(self.widget.screen.cursor.y, 2)
        self.assertEqual(self.widget.history_count, 0)
        with self.widget._changing_screen():
            self.widget.screen.resize(lines=2)
        self.assertEqual([r.rstrip() for r in self.widget.screen.display], ["two", "three"])
        self.assertEqual(self.widget.screen.cursor.y, 1)
        self.assertEqual(line_text(self.store.read_lines("session", 0, 1)[0]), "one")

    def test_view_resize_keeps_pending_find_cursor_and_complete_rows(self):
        terminal = self.widget
        terminal.resize(900, 300)
        self.focus_terminal()
        text = "A" * 40 + "界 last"
        terminal.feed(text)
        cursor = terminal.screen.cursor.x
        terminal.find_text("last")
        terminal.resize(260, 230)
        self.assertLess(terminal.screen.columns, 40)
        self.finish_find()
        self.assertEqual(terminal.selected_text(), "last")
        terminal.resize(900, 300)
        self.assertEqual(terminal.screen.cursor.x, cursor)
        self.assertEqual(terminal.selected_text(), "last")
        self.assertEqual(self.screen_text(), text)
        terminal.resize(260, 200)
        terminal.feed(" part two\r\n" + "next\r\n" * 24)
        self.assertEqual(terminal.selected_text(), "last")
        terminal.select_all()
        self.assertEqual(terminal.selected_text().splitlines(), [text + " part two"] + ["next"] * 24)

    def test_hidden_columns_stay_out_of_the_right_margin(self):
        terminal = self.widget
        terminal.resize(900, 300)
        self.focus_terminal()
        columns, cell = 30, terminal._cell_width
        # Narrowing hides the second half of the wide character and all of the word.
        text = "A" * (columns - 1) + "界 hidden"
        terminal.feed(f"\x1b[41m{text}\x1b[0m\r\n" * 40)
        frame = terminal.width() - terminal.viewport().width()
        edge = terminal._padding + columns * cell
        for spare in (0, cell // 2, cell - 1):
            terminal.resize(frame + edge + terminal._padding + spare, 300)
            self.assertEqual(terminal.screen.columns, columns)
            for place, line in (("history", 0), ("live", terminal.history_count)):
                terminal.scroll_to_line(line)
                image = QImage(terminal.viewport().size(), QImage.Format_RGB32)
                terminal.viewport().render(image)
                with self.subTest(place=place, spare=spare):
                    margin = {image.pixel(x, y) for x in range(edge, image.width()) for y in range(image.height())}
                    self.assertEqual(margin, {image.pixel(0, 0)})
                    self.assertNotEqual(image.pixel(edge - 1, terminal._padding + 1), image.pixel(0, 0))
        terminal.resize(900, 300)
        terminal.select_all()
        self.assertEqual(terminal.selected_text().splitlines(), [text] * 40)

    def test_output_from_before_a_width_change_keeps_its_scroll_region(self):
        terminal = self.widget
        terminal.resize(900, 300)
        self.focus_terminal()
        columns, lines = terminal.screen.columns, terminal.screen.lines
        # A full-screen program scrolls the rows above its status line.
        terminal.feed(f"\x1b[{lines};1Hstatus\x1b[1;{lines - 1}r\x1b[{lines - 1};1H")
        terminal.resize(600, 300)
        self.assertLess(terminal.screen.columns, columns)
        for number in range(3):
            terminal.feed(f"\r\nline {number}", columns=columns)
        self.assertEqual([row.rstrip() for row in terminal.screen.display[-4:]],
                         ["line 0", "line 1", "line 2", "status"])
        # The rows it covers have moved, so a change of height still clears it.
        terminal.resize(600, 300 - 2 * terminal._cell_height)
        self.assertIsNone(terminal.screen.margins)
        terminal.feed("\x1b[2;4r")
        self.assertIsNotNone(terminal.screen.margins)
        terminal.feed("\x1b[?3h")  # A request for 132 columns starts again with the whole screen.
        self.assertIsNone(terminal.screen.margins)

    def test_style_changes_while_narrow_preserve_the_unclipped_cursor(self):
        terminal = self.widget
        terminal.resize(1000, 300)
        self.focus_terminal()
        text = "A" * (terminal.screen.columns - 10) + "suffix"
        terminal.feed(text)
        terminal.resize(300, 300)
        self.assertLess(terminal.screen.columns, len(text))
        terminal.feed("\x1b[0m\x1b[3")
        terminal.feed("1m")
        terminal.resize(1000, 300)
        terminal.feed("!")
        self.assertEqual(self.screen_text(), text + "!")

    def test_alternate_resize_moves_selection_and_find_or_clears_lost_matches(self):
        terminal = self.widget
        terminal.resize(800, 400)
        self.focus_terminal()
        results = []
        terminal.find_status.connect(results.append)
        terminal.feed("\x1b[?1049h" + "\r\n".join(f"row{i:03}" for i in range(terminal.screen.lines)))
        terminal.find_text("row003")
        self.finish_find()
        terminal.resize(800, 400 - terminal._cell_height)
        self.assertEqual(terminal.selected_text(), "row003")
        self.assertEqual(terminal._find_match[0], (2, 0))
        terminal.find_text("row005")
        terminal.resize(800, 400 - 2 * terminal._cell_height)
        self.finish_find()
        self.assertEqual(terminal.selected_text(), "row005")
        terminal.resize(800, 400 - 6 * terminal._cell_height)
        self.assertIsNone(terminal._find_match)
        self.assertEqual(terminal.selected_text(), "")
        self.assertEqual(results[-1], "")
        self.assertEqual(terminal.history_count, 0)

    def test_edit_at_smaller_width_cannot_bring_back_hidden_output(self):
        terminal = self.widget
        terminal.resize(900, 300)
        self.focus_terminal()
        text = "A" * 40 + "old text"
        terminal.feed(text + "\r\n" + text)
        terminal.resize(260, 200)
        terminal.feed("\r\x1b[2Knew text")
        terminal.resize(900, 300)
        self.assertEqual(self.screen_text(), text + "\nnew text")

    def test_view_uses_current_cell_metrics_after_font_and_scale_change(self):
        terminal = self.widget
        self.focus_terminal()
        terminal.feed("remember")
        terminal.select_all()
        sizes = []
        terminal.resized.connect(lambda columns, rows: sizes.append((columns, rows)))
        previous = terminal.screen.columns
        font = terminal.font()
        font.setPointSize(19)
        terminal.setFont(font)
        self.app.sendEvent(terminal, QEvent(QEvent.Type.DevicePixelRatioChange))
        self.app.processEvents()
        self.assertLess(terminal.screen.columns, previous)
        self.assertEqual(sizes[-1], (terminal.screen.columns, terminal.screen.lines))
        self.assertEqual(terminal.selected_text(), "remember")

    def test_resize_during_alternate_screen_preserves_original_normal_rows(self):
        self.widget.screen.resize(lines=5, columns=20)
        self.widget.feed("one\r\ntwo\r\nthree\r\nfour\r\nfive")
        self.widget.feed("\x1b[?1049hredraw")
        self.widget.screen.resize(lines=3)
        self.widget.feed("\x1b[?1049l")
        self.assertEqual([r.rstrip() for r in self.widget.screen.display], ["three", "four", "five"])
        self.assertEqual([line_text(r) for r in self.store.read_lines("session", 0, 2)], ["one", "two"])
        self.assertEqual(self.widget.screen.cursor.y, 2)

    def test_oversized_split_control_strings_are_bounded_and_not_executed(self):
        replies = []
        self.widget.input_ready.connect(replies.append)
        stream = self.widget.stream
        stream.feed("\x1b")
        stream.feed("]0;" + "x" * 65536)
        self.assertLessEqual(len(stream._control_buffer), 8192)
        stream.feed("x" * 65536 + "\x1b[6n\x1b")
        self.assertLessEqual(len(stream._control_buffer), 8192)
        stream.feed("\\safe")
        self.assertEqual(replies, [])
        self.assertTrue(self.widget.screen.display[0].startswith("safe"))
        stream.feed("\x1b[" + "9" * 5000)
        self.assertLessEqual(len(stream._control_buffer), 1024)
        stream.feed("m text")
        self.assertTrue(self.widget.screen.display[0].startswith("safe text"))
        # Ordinary OSC/ST, SGR and status requests still work across every split.
        for char in "\x1b]0;title\x1b\\\x1b[31mR\x1b[6n":
            stream.feed(char)
        self.assertEqual(self.widget.screen.title, "title")
        self.assertEqual(self.widget.screen.buffer[0][9].fg, "red")
        self.assertEqual(replies, ["\x1b[1;11R"])

    def test_unsupported_sequences_neither_fail_nor_change_the_screen(self):
        errors, replies = [], []
        self.widget.failed.connect(errors.append)
        self.widget.input_ready.connect(replies.append)
        # Includes the queries Vim 9.1 sends on opening and closing a file.
        for sequence in ("\x1b[?4m", "\x1b[>4;2m", "\x1b[>4;m", "\x1b[>c", "\x1b[=c", "\x1b[?6n", "\x1b[?1r",
                         "\x1b[1;1;1;1;1T", "\x1b[9K", "\x1b[9J", "\x1b[2 q", "\x1b[?2026$p",
                         "\x1b[38:2::1:2:3m", "\x9b?4m", "\x1b]\x07", "\x1b]10;?\x07",
                         "\x1b]R\x1b[1;2;3X\x07", "\x9dP1234567\x1b[6n\x1b\\",
                         "\x1b F", "\x1b*0\x1b+B", "\x1b(\x1b]0;a\x1b[?6Cb\x07", "\x1b\x1b[m"):
            with self.subTest(sequence=sequence):
                self.widget.feed("\x1bcA" + sequence + "B")
                self.assertEqual(errors, [])
                self.assertEqual(self.widget.screen.display[0].rstrip(), "AB")
                self.assertEqual(self.widget.screen.buffer[0][1], self.widget.screen.buffer[0][0]._replace(data="B"))
        self.assertEqual(replies, [])

    def test_supported_sequences_keep_working_with_extra_parameters_and_controls(self):
        self.widget.feed("abcdef\x1b[1;1;9HX\x1b[2;7CY")
        self.assertEqual(self.widget.screen.display[0].rstrip(), "XbcYef")
        # A carriage return inside a sequence is executed before the sequence.
        self.widget.feed("\x1b[1\rCZ")
        self.assertEqual(self.widget.screen.display[0].rstrip(), "XZcYef")

    def test_random_control_sequences_never_stop_the_terminal(self):
        errors = []
        self.widget.failed.connect(errors.append)
        source = random.Random(7)
        for _ in range(4000):
            params = ";".join(source.choice(["", "0", "1", "2", "5", "40", "99999"]) for _ in range(source.randrange(5)))
            sequence = "\x1b[" + source.choice(["", "", "?", ">", "="]) + params + chr(source.randrange(0x40, 0x7F))
            self.widget.feed("x界\r\n" + sequence)
            self.assertEqual(errors, [], repr(sequence))

    def test_pasted_text_cannot_end_a_bracketed_paste(self):
        self.focus_terminal()
        emitted = []
        self.widget.input_ready.connect(emitted.append)
        self.widget.set_connected(True)
        self.widget.feed("\x1b[?2004h")
        # Removing only the end marker would let this text form another one.
        self.app.clipboard().setText("safe\x1b[20\x1b[201~1~\nreload\n")
        self.widget.paste()
        self.assertEqual(emitted[-1].count("\x1b"), 2)
        self.assertTrue(emitted[-1].startswith("\x1b[200~safe"))
        self.assertTrue(emitted[-1].endswith("reload\n\x1b[201~"))
        # Ctrl+C would cancel the paste, so the shell would run what follows it.
        self.app.clipboard().setText("echo hello\x03touch\tM2\x15\x7f\x9b\x00\nend")
        self.widget.paste()
        self.assertEqual(emitted[-1], "\x1b[200~echo hellotouch\tM2\nend\x1b[201~")

    def test_several_lines_are_pasted_only_with_approval(self):
        self.focus_terminal()
        emitted, asked, answers = [], [], []
        self.widget.input_ready.connect(emitted.append)
        self.widget.confirm_paste = lambda text: asked.append(text) or answers.pop(0)
        self.widget.set_connected(True)
        # A shell that accepts pasted text as one block does not run it line by line.
        for text in ("show version", "show version\n", "\n  show version\r\n\n"):
            self.app.clipboard().setText(text)
            self.widget.paste()
        self.assertEqual((asked, len(emitted)), ([], 3))
        self.app.clipboard().setText("show version\r\nreload\x1b[201~\x03\n")
        answers[:] = [False, True]
        self.widget.paste()
        self.assertEqual((asked, len(emitted)), (["show version\nreload[201~\n"], 3))
        self.widget.paste()
        self.assertEqual(emitted[3:], ["show version\rreload[201~\r"])
        self.widget.feed("\x1b[?2004h")
        self.widget.paste()
        self.assertEqual((len(asked), emitted[4:]), (2, ["\x1b[200~show version\nreload[201~\n\x1b[201~"]))

    def test_approved_paste_cannot_reach_a_later_connection(self):
        self.focus_terminal()
        emitted = []
        self.widget.input_ready.connect(emitted.append)
        self.widget.set_connected(True)
        self.app.clipboard().setText("configure terminal\nno shutdown")

        def reconnected(_text):
            self.widget.set_connected(False)
            self.widget.set_connected(True)
            return True
        self.widget.confirm_paste = reconnected
        self.widget.paste()
        self.assertEqual(emitted, [])

    def test_all_kinds_of_typing_return_to_the_live_output(self):
        emitted = []
        self.widget.input_ready.connect(emitted.append)
        self.widget.resize(500, 250)
        self.focus_terminal()
        self.widget.feed("row\r\n" * 400)
        self.widget.set_connected(True)
        self.app.clipboard().setText("paste")
        key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_K, Qt.KeyboardModifier.NoModifier, "k")
        composed = QInputMethodEvent()
        composed.setCommitString("é")
        for enter in (lambda: self.widget.keyPressEvent(key), lambda: self.widget.inputMethodEvent(composed), self.widget.paste):
            self.widget.scroll_to_line(10)
            enter()
            self.assertEqual(self.widget._top_line, self.widget._logical_maximum)
        self.assertEqual(emitted, ["k", "é", "paste"])

    def test_small_wheel_steps_scroll_equally_in_both_directions(self):
        self.widget.resize(500, 250)
        self.widget.feed("row\r\n" * 400)
        def scroll(delta, count):
            self.widget.scroll_to_line(200)
            for _ in range(count):
                self.widget.wheelEvent(QWheelEvent(
                    QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, delta), Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.ScrollUpdate, False))
            return self.widget._top_line - 200
        for delta, count, rows in ((120, 1, 3), (8, 15, 3), (30, 8, 6)):
            with self.subTest(delta=delta):
                self.assertEqual(scroll(delta, count), -rows)
                self.assertEqual(scroll(-delta, count), rows)

    def screen_text(self):
        """Every line in scrollback and on screen, without trailing blanks."""
        rows = self.widget._rows(0, self.widget._total_rows())
        return "\n".join(line_text(row) for row in rows).rstrip()

    def test_characters_without_width_do_not_hide_the_rest_of_a_line(self):
        self.widget.screen.resize(lines=4, columns=60)
        self.widget.feed("⚠️  WARNING: disk /dev/sda1 is 98% full\r\n")
        self.widget.feed("one\x01 two\x7f three\u200b four\x84 five\r\n")
        self.widget.feed("e\u0301te\u0301 界\u0301! " + "z" + "\u0301" * 200 + " end")
        rows = [line_text(row) for row in self.widget._rows(0, 3)]
        self.assertEqual(rows[0], "⚠️  WARNING: disk /dev/sda1 is 98% full")
        self.assertEqual(rows[1], "one two three four five")
        self.assertTrue(rows[2].startswith("été 界\u0301! ź") and rows[2].endswith(" end"))
        self.assertLessEqual(max(len(cell["data"]) for cell in self.widget._rows(2, 1)[0]), 16)
        # macOS sends Korean file names one part of a syllable at a time.
        self.widget.feed("\r\n" + unicodedata.normalize("NFD", "한글.txt"))
        self.assertEqual(line_text(self.widget._rows(3, 1)[0]), "한글.txt")
        self.widget.find_text("disk")
        self.finish_find()
        self.assertEqual(self.widget.selected_text(), "disk")

    def test_text_pushed_off_the_end_of_a_row_is_not_kept(self):
        self.widget.screen.resize(lines=2, columns=10)
        self.widget.feed("0123456789\x1b[1;1H\x1b[@A\x1b[2;1H\r\n\r\n")
        self.assertEqual(line_text(self.widget._rows(0, 1)[0]), "A012345678")
        self.widget.feed("0123456789\r\x1b[@A\x1b[P")
        self.assertEqual(line_text(self.widget.screen.cells(self.widget.screen.cursor.y)), "A12345678")

    def test_wide_character_that_does_not_fit_moves_to_the_next_row(self):
        self.widget.screen.resize(lines=3, columns=5)
        self.widget.feed("abcd界e")
        self.assertEqual([line_text(row) for row in self.widget._rows(0, 2)], ["abcd", "界e"])
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "abcd界e")
        self.widget.feed("\x1b[?7l\x1b[3;1Habcdefgh")
        self.assertEqual(line_text(self.widget._rows(2, 1)[0]), "abcdh")

    def test_editing_either_half_of_a_wide_character_keeps_columns_aligned(self):
        self.widget.screen.resize(lines=2, columns=8)
        self.widget.feed("界x\rA\r\n界x\r\x1b[CZ\r\n界x\r\x1b[X\r\n界x\r\x1b[C\x1b[K")
        # Read both the live screen and the rows already saved to scrollback.
        self.assertEqual([line_text(row) for row in self.widget._rows(0, 4)], ["A x", " Zx", "  x", ""])
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "A x\n Zx\n  x")

    def test_shifting_or_clipping_a_wide_character_clears_the_cut_edge(self):
        self.widget.screen.resize(lines=3, columns=5)
        self.widget.feed("界x\r\x1b[P\r\n界x\r\x1b[C\x1b[@\r\nabc界\r\x1b[@")
        self.assertEqual([line_text(row) for row in self.widget._rows(0, 3)], [" x", "   x", " abc"])
        self.widget.feed("\rabc界")
        self.widget.screen.resize(columns=4)
        self.assertEqual(line_text(self.widget.screen.cells(2)), "abc")

    def test_repeat_character(self):
        self.widget.screen.resize(lines=4, columns=30)
        self.widget.feed("Name-\x1b[19bStatus\r\n界\x1b[2b\x1b[bend\r\n")
        self.assertEqual(self.screen_text(), "Name" + "-" * 20 + "Status\n界界界界end")
        # No more than a row at a time, or a few bytes could keep the window busy for a long time.
        self.widget.feed("\x1b[2J\x1b[Hx\x1b[9999999999b")
        self.assertEqual(self.widget.screen.display[:2], ["x" * 30, "x" + " " * 29])

    def test_repeat_does_not_reuse_output_from_a_previous_connection_or_reset(self):
        self.widget.feed("first!")
        self.widget.start_session()
        self.widget.feed("\x1b[3bsecond")
        self.assertEqual(self.screen_text(), "first!\nsecond")
        self.widget.feed("\x1bc\x1b[2bnew-\x1b[2b")
        self.assertEqual(self.screen_text(), "first!\nsecond\nnew---")

    def test_tab_stops_follow_the_window_width(self):
        def tabbed(columns):
            self.widget.feed("\r\n" + "".join(f"\t{number}" for number in range(1, columns // 8)))
            return line_text(self.widget.screen.cells(self.widget.screen.cursor.y))
        expected = "".join(f"\t{number}" for number in range(1, 15)).expandtabs(8)
        self.widget.screen.resize(columns=120)
        self.assertEqual(tabbed(120), expected)
        self.widget.screen.resize(columns=60)
        self.widget.screen.resize(columns=120)
        self.assertEqual(tabbed(120), expected)
        # The window can also change while a full-screen program is open.
        self.widget.screen.resize(columns=80)
        self.widget.feed("\x1b[?1049h")
        self.widget.screen.resize(columns=120)
        self.widget.feed("\x1b[?1049l")
        self.assertEqual(tabbed(120), expected)
        self.widget.feed("\x1b[3g\x1b[1;5H\x1bH\r\tX")
        self.assertEqual(self.widget.screen.cursor.x, 5)
        self.widget.feed("\x1b[2J\x1b[H" + "x" * 120 + "\tnext")
        self.assertEqual(self.widget.screen.display[:2], ["x" * 120, "next".ljust(120)])

    def test_rows_above_a_reserved_bottom_line_reach_history(self):
        self.widget.screen.resize(lines=6, columns=30)
        # apt keeps its progress bar on the last row like this.
        self.widget.feed("\n\x1b7\x1b[0;5r\x1b8\x1b[1A")
        for number in range(100):
            self.widget.feed(f"Unpacking package {number}\r\n\x1b7\x1b[6;0fProgress: {number}%\x1b[K\x1b8")
        text = self.screen_text()
        for number in range(100):
            self.assertIn(f"Unpacking package {number}\n", text)
        self.assertEqual(text.count("Progress"), 1)

    def test_copying_a_wrapped_line_keeps_it_in_one_piece(self):
        self.widget.screen.resize(lines=4, columns=20)
        command = "rsync -av --delete   /srv/data/ backup:/srv/data/ --exclude '*.tmp'"
        self.widget.feed("$ " + command + "\r\nfull width line 20ch\r\nends with one space  next\r\n")
        expected = "$ " + command + "\nfull width line 20ch\nends with one space  next"
        self.assertGreater(self.widget.history_count, 1)  # Part of the command is in scrollback.
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), expected)
        # A selection that stops inside the wrapped line is unaffected.
        self.widget._selection_start, self.widget._selection_end = (0, 2), (1, 4)
        self.assertEqual(self.widget.selected_text(), command[:22].rstrip())

    def test_row_is_no_longer_wrapped_once_its_end_changes(self):
        cases = {
            "\x1b[1;5H\x1b[K": "abcd\nefgh",
            "\x1b[1;1H\x1b[2K": "\nefgh",
            "\x1b[1;8HX\x1b[4;1H": "abcdefgX\nefgh",
            "\x1b[1;1H\x1b[J": "",
            "\x1b[1;2H\x1b[2P": "adefgh\nefgh",
            "\x1b[1;7H\x1b[2X": "abcdef\nefgh",
            "\x1b[2;1H\x1b[JX": "abcdefgh\nX",
            "\x1b[2;3H\x1b[2KX": "abcdefgh\n  X",
            "\x1b[2;2H\x1b[1J\x1b[1;1HX": "X\n  gh",
            # These leave the end of the first row in place.
            "\x1b[2;1H\x1b[KX": "abcdefghX",
            "\x1b[1;2H\x1b[2X": "a  defghefgh",
            "\x1b[1;2H\x1b[1K": "  cdefghefgh",
            "\x1b[1;1H\x1b[@Z": "Zabcdefgefgh",
            "\x1b[2;1H\x1b[P": "abcdefghfgh",
        }
        for sequence, expected in cases.items():
            with self.subTest(sequence=sequence):
                self.widget.screen.reset()
                self.widget._history_count = 0
                self.widget._new_rows = []
                self.widget.screen.resize(lines=4, columns=8)
                self.widget.feed("abcdefghefgh" + sequence)
                self.widget.select_all()
                self.assertEqual(self.widget.selected_text(), expected)

    def test_line_in_scrollback_is_not_joined_to_a_row_that_replaced_its_end(self):
        start, end = "A" * 20, "B" * 5
        for number, (sequence, expected) in enumerate({
            "": [start + end, "1", "2", "3"],
            "\x1b[H\x1bMother": [start, "other", end, "1", "2"],
            "\x1b[H\x1b[Lother": [start, "other", end, "1", "2"],
            "\x1b[H\x1b[Mother": [start, "other", "2", "3"],
            "\x1b[H\x1b[2Kother": [start, "other", "1", "2", "3"],
            "\x1b[H\x1b[Jother": [start, "other"],
            "\x1b[H\x1b[2Jother": [start + end, "1", "2", "3", "other"],
            # A shell had just moved to a new row, for a command that filled the one above.
            "\x1b[3;1H" + "C" * 20 + " \r\x1b[K\x1b[H\x1b[2Jother": [start + end, "1", "C" * 20, "other"],
        }.items()):
            with self.subTest(sequence=sequence):
                self.widget = TerminalWidget(self.store, str(number))
                self.widget.screen.resize(lines=4, columns=20)
                self.widget.feed(start + end + "\r\n1\r\n2\r\n3" + sequence)
                self.assertGreater(self.widget.history_count, 0)
                self.widget.select_all()
                self.assertEqual(self.widget.selected_text().splitlines(), expected)

    def test_output_without_a_final_newline_is_not_joined_to_the_zsh_prompt(self):
        self.widget.screen.resize(lines=4, columns=20)
        marker = "\x1b[7m%\x1b[27m" + " " * 19 + "\r \r"
        for _ in range(4):  # Also once the screen has started to scroll.
            self.widget.feed(marker + "\r\x1b[0m\x1b[J$ printf foo\r\nfoo")
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "$ printf foo\nfoo%\n" * 3 + "$ printf foo\nfoo")

    def test_command_typed_past_the_window_edge_is_copied_in_one_piece(self):
        # Recorded one key at a time at 20 columns: fill the row, go one past it,
        # delete back over the edge, then carry on typing.
        typed = {
            "zsh": ("$ e\x08echo abcdefghijklm \r\x1b[K", "n", "\r\x1b[K",
                    "\x1b[A\x1b[19C\x1b[K\x1b[1B\r\x1b[K\x1b[A\x1b[19C", "y \r\x1b[Kz", "\rz0123456789",
                    "\x1b[A\x1b[9D", "\x1b[1B\x1b[9C"),  # To the start with Ctrl+A, and back.
            "bash": ("$ echo abcdefghijklm \r", "n", "\r\x1b[K",
                     "\x1b[A" + "\x1b[C" * 19 + "\x1b[K\r\n\r\x1b[K\x1b[A" + "\x1b[C" * 19, "y \rz", "0123456789"),
        }
        for shell, output in typed.items():
            with self.subTest(shell=shell):
                self.widget.feed("\x1bc")
                self.widget.screen.resize(lines=6, columns=20)
                self.widget.feed("".join(output))
                self.widget.select_all()
                self.assertEqual(self.widget.selected_text().splitlines()[-1], "$ echo abcdefghijklyz0123456789")

    def test_output_after_a_shortened_command_is_a_new_line(self):
        # As sent at 27 columns by ksh, which clears the rest of the command with spaces, and tcsh.
        for shell, edited in {
            "ksh": "$ echo one two three four five six seven eight nine ten eleven twelve"
                   "\x1b[A\x1b[A\r$ echo one two three four \r\n\r" + " " * 42 + "\x1b[A" + "\x08" * 15 + "new end\r\n",
            "tcsh": "$ echo one two three four f \x08ive six seven eight nine te \x08n eleven twelve"
                    "\x1b[2A\x1b[3Gecho one two three four fi\r\x1b[K\x1b[27G n\r\x1b[K\x1b[Anew end\r\r\n",
        }.items():
            with self.subTest(shell=shell):
                self.widget.feed("\x1bc")
                self.widget._history_count = 0
                self.widget._new_rows = []
                self.widget.screen.resize(lines=6, columns=27)
                self.widget.feed(edited + "one two three four fnew end\r\n$ ")
                self.widget.select_all()
                self.assertEqual(self.widget.selected_text(),
                                 "$ echo one two three four fnew end\none two three four fnew end\n$")

    def test_empty_row_below_a_zsh_command_is_not_part_of_it(self):
        # As sent at 27 columns. A space filled the first row, was deleted, and the command was run.
        self.widget.screen.resize(lines=6, columns=27)
        prompt = "$ \x1b[K\x1b[?2004h"
        self.widget.feed(prompt + "e\x08echo one two three fours  \r\x1b[K\x1b[K\x1b[A\x1b[26C\x1b[?2004l\x1b[1B\r"
                         "one two three fours\r\n")
        # Ctrl+E moved to the empty row in the same way, but the command went on there.
        self.widget.feed(prompt + "e\x08echo one two three four f \r\x1b[K\x1b[K\x1b[A\x1b[2C\x1b[1B\rn\rnew end"
                         "\x1b[?2004l\r\r\none two three four fnew end\r\n")
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "$ echo one two three fours\none two three fours\n"
                         "$ echo one two three four fnew end\none two three four fnew end")

    def test_wrapped_line_survives_a_wider_window_and_a_full_screen_program(self):
        self.widget.screen.resize(lines=4, columns=10)
        self.widget.feed("0123456789abc\x1b[?1049hvim\x1b[?1049l")
        self.widget.screen.resize(columns=30)
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "0123456789abc")
        self.widget.feed("\x1b[1;5H\x1b[2@")
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "0123  456789\nabc")
        self.widget.feed("\x1b[1;15Hlater")
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "0123  456789  later\nabc")

    def test_narrower_window_does_not_join_what_is_left_of_a_wrapped_line(self):
        self.widget.screen.resize(lines=4, columns=10)
        self.widget.feed("0123456789abc")
        self.widget.screen.resize(columns=6)
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text(), "012345\nabc")

    def test_new_connection_starts_on_a_normal_screen_and_keeps_scrollback(self):
        self.widget.screen.resize(lines=5, columns=30)
        self.widget.feed("first\x1b7\r\nswitch# vim notes")
        # vim, then a link that drops part way through a control sequence.
        self.widget.feed("\x1b[?1049h\x1b[?1h\x1b[?25l\x1b[?2004h\x1b[?6h\x1b[2;4r\x1b[4h\x1b[?7l\x1b[31;7m~\x1b[38;5;")
        self.widget.start_session()
        self.widget.feed("login: ")
        self.assertEqual(self.screen_text(), "first\nswitch# vim notes\nlogin:")
        screen = self.widget.screen
        self.assertFalse(screen.alternate or screen.cursor.hidden or screen.application_cursor or screen.bracketed_paste)
        self.assertIsNone(screen.margins)
        self.assertEqual(screen.savepoints, [])
        self.assertEqual(screen.buffer[2][0].fg, "default")
        self.widget.feed("".join(f"\r\nline {number}" for number in range(200)))
        self.assertIn("line 0\nline 1\n", self.screen_text())
        self.assertEqual(self.widget.history_count, 198)

    def test_new_connection_scrolls_a_full_screen_up_one_line(self):
        self.widget.screen.resize(lines=3, columns=20)
        self.widget.start_session()
        self.assertEqual((self.widget.history_count, self.widget.screen.cursor.y), (0, 0))
        self.widget.feed("one\r\ntwo\r\n\x1b[?5hthree")
        self.widget.start_session()
        self.widget.feed("four")
        self.assertEqual(self.screen_text(), "one\ntwo\nthree\nfour")
        self.assertFalse(any(cell["reverse"] for row in self.widget._rows(1, 3) for cell in row))
        # The shell had just moved to a new row for a command that fills this one.
        self.widget.feed("\r" + "x" * 20 + " \r\x1b[K")
        self.widget.start_session()
        self.widget.feed("five")
        self.widget.select_all()
        self.assertEqual(self.widget.selected_text().splitlines()[-2:], ["x" * 20, "five"])

    def test_same_failure_is_reported_again_for_a_later_connection(self):
        errors = []
        self.widget.failed.connect(errors.append)
        self.store.append_line = lambda *_: (_ for _ in ()).throw(OSError("disk full"))
        self.widget.screen.resize(lines=2, columns=20)
        for expected in (1, 1, 2):
            if expected == 2:
                self.widget.set_connected(True)
            self.widget.feed("one\r\ntwo\r\nthree\r\n")
            self.assertEqual(len(errors), expected)

    def test_full_reset_and_scrollback_clear_keep_the_session_text(self):
        self.widget.screen.resize(lines=3, columns=20)
        self.widget.feed("one\r\ntwo\x1b[3J\x1b[H\x1b[2J")  # What clear sends on macOS.
        self.assertEqual(self.screen_text(), "one\ntwo")
        self.widget.feed("three\x1b[?1049hfull screen\x1bcfour")
        self.assertFalse(self.widget.screen.alternate)
        self.assertEqual(self.screen_text(), "one\ntwo\nthree\nfour")

    def test_position_reply_stays_on_the_last_column_until_text_wraps(self):
        replies = []
        self.widget.input_ready.connect(replies.append)
        self.widget.screen.resize(lines=3, columns=5)
        self.widget.feed("12345\x1b[6nX\x1b[6n\r\nabc界\x1b[6n")
        self.assertEqual(replies, ["\x1b[1;5R", "\x1b[2;2R", "\x1b[3;5R"])
        self.assertEqual(self.screen_text(), "12345\nX\nabc界")

    def test_origin_mode_without_a_scrolling_region(self):
        errors, replies = [], []
        self.widget.failed.connect(errors.append)
        self.widget.input_ready.connect(replies.append)
        self.widget.screen.resize(lines=5, columns=20)
        self.widget.feed("\x1b[?6h\x1b[4dfour\x1b[6n\x1b[2;4r\x1b[2dthree\x1b[6n\x1b[5n\x1b[99dlimit")
        self.assertEqual([line_text(row) for row in self.widget._rows(0, 5)], ["", "", "three", "four limit", ""])
        self.assertEqual((replies, errors), (["\x1b[4;5R", "\x1b[2;6R", "\x1b[0n"], []))

    def test_drawing_stops_at_its_time_limit_and_returns_the_rest(self):
        lines = "".join(f"line {number}\r\n" for number in range(5000))
        rest, passes = lines, 0
        while rest:
            shorter = self.widget.feed(rest, 0)
            self.assertTrue(rest.endswith(shorter) and 0 < len(rest) - len(shorter) <= 1024)
            rest, passes = shorter, passes + 1
        self.assertGreater(passes, 40)
        self.assertEqual(self.screen_text() + "\r\n", lines.replace("\r\n", "\n")[:-1] + "\r\n")
        self.assertEqual(self.widget.feed("no limit" * 1000), "")

    def test_double_click_selects_a_word_after_a_wide_character(self):
        self.widget.feed("界界 switch-01 up")
        self.widget.scroll_to_line(0)
        event = type("Event", (), {"position": lambda _self: QPointF(8 + 7.5 * self.widget._cell_width, 12)})()
        self.widget.mouseDoubleClickEvent(event)
        self.assertEqual(self.widget.selected_text(), "switch-01")

    def test_cursor_save_is_single_slot_and_can_be_restored_repeatedly(self):
        self.widget.feed("abc" + "\x1b7" * 5000)
        self.assertEqual(len(self.widget.screen.savepoints), 1)
        self.widget.feed("more\x1b8")
        self.assertEqual(self.widget.screen.cursor.x, 3)
        self.widget.feed("different\x1b8")
        self.assertEqual(self.widget.screen.cursor.x, 3)


if __name__ == "__main__":
    unittest.main()
