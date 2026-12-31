"""Native PiNT Terminal desktop shell."""
from __future__ import annotations

import argparse
from contextlib import suppress
from dataclasses import replace
import os
from pathlib import Path
from datetime import datetime
import posixpath
import queue
import sys
import tempfile
import threading
import time

from asyncssh import PermissionDenied
from PySide6.QtCore import Qt, QThread, Signal, QSignalBlocker, QTimer, QSettings, QSize, QUrl, QItemSelection, QItemSelectionModel, QModelIndex
from PySide6.QtGui import QFont, QCloseEvent, QAction, QKeySequence, QIcon, QDesktopServices, QTextOption
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QLabel, QPushButton, QLineEdit,
    QCheckBox, QComboBox, QSpinBox, QDialog, QFileDialog,
    QMessageBox, QInputDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QStackedWidget, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QSplitter, QPlainTextEdit, QProgressBar, QTextBrowser,
    QTreeWidget, QTreeWidgetItem,
)

from . import __version__
from .models import SERIAL_FLOW_CONTROL, Group, Host, one_line
from .dialogs import GroupDialog, HostDialog, SerialQuickConnectDialog
from .connect_dialog import ConnectDialog
from .handoff import ConnectRequest, Handoff, register_executable
from .vault import Workspace, easily_guessed
from .recordings import RecordingError
from .recording_view import RecordingView
from .terminal import TerminalWidget
from .session_area import SessionArea, SessionView
from .session_layout import Placeholder, change_layout, restore_layout
from .window_geometry import watch_window
from .transport import ChangedHostKey, LoginRefused, SessionWorker, TrustedKeys, error_text, replace_host_key, trust_host_key
from .transfers import TransferClient, UnknownHostKey, readable
from .transfer_queue import TransferQueue, Transfer
from .transfer_ui import TransferFileItem, format_modified, format_size, reveal_file
from .tftp import TFTPServer
from .theme import DEFAULT_THEME, apply_theme
from .appearance import PASTE_KEY, SettingsDialog, reduced_motion, saved_theme
from .update_ui import UpdateNotice, checks_enabled
from .icons import icon
from .shell import Sidebar, FileDelegate, ProtocolDelegate, StatusLabel, brand, button, detail_rows, divider, label, literal

EXPORT_KEY = "recordings/unfinishedExport"


def table(headers):
    result = QTableWidget(0, len(headers))
    result.setHorizontalHeaderLabels(headers)
    result.verticalHeader().hide()
    result.verticalHeader().setDefaultSectionSize(44)
    result.setSelectionBehavior(QAbstractItemView.SelectRows)
    result.setSelectionMode(QAbstractItemView.SingleSelection)
    result.setEditTriggers(QAbstractItemView.NoEditTriggers)
    result.setShowGrid(False)
    result.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    result.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return result


def put_row(widget, values, data=None):
    row = widget.rowCount()
    widget.insertRow(row)
    for column, value in enumerate(values):
        item = QTableWidgetItem(str(value))
        if column == 0:
            item.setData(Qt.UserRole, data)
        widget.setItem(row, column, item)


def selected_data(widget):
    row = widget.currentRow()
    return widget.item(row, 0).data(Qt.UserRole) if row >= 0 and widget.item(row, 0) else None


def selected_ids(widget):
    rows = sorted(index.row() for index in widget.selectionModel().selectedRows())
    return [widget.item(row, 0).data(Qt.UserRole) for row in rows]


def recording_names(records):
    names = [f"{record['name']}, started {start_time(record)}" for record in records[:10]]
    if len(records) > 10:
        names.append(f"and {len(records) - 10} more")
    return "\n".join(names)


def start_time(record):
    if not record["started"]:
        return "Unknown"
    return datetime.fromisoformat(record["started"]).astimezone().strftime("%d %b %Y  %H:%M:%S")


def clear_unfinished_export(settings):
    """Delete the unencrypted text left in a hidden folder if PiNT was stopped while exporting a transcript."""
    folder = Path(settings.value(EXPORT_KEY, "")) if settings else Path()
    if folder.name.startswith(".pint-"):
        if not folder.parent.is_dir():
            return  # Its disk may be back next time.
        with suppress(OSError):
            for part in folder.glob("tmp*"):
                part.unlink()
            folder.rmdir()
    if settings:
        settings.remove(EXPORT_KEY)


def ask_password(parent, title, create=False):
    password, ok = QInputDialog.getText(parent, title, "Workspace passphrase:", QLineEdit.Password)
    if not ok:
        return None
    if create:
        password = one_line(password)
        if len(password) < 12:
            raise ValueError("Use a passphrase of at least 12 characters.")
        if easily_guessed(password):
            raise ValueError("That passphrase is easy to guess. Try four or more unrelated words.")
        again, ok = QInputDialog.getText(parent, title, "Confirm passphrase:", QLineEdit.Password)
        if not ok:
            return None
        if password != one_line(again):
            raise ValueError("The passphrases do not match.")
    return password


class Welcome(QDialog):
    def __init__(self):
        super().__init__()
        self.workspace = None
        self.setWindowTitle("PiNT Terminal")
        self.setMinimumWidth(540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 36, 40, 36)
        layout.setSpacing(16)
        layout.addLayout(brand())
        layout.addSpacing(12)
        layout.addWidget(label("Choose a workspace", "title"))
        intro = label("SSH, Telnet, serial consoles and file transfer.\nYour connections and recordings stay encrypted on your device.", "muted")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        layout.addSpacing(12)
        layout.addWidget(button("Create encrypted workspace", self.create, True, glyph="plus"))
        layout.addWidget(button("Open workspace", self.open, glyph="folder"))
        layout.addWidget(button("Import portable workspace", self.import_bundle, glyph="download"))
        self.recent = QSettings().value("last_workspace", "")
        if self.recent and Path(self.recent).is_file():
            layout.addWidget(button(f"Unlock {Path(self.recent).stem}", lambda: self.open(self.recent)))
        note = label(f"Keep your passphrase safe. There is no account recovery.\nPiNT Terminal {__version__}", "muted")
        note.setWordWrap(True)
        layout.addSpacing(8)
        layout.addWidget(note)

    def finish(self, workspace):
        self.workspace = workspace
        QSettings().setValue("last_workspace", str(workspace.path))
        self.accept()

    def create(self):
        path, _ = QFileDialog.getSaveFileName(self, "Create workspace", "My network.pint", "PiNT workspace (*.pint)")
        if not path:
            return
        try:
            password = ask_password(self, "New workspace", True)
            if password is not None:
                self.finish(Workspace.create(Path(path), password))
        except Exception as exc:
            QMessageBox.warning(self, "Workspace", str(exc))

    def open(self, path=None):
        if not isinstance(path, str) or not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open workspace", "", "PiNT workspace (*.pint)")
        if not path:
            return
        try:
            password = ask_password(self, "Unlock workspace")
            if password is not None:
                self.finish(Workspace.open(Path(path), password))
        except Exception as exc:
            QMessageBox.warning(self, "Cannot unlock workspace", str(exc))

    def import_bundle(self):
        source, _ = QFileDialog.getOpenFileName(self, "Import workspace", "", "PiNT portable workspace (*.pintbundle)")
        if not source:
            return
        destination, _ = QFileDialog.getSaveFileName(self, "Save imported workspace", "Imported network.pint", "PiNT workspace (*.pint)")
        if not destination:
            return
        try:
            password = ask_password(self, "Unlock portable workspace")
            if password is not None:
                self.finish(Workspace.import_bundle(Path(source), Path(destination), password))
        except Exception as exc:
            QMessageBox.warning(self, "Cannot import workspace", str(exc))


class Job(QThread):
    completed = Signal(object)
    failed = Signal(object)
    progress = Signal(object, object)

    def __init__(self, function, parent=None):
        super().__init__(parent)
        self.function = function

    def run(self):
        try:
            self.completed.emit(self.function(self.progress.emit))
        except Exception as exc:
            self.failed.emit(exc)


