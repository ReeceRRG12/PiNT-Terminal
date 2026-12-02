"""Upload approval and file-browser sorting regressions."""

import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from pint_terminal.app import MainWindow, selected_data
from pint_terminal.models import Host
from pint_terminal.vault import Workspace


@pytest.fixture
def transfer_window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    workspace = Workspace.create(tmp_path / "files.pint", "file transfer test passphrase")
    workspace.hosts = [Host(name="Files", address="192.0.2.10", protocol="sftp")]
    workspace.save()
    window = MainWindow(workspace)
    local = tmp_path / "upload.bin"
    local.write_bytes(b"upload data")
    window.list_local()
    for row in range(window.local_files.rowCount()):
        if window.local_files.item(row, 0).text() == local.name:
            window.local_files.setCurrentCell(row, 0)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, title, text, *_: warnings.append((title, text)))
    yield window, app, local, warnings
    wait_for(app, lambda: not window.jobs)
    window.close()
    window.deleteLater()
    app.processEvents()


def wait_for(app, condition):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        time.sleep(0.005)
    assert condition(), "File operation did not finish"


@pytest.mark.parametrize("existing,answer,expected_uploads,expected_questions", [
    (None, QMessageBox.No, 1, 0),
    ({"name": "upload.bin", "is_dir": False}, QMessageBox.No, 0, 1),
    ({"name": "upload.bin", "is_dir": False}, QMessageBox.Yes, 1, 1),
    ({"name": "upload.bin", "is_dir": True}, QMessageBox.Yes, 0, 0),
])
def test_upload_checks_current_destination_before_replacement(
        transfer_window, monkeypatch, existing, answer, expected_uploads, expected_questions):
    window, app, local, warnings = transfer_window
    calls, questions = [], []
    class Client:
        def __init__(self, *_):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def remote_entry(self, remote):
            calls.append(("check", remote))
            return existing
        def upload(self, source, remote, progress, *, overwrite):
            calls.append(("upload", source, remote, overwrite))
    monkeypatch.setattr("pint_terminal.app.TransferClient", Client)
    def question(*args):
        questions.append(args)
        assert args[-1] == QMessageBox.No
        return answer
    monkeypatch.setattr(QMessageBox, "question", question)
    window.upload_file()
    wait_for(app, lambda: not window.jobs)
    assert calls[0] == ("check", "./upload.bin")
    uploads = [call for call in calls if call[0] == "upload"]
    assert len(uploads) == expected_uploads
    assert len(questions) == expected_questions
    if uploads:
        assert uploads[0] == ("upload", str(local), "./upload.bin", existing is not None)
    assert not warnings


@pytest.mark.parametrize("change", ["cancel", "path", "host"])
def test_changed_or_cancelled_preflight_never_uploads(transfer_window, monkeypatch, change):
    window, app, _local, warnings = transfer_window
    entered, release = threading.Event(), threading.Event()
    uploads = []
    class Client:
        def __init__(self, *_):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def remote_entry(self, _remote):
            entered.set()
            assert release.wait(5)
            return None
        def upload(self, *_args, **_kwargs):
            uploads.append(True)
        def cancel(self):
            pass
    monkeypatch.setattr("pint_terminal.app.TransferClient", Client)
    window.upload_file()
    try:
        wait_for(app, entered.is_set)
        if change == "cancel":
            window.cancel_transfer()
        elif change == "path":
            window.remote_location.setText("somewhere-else")
        else:
            window.workspace.hosts[0].address = "192.0.2.99"
    finally:
        release.set()
    wait_for(app, lambda: not window.jobs)
    assert not uploads
    assert not warnings


def test_cancel_during_connection_never_starts_file_operation(transfer_window, monkeypatch):
    window, app, _local, warnings = transfer_window
    entered, release = threading.Event(), threading.Event()
    operations = []
    class Client:
        def __init__(self, *_):
            pass
        def __enter__(self):
            entered.set()
            assert release.wait(5)
            return self
        def __exit__(self, *_):
            pass
        def cancel(self):
            pass
    monkeypatch.setattr("pint_terminal.app.TransferClient", Client)
    window.run_transfer(lambda *_: operations.append(True), lambda *_: operations.append("completed"), "Connecting")
    try:
        wait_for(app, entered.is_set)
        window.cancel_transfer()
    finally:
        release.set()
    wait_for(app, lambda: not window.jobs)
    assert not operations
    assert not warnings


def test_file_dates_sort_chronologically_keep_selection_and_unknown_last(transfer_window):
    window, _app, _local, _warnings = transfer_window
    entries = [
        dict(name="new", is_dir=False, size=2, modified=1796200000),
        dict(name="old", is_dir=False, size=100, modified=1700000000),
        dict(name="unknown", is_dir=True, size=0, modified=None),
    ]
    widget = window.remote_files
    window.populate_file_table(widget, entries)
    widget.sortByColumn(2, Qt.AscendingOrder)
    assert [widget.item(row, 0).text() for row in range(3)] == ["old", "new", "unknown"]
    widget.setCurrentCell(0, 0)
    widget.sortByColumn(2, Qt.DescendingOrder)
    assert [widget.item(row, 0).text() for row in range(3)] == ["new", "old", "unknown"]
    assert selected_data(widget)["name"] == "old"
    window.populate_file_table(widget, entries)
    assert [widget.item(row, 0).text() for row in range(3)] == ["new", "old", "unknown"]
    assert selected_data(widget)["name"] == "old"
    widget.sortByColumn(1, Qt.AscendingOrder)
    assert [widget.item(row, 0).text() for row in range(3)] == ["unknown", "new", "old"]
    window.local_files.sortByColumn(2, Qt.DescendingOrder)
    assert window.local_files.item(0, 0).text() == ".."
    window.local_files.sortByColumn(2, Qt.AscendingOrder)
    assert window.local_files.item(0, 0).text() == ".."


def test_pending_completion_blocks_new_operation_and_workspace_close(transfer_window, monkeypatch):
    window, _app, _local, _warnings = transfer_window
    # A worker can have stopped before its queued completion callback runs.
    # That callback may still start the upload after a successful preflight.
    window.jobs.append(SimpleNamespace(isRunning=lambda: False))
    monkeypatch.setattr(QMessageBox, "information", lambda *_: QMessageBox.Ok)
    try:
        window.run_transfer(lambda *_: pytest.fail("Unexpected operation"), lambda _: None, "Unexpected")
        assert window.transfer_status.text() == "A transfer operation is already running."
        event = QCloseEvent()
        window.closeEvent(event)
        assert not event.isAccepted()
        assert not window.store._closed
    finally:
        window.jobs.clear()
