"""Build a Windows release with the pinned runtime and synthetic acceptance checks."""
from pathlib import Path
import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import sqlite3
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import tomllib


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "artifacts/windows-release"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_logged(args, name, *, env=None, timeout=900):
    path = EVIDENCE / name
    with path.open("w", encoding="utf-8") as stream:
        result = subprocess.run(args, cwd=ROOT, env=env, stdout=stream,
                                stderr=subprocess.STDOUT, timeout=timeout)
    print(path.read_text(encoding="utf-8", errors="replace")[-8000:], flush=True)
    result.check_returncode()


def check_runtime():
    from PySide6.QtCore import qVersion
    assert sys.platform == "win32" and struct.calcsize("P") == 8
    assert sys.version_info[:3] == (3, 14, 8), sys.version
    installed = {}
    for line in (ROOT / "requirements-verified-windows.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            name, expected = line.split("==")
            installed[name] = importlib.metadata.version(name)
            assert installed[name] == expected, (name, installed[name], expected)
    components = json.loads((ROOT / "third_party/components.json").read_text())
    expected_native = {item["name"]: item["version"] for item in components if "Windows" in item["platforms"]}
    assert platform.python_version() == expected_native["CPython"]
    assert qVersion() == expected_native["Qt runtime"]
    assert ssl.OPENSSL_VERSION.split()[1] == expected_native["OpenSSL"], ssl.OPENSSL_VERSION
    assert sqlite3.sqlite_version == expected_native["SQLite"], sqlite3.sqlite_version
    return {"python": platform.python_version(), "openssl": ssl.OPENSSL_VERSION,
            "sqlite": sqlite3.sqlite_version, "qt": qVersion(), "packages": installed}


def source_manifest():
    paths = [ROOT / name for name in ("LICENSE", "run.py", "pyproject.toml", "PiNT Terminal Windows.spec",
             "requirements-verified-windows.txt", ".github/workflows/release-windows.yml")]
    paths += [Path(__file__).resolve()]
    paths += list((ROOT / "pint_terminal").glob("*.py"))
    paths += list((ROOT / "tests").glob("test_*.py"))
    paths += list((ROOT / "pint_terminal/assets").glob("*"))
    paths += [path for path in (ROOT / "third_party").rglob("*") if path.is_file()]
    return {path.relative_to(ROOT).as_posix(): digest(path) for path in sorted(paths) if path.is_file()}


def native_v040(window, app, folder):
    """Exercise the released controls with native Qt events and synthetic data."""
    from PySide6.QtCore import QMimeData, QTimer, Qt
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox
    from pint_terminal.app import SessionPane, selected_data

    def wait_until(condition):
        deadline = time.monotonic() + 10
        while not condition():
            assert time.monotonic() < deadline, "Native control did not finish"
            QTest.qWait(10)
        QTest.qWait(80)

    def shortcut(widget, key):
        combination = QKeySequence(key)[0]
        if sys.platform == "win32":
            assert combination.keyboardModifiers() == Qt.ControlModifier
        QTest.keyClick(widget, combination.key(), combination.keyboardModifiers())

    def capture(name):
        QTest.qWait(100)
        assert window.grab().save(str(EVIDENCE / name))

    window.resize(1100, 720)
    pane = SessionPane(window, window.workspace.hosts[0], demo=True)
    window.sessions.append(pane)
    window.session_tabs.addTab(pane, "Synthetic terminal")
    window.show_page(1)
    window.activateWindow()
    pane.terminal.setFocus()
    QTest.qWait(100)
    inputs = []
    pane.terminal.input_ready.connect(inputs.append)
    pane.terminal.set_connected(True)
    shortcut(pane.terminal, QKeySequence.Find)
    assert pane.find_bar.isVisible() and pane.find_input.hasFocus()
    QTest.keyClicks(pane.find_input, "Gi1/0")
    wait_until(lambda: not pane.terminal._find_timer.isActive())
    first = pane.terminal._selection_start
    assert pane.terminal.selected_text() == "Gi1/0"
    QTest.keyClick(pane.find_input, Qt.Key_Return)
    wait_until(lambda: not pane.terminal._find_timer.isActive())
    assert pane.terminal._selection_start > first
    QTest.keyClick(pane.find_input, Qt.Key_Return, Qt.ShiftModifier)
    wait_until(lambda: not pane.terminal._find_timer.isActive())
    assert pane.terminal._selection_start == first
    capture("terminal-find.png")
    QTest.keyClick(pane.find_input, Qt.Key_Escape)
    assert pane.find_bar.isHidden()
    shortcut(pane.terminal, QKeySequence.SelectAll)
    assert "Local demonstration" in pane.terminal.selected_text()
    assert "Gi1/0/4" in pane.terminal.selected_text()
    assert not inputs, inputs
    pane.terminal.set_connected(False)

    session = window.store.start_session(window.workspace.hosts[0])
    chunks = [f"row {index:03d}\r\n" for index in range(205)]
    chunks[202] = "caf\u00e9 target device\r\n"
    with window.store.transaction():
        for chunk in chunks:
            window.store.append_output(session, chunk)
        window.store.finish_session(session, "Synthetic acceptance")
    window.show_page(2)
    # selectRow() would follow the Ctrl key from the last shortcut and could clear the selection.
    window.select_records([session])
    assert window.current_record() == session
    assert "row 000" in window.record_view.toPlainText()
    assert "target device" not in window.record_view.toPlainText()
    window.record_view.setFocus()
    shortcut(window.record_view, QKeySequence.Find)
    assert window.record_find_bar.isVisible()
    window.record_find.setText("target device")
    QTest.keyClick(window.record_find, Qt.Key_Return)
    wait_until(lambda: window.record_view._task is None)
    assert window.record_offset == 200
    assert window.record_view.textCursor().selectedText() == "target device"
    capture("recording-find.png")
    QTest.keyClick(window.record_find, Qt.Key_Escape)
    assert window.record_find_bar.isHidden()

    clipboard = app.clipboard()
    previous_clipboard = QMimeData()
    previous = clipboard.mimeData()
    if previous is not None:
        for mime_type in previous.formats():
            previous_clipboard.setData(mime_type, previous.data(mime_type))
    try:
        shortcut(window.record_view, QKeySequence.SelectAll)
        assert window.record_view.all_selected
        shortcut(window.record_view, QKeySequence.Copy)
        wait_until(lambda: window.record_view._task is None)
        assert clipboard.text() == "".join(chunks).replace("\r\n", "\n")
        assert "row 000" not in window.record_view.toPlainText()
    finally:
        if previous_clipboard.formats():
            clipboard.setMimeData(previous_clipboard)
        else:
            clipboard.clear()

    window.show_page(3)
    folder = Path(folder).resolve()
    older, newer = folder / "older.cfg", folder / "newer.cfg"
    older.write_text("synthetic old configuration", encoding="utf-8")
    newer.write_text("synthetic new configuration", encoding="utf-8")
    os.utime(older, (1700000000, 1700000000))
    os.utime(newer, (1796200000, 1796200000))
    window.local_path.setText(str(folder))
    window.list_local()
    window.local_files.sortByColumn(2, Qt.AscendingOrder)
    assert window.local_files.item(0, 0).text() == ".."
    local_names = [window.local_files.item(row, 0).text() for row in range(window.local_files.rowCount())]
    assert local_names.index(older.name) < local_names.index(newer.name)
    window.local_files.sortByColumn(2, Qt.DescendingOrder)
    assert window.local_files.item(0, 0).text() == ".."
    local_names = [window.local_files.item(row, 0).text() for row in range(window.local_files.rowCount())]
    assert local_names.index(newer.name) < local_names.index(older.name)
    entries = [dict(name="newer.cfg", is_dir=False, size=42, modified=1796200000),
               dict(name="older.cfg", is_dir=False, size=100, modified=1700000000),
               dict(name="Legacy folder", is_dir=True, size=0, modified=None)]
    window.populate_file_table(window.remote_files, entries)
    window.remote_files.sortByColumn(2, Qt.AscendingOrder)
    assert [window.remote_files.item(row, 0).text() for row in range(3)] == ["older.cfg", "newer.cfg", "Legacy folder"]
    window.remote_files.setCurrentCell(0, 0)
    window.remote_files.sortByColumn(2, Qt.DescendingOrder)
    assert [window.remote_files.item(row, 0).text() for row in range(3)] == ["newer.cfg", "older.cfg", "Legacy folder"]
    assert selected_data(window.remote_files)["name"] == "older.cfg"
    capture("file-dates.png")

    for row in range(window.local_files.rowCount()):
        if window.local_files.item(row, 0).text() == newer.name:
            window.local_files.setCurrentCell(row, 0)
            break
    assert selected_data(window.local_files) == str(newer)
    original_run, original_demo = window.run_transfer, window.demo
    state = {"existing": None, "uploads": []}

    class SyntheticTransfer:
        def remote_entry(self, remote):
            assert remote == "./newer.cfg", remote
            return state["existing"]

        def upload(self, local, remote, _progress, *, overwrite):
            assert local == str(newer) and remote == "./newer.cfg"
            state["uploads"].append(overwrite)

    client = SyntheticTransfer()
    window.run_transfer = lambda operation, completed, _description: completed(operation(client, lambda *_: None))
    try:
        window.demo = False  # Only the synthetic adapter above can receive transfers.
        for existing, answer, expected_uploads, expected_prompts in (
                (None, QMessageBox.No, [False], 0),
                ({"name": newer.name, "is_dir": False}, QMessageBox.No, [], 1),
                ({"name": newer.name, "is_dir": False}, QMessageBox.Yes, [True], 1),
                ({"name": newer.name, "is_dir": True}, QMessageBox.Yes, [], 0)):
            state.update(existing=existing, uploads=[])
            errors, prompts = [], []
            timer = QTimer(window)
            timer.setInterval(50)

            def answer_prompt():
                prompt = app.activeModalWidget()
                if prompt is None:
                    return
                timer.stop()
                try:
                    assert isinstance(prompt, QMessageBox), type(prompt)
                    assert prompt.defaultButton() == prompt.button(QMessageBox.No), "Replacement default must be No"
                    assert sys.platform != "win32" or prompt.windowTitle() == "Replace remote file?", prompt.windowTitle()
                    assert "newer.cfg" in prompt.text(), prompt.text()
                    assert prompt.grab().save(str(EVIDENCE / "upload-replacement.png"))
                    prompts.append(True)
                    prompt.button(answer).click()
                except Exception as exc:
                    errors.append(exc)
                    prompt.reject()

            timer.timeout.connect(answer_prompt)
            timer.start()
            window.upload_file()
            timer.stop()
            timer.deleteLater()
            assert not errors, errors
            assert len(prompts) == expected_prompts, prompts
            assert state["uploads"] == expected_uploads, state["uploads"]
    finally:
        window.demo = original_demo
        window.run_transfer = original_run
    print("Native v0.4 terminal/recording shortcuts, full recording copy, date sorting and upload approval passed", flush=True)


def native_v050(window, app, folder):
    """Check the new shell and controls without an external host or file handler."""
    from PySide6.QtCore import QItemSelectionModel, QTimer, Qt
    from PySide6.QtTest import QTest
    from pint_terminal.appearance import SettingsDialog
    from pint_terminal.theme import THEMES, current_theme

    def capture(name):
        QTest.qWait(220)
        assert window.grab().save(str(EVIDENCE / name))

    window.show_page(0)
    errors = []

    def choose_schemes():
        dialog = app.activeModalWidget()
        try:
            assert isinstance(dialog, SettingsDialog)
            assert len(dialog.group.buttons()) == 4
            assert dialog.grab().save(str(EVIDENCE / "settings.png"))
            for choice in dialog.group.buttons():
                choice.click()
                app.processEvents()
                assert current_theme() == THEMES[choice.key]
            dialog.reduce_motion.setChecked(True)
        except Exception as exc:
            errors.append(exc)
        finally:
            if dialog:
                dialog.accept()

    QTimer.singleShot(150, choose_schemes)
    window.sidebar.settings.click()
    assert not errors, errors
    assert window.reduce_motion and not window.host_tree.isAnimated()
    capture("vault-daylight.png")
    window.sidebar.group.button(2).click()
    window.archive_query.setText("target device")
    window.archive_button.click()
    deadline = time.monotonic() + 15
    while window.archive_timer.isActive():
        assert time.monotonic() < deadline
        QTest.qWait(20)
    assert window.archive_results.rowCount() == 1
    first = window.archive_results.visualItemRect(window.archive_results.item(0, 0)).center()
    QTest.mouseClick(window.archive_results.viewport(), Qt.LeftButton, Qt.NoModifier, first)
    while window.record_view._task is not None:
        assert time.monotonic() < deadline
        QTest.qWait(20)
    assert window.record_offset == 200
    assert window.record_view.textCursor().selectedText() == "target device"
    capture("archive-search.png")

    window.sidebar.group.button(3).click()
    local = Path(folder).resolve()
    subfolder = local / "Configs"
    subfolder.mkdir()
    window.visit_local(subfolder)
    window.local_back_button.click()
    assert window.local_folder == local
    window.visit_local(local, select="newer.cfg")
    assert window.open_file_button.isEnabled() and window.reveal_button.isEnabled()
    files = window.local_files
    older = files.findItems("older.cfg", Qt.MatchExactly)[0]
    files.selectionModel().select(files.indexFromItem(older), QItemSelectionModel.Select | QItemSelectionModel.Rows)
    assert not window.open_file_button.isEnabled()
    assert len(files.selectionModel().selectedRows()) == 2

    queue = window.file_queue
    queue.clear_finished()
    original_run, original_demo = window.run_transfer, window.demo
    pending = []
    try:
        window.run_transfer = lambda operation, done, description: pending.append(done)
        window.demo = False
        window.upload_file()
        assert len(queue.entries) == 2
        pending.pop()(None)  # Simulate an absent destination.
        queue.progress(47, 100)
        assert "47%" in queue.table.item(0, 3).text()
        assert queue.table.isVisible()
        capture("queue.png")
        pending.pop()(None)
        pending.pop()(None)
        pending.pop()(None)
        assert [item.state for item in queue.entries] == ["Complete", "Complete"]
    finally:
        window.demo = original_demo
        window.run_transfer = original_run
    print("Native v0.5 schemes, motion, archive search, Back, file selection and queue controls passed", flush=True)


def native_v060(app, folder):
    """Exercise Quick Connect in isolation, without opening any hardware."""
    from unittest.mock import patch
    from PySide6.QtWidgets import QDialog, QDialogButtonBox
    from pint_terminal import dialogs
    from pint_terminal.vault import Workspace

    path = Path(folder) / "Serial test.pint"
    password = "synthetic-serial-passphrase"
    ports = [("COM12", "Keyspan USB Serial Port")]
    with patch.object(dialogs, "list_serial_ports", return_value=ports):
        dialog = dialogs.SerialQuickConnectDialog(workspace=Workspace.create(path, password))
        dialog.show()
        app.processEvents()
        assert not dialog.serial_port.currentText()
        dialog.serial_port.setCurrentIndex(0)
        dialog.profile.setCurrentText("115200 8N1")
        assert dialog.baud_rate.currentText() == "115200"
        ports.insert(0, ("COM3", "USB console"))
        dialog.refresh_ports.click()
        assert dialog.serial_port.count() == 2 and dialog.serial_port.currentText() == "COM12"
        dialog.baud_rate.setEditText("57600")
        dialog.parity.setCurrentText("Even")
        assert dialog.profile.currentText() == "Manual"
        with patch.object(dialogs.QInputDialog, "getText", return_value=("Lab console", True)):
            dialog.save_profile_button.click()
        assert dialog.profile.currentText() == "Lab console"
        app.processEvents()
        assert dialog.grab().save(str(EVIDENCE / "serial-quick-connect.png"))
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()
        assert dialog.result() == QDialog.Rejected and dialog.result_host is None

        workspace = Workspace.open(path, password)
        assert not workspace.hosts
        reopened = dialogs.SerialQuickConnectDialog(workspace=workspace)
        reopened.show()
        app.processEvents()
        reopened.profile.setCurrentText("Lab console")
        assert not reopened.serial_port.currentText()
        reopened.serial_port.setCurrentIndex(0)
        reopened.connect_button.click()  # Only returns a host to the caller.
        host = reopened.result_host
        assert reopened.result() == QDialog.Accepted and host.address == "COM3"
        assert host.baud_rate == 57600 and host.serial_format == "8E1"
    print("Native v0.6 serial quick connect, simulated COM refresh, profile persistence and cancel passed", flush=True)


def native_updates(window, app):
    """Check the running architecture and the manual update dialogue offline."""
    from unittest.mock import patch
    from PySide6.QtNetwork import QSslSocket
    from pint_terminal.appearance import SettingsDialog
    from pint_terminal.releases import parse_release
    from pint_terminal.update_ui import UpdateDialog
    from pint_terminal.updates import UpdateClient

    assert QSslSocket.supportsSsl()
    name = "PiNT-Terminal-1.2.3-Windows-x64.exe"
    release = parse_release(json.dumps({
        "draft": False, "prerelease": False, "tag_name": "v1.2.3",
        "body": "Example release notes for the Windows update check.",
        "assets": [{"name": name, "state": "uploaded", "size": 53000000, "digest": "sha256:" + "a" * 64,
                    "browser_download_url": f"https://github.com/ReeceRRG12/PiNT-Terminal/releases/download/v1.2.3/{name}"}],
    }).encode(), installed="1.2.2")
    assert release.filename == name
    settings = SettingsDialog(window, None)
    settings.show()
    with patch.object(UpdateClient, "check", lambda client: client.checked.emit(release)):
        settings.check_updates.click()
    app.processEvents()
    dialog = settings.findChild(UpdateDialog)
    assert dialog.isVisible() and dialog.dismiss.text() == "Not now"
    assert dialog.action.isVisible() and dialog.action.text() == "Download update"
    assert dialog.grab().save(str(EVIDENCE / "update-offer.png"))
    dialog.dismiss.click()
    settings.close()
    app.processEvents()


def native_paste(window, app, host):
    """Several lines from the Windows clipboard are sent only after approval."""
    from unittest.mock import patch
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox
    from pint_terminal.app import SessionPane

    pane = SessionPane(window, host, demo=True)
    sent, errors = [], []
    pane.terminal.input_ready.connect(sent.append)
    pane.terminal.set_connected(True)
    app.clipboard().setText("show version\r\nshow clock\r\n")

    def paste(answer):
        def respond():
            prompt = app.activeModalWidget()
            try:
                assert isinstance(prompt, QMessageBox) and prompt.text() == f"Paste 2 lines into {host.name}?"
                assert prompt.defaultButton() == prompt.button(QMessageBox.Cancel)
                assert prompt.screen().availableGeometry().contains(prompt.frameGeometry())
                assert prompt.grab().save(str(EVIDENCE / "paste-question.png"))
                next(button for button in prompt.buttons() if button.text().replace("&", "") == answer).click()
            except Exception as exc:
                errors.append(exc)
                if prompt:
                    prompt.reject()
        QTimer.singleShot(300, respond)
        with patch.object(pane.terminal, "accepts_input", lambda: True):
            pane.terminal.paste()
        assert not errors, errors

    paste("Cancel")
    assert not sent
    paste("Paste")
    assert sent == ["show version\rshow clock\r"]
    assert pane.stop_and_wait()
    pane.deleteLater()


def native_deletion(window, app, folder):
    """Large recordings are deleted only after approval, and an export can leave them all out."""
    from unittest.mock import patch
    import zipfile
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from pint_terminal.app import selected_data
    from pint_terminal.models import Host

    store, errors = window.store, []
    log = Path(f"{store.path}-wal")
    line = "GigabitEthernet0/1 is up, line protocol is up"
    sessions = {}
    for name, blocks in (("Large recording", 640), ("Small recording", 1), ("Kept recording", 1)):
        sessions[name] = session = store.start_session(Host(name=name, address="192.0.2.50"))
        for _ in range(0, blocks, 64):
            with store.transaction():
                for _ in range(min(blocks, 64)):
                    store.append_output(session, f"{line}\r\n" * 1365)
        store.append_lines(session, [([(line,)], False, False)] * 50 * blocks)
        store.finish_session(session, "Synthetic acceptance")

    def answer(choice, default, picture, action):
        def respond():
            prompt = app.activeModalWidget()
            try:
                assert isinstance(prompt, QMessageBox)
                buttons = {button.text().replace("&", ""): button for button in prompt.buttons()}
                assert prompt.defaultButton() == buttons[default]
                space = prompt.screen().availableGeometry()
                # Qt fits the contents and title bar to the screen, but not the outer border.
                assert space.contains(prompt.geometry()) and prompt.frameGeometry().top() >= space.top()
                assert prompt.grab().save(str(EVIDENCE / picture))
                buttons[choice].click()
            except Exception as exc:
                errors.append(exc)
                if prompt:
                    prompt.reject()
        QTimer.singleShot(300, respond)
        action()
        assert not errors, errors

    window.resize(1100, 720)
    window.show_page(2)
    rows = {window.records.item(row, 0).text(): row for row in range(window.records.rowCount())}
    for name, modifier in (("Large recording", Qt.NoModifier), ("Small recording", Qt.ControlModifier)):
        item = window.records.item(rows[name], 0)
        window.records.scrollToItem(item)
        QTest.mouseClick(window.records.viewport(), Qt.LeftButton, modifier, window.records.visualItemRect(item).center())
    assert window.record_delete.text() == "Delete 2 recordings" and not window.record_export.isEnabled()
    QTest.qWait(100)
    assert window.grab().save(str(EVIDENCE / "recordings-selected.png"))
    before = store.path.stat().st_size
    answer("No", "No", "delete-question.png", window.record_delete.click)
    assert set(sessions.values()) <= {item["id"] for item in store.list_sessions()}
    timings = []
    delete = store.delete_sessions

    def timed(*args, **options):
        started = time.monotonic()
        delete(*args, **options)
        timings.append(time.monotonic() - started)

    with patch.object(store, "delete_sessions", timed):
        answer("Yes", "No", "delete-question.png", window.record_delete.click)
    left = {item["id"] for item in store.list_sessions()}
    assert sessions["Kept recording"] in left and not left & {sessions["Large recording"], sessions["Small recording"]}
    after = store.path.stat().st_size
    assert before - after > 40_000_000 and not log.stat().st_size, (before, after, log.stat().st_size)
    assert selected_data(window.records) in left and line in store.read_output(sessions["Kept recording"], 0, 1)[0]
    print(f"Deleted {(before - after) / 1e6:.0f} MB in {timings[0]:.1f} seconds, file now {after / 1e6:.1f} MB", flush=True)

    for choice, contents in (("Leave them out", {"workspace.pint"}), ("Include recordings", {"workspace.pint", "sessions.sqlite"})):
        bundle = Path(folder) / f"{choice}.pintbundle"
        with patch.object(QFileDialog, "getSaveFileName", lambda *_: (str(bundle), "")):
            answer(choice, "Include recordings", "export-question.png", window.export_workspace)
        with zipfile.ZipFile(bundle) as archive:
            assert set(archive.namelist()) == contents
    delete([sessions["Kept recording"]])


def native_ui():
    import asyncssh
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox
    from pint_terminal.app import MainWindow
    from pint_terminal.dialogs import GroupDialog, HostDialog
    from pint_terminal.models import Group, Host
    from pint_terminal.theme import apply_theme
    from pint_terminal.transport import _HostKeyClient, trust_host_key
    from pint_terminal.vault import Workspace
    app = QApplication([])
    assert app.platformName() == "windows", app.platformName()
    app.setApplicationName("PiNT release validation")
    app.setWindowIcon(QIcon(str(ROOT / "pint_terminal/assets/pint-terminal.png")))
    assert not app.windowIcon().isNull()
    apply_theme(app)
    with tempfile.TemporaryDirectory(prefix="PiNT GUI café ") as folder:
        workspace = Workspace.create(Path(folder) / "Test vault.pint", "synthetic-ui-passphrase")
        group = Group("Windows lab", username="test-operator", password="synthetic-only")
        host = Host(name="Lab switch", address="lab-switch.example", group=group.name, password="custom-test-only")
        workspace.groups, workspace.hosts = [group], [host]
        workspace.save()
        for kind, dialog, password in [("group", GroupDialog(group=group), group.password),
                                       ("device", HostDialog(host=host, groups=[group]), host.password)]:
            dialog.show()
            app.processEvents()
            assert dialog.password.echoMode() == QLineEdit.Password
            assert dialog.grab().save(str(EVIDENCE / f"{kind}-masked.png"))
            dialog.password_toggle.click()
            app.processEvents()
            assert dialog.password.displayText() == password
            assert dialog.grab().save(str(EVIDENCE / f"{kind}-shown.png"))
            dialog.reject()
            assert dialog.password.echoMode() == QLineEdit.Password
        window = MainWindow(workspace, demo=True)
        window.show()
        old, new = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
        trust_host_key(host, window.known_hosts, old.export_public_key().decode())
        workspace.settings["known_hosts"] = window.known_hosts.read_text()
        workspace.save()
        verifier = _HostKeyClient(window.known_hosts)
        verifier.validate_host_public_key(host.address, "192.0.2.10", 22, new)
        change = verifier.problem
        errors, captured = [], []
        def cancel_prompt():
            prompt = app.activeModalWidget()
            try:
                assert isinstance(prompt, QMessageBox)
                assert prompt.defaultButton() == prompt.button(QMessageBox.Cancel)
                assert change.fingerprint in prompt.text()
                assert prompt.grab().save(str(EVIDENCE / "changed-key.png"))
                captured.append(True)
            except Exception as exc:
                errors.append(exc)
            finally:
                if prompt:
                    prompt.reject()
        QTimer.singleShot(300, cancel_prompt)
        previous = window.known_hosts.read_bytes()
        assert not window.confirm_changed_key(host, change)
        assert not errors, errors
        assert captured and window.known_hosts.read_bytes() == previous
        native_paste(window, app, host)
        native_deletion(window, app, folder)
        native_v040(window, app, folder)
        native_v050(window, app, folder)
        native_v060(app, folder)
        native_updates(window, app)
        assert window.close()
        app.processEvents()
    print("Native Windows password controls and changed-key prompt passed at 125% scaling", flush=True)


def verify_executable(exe):
    import _sqlite3
    import _ssl
    import pefile
    from PyInstaller.archive.readers import CArchiveReader
    from PyInstaller.utils.win32.versioninfo import read_version_info_from_executable
    packed = CArchiveReader(str(exe))
    pyz = packed.open_embedded_archive("PYZ.pyz")
    serial_modules = {"serial", "serial.serialutil", "serial.serialwin32", "serial.win32",
                      "serial.tools.list_ports", "serial.tools.list_ports_common", "serial.tools.list_ports_windows",
                      "pint_terminal.serial_ports", "pint_terminal.serial_profiles"}
    assert serial_modules <= set(pyz.toc), serial_modules - set(pyz.toc)
    update_modules = {"pint_terminal.releases", "pint_terminal.updates", "pint_terminal.update_ui",
                      "pint_terminal.update_storage"}
    assert update_modules <= set(pyz.toc), update_modules - set(pyz.toc)
    assert importlib.metadata.version("pyserial") in pyz.extract("serial").co_consts
    members = {name.replace("\\", "/"): name for name in packed.toc}
    assert "PySide6/QtNetwork.pyd" in members
    assert any(name.endswith("/tls/qschannelbackend.dll") for name in members)
    assert packed.extract(members["LICENSE"]) == (ROOT / "LICENSE").read_bytes()
    for directory in (ROOT / "third_party", ROOT / "pint_terminal/assets"):
        for source in directory.rglob("*"):
            if source.is_file():
                relative = source.relative_to(ROOT).as_posix()
                assert packed.extract(members[relative]) == source.read_bytes(), relative
    assert f"PiNT Terminal {VERSION} includes" in (ROOT / "third_party/README.md").read_text()
    # The inspected runtime libraries must be the ones actually shipped.
    runtime_files = [Path(_ssl.__file__), Path(_sqlite3.__file__), Path(sys.base_prefix) / "python314.dll"]
    runtime_files += [path for path in (Path(sys.base_prefix) / "DLLs").glob("*.dll")
                     if path.name.lower().startswith(("libssl", "libcrypto", "sqlite3"))]
    assert any(path.name.lower() == "sqlite3.dll" for path in runtime_files)
    assert any(path.name.lower().startswith("libssl") for path in runtime_files)
    for source in runtime_files:
        matches = [name for name in members if Path(name).name.casefold() == source.name.casefold()]
        assert len(matches) == 1, (source.name, matches)
        assert packed.extract(members[matches[0]]) == source.read_bytes(), source.name
    pe = pefile.PE(str(exe))
    try:
        assert pe.FILE_HEADER.Machine == 0x8664
        assert pe.VS_FIXEDFILEINFO[0].FileVersionMS == (int(VERSION.split(".")[0]) << 16) + int(VERSION.split(".")[1])
        assert pe.VS_FIXEDFILEINFO[0].FileVersionLS == int(VERSION.split(".")[2]) << 16
        resources = {entry.id: entry for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries}
        assert 3 in resources and 14 in resources
        icon = (ROOT / "pint_terminal/assets/pint-terminal.ico").read_bytes()
        count = struct.unpack_from("<H", icon, 4)[0]
        expected_frames = []
        for index in range(count):
            length, offset = struct.unpack_from("<II", icon, 6 + 16 * index + 8)
            expected_frames.append(icon[offset:offset + length])
        frames = []
        for entry in resources[3].directory.entries:
            for language in entry.directory.entries:
                data = language.data.struct
                frames.append(pe.get_data(data.OffsetToData, data.Size))
        assert sorted(frames) == sorted(expected_frames)
    finally:
        pe.close()
    version = str(read_version_info_from_executable(str(exe)))
    assert VERSION in version
    return {"executable_machine": "AMD64", "icon_frames": count, "serial_modules": sorted(serial_modules),
            "runtime_libraries": {path.name: digest(path) for path in runtime_files}, "version_resource": version}


def isolated_launch(exe):
    isolated = Path(tempfile.mkdtemp(prefix="PiNT standalone ", dir=EVIDENCE))
    try:
        standalone = isolated / exe.name
        shutil.copy2(exe, standalone)
        env = dict(os.environ)
        env.pop("QT_QPA_PLATFORM", None)
        env.pop("PYTHONPATH", None)
        for page in range(5):
            assert list(isolated.iterdir()) == [standalone]
            capture = EVIDENCE / f"onefile-page{page}.png"
            subprocess.run([str(standalone), "--demo", "--page", str(page), "--screenshot", str(capture)],
                           cwd=isolated, env=env, check=True, timeout=120)
            assert capture.is_file() and capture.stat().st_size > 1000
            assert list(isolated.iterdir()) == [standalone]
    finally:
        for attempt in range(30):
            try:
                shutil.rmtree(isolated)
                break
            except PermissionError:
                if attempt == 29:
                    raise
                time.sleep(1)


def main():
    os.chdir(ROOT)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    if sys.argv[1:] == ["--ui"]:
        native_ui()
        return
    runtime = check_runtime()
    before = source_manifest()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    (EVIDENCE / "inputs.json").write_text(json.dumps({"commit": commit, "runtime": runtime, "source_sha256": before}, indent=2))
    # Exercise the actual Windows font and paint backend as well as the
    # offscreen suite. Retain colour samples to diagnose renderer failures.
    run_logged([sys.executable, "-m", "pytest", "-q", "-s", "tests/test_terminal_theme.py"],
               "terminal-native-colours.log", env=dict(os.environ, QT_QPA_PLATFORM="windows", QT_SCALE_FACTOR="1.25"))
    test_env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    run_logged([sys.executable, "-m", "pytest", "-v", "--durations=10", "-o", "faulthandler_timeout=60",
                "--junitxml=" + str(EVIDENCE / "tests.xml")], "tests.log", env=test_env)
    native_env = dict(os.environ, QT_SCALE_FACTOR="1.25")
    native_env.pop("QT_QPA_PLATFORM", None)
    run_logged([sys.executable, str(Path(__file__)), "--ui"], "native-ui.log", env=native_env, timeout=120)
    release = ROOT / "dist" / VERSION
    run_logged([sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", "--workpath", "build/windows-release",
                "--distpath", str(release), "PiNT Terminal Windows.spec"], "build.log")
    exe = release / f"PiNT-Terminal-{VERSION}-Windows-x64.exe"
    checks = verify_executable(exe)
    isolated_launch(exe)
    assert source_manifest() == before, "Release inputs changed during verification"
    checksum = digest(exe)
    (EVIDENCE / "SHA256SUMS.txt").write_text(f"{checksum}  {exe.name}\n", encoding="utf-8")
    receipt = {"passed": True, "version": VERSION, "commit": commit, "os": platform.platform(),
               "machine": platform.machine(), "python": sys.version, "runtime": runtime,
               "bytes": exe.stat().st_size, "sha256": checksum, "source_sha256": before,
               "native_isolated_exe_pages": list(range(5)), "native_scaled_forms": True,
               "native_v040_controls": True, "native_v050_controls": True, "native_v060_controls": True, **checks}
    (EVIDENCE / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps({key: receipt[key] for key in ("passed", "version", "commit", "bytes", "sha256")}), flush=True)


if __name__ == "__main__":
    main()
