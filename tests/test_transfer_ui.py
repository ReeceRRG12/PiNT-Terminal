"""File browser, local desktop integration and transfer regressions."""

import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import asyncssh
import pytest
from PySide6.QtCore import Qt, QItemSelectionModel
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from pint_terminal import transfer_ui
from pint_terminal.app import MainWindow, selected_data
from pint_terminal.models import Host
from pint_terminal.shell import literal
from pint_terminal.transport import LoginRefused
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


def test_local_back_visits_listed_folders_only(transfer_window, monkeypatch):
    window, _app, local, _warnings = transfer_window
    first, second = local.parent / "first", local.parent / "second"
    first.mkdir()
    second.mkdir()
    window.list_local()
    assert not window.local_back_button.isEnabled()
    folder = window.local_files.findItems(first.name, Qt.MatchExactly)[0]
    window.local_files.setCurrentItem(folder)
    assert not window.open_file_button.isEnabled()
    window.local_files.itemDoubleClicked.emit(folder)
    assert window.local_folder == first
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(second))
    window.choose_local()
    window.list_local()
    window.local_path.setText(str(second / "missing"))
    window.list_local()
    assert window.local_path.text() == str(second)
    window.local_back_button.click()
    assert window.local_folder == first
    window.local_back_button.click()
    assert window.local_folder == local.parent
    assert not window.local_back_button.isEnabled()


def test_remote_back_is_distinct_from_up_and_only_commits_on_success(transfer_window, monkeypatch):
    window, _app, _local, _warnings = transfer_window
    requests = []
    def request(operation, completed, _description):
        path = operation(SimpleNamespace(listdir=lambda p: p), None)
        requests.append((path, completed))
    monkeypatch.setattr(window, "run_transfer", request)
    window.remote_location.setText("/config")
    window.list_remote()
    requests[-1][1]([dict(name="logs", is_dir=True)])
    assert not window.remote_back_button.isEnabled()
    window.remote_files.setCurrentCell(0, 0)
    window.remote_files.itemDoubleClicked.emit(window.remote_files.currentItem())
    assert requests[-1][0] == "/config/logs"
    requests[-1][1]([])
    window.remote_parent()
    assert requests[-1][0] == "/config"
    requests[-1][1]([])
    window.list_remote()
    requests[-1][1]([])
    window.remote_back_button.click()
    # A failed listing never calls completed. Back must still retry the same folder.
    assert window.remote_location.text() == "/config"
    window.remote_back_button.click()
    assert [req[0] for req in requests[-2:]] == ["/config/logs"] * 2
    requests[-1][1]([])
    assert window.remote_location.text() == "/config/logs"
    window.remote_back_button.click()
    assert requests[-1][0] == "/config"
    requests[-1][1]([])
    assert not window.remote_back_button.isEnabled()


