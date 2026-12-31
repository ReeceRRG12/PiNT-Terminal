"""Integration checks for Qt forms, the encrypted workspace and live transport."""

import asyncio
import asyncssh
from dataclasses import replace
import os
from pathlib import Path
import socket
import sys
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import telnetlib3
from PySide6 import QtGui
from PySide6.QtCore import QEvent, QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox, QPushButton

from pint_terminal.app import EXPORT_KEY, GroupDialog, HostDialog, MainWindow, SessionPane, ask_password
from pint_terminal.transport import SessionWorker, _HostKeyClient, _match_known_hosts, trust_host_key
from pint_terminal.models import Group, Host
from pint_terminal.recordings import RecordingError, RecordStore
from pint_terminal.shell import literal
from pint_terminal.vault import VaultError, Workspace


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def notices(monkeypatch):
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, title, text, *_: messages.append((title, text)))
    monkeypatch.setattr(QMessageBox, "information", lambda *_: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    return messages


@pytest.fixture
def ui_workspace(tmp_path):
    workspace = Workspace.create(tmp_path / "integration.pint", "integration passphrase")
    workspace.hosts = [
        Host(name="Core switch", address="192.0.2.1", group="Lab", tags="uplink, network", password="private-password"),
        Host(name="Archive", address="192.0.2.2", protocol="sftp", group="Office", tags="storage"),
        Host(name="Legacy console", address="192.0.2.3", protocol="telnet", group="Lab"),
    ]
    workspace.save()
    return workspace


@pytest.fixture
def window(qt_app, notices, ui_workspace, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    main = MainWindow(ui_workspace)
    yield main
    if not main.store._closed:
        main.close()
    qt_app.processEvents()
    main.deleteLater()
    qt_app.sendPostedEvents(main, QEvent.DeferredDelete)
    qt_app.processEvents()


def test_workspace_changed_while_waiting_for_lock_is_never_used(qt_app, ui_workspace, monkeypatch):
    # Arrange the last save of the first instance during the second one's lock acquisition.
    stale = Workspace.open(ui_workspace.path, "integration passphrase")
    first = RecordStore(ui_workspace.recordings_path, ui_workspace.key)
    acquire = RecordStore.__init__

    def handover(store, *args, **kwargs):
        ui_workspace.hosts.append(Host(name="New device", address="192.0.2.88"))
        ui_workspace.save()
        first.close()
        acquire(store, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(RecordStore, "__init__", handover)
        with pytest.raises(VaultError, match="changed"):
            MainWindow(stale)
    # Failure must release the new lock immediately, even before garbage collection.
    current = Workspace.open(ui_workspace.path, "integration passphrase")
    assert current.hosts[-1].name == "New device"
    assert MainWindow(current).close()


def test_close_cannot_overwrite_a_replacement_vault(window, ui_workspace, tmp_path, monkeypatch):
    replacement = Workspace.create(tmp_path / "other.pint", "other workspace passphrase")
    replacement.path.replace(ui_workspace.path)
    saved = ui_workspace.path.read_bytes()
    recovery = tmp_path / "recovered.pint"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(recovery), ""))

    def save_copy(prompt):
        assert "changed" in prompt.text()
        next(b for b in prompt.buttons() if "Save a copy" in b.text().replace("&", "")).click()

    monkeypatch.setattr(QMessageBox, "exec", save_copy)
    assert window.close()
    assert ui_workspace.path.read_bytes() == saved
    assert Workspace.open(recovery, "integration passphrase").hosts == ui_workspace.hosts


def test_host_dialog_validates_and_preserves_id_on_edit(qt_app, notices):
    dialog = HostDialog()
    dialog.address.setText("not a host")
    dialog.save()
    assert dialog.result() != QDialog.Accepted
    assert notices and "without spaces" in notices[-1][1]
    dialog.address.setText(" 192.0.2.88 ")
    dialog.protocol.setCurrentText("Telnet")
    assert dialog.port.value() == 23
    dialog.username.setText(" operator ")
    dialog.password.setText(" keep surrounding spaces ")
    dialog.save()
    assert dialog.result() == QDialog.Accepted
    saved = dialog.result_host
    assert saved.name == saved.address == "192.0.2.88"
    assert saved.username == "operator"
    assert saved.password == " keep surrounding spaces "
    edited = HostDialog(host=saved)
    edited.name.setText("Renamed console")
    edited.port.setValue(2023)
    edited.save()
    assert edited.result_host.id == saved.id
    assert edited.result_host.port == 2023
    assert saved.name == "192.0.2.88"
    dialog.deleteLater()
    edited.deleteLater()


def group_item(window, name):
    return next(window.host_tree.topLevelItem(index)
                for index in range(window.host_tree.topLevelItemCount())
                if window.host_tree.topLevelItem(index).data(0, Qt.UserRole) == name)


def device_item(window, host):
    group = group_item(window, host.group)
    return next(group.child(index) for index in range(group.childCount())
                if group.child(index).data(0, Qt.UserRole) == host.id)


def test_main_window_filters_selects_and_saves(window, ui_workspace):
    assert window.pages.count() == 5
    assert window.host_tree.topLevelItemCount() == 2
    assert group_item(window, "Lab").childCount() == 2
    assert group_item(window, "Office").childCount() == 1
    assert window.transfer_hosts.count() == 2
    window.host_tree.setCurrentItem(group_item(window, "Lab"))
    assert window.selected_group().name == "Lab"
    assert window.selected_host() is None
    assert not window.connect_button.isEnabled()
    window.search.setText("UPLINK")
    assert window.host_tree.topLevelItemCount() == 1
    assert group_item(window, "Lab").childCount() == 1
    window.host_tree.setCurrentItem(device_item(window, ui_workspace.hosts[0]))
    assert window.selected_host().name == "Core switch"
    assert window.detail_title.text() == "Core switch"
    window.search.setText("office")
    assert window.host_tree.topLevelItemCount() == 1
    assert group_item(window, "Office").childCount() == 1
    window.host_tree.setCurrentItem(device_item(window, ui_workspace.hosts[1]))
    assert window.selected_host().name == "Archive"
    window.search.setText("missing")
    assert window.host_tree.topLevelItemCount() == 0
    assert not window.connect_button.isEnabled()
    ui_workspace.hosts[0].name = "Updated core switch"
    window.save_workspace()
    restored = Workspace.open(ui_workspace.path, "integration passphrase")
    assert restored.hosts[0].name == "Updated core switch"


@pytest.fixture
def changed_key(window, ui_workspace):
    host = ui_workspace.hosts[0]
    previous = asyncssh.generate_private_key("ssh-ed25519")
    replacement = asyncssh.generate_private_key("ssh-ed25519")
    trust_host_key(host, window.known_hosts, previous.export_public_key().decode())
    ui_workspace.settings["known_hosts"] = window.known_hosts.read_text()
    ui_workspace.save()
    verifier = _HostKeyClient(window.known_hosts)
    verifier.validate_host_public_key(host.address, host.address, host.port, replacement.convert_to_public())
    return host, verifier.problem


def answer_changed_key(monkeypatch, approve, captured=None):
    def execute(prompt):
        assert prompt.defaultButton() == prompt.button(QMessageBox.Cancel)
        assert prompt.escapeButton() == prompt.button(QMessageBox.Cancel)
        assert prompt.textFormat() == Qt.PlainText
        if captured is not None:
            captured.append(prompt.text())
        selected = next(button for button in prompt.buttons()
                        if button.text() == "Replace key") if approve else prompt.button(QMessageBox.Cancel)
        selected.click()
        return 0
    monkeypatch.setattr(QMessageBox, "exec", execute)


@pytest.mark.parametrize("approve", [False, True])
def test_changed_key_prompt_verifies_and_persists_only_approval(window, ui_workspace, changed_key, monkeypatch, approve):
    host, change = changed_key
    original = window.known_hosts.read_bytes()
    messages = []
    answer_changed_key(monkeypatch, approve, messages)
    assert window.confirm_changed_key(host, change) is approve
    assert f"{host.address}:{host.port}" in messages[0]
    assert change.fingerprint in messages[0]
    assert all(fingerprint in messages[0] for fingerprint in change.previous_fingerprints)
    current = window.known_hosts.read_bytes()
    restored = Workspace.open(ui_workspace.path, "integration passphrase")
    assert restored.settings["known_hosts"] == window.known_hosts.read_text()
    assert (current != original) is approve
    if approve:
        assert change.public_key.strip() in current.decode()
        assert change.public_key.strip().encode() not in ui_workspace.path.read_bytes()


def test_changed_key_failed_vault_save_preserves_live_and_saved_trust(window, ui_workspace, changed_key, monkeypatch, notices):
    host, change = changed_key
    original = window.known_hosts.read_bytes()
    original_text = window.known_hosts.read_text()
    original_vault = ui_workspace.path.read_bytes()
    answer_changed_key(monkeypatch, True)
    with monkeypatch.context() as failing:
        def fail_save():
            assert window.known_hosts.read_bytes() == original
            raise OSError("Synthetic disk failure")
        failing.setattr(ui_workspace, "save", fail_save)
        assert not window.confirm_changed_key(host, change)
    assert window.known_hosts.read_bytes() == original
    assert ui_workspace.settings["known_hosts"] == original_text
    assert ui_workspace.path.read_bytes() == original_vault
    assert notices[-1] == ("Cannot save host key", "Synthetic disk failure")


def test_changed_key_stale_prompt_preserves_newer_trust(window, ui_workspace, changed_key, monkeypatch, notices):
    host, change = changed_key
    window.known_hosts.write_bytes(window.known_hosts.read_bytes() + b"# Another approval changed trust\n")
    current = window.known_hosts.read_bytes()
    answer_changed_key(monkeypatch, True)
    assert not window.confirm_changed_key(host, change)
    assert window.known_hosts.read_bytes() == current
    assert "trust has changed" in notices[-1][1]


def test_trusted_keys_do_not_depend_on_temporary_files(qt_app, notices, ui_workspace, tmp_path, monkeypatch):
    import shutil
    import tempfile
    host = ui_workspace.hosts[0]
    first, second = [asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode() for _ in range(2)]
    saved = tmp_path / "known_hosts"
    trust_host_key(host, saved, first)
    ui_workspace.settings["known_hosts"] = saved.read_text()
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    window = MainWindow(ui_workspace)
    try:
        # macOS removes files from here once they are three days old, even while the app is open.
        for entry in temporary.iterdir():
            shutil.rmtree(entry)
        known = _match_known_hosts(window.known_hosts, host.address, "", host.port)[0]
        assert known == [asyncssh.import_public_key(first)]
        other = Host(name="Second", address="192.0.2.99")
        assert window.confirm_key(other, "SHA256:synthetic", second)
        assert Workspace.open(ui_workspace.path, "integration passphrase").settings["known_hosts"] == window.known_hosts.read_text()
        assert _match_known_hosts(window.known_hosts, "192.0.2.99", "", 22)[0] == [asyncssh.import_public_key(second)]
    finally:
        window.close()


def test_connection_failure_reason_stays_visible_and_is_recorded(pane, window, qt_app):
    if sys.platform == "win32":
        # Offscreen, Qt finds no fonts on Windows and draws each letter as a wide box.
        window.resize(2400, 720)
        qt_app.processEvents()
    rows, width = pane.terminal.screen.lines, window.width()
    reason = "Reconnecting in 30s: [Errno 8] nodename nor servname provided, or not known"
    pane.worker.status.emit(reason)
    qt_app.processEvents()
    assert pane.state.shown_text() == pane.state.text() == reason and pane.state.toolTip() == literal(reason)
    assert reason in [event["text"] for event in window.store.read_events(pane.session_id)]
    pane.worker.status.emit(reason + " " + "more detail " * 20)
    qt_app.processEvents()
    assert pane.state.shown_text().endswith("…") and "more detail </" in pane.state.toolTip()
    # A longer message must not resize the terminal, which would push lines into its history.
    assert (pane.terminal.screen.lines, window.width()) == (rows, width)
    pane.worker.status.emit("Connected")
    assert pane.state.text() == "Connected" and pane.state.toolTip() == ""


def test_message_from_a_device_is_only_ever_text(pane, window, qt_app):
    # Leave room for the literal tag even with Qt's wide offscreen fallback glyphs.
    window.resize(1600, 720)
    qt_app.processEvents()
    # As HTML, this would fetch a file from an address the device chose.
    message = 'Session ended: <img src="//192.0.2.1/logo.png">  &amp;\n' + "x" * 30000
    started = time.process_time()
    pane.worker.status.emit(message)
    assert pane.state.shown_text().startswith("Session ended: <img") and pane.state.shown_text().endswith("…")
    assert time.process_time() - started < 1
    shown = QtGui.QTextDocument()
    shown.setHtml(pane.state.toolTip())
    assert QtGui.Qt.mightBeRichText(pane.state.toolTip()) and shown.toPlainText() == message


@pytest.fixture
def pane(window, qt_app, ui_workspace, monkeypatch):
    """An open session whose connection is driven by the test."""
    monkeypatch.setattr(SessionWorker, "start", lambda _self: None)
    window.resize(1100, 720)
    window.show()
    window.show_page(1)
    pane = SessionPane(window, ui_workspace.hosts[0])
    window.sessions.append(pane)
    window.session_tabs.addTab(pane, "Core switch")
    pane.output_timer.stop()
    qt_app.processEvents()
    yield pane
    # Tests may have replaced the store's methods, and closing the window needs them.
    monkeypatch.undo()


def terminal_text(pane):
    pane.terminal.select_all()
    return pane.terminal.selected_text()


def test_reconnected_session_starts_clean_after_the_old_output(pane, window):
    worker = pane.worker
    worker.status.emit("Connected")
    worker.output.emit("switch# vim\r\n\x1b[?1049h\x1b[?25l\x1b[2;5r~ old screen")
    # The new connection can open before the old output has been drawn.
    worker.status.emit("Reconnecting in 1s: Connection reset by peer")
    worker.status.emit("Connected")
    worker.output.emit("".join(f"line {number}\r\n" for number in range(200)))
    while not pane._output_queue.empty() or pane._undrawn:
        pane.drain_output()
    text = terminal_text(pane)
    assert text.startswith("switch# vim\nline 0\nline 1\n") and text.endswith("line 199")
    assert "old screen" not in text
    assert not pane.terminal.screen.alternate and not pane.terminal.screen.cursor.hidden
    # Only what the device sent is recorded.
    assert "".join(window.store.read_output(pane.session_id)).count("\x1b") == 3


def test_recording_keeps_the_width_its_output_was_laid_out_for(pane, window):
    columns = pane.terminal.screen.columns
    command = "copy running-config " + "x" * columns
    pane.worker.output.emit("switch# " + command[:columns - 8] + " \r")
    pane.worker.output.emit(command[columns - 8:] + "\r\n")
    pane.worker.output.emit("\x1b[?3h")  # The device cannot change it.
    pane.worker.resize(columns + 10, 30)
    pane.worker.output.emit("done\r\n")
    assert window.store.widths(pane.session_id) == {0: columns, 3: columns + 10}
    window.show_page(2)
    assert window.record_view.toPlainText() == f"switch# {command}\ndone\n"
    window.record_find.setText(command)
    window.find_record()
    while window.record_view.busy:
        window.record_view._advance()
    assert window.record_view.textCursor().selectedText() == command


def test_closing_a_tab_keeps_how_its_session_ended(pane, window, qt_app):
    pane.worker.status.emit("Connected")
    pane.worker.status.emit("Session ended")
    pane.worker.ended.emit()
    before = window.store.list_sessions()[0]
    assert before["status"] == "Session ended" and before["ended"]
    assert pane.stop_and_wait()
    assert window.store.list_sessions()[0] == before


@pytest.mark.parametrize("answer", ["Save a copy…", "Close anyway", "Cancel"])
def test_window_can_close_when_the_workspace_cannot_be_saved(pane, window, ui_workspace, notices, monkeypatch, tmp_path, answer):
    copies = [ui_workspace.path, tmp_path / "copy.pint"]
    home, ui_workspace.path = ui_workspace.path, tmp_path / "removed drive" / "integration.pint"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(copies.pop(0)), ""))
    asked = []
    def execute(prompt):
        assert prompt.defaultButton() == prompt.escapeButton() == prompt.button(QMessageBox.Cancel)
        asked.append(prompt.text())
        next(button for button in prompt.buttons() if button.text().replace("&", "") == answer).click()
    monkeypatch.setattr(QMessageBox, "exec", execute)
    pane.worker.status.emit("Connected")
    try:
        closed = window.close()
    finally:
        ui_workspace.path = home
    assert "removed drive" in asked[0] and "folder is missing" in asked[0]
    if answer == "Cancel":
        # Asking first means that nothing has been disconnected yet.
        assert not closed and window.store.list_sessions()[0]["status"] == "Connected"
        assert window.close() and len(asked) == 1
    else:
        assert closed and window.store._closed
    if answer == "Save a copy…":
        # The first choice already held a workspace, which must never be replaced.
        assert [title for title, _text in notices] == ["Cannot save the copy"] and len(asked) == 2
        restored = Workspace.open(tmp_path / "copy.pint", "integration passphrase")
        assert [host.name for host in restored.hosts] == ["Core switch", "Archive", "Legacy console"]


