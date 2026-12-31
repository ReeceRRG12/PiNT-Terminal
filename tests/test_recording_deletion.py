"""Deleting recordings for good, from the list or a search, and leaving them out of an export."""
import os
import sqlite3
import threading
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtGui
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from pint_terminal import recordings
from pint_terminal.app import MainWindow, SessionPane, selected_ids
from pint_terminal.models import Host
from pint_terminal.recordings import RecordingError, RecordStore
from pint_terminal.transport import SessionWorker
from pint_terminal.vault import Workspace

PASSPHRASE = "integration passphrase"


@pytest.fixture
def store(tmp_path):
    with RecordStore(tmp_path / "test.sqlite", bytes(range(32))) as opened:
        yield opened


def record(store, name="Core switch", chunks=3, text="interface up"):
    session = store.start_session(Host(name=name, address="192.0.2.1"))
    with store.transaction():
        for index in range(chunks):
            store.append_output(session, f"{text} {index}\r\n")
            store.append_lines(session, [([(f"{text} {index}",)], False, False)])
    store.event(session, "Connected")
    return session


def saved_text(store, session):
    return "".join(store.read_output(session, 0, 1000))


def payloads(store, session):
    """The encrypted rows of one recording, in pieces that fit within a database page."""
    rows = [row[0] for table in ("outputs", "lines", "events") for row in
            store._connection.execute(f"SELECT payload FROM {table} WHERE session_id=?", (session,))]
    rows += store._connection.execute("SELECT payload FROM sessions WHERE id=?", (session,)).fetchone()
    return [row[start:start + 32] for row in rows for start in range(0, len(row) - 31, 1000)]


def on_disk(store, pieces):
    files = [store.path, Path(f"{store.path}-wal")]
    data = b"".join(file.read_bytes() for file in files if file.exists())
    return sum(piece in data for piece in pieces)


def test_deleted_recording_leaves_nothing_in_the_file_or_its_log(store):
    gone, kept = record(store, "Old", 40), record(store, "Kept")
    store.append_output(gone, "x" * 60_000)  # Spread over many database pages.
    old, others = payloads(store, gone), payloads(store, kept)
    assert on_disk(store, old) > 0.9 * len(old) and on_disk(store, others) == len(others)
    store.delete_sessions([gone], shrink=False)
    assert on_disk(store, [*old, gone.encode()]) == 0
    assert on_disk(store, others) == len(others) and [item["id"] for item in store.list_sessions()] == [kept]
    assert saved_text(store, kept) == "interface up 0\r\ninterface up 1\r\ninterface up 2\r\n"


def test_live_session_can_save_between_steps(store, monkeypatch):
    monkeypatch.setattr(recordings, "_ROWS_PER_STEP", 50)
    large, live = record(store, chunks=40), record(store, "Live", 0)
    original, steps = store.transaction, []

    @contextmanager
    def transaction():
        if threading.current_thread() is threading.main_thread():
            saving = threading.Thread(target=store.append_output, args=(live, "still saving\r\n"), daemon=True)
            saving.start()
            saving.join(5)
            assert not saving.is_alive(), "The deletion kept other sessions waiting"
            steps.append(saving)
        with original():
            yield

    monkeypatch.setattr(store, "transaction", transaction)
    store.delete_sessions([large])
    assert len(steps) > 5 and store.output_count(live) == len(steps)
    assert [item["id"] for item in store.list_sessions()] == [live]


def test_interrupted_deletion_leaves_a_readable_start_that_can_be_deleted_later(store, monkeypatch):
    monkeypatch.setattr(recordings, "_ROWS_PER_STEP", 50)
    small, large, later = record(store, "Small", 1), record(store, "Large", 40), record(store, "Later", 1)
    original, step, steps = store.read_output(large, 0, 100), store._delete_step, []

    def fail_part_way(pending):
        steps.append(list(pending))
        step(pending)
        if len(steps) == 5:
            raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(store, "_delete_step", fail_part_way)
    with pytest.raises(RecordingError):
        store.delete_sessions([small, large, later])
    assert {item["name"]: item["status"] for item in store.list_sessions()} == {"Large": "Partly deleted", "Later": "connecting"}
    left = store.read_output(large, 0, 100)
    assert 0 < len(left) < 40 and left == original[:len(left)]
    monkeypatch.setattr(store, "_delete_step", step)
    store.delete_sessions([large])
    assert [item["name"] for item in store.list_sessions()] == ["Later"]