class SessionPane(SessionView):
    _DRAW_SECONDS = 0.01
    connection_status = Signal(str, object)
    storage_error = Signal()

    def __init__(self, main, host, demo=False, *, demo_end=None):
        super().__init__(main, host)
        self.host = main.workspace.resolve_host(host)
        self.session_id = main.store.start_session(host)
        self.worker = None
        self.closed_record = False
        self.recording_error = None
        self._pending_recording_failure = queue.Queue(maxsize=1)
        self._closing = False
        self._connection_requested = False
        self._connection_lock = threading.Lock()
        self._connection = self._shown_connection = None
        self._drawing = False
        self.connection_status.connect(self.status_changed)
        self.approval_reconnect_timer = QTimer(self)
        self.approval_reconnect_timer.setSingleShot(True)
        self.approval_reconnect_timer.setInterval(200)
        self.approval_reconnect_timer.timeout.connect(self.reconnect)
        self._output_queue = queue.Queue(maxsize=16)
        self._undrawn = ""
        self.storage_error.connect(self._take_recording_failure)
        self.output_timer = QTimer(self)
        self.output_timer.setInterval(16)
        self.output_timer.timeout.connect(self.drain_output)
        self.output_timer.start()
        layout = self.body
        controls = self.controls = QHBoxLayout()
        controls.setContentsMargins(8, 5, 8, 5)
        controls.setSpacing(6)
        self.state = StatusLabel("Ready")
        self.state.setMinimumWidth(90)
        controls.addWidget(self.state, 1)
        self.recording_label = label("●  Encrypted recording", "eyebrow")
        self.select_button = button("Select all", self.select_all, kind="compact")
        # Optional controls must not hold a pop-out at its previous minimum
        # width and prevent the resize that would hide them.
        self.recording_label.setMinimumWidth(1)
        self.select_button.setMinimumWidth(1)
        controls.addWidget(self.recording_label)
        controls.addWidget(self.select_button)
        self.find_button = button("Find…", self.show_find, kind="compact")
        controls.addWidget(self.find_button)
        self.reconnect_button = button("Reconnect", self.reconnect, kind="compact")
        self.disconnect_button = button("Disconnect", self.disconnect, kind="compact")
        controls.addWidget(self.reconnect_button)
        controls.addWidget(self.disconnect_button)
        layout.addLayout(controls)
        # Buffered console output must never send terminal replies to a newly opened port.
        self.terminal = TerminalWidget(main.store, self.session_id, automatic_replies=host.protocol != "serial")
        self.terminal.failed.connect(self.recording_failed)
        self.terminal.confirm_paste = lambda text: main.confirm_paste(self, text)
        self.terminal.find_requested.connect(self.show_find)
        self.find_bar = QWidget()
        find_layout = QHBoxLayout(self.find_bar)
        find_layout.setContentsMargins(8, 0, 8, 6)
        find_layout.setSpacing(5)
        self.find_input = QLineEdit()
        self.find_input.setPlaceholderText("Find in terminal history")
        self.find_input.setClearButtonEnabled(True)
        self.find_input.textChanged.connect(self.find_next)
        self.find_input.returnPressed.connect(self.find_next)
        self.find_result = label("", "muted")
        self.terminal.find_status.connect(self.find_result.setText)
        find_layout.addWidget(self.find_input, 1)
        find_layout.addWidget(button("Previous", lambda: self.find_next(backwards=True), kind="compact"))
        find_layout.addWidget(button("Next", self.find_next, kind="compact"))
        find_layout.addWidget(button("Close", self.hide_find, kind="compact"))
        self.find_bar.hide()
        layout.addWidget(self.find_bar)
        layout.addWidget(self.find_result)
        self.find_result.hide()
        layout.addWidget(self.terminal, 1)
        find_action = QAction("Find in terminal", self)
        find_action.setShortcut(QKeySequence.StandardKey.Find)
        find_action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        find_action.triggered.connect(self.show_find)
        self.addAction(find_action)
        close_find = QAction("Close find", self.find_bar)
        close_find.setShortcut(QKeySequence(Qt.Key_Escape))
        close_find.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        close_find.triggered.connect(self.hide_find)
        self.find_bar.addAction(close_find)
        previous_find = QAction("Find previous", self.find_input)
        previous_find.setShortcuts([QKeySequence("Shift+Return"), QKeySequence("Shift+Enter")])
        previous_find.setShortcutContext(Qt.WidgetShortcut)
        previous_find.triggered.connect(lambda: self.find_next(backwards=True))
        self.find_input.addAction(previous_find)
        if demo:
            self.reconnect_button.setEnabled(False)
            self.disconnect_button.setEnabled(False)
            self.receive("\x1b[36mPiNT Terminal\x1b[0m  •  Local demonstration\r\n\r\n"
                         "This is a sample terminal. No network connection is open.\r\n"
                         "\r\n\x1b[32mlab-switch#\x1b[0m show interfaces status\r\n"
                         "Port       Name                 Status       VLAN     Speed\r\n"
                         "Gi1/0/1    Office uplink         connected    trunk    1000\r\n"
                         "Gi1/0/2    Wireless AP           connected    20       1000\r\n"
                         "Gi1/0/3    Meeting room          connected    30       1000\r\n"
                         "Gi1/0/4    Spare                 notconnect   1        auto\r\n"
                         "\r\n\x1b[32mlab-switch#\x1b[0m ")
            self.state.setText("DEMO • No connection")
            if demo_end:
                self.demo_end = demo_end
                self.demo_line = 0
                self.output_timer.timeout.connect(self.sample_output)
                self.output_timer.start(500)
            else:
                self.main.store.finish_session(self.session_id, "Demo output")
        else:
            self.start()

    def sample_output(self):
        """A bounded stream for trying the two ends of a link in the disposable demo."""
        if self.closed_record or self.recording_error:
            self.output_timer.stop()
            return
        rows = range(self.demo_line, self.demo_line + 4)
        data = "".join(f"{self.demo_end}-{number:04d}  link up   errors 0\r\n" for number in rows)
        self.receive(("\r\n" if not self.demo_line else "") + data)
        self.demo_line += 4
        if self.demo_line >= 160:
            self.output_timer.stop()
            self.ended()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Use the platform's actual font metrics, including the recording glyph.
        margins = self.controls.contentsMargins()
        needed = margins.left() + margins.right() + self.state.sizeHint().width()
        for control in (self.find_button, self.reconnect_button, self.disconnect_button,
                        self.select_button, self.recording_label):
            needed += self.controls.spacing() + control.sizeHint().width()
            if control in (self.select_button, self.recording_label):
                control.setVisible(self.width() >= needed)

    def select_all(self):
        self.terminal.select_all()
        self.terminal.setFocus()

    def show_find(self):
        self.find_bar.show()
        self.find_result.show()
        self.find_input.setFocus()
        self.find_input.selectAll()

    def hide_find(self):
        self.terminal.cancel_find()
        self.find_bar.hide()
        self.find_result.hide()
        self.terminal.setFocus()

    def find_next(self, _checked=False, *, backwards=False):
        self.terminal.find_text(self.find_input.text(), backwards)

    def start(self):
        if self.worker and self.worker.isRunning():
            return
        self._connection_requested = True
        self.worker = SessionWorker(self.host, self.main.known_hosts, self)
        # Persist synchronously in the transport thread. Only rendering is queued,
        # so closing a window cannot discard output waiting for the GUI event loop.
        self.worker.output.connect(self.enqueue_output, Qt.DirectConnection)
        self.worker.status.connect(self.enqueue_connection, Qt.DirectConnection)
        self.worker.error.connect(self.show_error)
        self.worker.host_key.connect(self.unknown_key)
        self.worker.changed_host_key.connect(self.changed_key)
        self.worker.ended.connect(self.ended)
        self.terminal.input_ready.connect(self.send_input)
        self.terminal.resized.connect(self.worker.resize)
        self.worker.resize(self.terminal.screen.columns, self.terminal.screen.lines)
        self.worker.start()

    def send_input(self, data):
        # The worker may already have moved on while a GUI event or a block of
        # output was waiting. Never reply to an old query on the new connection.
        expected = self._draw_connection if self._drawing else self._shown_connection
        # Keep the check and the worker's capture of its writer together. A
        # worker announces Connecting before installing a different writer.
        with self._connection_lock:
            if expected is not None and self._connection_requested and expected is self._connection:
                self.worker.send(data)

    def enqueue_output(self, data):
        connection = self._connection
        columns = self.worker.columns
        try:
            self.main.store.append_output(self.session_id, data, columns)
        except Exception as exc:
            # This runs in the transport thread. Closing can join it before Qt
            # delivers the signal, so keep the first error independently.
            with suppress(queue.Full):
                self._pending_recording_failure.put_nowait(str(exc))
            self.worker.disconnect()
            self.storage_error.emit()
            return
        self._enqueue((data, columns, connection))

    def enqueue_connection(self, status):
        """Invalidate earlier input in the transport thread, before GUI delivery."""
        with self._connection_lock:
            connection = self._connection = object() if status == "Connected" else None
        self.connection_status.emit(status, connection)
        # A serial device doesn't know the port was closed, so its screen carries on.
        if status == "Connected" and self.host.protocol != "serial":
            self._enqueue(None)

    def _enqueue(self, item):
        while not self._closing:
            try:
                self._output_queue.put(item, timeout=0.05)
                return
            except queue.Full:
                continue

    def drain_output(self):
        """Draw waiting output for a few milliseconds, so the window stays responsive."""
        if self.closed_record:
            return
        deadline = time.monotonic() + self._DRAW_SECONDS
        while (remaining := deadline - time.monotonic()) > 0:
            if not self._undrawn:
                try:
                    block = self._output_queue.get_nowait()
                except queue.Empty:
                    return
                if block is None:
                    self.terminal.start_session()
                    continue
                self._undrawn, self._draw_columns, self._draw_connection = block
            self._drawing = True
            try:
                self._undrawn = self.terminal.feed(self._undrawn, remaining, columns=self._draw_columns)
            finally:
                self._drawing = False

    def receive(self, data):
        try:
            self.main.store.append_output(self.session_id, data)
            self.terminal.feed(data)
        except Exception as exc:
            self.recording_failed(str(exc))

    def status_changed(self, status, connection):
        # A queued status must never re-enable input after the user disconnects.
        if not self._connection_requested and status != "Disconnected":
            return
        self._shown_connection = connection
        self.state.setText(self.recording_error or status)
        if status != "Connected":
            self.state.setToolTip(literal(self.state.text()))
        elif self.host.protocol == "serial":
            self.state.setToolTip(f"{self.host.address} • {self.host.baud_rate} baud • {self.host.serial_format}")
        else:
            self.state.setToolTip("")
        self.terminal.set_connected(not self.recording_error and status.lower() == "connected")
        self.indicate_focus(QApplication.focusWidget())
        if self.closed_record:
            return
        try:
            self.main.store.event(self.session_id, status)
            self.main.store.set_session_status(self.session_id, self.recording_error or status)
        except Exception as exc:
            self.recording_failed(str(exc))

    def show_error(self, error):
        if self.closed_record:
            return
        self.state.setText(self.recording_error or error)
        self.state.setToolTip(literal(self.state.text()))
        self.terminal.set_connected(False)
        self.indicate_focus(QApplication.focusWidget())

    def unknown_key(self, fingerprint, public_key):
        if self.closed_record or not self._connection_requested:
            return
        if self.main.confirm_key(self.host, fingerprint, public_key, self.window()):
            if self._connection_requested and not self.closed_record:
                self.approval_reconnect_timer.start()

    def changed_key(self, change):
        if self.closed_record or not self._connection_requested:
            return
        if self.main.confirm_changed_key(self.host, change, self.window()):
            if self._connection_requested and not self.closed_record:
                self.approval_reconnect_timer.start()

    def ended(self):
        if self.closed_record:
            return
        self.drain_output()
        self.terminal.set_connected(False)
        if self.state.text() == "Connected":
            self.state.setText("Disconnected")
        self.indicate_focus(QApplication.focusWidget())
        try:
            self.main.store.finish_session(self.session_id, self.state.text())
        except Exception as exc:
            self.show_error(str(exc))
        self.main.session_recorded(self.session_id)

    def _take_recording_failure(self):
        try:
            error = self._pending_recording_failure.get_nowait()
        except queue.Empty:
            return False
        self.recording_failed(error)
        return True

    def recording_failed(self, error):
        if self.closed_record:
            return
        self.recording_error = "Recording failed: " + error
        self.disconnect()
        self.state.setText(self.recording_error)
        self.state.setToolTip(literal(self.recording_error))
        self.indicate_focus(QApplication.focusWidget())
        self.main.statusBar().showMessage("Session stopped because its recording could not be saved.")

    def disconnect(self):
        self._connection_requested = False
        self._connection = None
        self.approval_reconnect_timer.stop()
        if self.worker:
            self.worker.disconnect()
        self.terminal.set_connected(False)
        if not self.recording_error and self.worker:
            self.state.setText("Disconnected")
            self.state.setToolTip("")
        self.indicate_focus(QApplication.focusWidget())

    def reconnect(self):
        self.approval_reconnect_timer.stop()
        if self._take_recording_failure():
            return
        self._connection = None
        # A tab stays open if closing it, or the window, was started and not completed.
        self.closed_record = self._closing = False
        self.output_timer.start()
        try:
            self.main.store.event(self.session_id, "Manual reconnect requested")
        except Exception as exc:
            self.recording_failed(str(exc))
            return
        self.recording_error = None
        self.terminal.set_connected(False)
        self.state.setText("Connecting")
        self.state.setToolTip("")
        self.indicate_focus(QApplication.focusWidget())
        self._connection_requested = True
        # Keep the same worker even between thread runs. Its finished signal may
        # still be queued with a restart request when the user retries again.
        if self.worker:
            self.worker.reconnect()
        else:
            self.start()

    def stop_and_wait(self):
        self._closing = True
        self.terminal.cancel_find()
        self.disconnect()
        stopped = not self.worker or self.worker.wait(4000)
        if stopped:
            self._take_recording_failure()
            self.drain_output()
            self.main.store.finish_session(self.session_id, self.recording_error or "Disconnected")
            self.output_timer.stop()
            self.closed_record = True
        return stopped