@pytest.mark.parametrize("whole_window", [True, False])
def test_recording_that_cannot_be_finished_does_not_block_closing(pane, window, monkeypatch, whole_window):
    def fail(*_):
        raise RecordingError("The recording operation failed.")
    monkeypatch.setattr(window.store, "finish_session", fail)
    answers, asked = {}, []
    def question(_parent, title, text, *_):
        asked.append(title)
        return answers.get(title, QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "question", question)
    for answer in (QMessageBox.No, QMessageBox.Yes):
        answers["Recording not finished"] = answer
        window.close() if whole_window else window.close_session(window.session_tabs.indexOf(pane))
        assert asked[-1] == "Recording not finished"
        assert (window.store._closed if whole_window else pane not in window.sessions) is (answer == QMessageBox.Yes)


@pytest.mark.parametrize("reason", ["another connection is stopping", "a recording cannot be finished"])
def test_tab_still_works_when_the_window_stays_open_because(pane, window, ui_workspace, qt_app, monkeypatch, reason):
    pane.worker.status.emit("Connected")
    with monkeypatch.context() as patch:
        if reason == "another connection is stopping":
            other = SessionPane(window, ui_workspace.hosts[2])
            window.sessions.append(other)
            patch.setattr(other, "stop_and_wait", lambda: False)
        else:
            def fail(*_):
                raise RecordingError("The recording operation failed.")
            patch.setattr(window.store, "finish_session", fail)
            patch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
        assert not window.close()
    pane.worker.status.emit("Disconnected")
    assert pane.state.text() == "Disconnected"
    pane.reconnect()
    pane.worker.status.emit("Connected")
    pane.worker.output.emit("still here")
    deadline = time.monotonic() + 5
    while "still here" not in terminal_text(pane) and time.monotonic() < deadline:
        qt_app.processEvents()
        time.sleep(0.005)
    assert "still here" in terminal_text(pane)
    assert window.store.read_output(pane.session_id) == ["still here"]


