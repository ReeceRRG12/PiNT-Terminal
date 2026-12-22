"""Offscreen checks of terminal behaviour, persistence and bounded rendering."""

import json
import os
import random
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QWheelEvent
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

    def test_resize_keeps_prompt_and_moves_cursor_with_scrolled_rows(self):
        self.widget.screen.resize(lines=5, columns=20)
        self.widget.feed("one\r\ntwo\r\nthree")
        self.widget.screen.resize(lines=3)
        self.assertEqual([r.rstrip() for r in self.widget.screen.display], ["one", "two", "three"])
        self.assertEqual(self.widget.screen.cursor.y, 2)
        self.assertEqual(self.widget.history_count, 0)
        self.widget.screen.resize(lines=2)
        self.assertEqual([r.rstrip() for r in self.widget.screen.display], ["two", "three"])
        self.assertEqual(self.widget.screen.cursor.y, 1)
        self.assertEqual(line_text(self.store.read_lines("session", 0, 1)[0]), "one")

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
                         "\x1b[38:2::1:2:3m", "\x9b?4m"):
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

    def test_cursor_save_is_single_slot_and_can_be_restored_repeatedly(self):
        self.widget.feed("abc" + "\x1b7" * 5000)
        self.assertEqual(len(self.widget.screen.savepoints), 1)
        self.widget.feed("more\x1b8")
        self.assertEqual(self.widget.screen.cursor.x, 3)
        self.widget.feed("different\x1b8")
        self.assertEqual(self.widget.screen.cursor.x, 3)


if __name__ == "__main__":
    unittest.main()