def test_many_small_recordings_go_in_one_step(store, monkeypatch):
    # Every step waits for the disk, which takes much longer on some computers.
    sessions, step, steps = [record(store) for _ in range(50)], store._delete_step, []
    monkeypatch.setattr(store, "_delete_step", lambda pending: steps.append(1) or step(pending))
    store.delete_sessions(sessions)
    assert not store.list_sessions() and len(steps) == 1
    assert all(not store._connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("outputs", "lines", "events"))


def test_damaged_recording_can_be_deleted(store, monkeypatch):
    monkeypatch.setattr(recordings, "_ROWS_PER_STEP", 15)
    damaged, kept = record(store, chunks=20), record(store, "Kept")
    with store.transaction():
        store._connection.execute("UPDATE sessions SET payload=? WHERE id=?", (b"x" * 40, damaged))
        store._connection.execute("UPDATE outputs SET payload=? WHERE session_id=?", (b"x" * 40, damaged))
    store.delete_sessions([damaged])
    assert [item["id"] for item in store.list_sessions()] == [kept] and not store.damaged_sessions()


class FullDisk:
    """A connection without the disk space to shrink its file."""

    def __init__(self, connection):
        self.connection = connection

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, sql, *values):
        if sql == "VACUUM":
            raise sqlite3.OperationalError("database or disk is full")
        return self.connection.execute(sql, *values)


@pytest.mark.parametrize("case", ["worthwhile", "little to gain", "session open", "disk full"])
def test_file_shrinks_when_it_is_worthwhile(store, monkeypatch, case):
    monkeypatch.setattr(recordings, "_WORTH_SHRINKING", 10**9 if case == "little to gain" else 4096)
    large, kept = record(store, chunks=300, text="x" * 500), record(store, "Kept")
    schema = store._connection.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    store._reclaim(False)
    before, connection = store.path.stat().st_size, store._connection
    if case == "disk full":
        store._connection = FullDisk(connection)
    store.delete_sessions([large], shrink=case != "session open")
    store._connection = connection
    assert (store.path.stat().st_size < before / 2) is (case == "worthwhile")
    # Earlier versions must still be able to open it.
    assert connection.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall() == schema
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    store.append_output(kept, "after\r\n")
    path, key = store.path, store._key
    store.close()
    with RecordStore(path, key) as reopened:
        assert [item["id"] for item in reopened.list_sessions()] == [kept] and saved_text(reopened, kept).endswith("after\r\n")


@pytest.fixture
def workspace(tmp_path):
    created = Workspace.create(tmp_path / "office.pint", PASSPHRASE)
    created.hosts = [Host(name="Core switch", address="192.0.2.1", password="private-password")]
    created.save()
    return created


@pytest.mark.parametrize("opened", [True, False])
def test_export_can_leave_every_recording_out(workspace, tmp_path, opened):
    with workspace.open_recordings() as store:
        record(store)
        if opened:
            bundle = workspace.export_bundle(tmp_path / "share.pintbundle", store, recordings=False)
    if not opened:
        bundle = workspace.export_bundle(tmp_path / "share.pintbundle", recordings=False)
    with zipfile.ZipFile(bundle) as archive:
        assert archive.namelist() == ["workspace.pint"]
    restored = Workspace.import_bundle(bundle, tmp_path / "restored.pint", PASSPHRASE)
    assert [host.password for host in restored.hosts] == ["private-password"]
    with restored.open_recordings() as store:
        assert not store.list_sessions()


def test_export_has_no_trace_of_deleted_recordings_or_their_space(workspace, tmp_path, monkeypatch):
    monkeypatch.setattr(recordings, "_WORTH_SHRINKING", 4096)
    with workspace.open_recordings() as store:
        large, kept = record(store, chunks=300, text="x" * 500), record(store, "Kept")
        old = payloads(store, large)
        store.delete_sessions([large], shrink=False)
        bundle = workspace.export_bundle(tmp_path / "move.pintbundle", store)
        with zipfile.ZipFile(bundle) as archive:
            copy = archive.read("sessions.sqlite")
        assert len(copy) < store.path.stat().st_size / 2 and not any(piece in copy for piece in old)
    restored = Workspace.import_bundle(bundle, tmp_path / "restored.pint", PASSPHRASE)
    with restored.open_recordings() as store:
        assert [item["id"] for item in store.list_sessions()] == [kept]