def test_tftp_folder_cannot_be_changed_while_it_is_served(window, tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        window.tftp_port.setValue(probe.getsockname()[1])
    window.tftp_root.setText(str(tmp_path))
    browse = window.tftp_root.parentWidget().findChild(QPushButton)
    controls = [window.tftp_root, browse, window.tftp_address, window.tftp_port]
    window.tftp_toggle.click()
    assert window.tftp_server and not any(control.isEnabled() for control in controls)
    window.tftp_toggle.click()
    assert not window.tftp_server and all(control.isEnabled() for control in controls)


def test_mac_app_states_the_oldest_macos_it_can_start_on():
    # Qt for Python 6.12 fails to load before macOS 15.4, without telling the user why.
    spec = Path(__file__).parents[1] / "PiNT Terminal.spec"
    assert "'LSMinimumSystemVersion': '15.4'" in spec.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["PiNT Terminal.spec", "PiNT Terminal Windows.spec"])
def test_packages_include_the_modules_asyncssh_loads_by_name(name):
    # Without them the packaged app cannot start, although it still runs from source.
    spec = Path(__file__).parents[1] / name
    assert "collect_submodules('asyncssh')" in spec.read_text(encoding="utf-8")


def test_ending_a_session_reads_no_recordings_while_another_page_is_open(pane, window, monkeypatch):
    pane.worker.output.emit("hello")
    reads, list_sessions = [], window.store.list_sessions
    monkeypatch.setattr(window.store, "list_sessions", lambda: reads.append(True) or list_sessions())
    pane.worker.ended.emit()
    assert not reads
    window.show_page(2)
    assert reads and window.record_view.toPlainText() == "hello"


def test_serial_reconnect_leaves_the_devices_screen_alone(pane):
    pane.host.protocol = "serial"
    pane.worker.output.emit("\x1b[?1049hmenu")
    pane.worker.status.emit("Connected")
    pane.drain_output()
    assert pane.terminal.screen.alternate and "menu" in terminal_text(pane)


