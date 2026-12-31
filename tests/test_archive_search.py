"""Cross-session search using only the encrypted recording store."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pint_terminal.app import MainWindow, demo_workspace, selected_data


@pytest.fixture
def archive(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Path, "home", classmethod(lambda _: tmp_path))
    window = MainWindow(demo_workspace(tmp_path), demo=True)
    sessions = []
    for host in window.workspace.hosts[:3]:
        sessions.append(window.store.start_session(host))
    with window.store.transaction():
        for _ in range(99):
            window.store.append_output(sessions[0], "padding\r\n")
        window.store.append_output(sessions[0], "😀 router: TA")
        window.store.append_output(sessions[0], "RGET.*\r\nsecond target.*")
        window.store.append_output(sessions[1], "\x1b[32mtarget.*\x1b[0m online")
        window.store.append_output(sessions[2], "target.*\r\x1b[2Koverwritten")
    window.show_page(2)
    window.resize(1100, 720)
    window.show()
    app.processEvents()
    yield app, window, sessions
    if window.isVisible():
        window.close()
    window.deleteLater()
    app.processEvents()


def drain(app, window):
    for _ in range(1200):
        app.processEvents()
        if not window.archive_timer.isActive() and window.record_view._task is None:
            return
    pytest.fail("Search did not finish")


def test_archive_search_and_navigation(archive, monkeypatch):
    app, window, sessions = archive
    original = window.store.read_output
    def bounded_read(sid, offset, limit):
        assert limit <= 100
        return original(sid, offset, limit)
    monkeypatch.setattr(window.store, "read_output", bounded_read)
    window.archive_query.setText("target.*")
    window.archive_button.click()
    drain(app, window)
    assert window.archive_results.rowCount() == 2
    assert selected_data(window.records) is None
    assert not window.record_view.toPlainText()
    rows = {window.archive_results.item(i, 2).text(): i for i in range(2)}
    for preview, sid in [("target.* online", sessions[1]), ("😀 router: TARGET.*", sessions[0])]:
        row = rows[preview]
        window.archive_results.selectRow(row)
        drain(app, window)
        assert selected_data(window.records) == sid
        assert window.record_view.textCursor().selectedText().lower() == "target.*"
    assert window.record_offset == 100
    window.find_record()
    drain(app, window)
    assert window.record_view.textCursor().selectedText() == "target.*"
    window.archive_query.clear()
    assert window.records.isVisible()
    assert selected_data(window.records) == sessions[0]


def test_stop_requery_refresh_and_close(archive):
    app, window, _ = archive
    window.archive_query.setText("missing")
    window.search_archive()
    window.archive_button.click()
    assert window.archive_task is None
    window.search_archive()
    window.archive_query.setText("online")
    drain(app, window)
    assert window.records.isVisible()
    window.search_archive()
    window.refresh_records()
    assert not window.archive_timer.isActive()
    window.search_archive()
    window.close()
    assert not window.archive_timer.isActive()


def test_another_session_ending_keeps_the_open_page_and_search(archive):
    app, window, sessions = archive
    window.select_records([sessions[0]])
    window.read_record_page(1)
    page = window.record_view.toPlainText()
    assert window.record_offset == 100
    window.store.finish_session(sessions[1], "Disconnected")
    window.session_recorded(sessions[1])
    assert window.record_offset == 100
    assert window.record_view.toPlainText() == page
    assert selected_data(window.records) == sessions[0]
    assert "Disconnected" in [window.records.item(row, 3).text() for row in range(window.records.rowCount())]
    # Its own final output appears without leaving the page.
    window.store.append_output(sessions[0], " final output")
    window.session_recorded(sessions[0])
    assert window.record_offset == 100
    assert window.record_view.toPlainText().endswith("final output")

    window.archive_query.setText("target.*")
    window.search_archive()
    app.processEvents()
    # A new session changes the row order while the search is running.
    latest = window.store.start_session(window.workspace.hosts[3])
    window.session_recorded(latest)
    drain(app, window)
    assert window.archive_results.rowCount() == 2
    assert selected_data(window.records) is None
    for row in range(2):
        window.archive_results.selectRow(row)
        drain(app, window)
        assert selected_data(window.records) == selected_data(window.archive_results)
        assert window.record_view.textCursor().selectedText().lower() == "target.*"
    window.session_recorded(latest)
    assert window.archive_results.rowCount() == 2 and window.archive_results.isVisible()


def test_first_recording_is_selected_when_its_session_ends(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Path, "home", classmethod(lambda _: tmp_path))
    window = MainWindow(demo_workspace(tmp_path), demo=True)
    try:
        window.show_page(2)
        assert selected_data(window.records) is None
        session = window.store.start_session(window.workspace.hosts[0])
        window.store.append_output(session, "first output")
        window.session_recorded(session)
        assert selected_data(window.records) == session
        assert window.record_view.toPlainText() == "first output"
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