def test_odd_remote_names_are_shown_readably_and_sent_back_unchanged(transfer_window, monkeypatch):
    window, _app, local, _warnings = transfer_window
    requests = []
    client = SimpleNamespace(listdir=lambda path: path, download=lambda remote, target, _progress: (remote, target))
    monkeypatch.setattr(window, "run_transfer",
                        lambda operation, done, _text: requests.append((operation(client, None), done)))
    window.list_remote()
    odd = b"R\xe9seau".decode("pint_names")
    requests[-1][1]([dict(name=odd, is_dir=True), dict(name=odd + ".cfg", is_dir=False),
                     dict(name="logs", is_dir=False, is_link=True)])
    rows = {window.remote_files.item(row, 0).text(): window.remote_files.item(row, 0)
            for row in range(window.remote_files.rowCount())}
    assert set(rows) == {"Réseau", "Réseau.cfg", "logs"}
    # A link is listed without checking where it leads, so opening it must be possible.
    for shown, path in (("logs", "./logs"), ("Réseau", f"./{odd}")):
        window.remote_files.setCurrentItem(rows[shown])
        window.remote_files.itemDoubleClicked.emit(rows[shown])
        assert requests[-1][0] == path
    offered = []
    def save_as(_parent, _title, suggested):
        offered.append(suggested)
        return suggested, ""
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_as)
    # Without this flag, a Ctrl key that an earlier test pressed would add to the selection.
    window.remote_files.setCurrentItem(rows["Réseau.cfg"], QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
    window.download_file()
    target = str(local.with_name("Réseau.cfg"))
    assert offered == [target] and requests[-1][0] == (f"./{odd}.cfg", target)
    assert "Réseau.cfg" in window.file_queue.table.item(0, 1).toolTip().split("\n")[1]
    requests[-1][1](None)
    # The address field must hand back the same bytes when the folder is refreshed.
    window.visit_remote(f"./{odd}")
    requests[-1][1]([])
    window.list_remote()
    assert requests[-1][0] == f"./{odd}" and "Réseau" in window.transfer_status.text()


def test_late_listing_cannot_restore_previous_host_or_replace_typed_location(transfer_window, monkeypatch):
    window, _app, _local, _warnings = transfer_window
    callbacks = []
    monkeypatch.setattr(window, "run_transfer", lambda _op, done, _text: callbacks.append(done))
    window.list_remote()
    callbacks[-1]([])
    window.remote_location.setText("/other")
    window.list_remote()
    callbacks[-1]([])
    assert window.remote_back_button.isEnabled()
    window.remote_back_button.click()
    window.transfer_hosts.addItem("Other", "other")
    window.transfer_hosts.setCurrentIndex(1)
    window.transfer_hosts.setCurrentIndex(0)
    stale_entries = [dict(name="old.cfg", is_dir=False)]
    callbacks[-1](stale_entries)
    assert not window.remote_back_button.isEnabled()
    assert window.remote_host_id is None
    assert window.remote_files.rowCount() == 0
    window.list_remote()
    window.remote_location.setText("/new")
    callbacks[-1](stale_entries)
    assert window.remote_location.text() == "/new"
    assert window.remote_files.rowCount() == 0


@pytest.mark.parametrize("protocol,name", [("ftp", "café #1 %20.cfg"), ("sftp", ".saved.cfg")])
def test_download_selects_actual_saved_file_open_requires_explicit_click(
        transfer_window, monkeypatch, protocol, name):
    window, app, local, warnings = transfer_window
    target = local.parent / "another folder" / name
    target.parent.mkdir()
    window.workspace.hosts[0].protocol = protocol
    window.refresh_hosts()
    opened = []
    class Client:
        def __init__(self, host, _path):
            assert host.protocol == protocol
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def listdir(self, _path):
            return [dict(name="settings.cfg", is_dir=False)]
        def download(self, remote, path, _progress):
            assert remote == "./settings.cfg"
            Path(path).write_bytes(b"synthetic")
    monkeypatch.setattr("pint_terminal.app.TransferClient", Client)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    window.list_remote()
    wait_for(app, lambda: not window.jobs)
    window.remote_files.setCurrentCell(0, 0)
    window.download_file()
    wait_for(app, lambda: not window.jobs)
    assert not warnings
    assert selected_data(window.local_files) == str(target)
    assert window.open_file_button.isEnabled()
    window.local_files.itemDoubleClicked.emit(window.local_files.currentItem())
    assert not opened
    window.open_file_button.click()
    assert len(opened) == 1 and opened[0].isLocalFile()
    assert Path(opened[0].toLocalFile()) == target
    target.unlink()
    window.open_file_button.click()
    assert len(opened) == 1
    assert not window.open_file_button.isEnabled()
    window.local_back_button.click()
    assert window.local_folder == local.parent


def test_open_failure_reported_and_clear_selection_disables_open(transfer_window, monkeypatch):
    window, _app, _local, _warnings = transfer_window
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda _url: False)
    window.open_file_button.click()
    assert "Could not open" in window.transfer_status.text()
    window.local_files.clearSelection()
    assert not window.open_file_button.isEnabled()