def test_heavy_output_is_drawn_in_short_updates_without_losing_any(pane):
    lines = "".join(f"{number}\r\n" for number in range(30000))
    for start in range(0, len(lines), 65536):
        pane.worker.output.emit(lines[start:start + 65536])
    updates, longest = 0, 0
    while not pane._output_queue.empty() or pane._undrawn:
        start = time.process_time()
        pane.drain_output()
        longest = max(longest, time.process_time() - start)
        updates += 1
    assert updates > 5 and longest < 0.5
    assert terminal_text(pane) == lines.replace("\r\n", "\n").rstrip()


@pytest.mark.parametrize("approve", [False, True])
def test_terminal_changed_key_reconnects_only_after_approval(window, changed_key, monkeypatch, approve):
    host, change = changed_key
    monkeypatch.setattr(SessionWorker, "start", lambda _self: None)
    pane = SessionPane(window, host)
    window.sessions.append(pane)
    monkeypatch.setattr(window, "confirm_changed_key", lambda *_: approve)
    pane.worker.changed_host_key.emit(change)
    assert pane.approval_reconnect_timer.isActive() is approve
    pane.approval_reconnect_timer.stop()
    pane.closed_record = True
    pane.worker.changed_host_key.emit(change)
    assert not pane.approval_reconnect_timer.isActive()
    pane.closed_record = False


def test_disconnect_cancels_pending_key_approval_reconnect(window, changed_key, monkeypatch, qt_app):
    from PySide6.QtTest import QTest
    host, change = changed_key
    monkeypatch.setattr(SessionWorker, "start", lambda _self: None)
    pane = SessionPane(window, host)
    window.sessions.append(pane)
    original_worker = pane.worker
    prompts = []
    monkeypatch.setattr(window, "confirm_changed_key", lambda *_: prompts.append(change) or True)
    pane.worker.changed_host_key.emit(change)
    assert pane.approval_reconnect_timer.isActive()
    pane.disconnect()
    assert not pane.approval_reconnect_timer.isActive()
    pane.worker.changed_host_key.emit(change)
    QTest.qWait(250)
    assert prompts == [change]
    assert pane.worker is original_worker


@pytest.mark.parametrize("approve", [False, True])
def test_sftp_changed_key_uses_same_approval_and_requires_retry(window, changed_key, monkeypatch, approve):
    host, change = changed_key
    calls = []
    def confirm(profile, error):
        calls.append((profile, error))
        return approve
    monkeypatch.setattr(window, "confirm_changed_key", confirm)
    window.transfer_cancelled = False
    window.transfer_error(host, change)
    assert calls == [(host, change)]
    assert window.transfer_status.text() == ("Host key replaced. Connect again to continue." if approve else str(change))
    window.transfer_cancelled = True
    window.transfer_error(host, change)
    assert len(calls) == 1


def test_empty_groups_remain_visible_and_group_search_includes_children(window, ui_workspace):
    ui_workspace.groups.append(Group(name="Empty lab"))
    window.refresh_hosts()
    assert group_item(window, "Empty lab").childCount() == 0
    window.host_tree.setCurrentItem(group_item(window, "Empty lab"))
    assert window.selected_group().name == "Empty lab"
    assert window.selected_host() is None
    window.search.setText("Lab")
    assert window.host_tree.topLevelItemCount() == 2
    assert group_item(window, "Lab").childCount() == 2
    assert group_item(window, "Empty lab").childCount() == 0
    window.search.setText("192.0.2.2")
    assert window.host_tree.topLevelItemCount() == 1
    assert group_item(window, "Office").childCount() == 1


def test_device_dialog_defaults_to_group_credentials_and_allows_custom_override(qt_app, notices):
    groups = [Group(name="Lab", username="group-user", password="group-secret", key_path="group-key")]
    dialog = HostDialog(groups=groups, selected_group="Lab")
    dialog.name.setText("New switch")
    dialog.address.setText("192.0.2.8")
    assert dialog.group.currentText() == "Lab"
    assert dialog.credential_source.currentText() == "Use group credentials"
    assert not dialog.username.isEnabled()
    assert not dialog.password.isEnabled()
    assert not dialog.key.isEnabled()
    dialog.save()
    assert dialog.result() == QDialog.Accepted
    assert dialog.result_host.inherit_credentials
    assert dialog.result_host.group == "Lab"
    assert dialog.result_host.password != "group-secret"
    dialog.deleteLater()

    custom = HostDialog(host=Host(name="Custom switch", address="192.0.2.9", group="Lab",
                                  username="own-user", password=" own secret "), groups=groups)
    assert custom.credential_source.currentText() == "Custom credentials"
    assert custom.username.isEnabled()
    assert custom.password.text() == " own secret "
    custom.credential_source.setCurrentText("Use group credentials")
    assert not custom.username.isEnabled()
    custom.credential_source.setCurrentText("Custom credentials")
    assert custom.username.isEnabled()
    assert custom.password.text() == " own secret "
    custom.password.setText("")
    custom.save()
    assert not custom.result_host.inherit_credentials
    assert custom.result_host.username == "own-user"
    assert custom.result_host.password == ""
    custom.deleteLater()


def test_group_dialog_preserves_password_spaces_and_rejects_duplicate_names(qt_app, notices):
    groups = [Group(name="Lab")]
    dialog = GroupDialog(groups=groups)
    dialog.name.setText("Lab")
    dialog.save()
    assert dialog.result() != QDialog.Accepted
    assert notices
    dialog.name.setText(" Office ")
    dialog.username.setText(" operator ")
    dialog.password.setText(" keep secret spaces ")
    dialog.save()
    assert dialog.result() == QDialog.Accepted
    assert dialog.result_group.name == "Office"
    assert dialog.result_group.username == "operator"
    assert dialog.result_group.password == " keep secret spaces "
    dialog.deleteLater()


def test_group_create_rename_and_empty_delete_persist_without_changing_custom_devices(window, ui_workspace, monkeypatch):
    def create_group(dialog):
        dialog.name.setText("Bench")
        dialog.username.setText("bench-user")
        dialog.password.setText("bench-secret")
        dialog.save()
        return dialog.result()
    monkeypatch.setattr(GroupDialog, "exec", create_group)
    window.new_group()
    assert group_item(window, "Bench").childCount() == 0
    restored = Workspace.open(ui_workspace.path, "integration passphrase")
    assert next(group for group in restored.groups if group.name == "Bench").password == "bench-secret"

    window.host_tree.setCurrentItem(group_item(window, "Lab"))
    before = [(host.id, host.username, host.password, host.inherit_credentials) for host in ui_workspace.hosts]
    def rename_group(dialog):
        dialog.name.setText("Network lab")
        dialog.username.setText("new-group-user")
        dialog.password.setText("new-group-secret")
        dialog.save()
        return dialog.result()
    monkeypatch.setattr(GroupDialog, "exec", rename_group)
    window.edit_group()
    assert group_item(window, "Network lab").childCount() == 2
    assert ui_workspace.hosts[0].group == ui_workspace.hosts[2].group == "Network lab"
    assert [(host.id, host.username, host.password, host.inherit_credentials) for host in ui_workspace.hosts] == before
    restored = Workspace.open(ui_workspace.path, "integration passphrase")
    assert restored.hosts[0].group == "Network lab"

    window.host_tree.setCurrentItem(group_item(window, "Network lab"))
    window.delete_group()
    assert any(group.name == "Network lab" for group in ui_workspace.groups)
    window.host_tree.setCurrentItem(group_item(window, "Bench"))
    window.delete_group()
    assert all(group.name != "Bench" for group in ui_workspace.groups)
    restored = Workspace.open(ui_workspace.path, "integration passphrase")
    assert all(group.name != "Bench" for group in restored.groups)