class MainWindow(QMainWindow):
    tftp_event = Signal(str)

    def __init__(self, workspace, demo=False, settings=None):
        super().__init__()
        self.workspace = workspace
        self.demo = demo
        self.settings = settings
        self.update_notice = None
        self.reduce_motion = reduced_motion(settings)
        self.ask_before_paste = settings.value(PASTE_KEY, True, type=bool) if settings else True
        clear_unfinished_export(settings)
        self.store = workspace.open_recordings()
        self.known_hosts = TrustedKeys(workspace.settings.get("known_hosts", ""))
        self.jobs = []
        self.sessions = []
        self.closing_workspace = False
        watch_window(self)
        self.tftp_server = None
        self.remote_path = "."
        self.remote_host_id = None
        self.active_transfer_client = None
        self.transfer_cancelled = False
        self.setWindowTitle(f"PiNT Terminal • {workspace.path.stem}" + (" • Demo" if demo else ""))
        self.resize(1440, 900)
        self.setMinimumSize(1100, 720)
        root = QWidget()
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.sidebar = Sidebar(self)
        self.sidebar.page_requested.connect(self.show_page)
        shell.addWidget(self.sidebar)
        self.pages = QStackedWidget()
        shell.addWidget(self.pages, 1)
        self.make_hosts_page()
        self.make_sessions_page()
        self.make_recordings_page()
        self.make_transfer_page()
        self.make_tftp_page()
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().addPermanentWidget(label(f"PiNT Terminal   {__version__}", "caption"))
        self.statusBar().showMessage("Demo workspace   ·   Sample data only" if demo else "Workspace unlocked   ·   Changes save automatically")
        preferences = QAction("Settings", self)
        preferences.setShortcut(QKeySequence("Ctrl+,"))
        preferences.triggered.connect(self.show_settings)
        self.addAction(preferences)
        self.refresh_hosts()
        self.show_page(0)
        new_action = QAction("New device", self)
        new_action.setShortcut(QKeySequence.New if sys.platform == "darwin" else QKeySequence("Ctrl+Shift+N"))
        new_action.triggered.connect(self.new_host)
        self.addAction(new_action)
        self.tftp_event.connect(self.tftp_log.appendPlainText)
        self.show_saved_windows = not demo and restore_layout(self.session_area)
        if self.show_saved_windows:
            self.show_page(1)
        elif not demo:
            size = workspace.settings.get("window_size")
            if isinstance(size, list) and len(size) == 2 and all(type(n) is int for n in size):
                self.resize(max(1100, min(size[0], 3840)), max(720, min(size[1], 2160)))
            page = workspace.settings.get("last_page")
            if type(page) is int and 0 <= page < self.pages.count():
                self.show_page(page)

    def showEvent(self, event):
        super().showEvent(event)
        if self.show_saved_windows:
            self.show_saved_windows = False
            for window in self.session_area.detached.values():
                window.show()

    def show_settings(self):
        dialog = SettingsDialog(self, self.settings)
        dialog.appearance_changed.connect(lambda: self.update_appearance(dialog.reduce_motion.isChecked()))
        dialog.exec()
        dialog.deleteLater()

    def update_appearance(self, reduce_motion):
        self.reduce_motion = reduce_motion
        self.host_tree.setAnimated(not reduce_motion)
        self.sidebar.select(self.pages.currentIndex(), False)
        self.sidebar.refresh_icons()
        for control in self.findChildren(QPushButton):
            if name := control.property("pintIcon"):
                control.setIcon(icon(name, control.property("pintRole"), control.iconSize().width()))
        self.search_action.setIcon(icon("search"))
        for index in range(self.host_tree.topLevelItemCount()):
            group = self.host_tree.topLevelItem(index)
            group.setIcon(0, icon("folder", "accent"))
            for row in range(group.childCount()):
                group.child(row).setIcon(0, icon("device"))
        self.update_details()

    def page(self, title, subtitle=None, *, actions=()):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(26, 24, 26, 20)
        layout.setSpacing(16)
        header = QHBoxLayout()
        heading = QVBoxLayout()
        heading.setSpacing(5)
        heading.addWidget(label(title, "title"))
        if subtitle is not None:
            heading.addWidget(label(subtitle, "muted") if isinstance(subtitle, str) else subtitle)
        header.addLayout(heading, 1)
        for action in actions:
            header.addWidget(action)
        layout.addLayout(header)
        self.pages.addWidget(widget)
        return layout

    def show_page(self, index):
        self.pages.setCurrentIndex(index)
        self.sidebar.select(index, not self.reduce_motion)
        if index == 2:
            self.refresh_records()

    def make_hosts_page(self):
        self.host_count = label("", "muted")
        self.serial_button = button("Serial quick connect", self.serial_quick_connect, glyph="serial")
        self.serial_button.setToolTip("Open a local console without saving a device")
        layout = self.page("Device vault", self.host_count, actions=[
            self.serial_button,
            button("New group", self.new_group, glyph="new_folder"),
            button("New device", self.new_host, True, glyph="plus"),
        ])
        split = QSplitter()
        split.setHandleWidth(16)
        split.setChildrenCollapsible(False)
        browser = QWidget()
        browse_layout = QVBoxLayout(browser)
        browse_layout.setContentsMargins(0, 0, 0, 0)
        browse_layout.setSpacing(12)
        self.search = QLineEdit()
        self.search_action = self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.search_action.triggered.connect(self.search.setFocus)
        self.search.setPlaceholderText("Search groups, devices, addresses, protocols or tags")
        self.search.setAccessibleName("Search vault")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_hosts)
        browse_layout.addWidget(self.search)
        self.host_tree = QTreeWidget()
        self.host_tree.setHeaderLabels(["GROUP / DEVICE", "ADDRESS / PORT", "PROTOCOL"])
        self.host_tree.setAccessibleName("Vault groups and devices")
        self.host_tree.setRootIsDecorated(True)
        self.host_tree.setIndentation(19)
        self.host_tree.setAnimated(not self.reduce_motion)
        self.host_tree.setItemDelegateForColumn(2, ProtocolDelegate(self.host_tree))
        self.host_tree.setUniformRowHeights(True)
        self.host_tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.host_tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.host_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.host_tree.header().setSectionResizeMode(1, QHeaderView.Interactive)
        self.host_tree.setColumnWidth(1, 156)
        self.host_tree.header().setStretchLastSection(False)
        self.host_tree.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.host_tree.itemSelectionChanged.connect(self.update_details)
        self.host_tree.itemDoubleClicked.connect(lambda item, _: self.connect_selected() if item.parent() else None)
        self._group_expansion = {}
        browse_layout.addWidget(self.host_tree, 1)
        split.addWidget(browser)
        details = QFrame()
        details.setObjectName("panel")
        details.setMinimumWidth(272)
        details.setMaximumWidth(338)
        detail_layout = QVBoxLayout(details)
        detail_layout.setContentsMargins(18, 20, 18, 18)
        detail_layout.setSpacing(14)
        head = QHBoxLayout()
        head.setSpacing(12)
        self.detail_mark = label("", "emblem")
        self.detail_mark.setAlignment(Qt.AlignCenter)
        self.detail_mark.setFixedSize(44, 44)
        head.addWidget(self.detail_mark)
        headings = QVBoxLayout()
        headings.setSpacing(3)
        self.detail_kind = label("GROUP DETAILS", "eyebrow")
        headings.addWidget(self.detail_kind)
        self.detail_title = label("", "detailTitle")
        self.detail_title.ensurePolished()
        self.detail_title.setWordWrap(True)
        headings.addWidget(self.detail_title)
        head.addLayout(headings, 1)
        detail_layout.addLayout(head)
        detail_layout.addWidget(divider())
        self.detail_body = QTextBrowser()
        self.detail_body.setAccessibleName("Vault selection details")
        self.detail_body.setFrameShape(QFrame.NoFrame)
        self.detail_body.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.detail_body.document().setDocumentMargin(0)
        self.detail_body.setOpenLinks(False)
        detail_layout.addWidget(self.detail_body, 1)
        self.connect_button = button("Connect", self.connect_selected, True, glyph="terminal")
        self.add_device_button = button("Add device to group", self.new_host, True, glyph="plus")
        self.edit_button = button("Edit group", self.edit_selection, glyph="edit")
        self.delete_button = button("Delete group", self.delete_selection, glyph="delete", kind="danger")
        detail_layout.addWidget(self.connect_button)
        detail_layout.addWidget(self.add_device_button)
        actions = QHBoxLayout()
        actions.addWidget(self.edit_button)
        actions.addWidget(self.delete_button)
        detail_layout.addLayout(actions)
        split.addWidget(details)
        split.setStretchFactor(0, 1)
        split.setSizes([750, 296])
        layout.addWidget(split, 1)

    def selected_host(self):
        item = self.host_tree.currentItem()
        if not item or item.data(0, Qt.UserRole + 1) != "host":
            return None
        return next((h for h in self.workspace.hosts if h.id == item.data(0, Qt.UserRole)), None)

    def selected_group(self):
        item = self.host_tree.currentItem()
        if not item:
            return None
        group_item = item.parent() or item
        return self.workspace.find_group(group_item.data(0, Qt.UserRole))

    def select_vault_item(self, value, kind):
        for index in range(self.host_tree.topLevelItemCount()):
            group = self.host_tree.topLevelItem(index)
            items = [group] if kind == "group" else [group.child(i) for i in range(group.childCount())]
            for item in items:
                if item.data(0, Qt.UserRole) == value:
                    if item.parent():
                        item.parent().setExpanded(True)
                    self.host_tree.setCurrentItem(item)
                    self.host_tree.scrollToItem(item)
                    return

    def refresh_hosts(self):
        self.filter_hosts()
        current_id = self.transfer_hosts.currentData()
        # Rebuilding the list must not look like choosing another device. That
        # would reset the remote folder and skip any queued transfers.
        with QSignalBlocker(self.transfer_hosts):
            self.transfer_hosts.clear()
            for host in sorted(self.workspace.hosts, key=lambda h: (h.group.casefold(), h.name.casefold())):
                if host.protocol in ("ssh", "sftp", "ftp"):
                    self.transfer_hosts.addItem(f"{host.group} / {host.name}  /  {'FTP' if host.protocol == 'ftp' else 'SFTP'}", host.id)
            if self.transfer_hosts.findData(current_id) >= 0:
                self.transfer_hosts.setCurrentIndex(self.transfer_hosts.findData(current_id))
        if self.transfer_target() != self._transfer_target:
            self.reset_remote()

    def filter_hosts(self, *_):
        query = self.search.text().strip().casefold()
        selected = self.host_tree.currentItem()
        identity = (selected.data(0, Qt.UserRole), selected.data(0, Qt.UserRole + 1)) if selected else None
        if not getattr(self, "_last_search", ""):
            for index in range(self.host_tree.topLevelItemCount()):
                item = self.host_tree.topLevelItem(index)
                self._group_expansion[item.data(0, Qt.UserRole)] = item.isExpanded()
        self._last_search = query
        self.host_tree.blockSignals(True)
        self.host_tree.clear()
        visible_devices = 0
        first_device = None
        selected_item = None
        for group in sorted(self.workspace.groups, key=lambda g: g.name.casefold()):
            members = [h for h in self.workspace.hosts if h.group == group.name]
            matches = [h for h in members if not query or query in " ".join(
                [h.name, h.address, h.group, h.tags, h.protocol]).casefold()]
            if query and query not in group.name.casefold() and not matches:
                continue
            count = f"{len(matches)} of {len(members)}" if len(matches) != len(members) else str(len(members))
            unit = "device" if len(members) == 1 else "devices"
            item = QTreeWidgetItem([f"{group.name}   ·   {count} {unit}", "", ""])
            item.setIcon(0, icon("folder", "accent"))
            item.setSizeHint(0, QSize(0, 44))
            item.setData(0, Qt.UserRole, group.name)
            item.setData(0, Qt.UserRole + 1, "group")
            item.setToolTip(0, literal(f"{group.name}: select to edit shared credentials"))
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            self.host_tree.addTopLevelItem(item)
            item.setFirstColumnSpanned(True)
            if identity == (group.name, "group"):
                selected_item = item
            for host in sorted(matches, key=lambda h: h.name.casefold()):
                child = QTreeWidgetItem([host.name, host.address, host.protocol.upper()])
                child.setIcon(0, icon("device"))
                child.setToolTip(1, literal(host.address))
                child.setSizeHint(0, QSize(0, 44))
                child.setData(0, Qt.UserRole, host.id)
                child.setData(0, Qt.UserRole + 1, "host")
                if host.protocol == "serial":
                    source = f"{host.baud_rate} baud • {host.serial_format}"
                else:
                    source = "Group credentials" if host.inherit_credentials else "Custom credentials"
                child.setToolTip(0, literal(f"{host.name}\n{source}"))
                item.addChild(child)
                first_device = first_device or child
                if identity == (host.id, "host"):
                    selected_item = child
            item.setExpanded(True if query else self._group_expansion.get(group.name, True))
            visible_devices += len(matches)
        target = selected_item or (first_device if query else self.host_tree.topLevelItem(0))
        if target:
            self.host_tree.setCurrentItem(target)
        self.host_tree.blockSignals(False)
        groups, devices = len(self.workspace.groups), len(self.workspace.hosts)
        count = f"{visible_devices} of {devices}" if query else str(devices)
        self.host_count.setText(f"{groups} {'group' if groups == 1 else 'groups'}    ·    "
                                f"{count} {'device' if devices == 1 else 'devices'}")
        self.update_details()

    def update_details(self):
        host = self.selected_host()
        group = self.selected_group()
        self.connect_button.setVisible(host is not None)
        self.connect_button.setEnabled(host is not None)
        self.add_device_button.setVisible(host is None)
        self.add_device_button.setEnabled(group is not None)
        self.edit_button.setEnabled(group is not None)
        self.edit_button.setText("Edit device" if host else "Edit group")
        self.delete_button.setText("Delete device" if host else "Delete group")
        members = [h for h in self.workspace.hosts if group and h.group == group.name]
        self.delete_button.setEnabled(host is not None or (group is not None and not members))
        self.delete_button.setToolTip("Move or delete its devices before deleting this group." if not host and members else "")
        self.detail_kind.setText("DEVICE DETAILS" if host else "GROUP DETAILS")
        mark = icon("device" if host else "folder", "accent", 24)
        self.detail_mark.setPixmap(mark.pixmap(QSize(24, 24), self.devicePixelRatioF()))
        if not group:
            self.detail_title.setText("No matches" if self.search.text() else "Create your first group")
            self.detail_title.setToolTip("")
            self.detail_body.setPlainText("Try another group, device name, address or tag." if self.search.text()
                                          else "Create a group for a site or project, then add your devices.")
            return
        title = host.name if host else group.name
        self.detail_title.setText(self.detail_title.fontMetrics().elidedText(title, Qt.ElideRight, 176))
        self.detail_title.setToolTip(literal(title))
        if host and host.protocol == "serial":
            self.connect_button.setText("Connect")
            self.detail_body.setHtml(detail_rows([
                ("SERIAL CONSOLE", [("Group", host.group), ("Port", host.address),
                                    ("Baud rate", host.baud_rate), ("Format", host.serial_format),
                                    ("Flow control", SERIAL_FLOW_CONTROL[host.flow_control]),
                                    ("Tags", host.tags or "None")]),
            ], "Log in at the console if prompted. Reconnect manually after checking the port."))
            return
        effective = self.workspace.resolve_host(host) if host else group
        credentials = [
            ("Username", effective.username or "Not set"),
            ("Password", "Saved" if effective.password else "Not set"),
            ("SSH key", "Selected" if effective.key_path else "Not set"),
        ]
        if host:
            credentials.insert(0, ("Source", "Group defaults" if host.inherit_credentials else "Custom"))
            sections = [
                ("CONNECTION", [("Group", host.group), ("Protocol", host.protocol.upper()),
                                ("Address", host.address), ("Port", host.port),
                                ("Tags", host.tags or "None")]),
                ("CREDENTIALS", credentials),
            ]
            notes = []
            if host.protocol == "telnet":
                notes.append("Telnet login is interactive.")
            if host.protocol in ("ssh", "telnet"):
                notes.append("Reconnect automatically." if host.auto_reconnect else "Reconnect manually.")
            note = " ".join(notes)
            self.connect_button.setText("Browse files" if host.protocol in ("ftp", "sftp") else "Connect")
        else:
            inherited = sum(h.inherit_credentials for h in members)
            consoles = sum(h.protocol == "serial" for h in members)
            counts = [("Total", len(members)), ("Using group defaults", inherited),
                      ("Custom credentials", len(members) - inherited - consoles)]
            if consoles:
                counts.append(("Serial consoles", consoles))
            sections = [
                ("DEVICES", counts),
                ("GROUP DEFAULTS", credentials),
            ]
            note = "Changes apply to new sessions and file transfers. Open sessions keep their credentials."
        self.detail_body.setHtml(detail_rows(sections, note))

    def save_workspace(self):
        self.workspace.save()
        self.statusBar().showMessage("Workspace saved • Credentials encrypted")

    def edit_selection(self):
        self.edit_host() if self.selected_host() else self.edit_group()

    def delete_selection(self):
        self.delete_host() if self.selected_host() else self.delete_group()

    def new_group(self):
        dialog = GroupDialog(self, groups=self.workspace.groups)
        if dialog.exec() != QDialog.Accepted:
            return None
        group = dialog.result_group
        self.workspace.groups.append(group)
        try:
            self.save_workspace()
        except Exception as exc:
            self.workspace.groups.remove(group)
            QMessageBox.warning(self, "Cannot save group", str(exc))
            return None
        self.search.clear()
        self.refresh_hosts()
        self.select_vault_item(group.name, "group")
        return group

    def edit_group(self):
        group = self.selected_group()
        if not group:
            return
        members = [h for h in self.workspace.hosts if h.group == group.name]
        dialog = GroupDialog(self, group, groups=self.workspace.groups, device_count=len(members))
        if dialog.exec() != QDialog.Accepted:
            return
        previous_groups, previous_hosts = self.workspace.groups[:], self.workspace.hosts[:]
        updated = dialog.result_group
        self.workspace.groups[self.workspace.groups.index(group)] = updated
        self.workspace.hosts = [replace(h, group=updated.name) if h.group == group.name else h for h in self.workspace.hosts]
        try:
            self.save_workspace()
        except Exception as exc:
            self.workspace.groups, self.workspace.hosts = previous_groups, previous_hosts
            QMessageBox.warning(self, "Cannot save group", str(exc))
            self.refresh_hosts()
            return
        self.search.clear()
        self.refresh_hosts()
        self.select_vault_item(updated.name, "group")

    def delete_group(self):
        group = self.selected_group()
        if not group:
            return
        if any(h.group == group.name for h in self.workspace.hosts):
            QMessageBox.information(self, "Group contains devices", "Move or delete its devices before deleting this group.")
            return
        if QMessageBox.question(self, "Delete group", literal(f"Delete the empty group {group.name} and its default credentials?")) != QMessageBox.Yes:
            return
        previous = self.workspace.groups[:]
        self.workspace.groups.remove(group)
        try:
            self.save_workspace()
        except Exception as exc:
            self.workspace.groups = previous
            QMessageBox.warning(self, "Cannot delete group", str(exc))
        self.refresh_hosts()

    def new_host(self):
        group = self.selected_group()
        if not self.workspace.groups:
            group = self.new_group()
            if group is None:
                return
        dialog = HostDialog(self, groups=self.workspace.groups, selected_group=group.name if group else None,
                            workspace=self.workspace)
        if dialog.exec() == QDialog.Accepted:
            self.workspace.hosts.append(dialog.result_host)
            try:
                self.save_workspace()
            except Exception as exc:
                self.workspace.hosts.pop()
                QMessageBox.warning(self, "Cannot save device", str(exc))
                self.refresh_hosts()
                return
            self.search.clear()
            self.refresh_hosts()
            self.select_vault_item(dialog.result_host.id, "host")

    def edit_host(self):
        host = self.selected_host()
        if not host:
            return
        dialog = HostDialog(self, host, groups=self.workspace.groups, workspace=self.workspace)
        if dialog.exec() == QDialog.Accepted:
            index = self.workspace.hosts.index(host)
            self.workspace.hosts[index] = dialog.result_host
            try:
                self.save_workspace()
            except Exception as exc:
                self.workspace.hosts[index] = host
                QMessageBox.warning(self, "Cannot save device", str(exc))
                self.refresh_hosts()
                return
            self.search.clear()
            self.refresh_hosts()
            self.select_vault_item(host.id, "host")

    def delete_host(self):
        host = self.selected_host()
        if not host or QMessageBox.question(self, "Delete device", literal(f"Delete {host.name}? Its recordings will remain available.")) != QMessageBox.Yes:
            return
        index = self.workspace.hosts.index(host)
        self.workspace.hosts.remove(host)
        try:
            self.save_workspace()
        except Exception as exc:
            self.workspace.hosts.insert(index, host)
            QMessageBox.warning(self, "Cannot delete device", str(exc))
        self.refresh_hosts()

    def make_sessions_page(self):
        area = self.session_area = SessionArea(self)
        self.session_tabs = area.first
        self.session_empty = area.empty
        area.save_button = button("Save layout", lambda: change_layout(area))
        area.save_button.setToolTip("Save these tabs and window positions. They reopen disconnected.")
        area.forget_button = button("Forget layout", lambda: change_layout(area, clear=True))
        area.forget_button.hide()
        layout = self.page("Terminal sessions", actions=(area.swap_button, area.windows_button,
                                                         area.forget_button, area.save_button))
        layout.addWidget(area, 1)
        shortcuts = ("Select all: Cmd+A  ·  Find: Cmd+F  ·  Copy: Cmd+C  ·  Paste: Cmd+V" if sys.platform == "darwin" else
                     "Select all: Ctrl+A  ·  Find: Ctrl+F  ·  Copy: Ctrl+Shift+C  ·  Paste: Ctrl+Shift+V")
        layout.addWidget(label(shortcuts, "muted"))

    def serial_quick_connect(self):
        if self.demo:
            QMessageBox.information(self, "Demo workspace", "Open a real workspace to connect a serial console.")
            return
        dialog = SerialQuickConnectDialog(self, workspace=self.workspace)
        if dialog.exec() == QDialog.Accepted:
            self.open_terminal(dialog.result_host)
        dialog.deleteLater()

    def connect_selected(self):
        host = self.selected_host()
        if not host:
            return
        if self.demo:
            QMessageBox.information(self, "Demo workspace", "Demo hosts are examples. Create a real workspace to connect to your devices.")
            return
        if host.protocol in ("ftp", "sftp"):
            self.transfer_hosts.setCurrentIndex(self.transfer_hosts.findData(host.id))
            self.show_page(3)
            self.list_remote()
            return
        self.open_terminal(host)

    def open_terminal(self, host, *, placeholder=None):
        if self.closing_workspace:
            return
        try:
            pane = SessionPane(self, host)
        except Exception as exc:
            QMessageBox.warning(placeholder.window() if placeholder else self, "Cannot start session", str(exc))
            return
        self.sessions.append(pane)
        if placeholder is None:
            self.session_area.insert(pane)
            self.show_page(1)
        else:
            self.session_area.replace(placeholder, pane)
        pane.focus_view()

    def close_session(self, index):
        self.close_pane(self.session_tabs.widget(index))

    def close_pane(self, pane):
        if pane is None or self.closing_workspace:
            return
        if isinstance(pane, Placeholder):
            self.session_area.remove(pane)
            return
        if pane.worker and pane.worker.isRunning():
            if QMessageBox.question(pane.window(), "Close session",
                                    literal(f"Disconnect and close this session?\n\n{pane.details}"),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        if not self.stop_session(pane):
            return
        self.sessions.remove(pane)
        self.session_area.remove(pane)

    def stop_session(self, pane):
        """Each incomplete recording needs a decision independent of the workspace save."""
        try:
            if not pane.stop_and_wait():
                if self.closing_workspace:
                    self.statusBar().showMessage("Connections are stopping. Close again in a moment.")
                else:
                    QMessageBox.warning(pane.window(), "Session is stopping",
                                        "The connection is still closing. Try again in a moment.")
                return False
        except Exception as exc:
            problem = f"Could not save the end of the session. {exc}"
            if pane.recording_error:
                problem = f"{pane.recording_error}\n{problem}"
        else:
            if not pane.recording_error:
                return True
            problem = pane.recording_error
        return QMessageBox.question(
            self if self.closing_workspace else pane.window(), "Recording not finished",
            literal(f"{pane.details}\n\n{problem}\n\nThis recording may be incomplete. "
                    "Output already saved is kept. Close anyway?"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def confirm_key(self, host, fingerprint, public_key, parent=None):
        answer = QMessageBox.question(parent or self, "Verify SSH host key", literal(f"First connection to {host.address}:{host.port}\n\n"
            f"Host key fingerprint:\n{fingerprint}\n\nVerify this fingerprint with the device administrator before trusting it.\nTrust this key in this workspace?"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return False
        return self.save_host_key(lambda keys: trust_host_key(host, keys, public_key), parent)

    def confirm_paste(self, pane, text):
        if not self.ask_before_paste:
            return True
        prompt = QMessageBox(pane.window())
        prompt.setWindowTitle("Paste several lines")
        prompt.setIcon(QMessageBox.Question)
        prompt.setTextFormat(Qt.PlainText)
        lines = text.strip().count("\n") + 1
        prompt.setText(f"Paste {lines} lines into {pane.host.name}?")
        prompt.setInformativeText("Each line is sent as if you pressed Enter after it, so commands can run straight away.")
        prompt.setDetailedText(text if len(text) <= 20_000 else text[:20_000] + "\n…")
        remember = QCheckBox("Don't ask again")
        prompt.setCheckBox(remember)
        paste_button = prompt.addButton("Paste", QMessageBox.AcceptRole)
        cancel_button = prompt.addButton(QMessageBox.Cancel)
        prompt.setDefaultButton(cancel_button)
        prompt.setEscapeButton(cancel_button)
        # The text was meant for this connection, so the question ends with it.
        pane.connection_status.connect(prompt.reject)
        prompt.exec()
        prompt.deleteLater()
        if prompt.clickedButton() != paste_button:
            return False
        if remember.isChecked():
            self.ask_before_paste = False
            if self.settings:
                self.settings.setValue(PASTE_KEY, False)
        return True

    def confirm_changed_key(self, host, change, parent=None):
        if not change.public_key:
            QMessageBox.warning(parent or self, "SSH connection blocked", str(change))
            return False
        prompt = QMessageBox(parent or self)
        prompt.setWindowTitle("SSH host key changed")
        prompt.setIcon(QMessageBox.Warning)
        prompt.setTextFormat(Qt.PlainText)
        previous = "\n".join(change.previous_fingerprints)
        prompt.setText(f"The SSH host key for {host.address}:{host.port} has changed.\n\n"
                       f"Saved fingerprint(s):\n{previous}\n\n"
                       f"New fingerprint:\n{change.fingerprint}\n\n"
                       "This can follow a switch reset or key rotation, but can also mean you are connecting to a different device. "
                       "Verify the new fingerprint with the device administrator before replacing the saved key.")
        replace_button = prompt.addButton("Replace key", QMessageBox.AcceptRole)
        cancel_button = prompt.addButton(QMessageBox.Cancel)
        prompt.setDefaultButton(cancel_button)
        prompt.setEscapeButton(cancel_button)
        prompt.exec()
        if prompt.clickedButton() != replace_button:
            return False
        return self.save_host_key(lambda keys: replace_host_key(host, keys, change), parent)

    def save_host_key(self, update, parent=None):
        # Stage trust separately so active connections cannot see an approval
        # until it has been saved in the encrypted workspace.
        staged = TrustedKeys(self.known_hosts.read_text())
        previous = self.workspace.settings.get("known_hosts")
        try:
            update(staged)
            self.workspace.settings["known_hosts"] = staged.read_text()
            self.save_workspace()
        except Exception as exc:
            if previous is None:
                self.workspace.settings.pop("known_hosts", None)
            else:
                self.workspace.settings["known_hosts"] = previous
            QMessageBox.warning(parent or self, "Cannot save host key", str(exc))
            return False
        self.known_hosts.write_bytes(staged.read_bytes())
        return True

    def make_recordings_page(self):
        layout = self.page("Recordings")
        archive_bar = QHBoxLayout()
        self.archive_query = QLineEdit()
        self.archive_query.setPlaceholderText("Search output across all recordings")
        self.archive_query.setAccessibleName("Search all recordings")
        self.archive_query.setClearButtonEnabled(True)
        self.archive_query.returnPressed.connect(self.search_archive)
        self.archive_query.textChanged.connect(self.reset_archive)
        archive_bar.addWidget(self.archive_query, 1)
        self.archive_button = button("Search all", self.toggle_archive_search, True, glyph="search")
        archive_bar.addWidget(self.archive_button)
        self.archive_status = label("", "muted")
        archive_bar.addWidget(self.archive_status)
        layout.addLayout(archive_bar)
        self.archive_timer = QTimer(self)
        self.archive_timer.timeout.connect(self.advance_archive_search)
        self.archive_task = None
        self.archive_sessions = []
        self.archive_unreadable = 0
        self.archive_results = table(["DEVICE", "STARTED", "FIRST MATCH"])
        for column, width in enumerate([180, 200]):
            self.archive_results.horizontalHeader().setSectionResizeMode(column, QHeaderView.Interactive)
            self.archive_results.setColumnWidth(column, width)
        self.archive_results.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.archive_results.itemSelectionChanged.connect(self.open_archive_result)
        self.archive_results.hide()
        layout.addWidget(self.archive_results, 2)
        self.records = table(["HOST", "PROTOCOL", "STARTED", "STATUS"])
        self.records.setItemDelegateForColumn(1, ProtocolDelegate(self.records))
        self.records.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.records.itemSelectionChanged.connect(self.read_record)
        layout.addWidget(self.records, 2)
        self.record_view = RecordingView()
        self.record_view.setReadOnly(True)
        self.record_view.setFont(QFont("Menlo" if sys.platform == "darwin" else "Consolas", 12))
        self.record_view.find_requested.connect(self.show_record_find)
        self.record_view.match_found.connect(self.show_record_match)
        self.record_view.status.connect(self.statusBar().showMessage)
        tools = QHBoxLayout()
        tools.addWidget(button("Select all", self.record_view.selectAll))
        tools.addWidget(button("Copy", self.record_view.copy, glyph="copy"))
        tools.addWidget(button("Find…", self.show_record_find, glyph="search"))
        tools.addStretch()
        self.record_delete = button("Delete recording", self.delete_records, glyph="delete", kind="danger")
        self.record_delete.setToolTip("Select several with Shift or " + ("Cmd" if sys.platform == "darwin" else "Ctrl") + ".")
        tools.addWidget(self.record_delete)
        layout.addLayout(tools)
        self.record_find_bar = QWidget()
        search = QHBoxLayout(self.record_find_bar)
        search.setContentsMargins(0, 0, 0, 0)
        self.record_find = QLineEdit()
        self.record_find.setPlaceholderText("Find in the entire recording")
        self.record_find.returnPressed.connect(lambda: self.find_record(False))
        self.record_find.textChanged.connect(lambda: self.record_view.cancel_operation())
        search.addWidget(self.record_find, 1)
        search.addWidget(button("Previous", lambda: self.find_record(True)))
        search.addWidget(button("Next", lambda: self.find_record(False)))
        search.addWidget(button("Close", self.close_record_find))
        layout.addWidget(self.record_find_bar)
        self.record_find_bar.hide()
        find_action = QAction("Find in recording", self.record_view)
        find_action.setShortcut(QKeySequence.Find)
        find_action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        find_action.triggered.connect(self.show_record_find)
        layout.parentWidget().addAction(find_action)
        for shortcut, callback in (("Escape", self.close_record_find),
                                   ("Shift+Return", lambda: self.find_record(True)),
                                   ("Shift+Enter", lambda: self.find_record(True))):
            action = QAction(self.record_find_bar)
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            action.triggered.connect(callback)
            self.record_find_bar.addAction(action)
        layout.addWidget(self.record_view, 3)
        row = QHBoxLayout()
        self.record_prev = button("Previous output", lambda: self.read_record_page(-1))
        self.record_next = button("Next output", lambda: self.read_record_page(1))
        self.record_position = label("", "muted")
        row.addWidget(self.record_prev)
        row.addWidget(self.record_next)
        row.addWidget(self.record_position)
        row.addStretch()
        self.record_export = button("Export raw transcript", self.export_record, glyph="export")
        row.addWidget(self.record_export)
        row.addWidget(button("Refresh", self.refresh_records, glyph="refresh"))
        layout.addLayout(row)
        self.read_record()

    def cancel_archive_search(self):
        self.archive_timer.stop()
        self.archive_task = None
        self.archive_button.setText("Search all")

    def reset_archive(self):
        self.cancel_archive_search()
        if not self.archive_results.isHidden():
            self.record_view.cancel_operation()
            self.archive_results.hide()
            self.archive_results.setRowCount(0)
            self.records.show()
            self.update_record_actions()
        self.archive_status.clear()

    def toggle_archive_search(self):
        if self.archive_timer.isActive():
            self.cancel_archive_search()
            self.archive_status.setText("Stopped")
        else:
            self.search_archive()

    def search_archive(self):
        query = self.archive_query.text()
        self.reset_archive()
        if not query:
            self.archive_query.setFocus()
            return
        self.refresh_records()
        self.close_record_find()
        self.select_records([])
        self.records.hide()
        self.archive_results.show()
        self.update_record_actions()
        self.archive_query.setFocus()
        # Sessions can start or end during a search, so do not rely on list rows.
        self.archive_sessions = [
            (self.records.item(row, 0).data(Qt.UserRole), self.records.item(row, 0).text(), self.records.item(row, 2).text())
            for row in range(self.records.rowCount())]
        self.archive_unreadable = 0
        self.archive_task = RecordingView.search_archive(self.store, [item[0] for item in self.archive_sessions], query)
        self.archive_button.setText("Stop")
        self.archive_status.setText(f"Searching 0 of {len(self.archive_sessions)}")
        self.archive_timer.start(0)

    def advance_archive_search(self):
        if self.archive_task is None:
            return
        try:
            result = next(self.archive_task)
        except StopIteration:
            self.cancel_archive_search()
            self.show_match_count()
            return
        except Exception as exc:
            self.cancel_archive_search()
            self.archive_status.setText("Search failed")
            self.statusBar().showMessage(f"Archive search stopped: {exc}")
            return
        if result is None:
            return
        index, snippet, damaged = result
        self.archive_unreadable += damaged
        self.archive_status.setText(f"Searching {index + 1} of {len(self.archive_sessions)}")
        if snippet is not None:
            session_id, device, started = self.archive_sessions[index]
            put_row(self.archive_results, [device, started, snippet], session_id)
            self.archive_results.item(self.archive_results.rowCount() - 1, 2).setToolTip(
                literal(snippet))

    def show_match_count(self):
        count = self.archive_results.rowCount()
        text = f"{count} matching recording{'s' if count != 1 else ''}" if count else "No matches"
        if self.archive_unreadable:
            text += f" • {self.archive_unreadable} could not be read"
        self.archive_status.setText(text)

    def open_archive_result(self):
        self.update_record_actions()
        chosen = selected_ids(self.archive_results)
        if not chosen:
            return
        if len(chosen) > 1:
            self.select_records([])
            return
        if self.current_record() == chosen[0]:
            self.read_record()
        else:
            self.select_records(chosen)
        self.record_find.setText(self.archive_query.text())
        self.record_find_bar.show()
        self.find_record()

    def show_record_find(self):
        self.record_find_bar.show()
        self.record_find.setFocus()
        self.record_find.selectAll()

    def close_record_find(self):
        self.record_view.cancel_operation()
        self.record_find_bar.hide()
        self.record_view.setFocus()

    def find_record(self, backwards=False):
        self.record_view.find_text(self.record_find.text(), backwards)

    def show_record_match(self, offset, text, start, end):
        self.record_offset = offset
        self.record_view.show_match(offset, text, start, end)
        count = self.store.output_count(self.current_record())
        self.record_position.setText(f"{offset + 1}–{min(count, offset + 100)} / {count} chunks")
        self.record_prev.setEnabled(offset > 0)
        self.record_next.setEnabled(offset + 100 < count)

    def refresh_records(self):
        self.reset_archive()
        self.update_record_rows()
        if self.current_record() is not None:
            self.reload_record()
        elif self.records.rowCount() and not selected_ids(self.records):
            self.select_records([self.records.item(0, 0).data(Qt.UserRole)])

    def session_recorded(self, session_id):
        """Show a session that ended without disturbing any other reading or search."""
        if self.pages.currentIndex() != 2:
            return  # Opening the page reads the list and the selected recording again.
        self.update_record_rows()
        if not selected_ids(self.records) and self.archive_results.isHidden() and self.records.rowCount():
            self.select_records([self.records.item(0, 0).data(Qt.UserRole)])
        elif self.current_record() == session_id and not self.record_view.busy:
            self.reload_record()

    def update_record_rows(self):
        selected = selected_ids(self.records)
        try:
            records = self.store.list_sessions()
            with QSignalBlocker(self.records):
                self.records.setRowCount(0)
                for record in records:
                    put_row(self.records, [record["name"], record["protocol"].upper(), start_time(record), record["status"]], record["id"])
                self.select_records(selected)
        except Exception as exc:
            self.statusBar().showMessage("Could not read recordings: " + str(exc))
        self.update_record_actions()

    def select_records(self, session_ids):
        """Select exactly these recordings. selectRow() would follow any modifier key being held."""
        model, chosen, last = self.records.model(), QItemSelection(), self.records.columnCount() - 1
        wanted = set(session_ids)
        rows = [row for row in range(self.records.rowCount()) if self.records.item(row, 0).data(Qt.UserRole) in wanted]
        for row in rows:
            chosen.select(model.index(row, 0), model.index(row, last))
        selection = self.records.selectionModel()
        selection.setCurrentIndex(model.index(rows[0], 0) if rows else QModelIndex(), QItemSelectionModel.NoUpdate)
        selection.select(chosen, QItemSelectionModel.ClearAndSelect)

    def current_record(self):
        """The recording being read. Selecting several, to delete them, shows none."""
        chosen = selected_ids(self.records)
        return chosen[0] if len(chosen) == 1 else None

    def selected_recordings(self):
        return selected_ids(self.records if self.archive_results.isHidden() else self.archive_results)

    def update_record_actions(self):
        count = len(self.selected_recordings())
        self.record_delete.setEnabled(count > 0)
        self.record_delete.setText(f"Delete {count} recordings" if count > 1 else "Delete recording")
        self.record_export.setEnabled(self.current_record() is not None)
        self.record_view.setPlaceholderText(f"{count} recordings selected." if count > 1 else "Select a session to read its recorded output.")

    def delete_records(self):
        chosen = set(self.selected_recordings())
        # An open tab still saves to its recording, and reads its scrollback from it.
        in_use = {pane.session_id for pane in self.sessions}
        try:
            records = [record for record in self.store.list_sessions() if record["id"] in chosen and record["id"] not in in_use]
        except Exception as exc:
            QMessageBox.warning(self, "Cannot delete recordings", str(exc))
            return
        kept = len(in_use.intersection(chosen))
        if not records:
            if kept:
                QMessageBox.information(self, "Session still open", "A recording cannot be deleted while its session is open. Close its tab first.")
            return
        count = len(records)
        text = f"Delete the recording of {recording_names(records)}?" if count == 1 else f"Delete these {count} recordings?\n\n{recording_names(records)}"
        text += "\n\nThis cannot be undone. Exports and backups you have already made keep their copies."
        if kept:
            text += f"\n\n{kept} more selected will be kept, because a recording cannot be deleted while its session is open."
        if QMessageBox.question(self, "Delete recordings", literal(text), QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.record_view.cancel_operation()
        first = min(index.row() for index in self.records.selectionModel().selectedRows()) if self.records.selectionModel().hasSelection() else 0
        # A very large recording can take several seconds.
        self.statusBar().showMessage("Deleting recordings…")
        self.statusBar().repaint()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            # Shrinking the file would hold up sessions that are still saving.
            self.store.delete_sessions([record["id"] for record in records], shrink=not self.sessions)
            error = None
        except Exception as exc:
            error = str(exc)
        finally:
            QApplication.restoreOverrideCursor()
        self.update_record_rows()
        left = {self.records.item(row, 0).data(Qt.UserRole) for row in range(self.records.rowCount())}
        deleted = sum(record["id"] not in left for record in records)
        if self.archive_results.isHidden():
            if self.records.rowCount() and not selected_ids(self.records):
                self.select_records([self.records.item(min(first, self.records.rowCount() - 1), 0).data(Qt.UserRole)])
        else:
            with QSignalBlocker(self.archive_results):
                for row in reversed(range(self.archive_results.rowCount())):
                    if self.archive_results.item(row, 0).data(Qt.UserRole) not in left:
                        self.archive_results.removeRow(row)
                self.archive_results.clearSelection()
            if "matching" in self.archive_status.text():
                self.show_match_count()
        self.read_record()
        if error:
            self.statusBar().showMessage("Not every recording was deleted.")
            QMessageBox.warning(self, "Cannot delete recordings", f"{deleted} of {count} recordings deleted. {error}")
        else:
            self.statusBar().showMessage(f"{count} recording{'s' if count != 1 else ''} deleted.")

    def reload_record(self):
        """Read the current page again, keeping its position."""
        bar = self.record_view.verticalScrollBar()
        position = bar.value()
        self.read_record_page(0)
        bar.setValue(position)

    def read_record(self):
        self.record_offset = 0
        self.read_record_page(0)

    def read_record_page(self, direction):
        session_id = self.current_record()
        self.record_view.cancel_operation()
        self.update_record_actions()
        if not session_id:
            self.record_view.set_record(self.store, None, 0, 0)
            self.record_view.clear()
            self.record_position.clear()
            self.record_prev.setEnabled(False)
            self.record_next.setEnabled(False)
            return
        try:
            count = self.store.output_count(session_id)
            self.record_offset = max(0, min(max(0, ((count - 1) // 100) * 100), self.record_offset + direction * 100))
            self.record_view.set_record(self.store, session_id, self.record_offset, count)
            self.record_position.setText(f"{self.record_offset + 1 if count else 0}–{min(count, self.record_offset + 100)} / {count} chunks")
            self.record_prev.setEnabled(self.record_offset > 0)
            self.record_next.setEnabled(self.record_offset + 100 < count)
            self.record_view.setPlainText(self.record_view.render_page(self.record_offset))
        except Exception as exc:
            self.record_view.clear()
            QMessageBox.warning(self, "Recording", str(exc))

    def export_record(self):
        session_id = self.current_record()
        if not session_id:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export unencrypted transcript", "session.log", "Terminal log (*.log)")
        if not path:
            return
        try:
            # A later page may be unreadable. Keep the previous export until the whole log is ready.
            target = Path(path)
            self.workspace.check_output_path(target, "transcript")
            count = self.store.output_count(session_id)
            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".pint-") as staging:
                if self.settings:
                    self.settings.setValue(EXPORT_KEY, staging)
                    self.settings.sync()
                with tempfile.NamedTemporaryFile(dir=staging, mode="w", encoding="utf-8",
                                                 newline="", delete=False) as stream:
                    for offset in range(0, count, 100):
                        stream.writelines(self.store.read_output(session_id, offset, min(count - offset, 100)))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(stream.name, target)
            self.statusBar().showMessage("Transcript exported as an unencrypted file.")
        except Exception as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
        finally:
            clear_unfinished_export(self.settings)

    def make_transfer_page(self):
        layout = self.page("File transfer", "Select multiple files with Shift or " + ("Cmd" if sys.platform == "darwin" else "Ctrl") + " to queue uploads or downloads.")
        self._transfer_target = None
        self.local_folder = None
        self.local_history = []
        self.remote_history = []
        bar = QHBoxLayout()
        bar.addWidget(label("Saved device", "muted"))
        self.transfer_hosts = QComboBox()
        self.transfer_hosts.setMinimumWidth(260)
        self.transfer_hosts.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        bar.addWidget(self.transfer_hosts, 1)
        bar.addWidget(button("Connect / refresh", self.list_remote, True, glyph="refresh"))
        layout.addLayout(bar)

        panes = QHBoxLayout()
        panes.setSpacing(16)
        local = QVBoxLayout()
        local.setSpacing(8)
        local_header = QHBoxLayout()
        local_header.addWidget(label("Local device", "section"), 1)
        self.open_file_button = button("Open file", self.open_local_file, glyph="open")
        self.open_file_button.setToolTip("Open the selected local file in its default application. Only open files you trust.")
        self.open_file_button.setEnabled(False)
        reveal = "Show in Finder" if sys.platform == "darwin" else "Show in Explorer"
        self.reveal_button = button(reveal, self.reveal_local_file, glyph="folder")
        self.reveal_button.setEnabled(False)
        self.reveal_button.setVisible(sys.platform in ("darwin", "win32"))
        local_header.addWidget(self.reveal_button)
        local_header.addWidget(self.open_file_button)
        local.addLayout(local_header)
        local_bar = QHBoxLayout()
        self.local_back_button = button("Back", self.local_back, glyph="back")
        self.local_back_button.setAccessibleName("Back to previous local folder")
        self.local_back_button.setEnabled(False)
        local_bar.addWidget(self.local_back_button)
        self.local_path = QLineEdit(str(Path.home()))
        self.local_path.setAccessibleName("Local folder")
        self.local_path.returnPressed.connect(self.list_local)
        local_bar.addWidget(self.local_path, 1)
        local_bar.addWidget(button("Browse", self.choose_local, glyph="folder"))
        local.addLayout(local_bar)
        self.local_files = self.file_table()
        self.local_files.itemDoubleClicked.connect(self.open_local_folder)
        self.local_files.itemSelectionChanged.connect(self.update_open_file)
        local.addWidget(self.local_files, 1)

        remote = QVBoxLayout()
        remote.setSpacing(8)
        remote_header = QHBoxLayout()
        remote_header.addWidget(label("Remote host", "section"), 1)
        remote_header.addWidget(button("New folder", self.remote_mkdir, glyph="new_folder"))
        remote.addLayout(remote_header)
        remote_bar = QHBoxLayout()
        self.remote_back_button = button("Back", self.remote_back, glyph="back")
        self.remote_back_button.setAccessibleName("Back to previous remote folder")
        self.remote_back_button.setEnabled(False)
        remote_bar.addWidget(self.remote_back_button)
        self.remote_location = QLineEdit(".")
        self.remote_location.setAccessibleName("Remote folder")
        self.remote_location.returnPressed.connect(self.list_remote)
        remote_bar.addWidget(self.remote_location, 1)
        parent = button("Up", self.remote_parent, glyph="up")
        parent.setToolTip("Go to the parent folder")
        remote_bar.addWidget(parent)
        remote.addLayout(remote_bar)
        self.remote_files = self.file_table()
        self.remote_files.itemDoubleClicked.connect(self.open_remote_folder)
        remote.addWidget(self.remote_files, 1)
        panes.addLayout(local, 1)
        panes.addLayout(remote, 1)
        layout.addLayout(panes, 1)
        actions = QHBoxLayout()
        actions.addWidget(button("Upload", self.upload_file, glyph="upload"))
        actions.addWidget(button("Download", self.download_file, True, glyph="download"))
        self.cancel_transfer_button = button("Cancel", self.cancel_transfer)
        self.cancel_transfer_button.setEnabled(False)
        actions.addWidget(self.cancel_transfer_button)
        self.file_queue = TransferQueue(self)
        actions.addWidget(self.file_queue.toggle)
        self.transfer_status = label("Choose a saved host to browse its files.", "muted")
        self.transfer_status.setWordWrap(True)
        self.transfer_status.setTextFormat(Qt.PlainText)
        actions.addWidget(self.transfer_status, 1)
        layout.addLayout(actions)
        self.transfer_progress = QProgressBar()
        self.transfer_progress.setTextVisible(False)
        self.transfer_progress.setFixedHeight(8)
        self.transfer_progress.hide()
        layout.addWidget(self.transfer_progress)
        layout.addWidget(self.file_queue)
        self.transfer_hosts.currentIndexChanged.connect(self.reset_remote)
        self.list_local()

    @staticmethod
    def file_table():
        files = table(["NAME", "SIZE", "MODIFIED"])
        files.setItemDelegateForColumn(0, FileDelegate(files))
        files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        files.setSortingEnabled(True)
        files.sortByColumn(0, Qt.AscendingOrder)
        header = files.horizontalHeader()
        header.setToolTip("Click a heading to sort. Modified dates use your local time.")
        for index, width in ((1, 96), (2, 118)):
            header.setSectionResizeMode(index, QHeaderView.Interactive)
            header.resizeSection(index, width)
        files.verticalHeader().setDefaultSectionSize(files.fontMetrics().height() * 2 + 16)
        return files

    def reset_remote(self, *_):
        self._transfer_target = self.transfer_target()
        self.remote_files.setRowCount(0)
        self.remote_location.setText(".")
        self.remote_path = "."
        self.remote_host_id = None
        self.remote_history = []
        self.remote_back_button.setEnabled(False)
        if not self.jobs:
            self.transfer_status.setText("Choose a saved host to browse its files.")

    def choose_local(self):
        path = QFileDialog.getExistingDirectory(self, "Local folder", self.local_path.text())
        if path:
            self.visit_local(path)

    def list_local(self):
        self.visit_local(self.local_path.text())

    def local_back(self):
        if self.local_history:
            self.visit_local(self.local_history[-1], back=True)

    def visit_local(self, path, *, back=False, select=None):
        try:
            folder = Path(path).expanduser().resolve()
            entries = [dict(name="..", is_dir=True, size=0, modified=None,
                            data=str(folder.parent), parent=True)]
            for entry in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold())):
                if entry.name.startswith(".") and entry.name != select:
                    continue
                try:
                    metadata = entry.stat()
                except OSError:
                    # Broken or looping links, denied entries and files removed
                    # during the scan must not hide the rest of the folder.
                    continue
                entries.append(dict(name=entry.name, is_dir=entry.is_dir(),
                                    size=metadata.st_size, modified=metadata.st_mtime, data=str(entry)))
        except (OSError, RuntimeError, ValueError) as exc:
            if self.local_folder is not None:
                self.local_path.setText(str(self.local_folder))
            self.transfer_status.setText(str(exc))
            return

        if back:
            self.local_history.pop()
        elif self.local_folder is not None and folder != self.local_folder:
            self.local_history.append(self.local_folder)
        self.local_folder = folder
        self.local_back_button.setEnabled(bool(self.local_history))
        self.local_path.setText(str(folder))
        self.populate_file_table(self.local_files, entries, select=str(folder / select) if select else None)

    def populate_file_table(self, widget, entries, *, select=None):
        selected = selected_data(widget) if select is None else select
        selected_name = selected.get("name") if isinstance(selected, dict) else selected
        widget.setSortingEnabled(False)
        widget.setRowCount(0)
        selected_item = None
        for entry in entries:
            row = widget.rowCount()
            widget.insertRow(row)
            parent = entry.get("parent", False)
            modified = entry.get("modified")
            formatted = "" if parent else format_modified(modified)
            name = TransferFileItem(entry["name"], (not entry["is_dir"], entry["name"].casefold()), parent=parent)
            data = entry.get("data", entry)
            name.setData(Qt.UserRole, data)
            name.setData(Qt.UserRole + 1, "up" if parent else "folder" if entry["is_dir"] else "file")
            kind = "Folder" if entry["is_dir"] else "Link" if entry.get("is_link") else ""
            size = TransferFileItem(kind or format_size(entry.get("size", 0)), entry.get("size", 0), parent=parent)
            stamp = "\n".join(formatted.rsplit(" ", 1))
            date = TransferFileItem(stamp, modified or 0, parent=parent, unknown=formatted == "Unknown")
            for column, item in enumerate((name, size, date)):
                tooltip = formatted if item is date else item.text()
                if item is size and not entry["is_dir"]:
                    tooltip = "Double-click to open a linked folder." if kind else f"{entry.get('size', 0):,} bytes"
                item.setToolTip(literal(tooltip))
                widget.setItem(row, column, item)
            item_name = data.get("name") if isinstance(data, dict) else data
            if item_name == selected_name:
                selected_item = name
        widget.setSortingEnabled(True)
        if selected_item is not None:
            # Completion may arrive while a selection modifier is still held.
            widget.setCurrentItem(selected_item, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
            widget.scrollToItem(selected_item)

    def open_local_folder(self, _):
        path = selected_data(self.local_files)
        if path and Path(path).is_dir():
            self.visit_local(path)

    def selected_local_file(self):
        rows = self.local_files.selectionModel().selectedRows()
        if len(rows) == 1:
            path = rows[0].data(Qt.UserRole)
            if path and Path(path).is_file():
                return path
        return None

    def update_open_file(self):
        enabled = bool(self.selected_local_file())
        self.open_file_button.setEnabled(enabled)
        self.reveal_button.setEnabled(enabled)

    def open_local_file(self):
        path = self.selected_local_file()
        if not path:
            self.update_open_file()
            self.transfer_status.setText("Select an available local file to open.")
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.transfer_status.setText("Could not open this file. Check its default application.")

    def reveal_local_file(self):
        path = self.selected_local_file()
        if not path or not reveal_file(path):
            self.update_open_file()
            self.transfer_status.setText("Could not show this file in its folder.")

    def transfer_host(self):
        host_id = self.transfer_hosts.currentData()
        return next((h for h in self.workspace.hosts if h.id == host_id), None)

    def transfer_target(self):
        """Copy the connection details in use, to detect a later change to them."""
        host = self.transfer_host()
        try:
            return self.workspace.resolve_host(host) if host else None
        except ValueError:
            return None

    def run_transfer(self, operation, completed, description):
        host = self.transfer_host()
        if not host or self.demo:
            self.transfer_status.setText("Select a real saved host first.")
            return
        if self.jobs:
            self.transfer_status.setText("A transfer operation is already running.")
            return
        try:
            host = self.workspace.resolve_host(host)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot start file operation", str(exc))
            return
        def execute(progress):
            client = TransferClient(host, self.known_hosts)
            self.active_transfer_client = client
            if self.transfer_cancelled:
                return None
            with client:
                if self.transfer_cancelled:
                    return None
                return operation(client, progress)
        job = Job(execute, self)
        self.jobs.append(job)
        self.transfer_status.setText(description)
        self.transfer_cancelled = False
        self.remote_back_button.setEnabled(False)
        self.cancel_transfer_button.setEnabled(True)
        self.transfer_progress.setRange(0, 0)
        self.transfer_progress.show()
        job.progress.connect(self.update_transfer_progress)
        result, errors = [], []
        job.completed.connect(result.append)
        job.failed.connect(errors.append)
        def finished():
            # Clear the completed worker before a callback starts a follow-up
            # operation, such as uploading after an existence check.
            self.transfer_progress.hide()
            self.transfer_finished()
            self.jobs.remove(job)
            job.deleteLater()
            if self.transfer_cancelled:
                if self.file_queue.active:
                    self.file_queue.finish("Cancelled")
                else:
                    self.transfer_status.setText("File operation cancelled.")
            elif errors:
                if self.file_queue.active:
                    # Every other file would need the same answer, or send the same wrong password.
                    if isinstance(errors[0], (UnknownHostKey, ChangedHostKey, LoginRefused, PermissionDenied)):
                        self.file_queue.cancel_all()
                        self.transfer_cancelled = False
                        self.transfer_error(host, errors[0])
                    self.file_queue.finish("Failed", readable(error_text(errors[0])))
                else:
                    self.transfer_error(host, errors[0])
            elif result:
                completed(result[0])
        job.finished.connect(finished)
        job.start()

    def cancel_transfer(self):
        self.transfer_cancelled = True
        self.cancel_transfer_button.setEnabled(False)
        self.transfer_status.setText("Cancelling file operation…")
        if self.active_transfer_client:
            self.active_transfer_client.cancel()

    def transfer_finished(self):
        self.active_transfer_client = None
        self.remote_back_button.setEnabled(bool(self.remote_history))
        self.cancel_transfer_button.setEnabled(False)

    def update_transfer_progress(self, transferred, total):
        self.file_queue.progress(transferred, total)
        if total > 0:
            self.transfer_progress.setRange(0, 100)
            self.transfer_progress.setValue(int(transferred * 100 / total))

    def transfer_error(self, host, exc):
        if self.transfer_cancelled:
            self.transfer_status.setText("File operation cancelled.")
            return
        self.transfer_status.setText(readable(error_text(exc)))
        if isinstance(exc, UnknownHostKey):
            if self.confirm_key(host, exc.fingerprint, exc.public_key):
                self.transfer_status.setText("Host key saved. Connect again to continue.")
        elif isinstance(exc, ChangedHostKey) and exc.public_key:
            if self.confirm_changed_key(host, exc):
                self.transfer_status.setText("Host key replaced. Connect again to continue.")
        else:
            QMessageBox.warning(self, "File transfer", literal(readable(error_text(exc))))

    def list_remote(self):
        self.visit_remote(self.remote_location.text().strip() or ".")

    def remote_back(self):
        if self.remote_history:
            self.visit_remote(self.remote_history[-1], back=True)

    def visit_remote(self, path, *, back=False):
        if self.jobs:
            self.transfer_status.setText("A transfer operation is already running.")
            return
        host_id = self.transfer_hosts.currentData()
        # Keep the address and rows together if a listing fails or is cancelled.
        if self.remote_host_id is not None:
            self.remote_location.setText(self.remote_path)
        location = self.remote_location.text()
        history = self.remote_history
        def completed(entries):
            # A host refresh or switching away and back starts a new history.
            if history is not self.remote_history or self.remote_location.text() != location:
                self.transfer_status.setText("The destination changed. Refresh to browse it.")
                return
            if back:
                history.pop()
            elif self.remote_host_id is not None and path != self.remote_path:
                history.append(self.remote_path)
            if path != self.remote_path:
                self.remote_files.setCurrentItem(None)
            self.remote_path, self.remote_host_id = path, host_id
            self.remote_location.setText(path)
            self.remote_back_button.setEnabled(bool(history))
            self.populate_file_table(self.remote_files, [{**entry, "name": readable(entry["name"]), "data": entry}
                                                         for entry in entries])
            self.transfer_status.setText(f"{len(entries)} items • {readable(path)}")
        self.run_transfer(lambda client, _: client.listdir(path), completed, "Reading remote folder…")

    def open_remote_folder(self, _):
        entry = selected_data(self.remote_files)
        # Opening a link may be the only way to learn where it leads.
        if entry and (entry["is_dir"] or entry.get("is_link")):
            self.visit_remote(posixpath.join(self.remote_path, entry["name"]))

    def remote_parent(self):
        self.visit_remote(posixpath.normpath(posixpath.join(self.remote_path, "..")))

    def remote_mkdir(self):
        name, ok = QInputDialog.getText(self, "New remote folder", "Folder name:")
        if ok and name and "/" not in name and name not in (".", ".."):
            path = posixpath.join(self.remote_location.text(), name)
            self.run_transfer(lambda client, _: client.mkdir(path), lambda _: self.transfer_status.setText("Folder created. Refresh to view it."), "Creating folder…")

    def upload_file(self):
        self.enqueue_files(True)

    def download_file(self):
        self.enqueue_files(False)

    def enqueue_files(self, upload):
        host = self.transfer_host()
        if not host or self.demo:
            self.transfer_status.setText("Select a real saved host first.")
            return
        if self.jobs and not self.file_queue.active:
            self.transfer_status.setText("Wait for the current operation to finish.")
            return
        try:
            host = self.workspace.resolve_host(host)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot start file operation", str(exc))
            return
        table = self.local_files if upload else self.remote_files
        rows = sorted(table.selectionModel().selectedRows(), key=lambda index: index.row())
        files = [index.data(Qt.UserRole) for index in rows]
        destination = self.remote_location.text().strip() or "."
        if not files or any(not Path(value).is_file() if upload else value["is_dir"] for value in files):
            self.transfer_status.setText("Select files only. Folders cannot be queued.")
            return
        if upload:
            items = [Transfer(host, destination, Path(path), posixpath.join(destination, Path(path).name), True)
                     for path in files]
        else:
            if self.remote_host_id != host.id or self.remote_path != destination:
                self.transfer_status.setText("Refresh this host before downloading.")
                return
            folder = self.local_folder or Path.home()
            names = [readable(entry["name"]) for entry in files]
            if any(not name or name in (".", "..") or "/" in name or "\\" in name or ":" in name
                   or chr(0) in name or (sys.platform == "win32" and
                       (Path(name).is_reserved() or name.endswith((" ", ".")))) for name in names):
                self.transfer_status.setText("A remote name is unsafe for this computer.")
                return
            single = len(names) == 1
            if single:
                path, _ = QFileDialog.getSaveFileName(self, "Download file", str(folder / names[0]))
            else:
                path = QFileDialog.getExistingDirectory(self, "Download files to folder", str(folder))
            if not path:
                return
            items = [Transfer(host, destination, Path(path) if single else Path(path) / name,
                              posixpath.join(destination, entry["name"]), False, single and not self.file_queue.active)
                     for entry, name in zip(files, names)]
        self.file_queue.add(items)

    def make_tftp_page(self):
        layout = self.page("TFTP host", "Serve configuration and firmware files from a read-only folder.")
        panel = QFrame()
        panel.setObjectName("panel")
        form = QFormLayout(panel)
        form.setContentsMargins(24, 24, 24, 24)
        form.setSpacing(18)
        self.tftp_root = QLineEdit()
        self.tftp_root.setPlaceholderText("Choose a folder to serve")
        root_row = QWidget()
        row = QHBoxLayout(root_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.tftp_root)
        browse = button("Browse", self.choose_tftp_root, glyph="folder")
        row.addWidget(browse)
        self.tftp_address = QLineEdit("127.0.0.1")
        self.tftp_port = QSpinBox()
        self.tftp_port.setRange(1, 65535)
        self.tftp_port.setValue(1069)
        self.tftp_fields = [self.tftp_root, browse, self.tftp_address, self.tftp_port]
        form.addRow("Folder", root_row)
        form.addRow("Bind IPv4 address", self.tftp_address)
        form.addRow("UDP port", self.tftp_port)
        layout.addWidget(panel)
        note = label("Use your network interface address for device access. 127.0.0.1 is local only.\n"
                     "TFTP has no authentication or encryption. Only files in the selected folder are served; uploads are disabled.\n"
                     "Most devices expect UDP 69. Binding that port may need OS configuration; the app does not elevate itself.", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.tftp_toggle = button("Start TFTP host", self.toggle_tftp, True)
        layout.addWidget(self.tftp_toggle, alignment=Qt.AlignLeft)
        self.tftp_log = QPlainTextEdit()
        self.tftp_log.setReadOnly(True)
        self.tftp_log.setMaximumBlockCount(1000)
        self.tftp_log.setPlaceholderText("The host is stopped. Activity will appear here.")
        layout.addWidget(self.tftp_log, 1)

    def choose_tftp_root(self):
        path = QFileDialog.getExistingDirectory(self, "Choose TFTP root")
        if path:
            self.tftp_root.setText(path)

    def toggle_tftp(self):
        if self.tftp_server:
            self.tftp_server.stop()
            self.tftp_server = None
            self.tftp_toggle.setText("Start TFTP host")
            for field in self.tftp_fields:
                field.setEnabled(True)
            return
        try:
            if not self.tftp_root.text().strip():
                raise ValueError("Choose a folder to serve first.")
            self.tftp_server = TFTPServer(Path(self.tftp_root.text()), host=self.tftp_address.text().strip(),
                                           port=self.tftp_port.value(), on_event=self.tftp_event.emit)
            self.tftp_server.start()
            self.tftp_toggle.setText("Stop TFTP host")
            for field in self.tftp_fields:
                field.setEnabled(False)
        except Exception as exc:
            self.tftp_server = None
            QMessageBox.warning(self, "Cannot start TFTP host", str(exc))

    def include_recordings(self):
        """Ask what an export should hold. Returns None if it is cancelled."""
        if not self.records_exist():
            return True
        prompt = QMessageBox(self)
        prompt.setWindowTitle("Export workspace")
        prompt.setIcon(QMessageBox.Question)
        prompt.setText("Include recordings in this export?")
        prompt.setInformativeText("Your devices, saved logins, settings and trusted host keys are always included. Recordings add "
                                  "everything your devices have shown. Leave them out if someone else will use this file.")
        include_button = prompt.addButton("Include recordings", QMessageBox.AcceptRole)
        leave_button = prompt.addButton("Leave them out", QMessageBox.AcceptRole)
        prompt.setEscapeButton(prompt.addButton(QMessageBox.Cancel))
        prompt.setDefaultButton(include_button)
        prompt.exec()
        prompt.deleteLater()
        return {include_button: True, leave_button: False}.get(prompt.clickedButton())

    def records_exist(self):
        try:
            return bool(self.store.list_sessions())
        except RecordingError:
            return True

    def export_workspace(self):
        recordings = self.include_recordings()
        if recordings is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export encrypted workspace" + (" and recordings" if recordings else " without recordings"), self.workspace.path.stem + ".pintbundle", "PiNT portable workspace (*.pintbundle)")
        if not path:
            return
        # Every recording is checked, which can take several seconds.
        self.statusBar().showMessage("Checking and exporting every recording…" if recordings else "Exporting the workspace…")
        self.statusBar().repaint()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.workspace.export_bundle(Path(path), self.store, recordings=recordings)
            error = None
        except Exception as exc:
            error = str(exc)
        finally:
            QApplication.restoreOverrideCursor()
        if error:
            self.statusBar().showMessage("Export failed.")
            QMessageBox.warning(self, "Export failed", error)
            return
        self.statusBar().showMessage(("Portable workspace exported." if recordings else "Portable workspace exported without recordings.") + " Use the same passphrase to import it on another device.")
        if damaged := self.workspace.left_out_recordings:
            QMessageBox.warning(self, "Damaged recordings left out",
                                literal("The workspace was exported without these recordings, because they are damaged:\n\n"
                                        + recording_names(damaged) + "\n\nThey are still in this workspace."))

    def close_unsaved(self, problem):
        """Offer a way out when the workspace cannot be saved. Without one, only a force quit would close it."""
        prompt = QMessageBox(self)
        prompt.setWindowTitle("Could not save the workspace")
        prompt.setIcon(QMessageBox.Warning)
        prompt.setTextFormat(Qt.PlainText)
        prompt.setText(problem)
        prompt.setInformativeText(
            "Close anyway leaves the file on disk untouched. To keep the devices and settings from this "
            "window, save a separate copy first. The copy has no recordings.")
        copy_button = prompt.addButton("Save a copy…", QMessageBox.AcceptRole)
        close_button = prompt.addButton("Close anyway", QMessageBox.DestructiveRole)
        cancel_button = prompt.addButton(QMessageBox.Cancel)
        prompt.setDefaultButton(cancel_button)
        prompt.setEscapeButton(cancel_button)
        while True:
            prompt.exec()
            if prompt.clickedButton() is not copy_button:
                return prompt.clickedButton() is close_button
            path, _ = QFileDialog.getSaveFileName(self, "Save a copy of the workspace", str(Path.home() / self.workspace.path.name),
                                                  "PiNT workspace (*.pint)")
            if path:
                try:
                    self.workspace.save_copy(Path(path))
                    return True
                except Exception as exc:
                    QMessageBox.warning(self, "Cannot save the copy", str(exc))

    def closeEvent(self, event: QCloseEvent):
        event.ignore()
        if self.closing_workspace:
            return
        self.closing_workspace = True
        try:
            self.close_workspace(event)
        finally:
            self.closing_workspace = event.isAccepted()

    def close_workspace(self, event):
        if self.jobs or self.file_queue.active:
            QMessageBox.information(self, "Transfer in progress", "Wait for the current file operation to finish before closing the workspace.")
            return
        active = [pane for pane in self.sessions if pane.worker and pane.worker.isRunning()]
        if active and QMessageBox.question(self, "Close workspace", f"Disconnect {len(active)} active session(s) and lock the workspace?") != QMessageBox.Yes:
            return
        self.workspace.settings["window_size"] = [self.width(), self.height()]
        self.workspace.settings["last_page"] = self.pages.currentIndex()
        # Save before disconnecting anything, so that Cancel leaves the sessions running.
        try:
            self.workspace.save()
        except Exception as exc:
            if not self.close_unsaved(str(exc)):
                return
        for pane in self.sessions:
            if not self.stop_session(pane):
                return
        if self.tftp_server:
            self.tftp_server.stop()
        self.session_area.shutdown()
        self.record_view.cancel_operation()
        self.cancel_archive_search()
        # Output is saved as it arrives, so a failure here loses nothing.
        with suppress(RecordingError):
            self.store.close()
        event.accept()


def demo_workspace(folder):
    workspace = Workspace.create(Path(folder) / "PiNT demo.pint", "local-demo-passphrase")
    workspace.groups = [
        Group(name="Home lab", username="admin"),
        Group(name="Project Atlas", username="admin"),
        Group(name="Workshop", username="operator"),
    ]
    workspace.hosts = [
        Host(name="Core switch", address="192.0.2.10", username="admin", group="Home lab", tags="switch, core"),
        Host(name="Edge router", address="192.0.2.1", username="admin", group="Home lab", tags="router"),
        Host(name="Storage server", address="192.0.2.20", protocol="sftp", username="reece", group="Home lab", tags="files"),
        Host(name="Access switch 01", address="198.51.100.11", username="admin", group="Project Atlas", tags="access"),
        Host(name="Access switch 02", address="198.51.100.12", username="admin", group="Project Atlas", tags="access"),
        Host(name="AV controller", address="198.51.100.30", protocol="telnet", group="Project Atlas", tags="av, control"),
        Host(name="Firmware archive", address="203.0.113.20", protocol="ftp", username="operator", group="Workshop", tags="firmware"),
        Host(name="Bench switch", address="203.0.113.10", protocol="telnet", group="Workshop", tags="bench"),
    ]
    for host in workspace.hosts:
        host.inherit_credentials = host.name != "Storage server"
        if host.inherit_credentials:
            host.username = ""
    workspace.save()
    return workspace


def _bring_forward(widget):
    if widget.isMinimized():
        widget.setWindowState(widget.windowState() & ~Qt.WindowMinimized)
    widget.raise_()
    widget.activateWindow()
    if sys.platform == "win32":
        import ctypes
        if not ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(int(widget.winId()))):
            QApplication.alert(widget)


class ConnectionPrompts:
    """Keep just the latest pending address, never replace a form being edited."""

    def __init__(self, welcome, request):
        self.welcome = welcome
        self.pending = request
        self.window = self.dialog = None
        self.retry = QTimer(welcome)
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self.present)
        # A second Mac launch may take focus back as it quits.
        self.refocus = QTimer(welcome)
        self.refocus.setSingleShot(True)
        self.refocus.timeout.connect(self.focus)

    def receive(self, request):
        self.pending = request
        if self.window and not self.dialog and QApplication.activeModalWidget():
            self.focus()
        self.present()
        if sys.platform == "darwin":
            self.refocus.start(350)

    def unlocked(self, window):
        self.window = window
        if self.pending:
            self.retry.start(0)

    def focus(self):
        if self.pending or self.dialog:
            target = QApplication.activeModalWidget() or self.dialog or self.window or self.welcome
            if target.isVisible():
                _bring_forward(target)

    def present(self):
        if not self.pending:
            return
        if not self.window or self.dialog:
            self.focus()
            return
        if not self.window.isVisible():
            return
        if QApplication.activeModalWidget():
            # Don't interrupt a password, key approval or another modal task.
            self.retry.start(150)
            return
        if self.window.isMinimized():
            self.window.setWindowState(self.window.windowState() & ~Qt.WindowMinimized)
        self.dialog = ConnectDialog(self.window, self.window.workspace, self.pending)
        self.pending = None
        self.dialog.finished.connect(self.finished)
        self.dialog.setModal(True)
        self.dialog.show()
        self.focus()

    def finished(self, result):
        dialog, self.dialog = self.dialog, None
        dialog.deleteLater()
        if result == QDialog.Accepted and dialog.host() is not None:
            self.window.open_terminal(dialog.host())
        if self.pending:
            self.retry.start(0)


def parse_options(argv):
    parser = argparse.ArgumentParser(description="PiNT Terminal", allow_abbrev=False)
    parser.add_argument("--demo", action="store_true", help="Open a disposable workspace with example hosts; no connections are made")
    parser.add_argument("--screenshot", type=Path, help="Save a demo window screenshot and exit")
    parser.add_argument("--page", type=int, default=0, choices=range(5), help="Demo page to display")
    parser.add_argument("--connect", nargs=2, metavar=("PROTOCOL", "IP"), help="Review an SSH or Telnet connection")
    if "--connect" in argv and (len(argv) != 3 or argv[0] != "--connect" or argv[1] not in ("ssh", "telnet")
                               or argv[2].startswith("-")):
        parser.error("Use --connect ssh IP or --connect telnet IP on its own.")
    args = parser.parse_args(argv)
    if args.connect:
        try:
            args.connect = ConnectRequest(*args.connect)
        except ValueError:
            parser.error("Enter one IPv4 or IPv6 address, optionally with an IPv6 scope.")
    if args.screenshot and not args.demo:
        parser.error("--screenshot requires --demo")
    return args


def main(argv=None):
    args = parse_options(sys.argv[1:] if argv is None else argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("PiNT Terminal")
    app.setOrganizationName("PiNT")
    register_executable(QSettings())
    handoff = None
    if not args.demo:
        handoff = Handoff()
        try:
            if handoff.start(args.connect):
                return 0
        except OSError as exc:
            if args.connect:
                QMessageBox.warning(None, "Cannot open connection", str(exc))
                return 1
            # A failure in local discovery must not prevent ordinary use.
    try:
        return run(app, args, handoff)
    finally:
        if handoff:
            handoff.close()


def run(app, args, handoff):
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parent / "assets" / "pint-terminal.png")))
    settings = None if args.demo else QSettings()
    apply_theme(app, saved_theme(settings) if settings else DEFAULT_THEME)
    demo_dir = None
    if args.demo:
        demo_dir = tempfile.TemporaryDirectory(prefix="pint-demo-")
        workspace = demo_workspace(demo_dir.name)
    else:
        welcome = Welcome()
        prompts = ConnectionPrompts(welcome, args.connect)
        handoff.received.connect(prompts.receive)
        notice = UpdateNotice(welcome) if checks_enabled(settings) else None
        if welcome.exec() != QDialog.Accepted:
            if notice:
                notice.dismiss()
            return 0
        workspace = welcome.workspace
    try:
        window = MainWindow(workspace, demo=args.demo, settings=settings)
    except Exception as exc:
        QMessageBox.critical(None, "Cannot open PiNT Terminal", str(exc))
        if demo_dir:
            demo_dir.cleanup()
        return 1
    if args.demo:
        for end, host in zip("AB", (workspace.hosts[0], workspace.hosts[3])):
            sample = replace(host, name=f"{end} · {host.name}")
            pane = SessionPane(window, sample, demo=True, demo_end=end)
            window.sessions.append(pane)
            window.session_area.insert(pane)
        window.show_page(args.page)
    else:
        if notice:
            notice.move_to(window)
    window.show()
    if not args.demo:
        prompts.unlocked(window)
    if args.screenshot:
        def capture():
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(args.screenshot))
            window.close()
        QTimer.singleShot(1000, capture)
    result = app.exec()
    if demo_dir:
        demo_dir.cleanup()
    return result