@pytest.mark.parametrize("platform,program,flag", [
    ("darwin", "/usr/bin/open", "-R"),
    ("win32", r"C:\Windows\explorer.exe", "/select,"),
])
def test_reveal_file_uses_separate_literal_arguments(transfer_window, monkeypatch, platform, program, flag):
    window, app, local, _warnings = transfer_window
    target = local.parent / "a #1 & b.cfg"
    target.write_bytes(b"synthetic")
    window.list_local()
    window.show_page(3)
    window.show()
    app.processEvents()
    item = window.local_files.findItems(target.name, Qt.MatchExactly)[0]
    window.local_files.scrollToItem(item)
    calls = []
    def dispatch(binary, args):
        calls.append((binary, args))
        return True, 1
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    monkeypatch.setattr(transfer_ui, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(transfer_ui, "QProcess", SimpleNamespace(startDetached=dispatch))
    # Extended selection must contain exactly one file for Reveal.
    window.local_files.setCurrentCell(item.row(), 0, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
    assert window.reveal_button.isEnabled()
    window.reveal_button.click()
    path = str(target) if platform == "darwin" else target.as_posix().replace("/", "\\")
    assert calls == [(program, [flag, path])]
    assert selected_data(window.local_files) == str(target)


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
        assert args[2] == literal("A file already exists at ./upload.bin. Replace it with upload.bin?")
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


def select_files(table, *names):
    table.clearSelection()
    for name in names:
        item = table.findItems(name, Qt.MatchExactly)[0]
        table.selectionModel().select(table.indexFromItem(item), QItemSelectionModel.Select | QItemSelectionModel.Rows)


def test_batch_upload_progress_failure_retry_and_cancel_waiting(transfer_window, monkeypatch):
    window, app, local, warnings = transfer_window
    for name in ("a.cfg", "b.cfg"):
        (local.parent / name).write_bytes(b"demo")
    window.list_local()
    select_files(window.local_files, "a.cfg", "b.cfg", local.name)
    queue = window.file_queue
    calls, release = [], threading.Event()
    class Client:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def remote_entry(self, remote): return None
        def upload(self, path, remote, progress, *, overwrite):
            calls.append(remote)
            assert not overwrite
            if len(calls) == 1:
                progress(2, 4)
                assert release.wait(5)
                raise OSError("Connection lost")
    monkeypatch.setattr("pint_terminal.app.TransferClient", Client)
    window.upload_file()
    try:
        wait_for(app, lambda: "50%" in queue.table.item(0, 3).text())
        queue.table.selectRow(2)
        queue.cancel.click()
    finally:
        release.set()
    wait_for(app, lambda: not window.jobs)
    assert [item.state for item in queue.entries] == ["Failed", "Complete", "Cancelled"]
    queue.table.selectRow(0)
    queue.retry.click()
    wait_for(app, lambda: not window.jobs)
    assert calls == ["./a.cfg", "./b.cfg", "./a.cfg"]
    assert queue.entries[0].state == "Complete"
    queue.clear.click()
    assert not queue.entries and not warnings


@pytest.mark.parametrize("error", [LoginRefused("530 Login incorrect."), asyncssh.PermissionDenied("Permission denied")])
def test_refused_login_is_not_repeated_for_every_queued_file(transfer_window, monkeypatch, error):
    window, app, local, warnings = transfer_window
    (local.parent / "a.cfg").write_bytes(b"demo")
    window.list_local()
    select_files(window.local_files, "a.cfg", local.name)
    logins = []
    class Client:
        def __init__(self, *_): pass
        def __enter__(self):
            logins.append(1)
            raise error
        def __exit__(self, *_): pass
    monkeypatch.setattr("pint_terminal.app.TransferClient", Client)
    window.upload_file()
    wait_for(app, lambda: not window.jobs)
    assert len(logins) == 1
    assert [item.state for item in window.file_queue.entries] == ["Failed", "Cancelled"]
    assert warnings == [("File transfer", literal(str(error)))]


@pytest.mark.parametrize("protocol", ["ftp", "sftp"])
def test_batch_download_checks_names_collisions_and_retry(transfer_window, monkeypatch, protocol):
    window, app, local, warnings = transfer_window
    window.workspace.hosts[0].protocol = protocol
    window.refresh_hosts()
    target = local.parent / "chosen"
    target.mkdir()
    (target / "a.cfg").write_text("old")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(target))
    questions = []
    def answer(*args):
        questions.append(args[-1])
        return QMessageBox.No if len(questions) == 1 else QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "question", answer)
    calls = []
    class Client:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def download(self, name, path, progress, *, overwrite=True):
            calls.append((name, overwrite))
            Path(path).write_text("new")
    monkeypatch.setattr("pint_terminal.app.TransferClient", Client)
    window.remote_host_id = window.transfer_hosts.currentData()
    window.populate_file_table(window.remote_files, [dict(name=n, is_dir=False) for n in ("a.cfg", "b.cfg", "../other")])
    select_files(window.remote_files, "../other", "b.cfg")
    window.download_file()
    assert not window.jobs and not calls
    select_files(window.remote_files, "a.cfg", "b.cfg")
    window.download_file()
    wait_for(app, lambda: not window.jobs)
    assert (target / "a.cfg").read_text() == "old"
    assert selected_data(window.local_files) == str(target / "b.cfg")
    queue = window.file_queue
    queue.table.selectRow(0)
    queue.retry.click()
    wait_for(app, lambda: not window.jobs)
    assert calls == [("./b.cfg", False), ("./a.cfg", True)]
    assert questions == [QMessageBox.No, QMessageBox.No]
    assert not warnings