def test_new_device_uses_selected_group_and_moving_it_updates_inherited_credentials(window, ui_workspace, monkeypatch):
    lab = next(group for group in ui_workspace.groups if group.name == "Lab")
    office = next(group for group in ui_workspace.groups if group.name == "Office")
    lab.username, lab.password = "lab-user", "lab-secret"
    office.username, office.password = "office-user", "office-secret"
    window.host_tree.setCurrentItem(group_item(window, "Lab"))
    def add_device(dialog):
        assert dialog.group.currentText() == "Lab"
        assert dialog.credential_source.currentText() == "Use group credentials"
        dialog.name.setText("Added device")
        dialog.address.setText("192.0.2.25")
        dialog.save()
        return dialog.result()
    monkeypatch.setattr(HostDialog, "exec", add_device)
    window.new_host()
    added = window.selected_host()
    assert added.name == "Added device"
    assert added.group == "Lab" and added.inherit_credentials
    assert ui_workspace.resolve_host(added).password == "lab-secret"
    def move_device(dialog):
        dialog.group.setCurrentText("Office")
        dialog.save()
        return dialog.result()
    monkeypatch.setattr(HostDialog, "exec", move_device)
    window.edit_host()
    moved = window.selected_host()
    assert moved.id == added.id
    assert moved.group == "Office" and moved.inherit_credentials
    assert ui_workspace.resolve_host(moved).password == "office-secret"
    assert device_item(window, moved).parent().data(0, Qt.UserRole) == "Office"
    restored = Workspace.open(ui_workspace.path, "integration passphrase")
    saved = next(host for host in restored.hosts if host.id == added.id)
    assert saved.group == "Office" and saved.inherit_credentials
    assert restored.resolve_host(saved).password == "office-secret"


def test_failed_group_rename_restores_devices_and_saved_credentials(window, ui_workspace, monkeypatch, notices):
    window.host_tree.setCurrentItem(group_item(window, "Lab"))
    saved_bytes = ui_workspace.path.read_bytes()
    original_hosts = [host.to_dict() for host in ui_workspace.hosts]
    original_groups = [group.to_dict() for group in ui_workspace.groups]
    def rename_group(dialog):
        dialog.name.setText("Unsaved lab")
        dialog.password.setText("unsaved secret")
        dialog.save()
        return dialog.result()
    def fail_save():
        raise OSError("simulated disk failure")
    monkeypatch.setattr(GroupDialog, "exec", rename_group)
    with monkeypatch.context() as scoped:
        scoped.setattr(ui_workspace, "save", fail_save)
        window.edit_group()
    assert [host.to_dict() for host in ui_workspace.hosts] == original_hosts
    assert [group.to_dict() for group in ui_workspace.groups] == original_groups
    assert ui_workspace.path.read_bytes() == saved_bytes
    assert notices and "simulated disk failure" in notices[-1][1]


def test_details_identify_credential_source_without_showing_password(window, ui_workspace):
    group = next(group for group in ui_workspace.groups if group.name == "Lab")
    group.username, group.password = "group-user", "never-display-this-secret"
    host = ui_workspace.hosts[0]
    host.inherit_credentials = True
    window.refresh_hosts()
    window.host_tree.setCurrentItem(device_item(window, host))
    assert "group-user" in window.detail_body.toPlainText()
    assert "group" in window.detail_body.toPlainText().casefold()
    assert "never-display-this-secret" not in window.detail_body.toPlainText()
    host.inherit_credentials = False
    host.username = "custom-user"
    window.update_details()
    assert "custom-user" in window.detail_body.toPlainText()
    assert "custom" in window.detail_body.toPlainText().casefold()
    assert "private-password" not in window.detail_body.toPlainText()


def test_terminal_credentials_are_snapshotted_per_tab_without_mutating_profile(window, ui_workspace, monkeypatch):
    group = next(group for group in ui_workspace.groups if group.name == "Lab")
    group.username, group.password, group.key_path = "group-user", "group-secret", "group-key"
    host = ui_workspace.hosts[0]
    host.inherit_credentials = True
    original = host.to_dict()
    monkeypatch.setattr(SessionWorker, "start", lambda _self: None)
    def open_pane(profile):
        pane = SessionPane(window, profile)
        window.sessions.append(pane)
        window.session_tabs.addTab(pane, profile.name)
        return pane
    pane = open_pane(host)
    first = pane.worker.host
    assert (first.username, first.password, first.key_path) == ("group-user", "group-secret", "group-key")
    assert host.to_dict() == original
    group.password = "rotated-secret"
    pane.reconnect()
    assert pane.worker.host.password == "group-secret"
    assert open_pane(host).worker.host.password == "rotated-secret"
    assert host.password == "private-password"
    custom = replace(host, inherit_credentials=False, username="custom-user", password="")
    ui_workspace.hosts[0] = custom
    assert open_pane(custom).worker.host.password == ""
    ui_workspace.hosts = [saved for saved in ui_workspace.hosts if saved.group != "Lab"]
    ui_workspace.groups.remove(group)
    pane.reconnect()
    assert pane.worker.host.username == "group-user"
    assert pane.worker.host.password == "group-secret"
    assert pane.worker.host.address == host.address


@pytest.mark.asyncio
async def test_file_operations_use_group_defaults_and_device_overrides(window, ui_workspace, qt_app, monkeypatch):
    group = next(group for group in ui_workspace.groups if group.name == "Office")
    group.username, group.password, group.key_path = "file-user", "file-secret", "file-key"
    host = ui_workspace.hosts[1]
    host.inherit_credentials = True
    window.transfer_hosts.setCurrentIndex(window.transfer_hosts.findData(host.id))
    received = []
    completed = []
    class LocalClient:
        def __init__(self, effective_host, _known_hosts_path):
            self.host = effective_host
            received.append(effective_host)
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
    monkeypatch.setattr("pint_terminal.app.TransferClient", LocalClient)
    window.run_transfer(lambda client, _progress: client.host.username, completed.append, "Checking credentials")
    await pump_until(qt_app, lambda: bool(completed) and not window.jobs)
    assert completed == ["file-user"]
    assert (received[0].password, received[0].key_path) == ("file-secret", "file-key")
    assert host.password == ""
    group.password = "changed-secret"
    assert received[0].password == "file-secret"
    host.inherit_credentials = False
    host.username = "custom-file-user"
    host.password = ""
    window.run_transfer(lambda client, _progress: client.host.username, completed.append, "Checking override")
    await pump_until(qt_app, lambda: len(completed) == 2 and not window.jobs)
    assert completed[-1] == "custom-file-user"
    assert received[-1].password == received[-1].key_path == ""