class Asked(list):
    """Every question and notice, in order."""

    answer, default = QMessageBox.Yes, None


@pytest.fixture
def asked(monkeypatch):
    messages = Asked()

    def shown(text):
        document = QtGui.QTextDocument()
        document.setHtml(text) if QtGui.Qt.mightBeRichText(text) else document.setPlainText(text)
        return document.toPlainText()

    def question(_parent, title, text, _buttons=None, default=None):
        messages.append((title, shown(text)))
        messages.default = default
        return messages.answer

    monkeypatch.setattr(QMessageBox, "question", question)
    for kind in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, kind, lambda _parent, title, text, *_: messages.append((title, shown(text))))
    return messages


@pytest.fixture
def window(workspace, asked, tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    # Recordings made within the same millisecond would have no order.
    seconds = count()
    monkeypatch.setattr(recordings, "_now", lambda: (datetime(2026, 1, 5, tzinfo=timezone.utc) + timedelta(seconds=next(seconds))).isoformat())
    main = MainWindow(workspace)
    for name, text in (("Oldest", "username admin"), ("Core & <b>edge</b>", "interface up"), ("Newest", "username guest")):
        record(main.store, name, text=text)
    main.resize(1100, 720)
    main.show()
    main.show_page(2)
    app.processEvents()
    yield main
    if not main.store._closed:
        main.close()
    main.deleteLater()
    app.sendPostedEvents(main, QEvent.DeferredDelete)
    app.processEvents()


def names(widget):
    return [widget.item(row, 0).text() for row in range(widget.rowCount())]


def click(widget, row, modifier=Qt.NoModifier):
    QTest.mouseClick(widget.viewport(), Qt.LeftButton, modifier, widget.visualItemRect(widget.item(row, 0)).center())


def search(window, text):
    window.archive_query.setText(text)
    window.search_archive()
    while window.archive_timer.isActive():
        window.advance_archive_search()


def test_deleting_asks_first_then_shows_the_next_recording(window, asked):
    assert names(window.records) == ["Newest", "Core & <b>edge</b>", "Oldest"]
    click(window.records, 1)
    asked.answer = QMessageBox.No
    window.record_delete.click()
    title, text = asked[-1]
    assert title == "Delete recordings" and "Core & <b>edge</b>, started " in text and "cannot be undone" in text
    assert asked.default == QMessageBox.No and len(names(window.records)) == 3
    assert "interface up 0" in window.record_view.toPlainText()
    asked.answer = QMessageBox.Yes
    window.record_delete.click()
    assert names(window.records) == ["Newest", "Oldest"] and window.records.currentRow() == 1
    assert "username admin 0" in window.record_view.toPlainText()
    assert window.statusBar().currentMessage() == "1 recording deleted." and QApplication.overrideCursor() is None
    window.record_delete.click()
    window.record_delete.click()
    assert not names(window.records) and not window.store.list_sessions() and not window.record_view.toPlainText()
    assert not window.record_delete.isEnabled() and not window.record_export.isEnabled()


def test_several_recordings_can_be_selected_and_deleted(window, asked):
    click(window.records, 0)
    click(window.records, 2, Qt.ShiftModifier)
    assert len(selected_ids(window.records)) == 3 and window.record_delete.text() == "Delete 3 recordings"
    click(window.records, 1, Qt.ControlModifier)
    # Which one to read or export would be a guess.
    assert window.record_view.placeholderText() == "2 recordings selected." and not window.record_view.toPlainText()
    assert not window.record_export.isEnabled() and window.record_delete.text() == "Delete 2 recordings"
    chosen = selected_ids(window.records)
    window.session_recorded(record(window.store, "Just ended"))
    window.refresh_records()
    assert selected_ids(window.records) == chosen and len(names(window.records)) == 4
    window.record_delete.click()
    assert "Delete these 2 recordings?" in asked[-1][1] and "Newest, started " in asked[-1][1] and "Oldest, started " in asked[-1][1]
    assert names(window.records) == ["Just ended", "Core & <b>edge</b>"] and window.record_delete.text() == "Delete recording"
    assert window.statusBar().currentMessage() == "2 recordings deleted." and window.record_view.toPlainText()


def test_recording_of_an_open_session_is_kept(window, asked, workspace, monkeypatch):
    monkeypatch.setattr(SessionWorker, "start", lambda _self: None)
    pane = SessionPane(window, workspace.hosts[0])
    window.sessions.append(pane)
    window.store.append_output(pane.session_id, "live output\r\n")
    window.refresh_records()
    window.select_records([pane.session_id])
    window.record_delete.click()
    assert asked == [("Session still open", "A recording cannot be deleted while its session is open. Close its tab first.")]
    delete, options = window.store.delete_sessions, []
    monkeypatch.setattr(window.store, "delete_sessions", lambda ids, **given: options.append(given) or delete(ids, **given))
    window.records.selectAll()
    window.record_delete.click()
    assert "Delete these 3 recordings?" in asked[-1][1] and "1 more selected will be kept" in asked[-1][1]
    assert options == [{"shrink": False}]  # Shrinking would hold up the open session.
    assert names(window.records) == ["Core switch"] and "live output" in window.record_view.toPlainText()
    window.store.append_output(pane.session_id, "still saving\r\n")
    assert window.store.output_count(pane.session_id) == 2


def test_search_results_can_be_deleted(window, asked):
    search(window, "username")
    assert sorted(names(window.archive_results)) == ["Newest", "Oldest"] and not window.record_delete.isEnabled()
    click(window.archive_results, 0)
    first = names(window.archive_results)[0]
    assert "username" in window.record_view.toPlainText()
    window.record_delete.click()
    assert first in asked[-1][1] and first not in names(window.archive_results)
    assert window.archive_status.text() == "1 matching recording" and not window.record_view.toPlainText()
    window.archive_results.selectAll()
    window.record_delete.click()
    assert window.archive_status.text() == "No matches" and not window.record_delete.isEnabled()
    window.reset_archive()
    assert names(window.records) == ["Core & <b>edge</b>"]


def test_selecting_several_search_results_reads_none_of_them(window):
    search(window, "username")
    click(window.archive_results, 0)
    window.archive_results.selectAll()
    assert window.record_delete.text() == "Delete 2 recordings" and not window.record_view.toPlainText()
    click(window.archive_results, 1)
    assert window.record_delete.text() == "Delete recording" and "username" in window.record_view.toPlainText()


def test_failed_deletion_says_how_many_went(window, asked, monkeypatch):
    delete = window.store.delete_sessions

    def fail_after_one(session_ids, **options):
        delete(session_ids[:1], **options)
        raise RecordingError("The recording operation failed.")

    monkeypatch.setattr(window.store, "delete_sessions", fail_after_one)
    window.records.selectAll()
    window.record_delete.click()
    assert asked[-1] == ("Cannot delete recordings", "1 of 3 recordings deleted. The recording operation failed.")
    assert len(names(window.records)) == 2 and QApplication.overrideCursor() is None
    assert window.statusBar().currentMessage() == "Not every recording was deleted."


@pytest.mark.parametrize("answer", ["Include recordings", "Leave them out", "Cancel"])
def test_export_asks_whether_to_include_recordings(window, monkeypatch, tmp_path, answer):
    target, offered = tmp_path / "share.pintbundle", []

    def choose(prompt):
        assert prompt.defaultButton().text() == "Include recordings" and prompt.escapeButton() == prompt.button(QMessageBox.Cancel)
        next(item for item in prompt.buttons() if item.text().replace("&", "") == answer).click()

    monkeypatch.setattr(QMessageBox, "exec", choose)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: offered.append(1) or (str(target), ""))
    window.export_workspace()
    if answer == "Cancel":
        assert not offered and not target.exists()
        return
    with zipfile.ZipFile(target) as archive:
        assert ("sessions.sqlite" in archive.namelist()) is (answer == "Include recordings")
    assert ("without recordings" in window.statusBar().currentMessage()) is (answer == "Leave them out")
    # With nothing recorded there is nothing to ask.
    window.store.delete_sessions([item["id"] for item in window.store.list_sessions()])
    monkeypatch.setattr(QMessageBox, "exec", lambda _prompt: pytest.fail("Asked about recordings that do not exist"))
    window.export_workspace()
    assert len(offered) == 2
