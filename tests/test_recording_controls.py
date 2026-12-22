"""Whole-recording selection/search, paging and keyboard regressions."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent, QKeySequence, QTextCursor
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from pint_terminal.models import Host
from pint_terminal.recordings import RecordStore
from pint_terminal.recording_view import RecordingView


@pytest.fixture
def view(tmp_path):
    app = QApplication.instance() or QApplication([])
    with RecordStore(tmp_path / "recording.sqlite", b"x" * 32) as store:
        session = store.start_session(Host(name="Test", address="192.0.2.1"))
        widget = RecordingView()
        widget.setReadOnly(True)
        widget.set_record(store, session, 0, 0)
        widget.match_found.connect(widget.show_match)
        yield app, widget, store, session
        widget.cancel_operation()
        widget.close()
        widget.deleteLater()
        app.processEvents()


def finish(app, widget):
    deadline = time.monotonic() + 5
    while widget._task is not None:
        assert time.monotonic() < deadline, "Recording operation did not finish"
        app.processEvents()


def test_find_reaches_unloaded_pages_wraps_and_selects_unicode(view):
    app, widget, store, session = view
    for index in range(205):
        store.append_output(session, f"row {index}\r\n" if index != 202 else "😀 café TARGET two target\r\n")
    widget.setPlainText("row 0\n")
    reads = []
    original = store.read_output
    def read(sid, offset, limit):
        reads.append((offset, limit))
        return original(sid, offset, limit)
    store.read_output = read
    widget.find_text("target")
    finish(app, widget)
    assert widget.offset == 200
    assert widget.textCursor().selectedText() == "TARGET"
    widget.find_text("target")
    finish(app, widget)
    assert widget.textCursor().selectedText() == "target"
    widget.find_text("target")
    finish(app, widget)
    assert widget.textCursor().selectedText() == "TARGET"
    widget.find_text("target", backwards=True)
    finish(app, widget)
    assert widget.textCursor().selectedText() == "target"
    assert any(offset == 200 for offset, _ in reads)
    assert all(limit <= 100 for _, limit in reads)


def test_find_uses_final_edited_text_across_page_boundary(view):
    app, widget, store, session = view
    for index in range(99):
        store.append_output(session, "line\r\n")
    store.append_output(session, "wrong\r\x1b[")
    store.append_output(session, "2K😀 caf")
    store.append_output(session, "é target\r\n")
    status = []
    widget.status.connect(status.append)
    widget.find_text("wrong")
    finish(app, widget)
    assert status[-1] == "No matches in this recording."
    widget.find_text("café target")
    finish(app, widget)
    assert widget.offset == 100
    assert widget.textCursor().selectedText() == "café target"


def test_select_all_copy_includes_every_page_without_repeated_tails(view):
    app, widget, store, session = view
    for index in range(99):
        store.append_output(session, f"row {index}\r\n")
    store.append_output(session, "old\r\x1b[2Kcaf")
    store.append_output(session, "é\r\nlast")
    widget.setPlainText("visible page only")
    widget.selectAll()
    assert widget.all_selected
    widget.copy()
    finish(app, widget)
    expected = "".join(f"row {i}\n" for i in range(99)) + "café\nlast"
    assert QApplication.clipboard().text() == expected
    assert widget.toPlainText() == "visible page only"
    cursor = widget.textCursor()
    cursor.clearSelection()
    widget.setTextCursor(cursor)
    assert not widget.all_selected


def test_cancelled_search_and_copy_do_not_update_other_session(view):
    app, widget, store, session = view
    store.append_output(session, "secret old session")
    widget.setPlainText("secret old session")
    QApplication.clipboard().setText("unchanged")
    widget.selectAll()
    widget.copy()
    new_session = store.start_session(Host(name="New", address="192.0.2.2"))
    widget.set_record(store, new_session, 0, 0)
    widget.setPlainText("new session")
    app.processEvents()
    assert QApplication.clipboard().text() == "unchanged"
    widget.find_text("secret")
    widget.cancel_operation()
    app.processEvents()
    assert widget.toPlainText() == "new session"


def test_pages_resume_from_saved_state_in_either_direction(view):
    app, widget, store, session = view
    with store.transaction():
        for index in range(1000):
            # Lines and control sequences deliberately cross page boundaries.
            store.append_output(session, f"start {index} \x1b[3" if index % 2 else f"2mtail {index}\r\n")
    expected = {}
    for offset in range(0, 1000, 100):
        fresh = RecordingView()
        fresh.set_record(store, session, 0, 1000)
        expected[offset] = fresh.render_page(offset)
        fresh.deleteLater()
    reads = []
    original = store.read_output
    def read(sid, offset, limit):
        reads.append(offset)
        return original(sid, offset, limit)
    store.read_output = read
    widget.set_record(store, session, 900, 1000)
    assert widget.render_page(900) == expected[900]
    for offset in (800, 700, 100, 200, 0):
        reads.clear()
        assert widget.render_page(offset) == expected[offset]
        assert reads == [offset]
    # A search has passed the pages before its match, so Next is immediate.
    widget.set_record(store, store.start_session(Host(name="New", address="192.0.2.2")), 0, 0)
    assert widget.render_page(0) == ""
    widget.set_record(store, session, 0, 1000)
    widget.find_text("tail 850")
    finish(app, widget)
    reads.clear()
    assert widget.render_page(900) == expected[900]
    assert reads == [800, 900]


def test_native_find_and_select_all_shortcuts(view):
    _app, widget, _store, _session = view
    requested = []
    widget.find_requested.connect(lambda: requested.append(True))
    widget.setPlainText("output")
    for standard_key in (QKeySequence.SelectAll, QKeySequence.Find):
        key = QKeySequence(standard_key)[0]
        event = QKeyEvent(QEvent.KeyPress, key.key(), key.keyboardModifiers())
        widget.keyPressEvent(event)
    assert widget.all_selected
    assert requested == [True]


def test_new_selection_and_copy_supersede_pending_recording_operations(view):
    app, widget, store, session = view
    for index in range(205):
        store.append_output(session, f"row {index}\r\n")
    widget.setPlainText("abc def")
    widget.find_text("row 204")
    widget.selectAll()
    app.processEvents()
    assert widget.all_selected
    assert widget.textCursor().selectedText() == "abc def"
    widget.copy()
    cursor = widget.textCursor()
    cursor.setPosition(0)
    cursor.setPosition(3, QTextCursor.KeepAnchor)
    widget.setTextCursor(cursor)
    widget.copy()
    app.processEvents()
    assert QApplication.clipboard().text() == "abc"
    assert widget._task is None


def test_recording_page_find_controls_and_navigation(tmp_path, monkeypatch):
    from pint_terminal.app import MainWindow
    from pint_terminal.vault import Workspace
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[2])))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    workspace = Workspace.create(tmp_path / "gui.pint", "testing password")
    window = MainWindow(workspace)
    try:
        session = window.store.start_session(Host(name="Test", address="192.0.2.1"))
        for index in range(105):
            window.store.append_output(session, f"row {index}\r\n")
        window.show_page(2)
        window.show()
        window.activateWindow()
        window.record_view.setFocus()
        app.processEvents()
        find = QKeySequence(QKeySequence.Find)[0]
        QTest.keyClick(window.record_view, find.key(), find.keyboardModifiers())
        assert window.record_find_bar.isVisible()
        window.record_find.setText("row 104")
        QTest.keyClick(window.record_find, Qt.Key_Return)
        finish(app, window.record_view)
        assert window.record_offset == 100
        assert window.record_view.textCursor().selectedText() == "row 104"
        window.read_record_page(-1)
        assert "row 0\n" in window.record_view.toPlainText()
        assert "row 104" not in window.record_view.toPlainText()
        QTest.keyClick(window.record_find, Qt.Key_Escape)
        assert window.record_find_bar.isHidden()
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