def test_download_cannot_replace_an_open_workspace_file(transfer_window, monkeypatch):
    window, _app, local, _warnings = transfer_window
    window.remote_host_id = window.transfer_hosts.currentData()
    window.populate_file_table(window.remote_files, [dict(name="backup.cfg", is_dir=False)])
    select_files(window.remote_files, "backup.cfg")
    downloads = []

    def transfer(_operation, done, _text):
        downloads.append(True)
        done(None)

    monkeypatch.setattr(window, "run_transfer", transfer)
    for path in (window.workspace.path, window.workspace.recordings_path,
                 Path(f"{window.workspace.recordings_path}-wal")):
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(path), ""))
        window.download_file()
        assert not downloads
        assert window.file_queue.entries[-1].state == "Skipped"
        assert "separate location" in window.transfer_status.text()


def test_retry_after_unavailable_download_location_asks_again(transfer_window, monkeypatch):
    window, _app, local, _warnings = transfer_window
    window.remote_host_id = window.transfer_hosts.currentData()
    window.populate_file_table(window.remote_files, [dict(name="backup.cfg", is_dir=False)])
    select_files(window.remote_files, "backup.cfg")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(local), ""))
    questions, transfers = [], []
    monkeypatch.setattr(QMessageBox, "question", lambda *_: questions.append(True) or QMessageBox.No)
    monkeypatch.setattr(window, "run_transfer", lambda _op, done, _text: transfers.append(True) or done(None))

    def offline(*_):
        raise OSError("Volume unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(window.workspace, "check_output_path", offline)
        window.download_file()
        assert window.file_queue.entries[0].state == "Skipped"
    # The file could have changed before the volume became available again.
    window.file_queue.table.selectRow(0)
    window.file_queue.retry.click()
    assert questions == [True] and not transfers


def test_vault_edits_only_reset_the_device_they_change(transfer_window, monkeypatch):
    window, _app, local, warnings = transfer_window
    # If this test fails, closing must not wait for an answer about the queue.
    monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
    callbacks = []
    monkeypatch.setattr(window, "run_transfer", lambda _op, done, _text: callbacks.append(done))
    second = local.with_name("second.bin")
    second.write_bytes(b"second")
    window.remote_location.setText("/flash")
    window.list_remote()
    callbacks.pop()([dict(name="old.cfg", is_dir=False)])
    window.list_local()
    select_files(window.local_files, local.name, second.name)
    window.upload_file()
    callbacks.pop()(None)
    # Adding or editing another device leaves the browser and queue alone.
    other = Host(name="A switch", address="192.0.2.20", protocol="sftp")
    window.workspace.hosts.insert(0, other)
    window.workspace.save()
    window.refresh_hosts()
    assert window.transfer_host().name == "Files"
    assert window.remote_location.text() == "/flash"
    assert window.remote_files.rowCount() == 1
    while callbacks:
        callbacks.pop()(None)
    assert [item.state for item in window.file_queue.entries] == ["Complete", "Complete"]
    # A new address could be a different machine, so its old listing must go.
    window.workspace.hosts[1].address = "192.0.2.30"
    window.refresh_hosts()
    assert window.remote_location.text() == "."
    assert window.remote_host_id is None and window.remote_files.rowCount() == 0
    assert not warnings


def test_unreadable_local_entry_does_not_hide_the_folder(transfer_window):
    window, _app, local, _warnings = transfer_window
    folder = local.parent / "configs"
    folder.mkdir()
    (folder / "good.cfg").write_text("good")
    try:
        (folder / "loop").symlink_to("loop")
    except OSError:
        pytest.skip("Symlinks unavailable on this platform")
    window.visit_local(folder)
    assert window.local_folder == folder.resolve()
    assert [window.local_files.item(row, 0).text() for row in range(window.local_files.rowCount())] == ["..", "good.cfg"]