def test_recordings_page_paginates_persistent_output(window, ui_workspace, qt_app):
    session_id = window.store.start_session(ui_workspace.hosts[0])
    with window.store.transaction():
        for index in range(105):
            window.store.append_output(session_id, f"\x1b[32mrow {index:03d}\x1b[0m\r\n")
        window.store.finish_session(session_id, "Disconnected")
    window.show_page(2)
    window.records.selectRow(0)
    assert "row 000" in window.record_view.toPlainText()
    assert "row 099" in window.record_view.toPlainText()
    assert "row 100" not in window.record_view.toPlainText()
    assert "\x1b" not in window.record_view.toPlainText()
    window.read_record_page(1)
    assert "row 100" in window.record_view.toPlainText()
    assert "row 104" in window.record_view.toPlainText()
    assert not window.record_next.isEnabled()
    assert window.record_prev.isEnabled()
    window.close()
    qt_app.processEvents()
    with RecordStore(ui_workspace.recordings_path, ui_workspace.key) as reopened:
        assert reopened.output_count(session_id) == 105
        assert reopened.list_sessions()[0]["status"] == "Disconnected"


def test_one_damaged_recording_leaves_the_rest_usable(window, ui_workspace, notices, monkeypatch, tmp_path, qt_app):
    sessions = [window.store.start_session(host) for host in ui_workspace.hosts]
    for session_id in sessions:
        window.store.append_output(session_id, "interface up\r\n")
    with window.store.transaction():
        connection = window.store._connection
        connection.execute("UPDATE sessions SET payload=? WHERE id=?", (b"x" * 40, sessions[0]))
        connection.execute("UPDATE outputs SET payload=? WHERE session_id=?", (b"x" * 40, sessions[1]))
    window.show_page(2)
    rows = {window.records.item(row, 0).text(): window.records.item(row, 2).text() for row in range(window.records.rowCount())}
    assert len(rows) == 3 and rows["Damaged recording"] == "Unknown"
    window.select_records([sessions[2]])
    assert window.record_view.toPlainText() == "interface up\n"
    # The text of the last recording must not appear under the damaged one.
    window.select_records([sessions[1]])
    assert notices[-1][0] == "Recording" and not window.record_view.toPlainText()
    window.archive_query.setText("interface")
    window.search_archive()
    while window.archive_timer.isActive():
        window.advance_archive_search()
    assert window.archive_status.text() == "2 matching recordings • 1 could not be read"

    exported = tmp_path / "export.pintbundle"
    monkeypatch.setattr(window, "include_recordings", lambda: True)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(exported), ""))
    window.export_workspace()
    title, text = notices[-1]
    assert title == "Damaged recordings left out" and "still in this workspace" in text
    assert "Damaged recording, started Unknown" in text and f"{ui_workspace.hosts[1].name}, started " in text
    assert QApplication.overrideCursor() is None
    restored = Workspace.import_bundle(exported, tmp_path / "restored.pint", "integration passphrase")
    with RecordStore(restored.recordings_path, restored.key) as store:
        assert [session["id"] for session in store.list_sessions()] == [sessions[2]]


@pytest.mark.parametrize("existing", [True, False])
def test_raw_export_never_leaves_half_a_transcript(window, ui_workspace, notices, monkeypatch, tmp_path, existing):
    session = window.store.start_session(ui_workspace.hosts[0])
    with window.store.transaction():
        for index in range(102):
            window.store.append_output(session, f"résultat {index}\r\n")
        # The first page reads normally. The next one has a gap.
        window.store._connection.execute("DELETE FROM outputs WHERE session_id=? AND position=100", (session,))
    window.show_page(2)
    export = tmp_path / "export"
    export.mkdir()
    target = export / "tracé.log"
    if existing:
        target.write_bytes(b"last good transcript")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    window.export_record()
    assert notices[-1][0] == "Export failed" and "missing" in notices[-1][1]
    if existing:
        assert target.read_bytes() == b"last good transcript"
    assert list(export.iterdir()) == ([target] if existing else [])


def test_transcript_export_cannot_replace_the_open_workspace_file(window, ui_workspace, notices, monkeypatch):
    session = window.store.start_session(ui_workspace.hosts[0])
    window.store.append_output(session, "synthetic output")
    window.show_page(2)
    target = ui_workspace.path
    original = target.read_bytes()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    try:
        window.export_record()
        assert target.read_bytes() == original
        assert notices[-1][0] == "Export failed" and "separate location" in notices[-1][1]
    finally:
        if target.read_bytes() != original:
            target.write_bytes(original)


def test_failed_export_is_reported(window, notices, monkeypatch, tmp_path):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(window.workspace.path), ""))
    window.export_workspace()
    assert notices[-1] == ("Export failed", "Choose a separate location for the portable bundle.")
    assert window.statusBar().currentMessage() == "Export failed."
    assert QApplication.overrideCursor() is None


def test_pasted_line_break_is_left_out_of_a_new_passphrase(qt_app, monkeypatch, tmp_path):
    answers = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: (answers.pop(0), True))
    answers[:] = ["kettle orbit mango\n", "kettle orbit mango"]
    assert ask_password(None, "New workspace", True) == "kettle orbit mango"
    answers[:] = ["elevenchars\n", "elevenchars\n"]
    with pytest.raises(ValueError, match="at least 12"):
        ask_password(None, "New workspace", True)
    answers[:] = ["kettle orbit mango", "kettle orbit mangoes"]
    with pytest.raises(ValueError, match="do not match"):
        ask_password(None, "New workspace", True)


@pytest.mark.parametrize("text", [
    "aaaaaaaaaaaa", "password1234", "P@ssw0rd2026!", "123456789012", "abcabcabcabc", "qwertyuiop12", "adminadmin12",
    "Welcome12345", "PiNT Terminal", "cisco cisco cisco", "a1a1a1a1a1a1", "            ", "Letmein!!!!!!!!", "0987654321qwerty",
    "1qaz2wsx3edc", "Summer2026!!"])
def test_easily_guessed_passphrase_is_refused(qt_app, monkeypatch, text):
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: (text, True))
    with pytest.raises(ValueError, match="easy to guess"):
        ask_password(None, "New workspace", True)
    # A workspace that already has one must still open.
    assert ask_password(None, "Unlock workspace") == text


@pytest.mark.parametrize("text", ["integration passphrase", "kettle orbit mango", "x7Kp2mQ9vLw4", "9f1c-4b7e-20d8", "Tuesday-otters-1987",
                                  "пять зелёных чайников", "山田太郎の青い自転車と猫"])
def test_reasonable_passphrase_is_accepted(qt_app, monkeypatch, text):
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: (text, True))
    assert ask_password(None, "New workspace", True) == text


def shown(text):
    document = QtGui.QTextDocument()
    document.setHtml(text) if QtGui.Qt.mightBeRichText(text) else document.setPlainText(text)
    return document.toPlainText()


def test_names_are_never_shown_as_html(window, ui_workspace, notices, monkeypatch, tmp_path):
    name, address = '<img src="file:///picture.png">Core & <b>edge</b>', "<img/src='file:///picture.png'>"
    questions = []
    monkeypatch.setattr(QMessageBox, "question", lambda _parent, _title, text, *_: questions.append(shown(text)) or QMessageBox.No)
    host = Host(name=name, address=address, group=name)
    ui_workspace.groups[:] = [Group(name)]
    ui_workspace.hosts[:] = [host]
    window.refresh_hosts()
    group_row = window.host_tree.topLevelItem(0)
    tips = [group_row.toolTip(0), group_row.child(0).toolTip(0), group_row.child(0).toolTip(1)]
    assert [shown(tip) for tip in tips] == [f"{name}: select to edit shared credentials", f"{name}\nCustom credentials", address]
    window.select_vault_item(host.id, "host")
    window.delete_host()
    window.confirm_key(host, "SHA256:synthetic", "")
    ui_workspace.hosts.clear()
    window.refresh_hosts()
    window.select_vault_item(name, "group")
    window.delete_group()
    assert name in questions[0] and f"{address}:22" in questions[1] and name in questions[2] and len(questions) == 3
    session = window.store.start_session(host)
    window.store.append_output(session, "synthetic")
    with window.store.transaction():
        window.store._connection.execute("UPDATE outputs SET payload=? WHERE session_id=?", (b"x" * 40, session))
    monkeypatch.setattr(window, "include_recordings", lambda: True)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(tmp_path / "moved.pintbundle"), ""))
    window.export_workspace()
    assert notices[-1][0] == "Damaged recordings left out" and name in shown(notices[-1][1])


def test_unfinished_transcript_is_cleared_at_the_next_launch(qt_app, notices, ui_workspace, monkeypatch, tmp_path):
    settings = QSettings(str(tmp_path / "user.ini"), QSettings.IniFormat)
    exports = tmp_path / "exports"
    exports.mkdir()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(exports / "session.log"), ""))
    first = MainWindow(ui_workspace, settings=settings)
    session = first.store.start_session(ui_workspace.hosts[0])
    first.store.append_output(session, "synthetic secret")
    first.show_page(2)
    read, left = first.store.read_output, []

    def stopped_part_way(*args):
        folder, = exports.iterdir()
        left.append((folder, QSettings(settings.fileName(), QSettings.IniFormat).value(EXPORT_KEY)))
        return read(*args)
    monkeypatch.setattr(first.store, "read_output", stopped_part_way)
    first.export_record()
    assert left == [(left[0][0], str(left[0][0]))]
    assert list(exports.iterdir()) == [exports / "session.log"] and not settings.contains(EXPORT_KEY)
    first.close()

    # Leave what a crash would, beside a folder that is not PiNT's.
    folder, other = left[0][0], exports / "accounts"
    for place in (folder, other):
        place.mkdir()
        (place / "tmpabcdefgh").write_text("part of a transcript")
    for noted, kept in ((folder, [other, exports / "session.log"]), (other, [other, exports / "session.log"]),
                        (exports / ".pint-missing", [other, exports / "session.log"])):
        settings.setValue(EXPORT_KEY, str(noted))
        window = MainWindow(ui_workspace, settings=settings)
        window.close()
        assert sorted(exports.iterdir()) == kept and not settings.contains(EXPORT_KEY)
    assert (other / "tmpabcdefgh").exists()


def test_recordings_render_edits_and_pager_cleanup_without_changing_raw_data(window, ui_workspace, qt_app, monkeypatch, tmp_path):
    session_id = window.store.start_session(ui_workspace.hosts[0])
    pager = "--More--, next page: Space, quit: Control-c"
    chunks = [
        "switch# show int eth 1/2\b \b1\r\n",
        "Status: bad\rStatus: up\x1b[K\r\n",
        pager, "\b \b" * len(pager),
        "  0 errors\x07\x00\r\n",
        "\x1b]0;device title", "\x07switch# café",
    ]
    for chunk in chunks:
        window.store.append_output(session_id, chunk)
    window.store.finish_session(session_id, "Disconnected")
    # The fix must work for already-saved recordings when the app is reopened.
    window.close()
    qt_app.processEvents()
    reopened = MainWindow(ui_workspace)
    try:
        reopened.show_page(2)
        expected = "switch# show int eth 1/1\nStatus: up\n  0 errors\nswitch# café"
        assert reopened.record_view.toPlainText() == expected
        assert reopened.store.read_output(session_id) == chunks
        exported = tmp_path / "raw-session.log"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(exported), ""))
        reopened.export_record()
        assert exported.read_bytes().decode("utf-8") == "".join(chunks)
    finally:
        reopened.close()
        reopened.deleteLater()
        qt_app.processEvents()


def test_recordings_keep_control_state_across_pages_and_refresh(window, ui_workspace):
    session_id = window.store.start_session(ui_workspace.hosts[0])
    for index in range(99):
        window.store.append_output(session_id, f"row {index:03d}\r\n")
    window.store.append_output(session_id, "switch# wrong\r\x1b[")
    window.store.append_output(session_id, "2Kswitch# right\r\n\x1b]0;hidden title")
    window.store.append_output(session_id, "\x07done\r\n")
    window.store.finish_session(session_id, "Disconnected")
    window.show_page(2)
    assert window.record_view.toPlainText().endswith("switch# wrong")
    reads = []
    read_output = window.store.read_output
    def tracked_read(sid, offset=0, limit=200):
        reads.append((offset, limit))
        return read_output(sid, offset, limit)
    window.store.read_output = tracked_read
    window.read_record_page(1)
    assert window.record_view.toPlainText() == "switch# right\ndone\n"
    assert reads == [(100, 100)]  # Forward paging continues without rereading history.
    window.read_record_page(-1)
    assert window.record_view.toPlainText().endswith("switch# wrong")
    window.read_record_page(1)
    window.read_record_page(0)
    assert window.record_view.toPlainText() == "switch# right\ndone\n"
    assert all(limit <= 100 for _, limit in reads)


async def pump_until(qt_app, predicate, timeout=6):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("Qt transport integration did not reach the expected state.")
        qt_app.processEvents()
        await asyncio.sleep(0.01)
    qt_app.processEvents()


def test_serial_device_details_search_and_transfer_exclusion(window, ui_workspace):
    host = Host(name="Rack console", protocol="serial", address="COM11", group="Lab",
                baud_rate=115200, flow_control="rtscts")
    ui_workspace.hosts.append(host)
    window.refresh_hosts()
    window.select_vault_item("Lab", "group")
    assert "Serial consoles" in window.detail_body.toPlainText()
    window.search.setText("serial")
    assert group_item(window, "Lab").childCount() == 1
    window.host_tree.setCurrentItem(device_item(window, host))
    assert window.selected_host() == host and window.transfer_hosts.findData(host.id) == -1
    details = window.detail_body.toPlainText()
    assert all(text in details for text in ("COM11", "115200", "8N1", "RTS/CTS"))
    assert "Password" not in details and "credentials" not in details
    assert window.connect_button.text() == "Connect"


@pytest.mark.asyncio
async def test_serial_quick_connect_from_empty_vault(window, ui_workspace, qt_app, notices, monkeypatch):
    from unittest.mock import Mock
    from serial.tools.list_ports_common import ListPortInfo
    from pint_terminal.dialogs import SerialQuickConnectDialog

    ui_workspace.hosts.clear()
    ui_workspace.groups.clear()
    window.refresh_hosts()
    port = ListPortInfo("COM11", skip_link_detection=True)
    port.description = "USB serial adapter"
    scan = Mock(return_value=[port])
    monkeypatch.setattr("pint_terminal.serial_ports.list_ports.comports", scan)
    adapter = Mock()
    adapter.read.return_value = b""
    opener = Mock(return_value=adapter)
    monkeypatch.setattr("pint_terminal.transport.serial.Serial", opener)
    window.demo = True
    window.serial_button.click()
    assert not window.sessions and not scan.called
    window.demo = False
    monkeypatch.setattr(SerialQuickConnectDialog, "exec", lambda self: QDialog.Rejected)
    window.serial_button.click()
    assert not window.sessions and not opener.called

    def choose(dialog):
        assert dialog.serial_port.currentText() == ""
        dialog.serial_port.setCurrentIndex(0)
        dialog.profile.setCurrentText("115200 8N1")
        dialog.save()
        return dialog.result()

    monkeypatch.setattr(SerialQuickConnectDialog, "exec", choose)
    window.serial_button.click()
    pane = window.session_tabs.currentWidget()
    assert pane and window.pages.currentIndex() == 1
    await pump_until(qt_app, lambda: pane.state.text() == "Connected")
    assert opener.call_args.kwargs["port"] == "COM11" and opener.call_args.kwargs["baudrate"] == 115200
    assert "COM11" in window.session_tabs.tabToolTip(0)
    assert not ui_workspace.hosts and not ui_workspace.groups and not adapter.write.called
    window.close_session(0)
    assert not notices and not window.sessions
    adapter.close.assert_called_once()


@pytest.mark.skipif(sys.platform != "darwin", reason="Uses a macOS pseudo-terminal as a serial adapter")
@pytest.mark.asyncio
async def test_saved_serial_console_round_trip(window, ui_workspace, qt_app, notices, monkeypatch):
    from PySide6.QtTest import QTest
    from serial.tools.list_ports_common import ListPortInfo

    master, slave = os.openpty()
    try:
        os.set_blocking(master, False)
        device = os.ttyname(slave)
        monkeypatch.setattr("pint_terminal.serial_ports.list_ports.comports", lambda: [ListPortInfo(device)])
        group = ui_workspace.find_group("Lab")
        group.username, group.password = "lab-user", "lab-password"
        host = Host(name="Bench console", protocol="serial", address=device, group=group.name)
        ui_workspace.hosts.append(host)
        ui_workspace.save()
        window.refresh_hosts()
        window.select_vault_item(host.id, "host")
        window.show()
        window.activateWindow()
        window.connect_selected()
        assert not notices
        pane = window.session_tabs.currentWidget()
        assert not pane.host.username and not pane.host.password
        session_id = pane.session_id

        async def exchange(prompt, command):
            await pump_until(qt_app, lambda: pane.state.text() == "Connected")
            data = f"\x1b[5n{prompt}\r\n"
            assert os.write(master, data.encode()) == len(data.encode())
            await pump_until(qt_app, lambda: prompt in "\n".join(pane.terminal.screen.display))
            pane.terminal.setFocus()
            QTest.keyClicks(pane.terminal, command)
            QTest.keyClick(pane.terminal, Qt.Key_Return)
            received = bytearray()

            def got_return():
                try:
                    received.extend(os.read(master, 4096))
                except BlockingIOError:
                    pass
                return b"\r" in received

            await pump_until(qt_app, got_return)
            # No group login, terminal status response or input from a prior session.
            assert received == command.encode() + b"\r"
            return data

        output = await exchange("Synthetic console login", "operator")
        pane.disconnect_button.click()
        await pump_until(qt_app, lambda: not pane.worker.isRunning() and
                         window.store.list_sessions()[0]["ended"] is not None)
        pane.terminal.input_ready.emit("stale input\r")
        pane.reconnect_button.click()
        output += await exchange("Synthetic switch ready", "show version")
        assert "".join(window.store.read_output(session_id)) == output
        assert window.close()
        qt_app.processEvents()
        assert b"Synthetic switch ready" not in ui_workspace.recordings_path.read_bytes()
        with RecordStore(ui_workspace.recordings_path, ui_workspace.key) as reopened:
            assert "".join(reopened.read_output(session_id)) == output
            session, = reopened.list_sessions()
            assert session["protocol"] == "serial" and session["address"] == device
            assert session["ended"] is not None
        assert not notices
    finally:
        if not window.store._closed:
            window.close()
        os.close(slave)
        os.close(master)


@pytest.mark.asyncio
async def test_session_pane_telnet_records_real_output_and_history(window, ui_workspace, qt_app, notices):
    shell_closed = asyncio.Event()
    async def shell(reader, writer):
        try:
            writer.write("".join(f"loopback row {index:03d}\r\n" for index in range(60)))
            await writer.drain()
            await reader.read()
        finally:
            writer.close()
            shell_closed.set()
    server = await telnetlib3.create_server(host="127.0.0.1", port=0, shell=shell, connect_maxwait=0.1)
    host = Host(name="Local Telnet", address="127.0.0.1", protocol="telnet", port=server.sockets[0].getsockname()[1], auto_reconnect=False)
    pane = SessionPane(window, host)
    window.sessions.append(pane)
    window.session_tabs.addTab(pane, host.name)
    try:
        await pump_until(qt_app, lambda: window.store.output_count(pane.session_id) > 0 and pane.terminal.history_count > 0)
        assert "loopback row 059" in "".join(window.store.read_output(pane.session_id))
        assert "loopback row 000" in "".join(cell["data"] for cell in window.store.read_lines(pane.session_id, 0, 1)[0])
        assert window.store.list_sessions()[0]["status"] == "Connected"
        pane.disconnect()
        await pump_until(qt_app, lambda: not pane.worker.isRunning() and window.store.list_sessions()[0]["ended"] is not None)
        assert not notices
        window.close()
        qt_app.processEvents()
        with RecordStore(ui_workspace.recordings_path, ui_workspace.key) as reopened:
            assert "loopback row 059" in "".join(reopened.read_output(pane.session_id))
    finally:
        if pane.worker.isRunning():
            pane.stop_and_wait()
        server.close()
        await server.wait_closed()
        await asyncio.wait_for(shell_closed.wait(), 2)


@pytest.mark.asyncio
async def test_transport_output_survives_close_before_gui_delivery(window, ui_workspace, qt_app, notices):
    emitted = threading.Event()
    async def shell(_reader, writer):
        writer.write("persist before GUI delivery\r\n")
        await writer.drain()
        writer.close()
    server = await telnetlib3.create_server(host="127.0.0.1", port=0, shell=shell, connect_maxwait=0.1)
    host = Host(name="Fast Telnet", address="127.0.0.1", protocol="telnet", port=server.sockets[0].getsockname()[1], auto_reconnect=False)
    pane = SessionPane(window, host)
    window.sessions.append(pane)
    window.session_tabs.addTab(pane, host.name)
    pane.worker.output.connect(lambda _data: emitted.set(), Qt.DirectConnection)
    try:
        deadline = time.monotonic() + 6
        # Run the server loop while intentionally withholding GUI event delivery.
        while not emitted.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert emitted.is_set()
        window.close()
        qt_app.processEvents()
        with RecordStore(ui_workspace.recordings_path, ui_workspace.key) as reopened:
            assert "persist before GUI delivery" in "".join(reopened.read_output(pane.session_id))
            assert reopened.list_sessions()[0]["ended"] is not None
        assert not notices
    finally:
        if pane.worker.isRunning():
            pane.stop_and_wait()
        server.close()
        await server.wait_closed()
