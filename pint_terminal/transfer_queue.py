"""Session-only, serial FTP/SFTP queue using the main window's transfer worker."""
from collections import deque
from dataclasses import dataclass, field
import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QHBoxLayout, QMessageBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .models import Host
from .shell import button, label, literal
from .transfer_ui import format_size
from .transfers import readable


@dataclass
class Transfer:
    host: Host = field(repr=False)
    folder: str
    local: Path
    remote: str
    upload: bool
    save_as: bool = False
    state: str = "Waiting"
    row: int = 0


class TransferQueue(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.entries = []
        self.waiting = deque()
        self.active = None
        self.pumping = False
        self.last_download = None
        self.toggle = button("Queue", glyph="transfer")
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self.setVisible)
        self.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        bar = QHBoxLayout()
        self.summary = label("No transfers yet", "muted")
        self.summary.setMinimumWidth(0)
        self.summary.setWordWrap(True)
        bar.addWidget(self.summary, 1)
        self.retry = button("Retry", self.retry_selected, glyph="refresh")
        self.cancel = button("Cancel selected", self.cancel_selected)
        self.stop = button("Cancel all", self.cancel_all)
        self.clear = button("Clear finished", self.clear_finished)
        for control in (self.retry, self.cancel, self.stop, self.clear):
            bar.addWidget(control)
        layout.addLayout(bar)
        self.table = QTableWidget(0, 5)
        self.table.setAccessibleName("Transfer queue")
        self.table.setHorizontalHeaderLabels(["DIRECTION", "FILE", "DEVICE", "PROGRESS", "STATUS"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(33)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 106)
        self.table.itemSelectionChanged.connect(self.controls)
        self.table.setFixedHeight(144)
        layout.addWidget(self.table)
        self.controls()

    def selected(self):
        row = self.table.currentRow()
        return self.entries[row] if 0 <= row < len(self.entries) and self.table.selectedItems() else None

    def controls(self):
        item = self.selected()
        self.retry.setEnabled(bool(item and item.state in ("Failed", "Cancelled", "Skipped")))
        self.cancel.setEnabled(bool(item and (item is self.active or item.state == "Waiting")))
        self.stop.setEnabled(bool(self.active or self.waiting))
        self.clear.setEnabled(len(self.entries) > len(self.waiting) + int(bool(self.active)))
        self.toggle.setText(f"Queue ({len(self.entries)})" if self.entries else "Queue")

    def add(self, items):
        if len(items) > 1 or self.active:
            self.toggle.setChecked(True)
        for item in items:
            item.row = len(self.entries)
            self.entries.append(item)
            self.table.insertRow(item.row)
            direction = "Upload" if item.upload else "Download"
            for col, value in enumerate((direction, item.local.name, item.host.name, "Pending", item.state)):
                cell = QTableWidgetItem(value)
                cell.setToolTip(literal(f"{item.local}\n{item.host.name}   {readable(item.remote)}"))
                self.table.setItem(item.row, col, cell)
            self.waiting.append(item)
        self.controls()
        self.advance()

    def status(self, item, state, detail=""):
        item.state = state
        cell = self.table.item(item.row, 4)
        cell.setText(state + (f" · {detail}" if detail else ""))
        cell.setToolTip(literal(cell.text()))

    def progress(self, done, total):
        if self.active:
            value = f"{int(100 * done / total)}%   " if total else ""
            self.table.item(self.active.row, 3).setText(value + format_size(done))

    def retry_selected(self):
        if self.window.jobs and not self.active:
            self.window.transfer_status.setText("Wait for the current operation to finish.")
            return
        item = self.selected()
        if item and item.state in ("Failed", "Cancelled", "Skipped"):
            self.status(item, "Waiting")
            self.table.item(item.row, 3).setText("Pending")
            self.waiting.append(item)
            self.advance()

    def cancel_selected(self):
        item = self.selected()
        if item and item is self.active:
            self.window.cancel_transfer()
        elif item and item.state == "Waiting":
            self.waiting.remove(item)
            self.status(item, "Cancelled")
            self.summary.setText(f"1 active   ·   {len(self.waiting)} waiting")
            self.controls()

    def cancel_all(self):
        while self.waiting:
            self.status(self.waiting.popleft(), "Cancelled")
        if self.active and self.window.jobs:
            self.window.cancel_transfer()
        self.controls()

    def clear_finished(self):
        for i in range(len(self.entries) - 1, -1, -1):
            item = self.entries[i]
            if item is not self.active and item.state != "Waiting":
                self.table.removeRow(i)
                self.entries.pop(i)
        for i, item in enumerate(self.entries):
            item.row = i
        self.controls()
        if not self.active:
            self.summary.setText("No transfers yet")

    def valid(self, item):
        w = self.window
        host = w.transfer_host()
        try:
            return (host is not None and w.workspace.resolve_host(host) == item.host
                    and (w.remote_location.text().strip() or ".") == item.folder)
        except ValueError:
            return False

    def advance(self):
        # Rejections and test adapters may complete synchronously.
        if self.pumping or self.active:
            self.controls()
            return
        self.pumping = True
        try:
            while self.waiting and not self.active:
                item = self.active = self.waiting.popleft()
                self.window.transfer_cancelled = False
                self.summary.setText(f"1 active   ·   {len(self.waiting)} waiting")
                self.controls()
                if not self.valid(item):
                    self.finish("Skipped", "Device or folder changed. Select files again.")
                elif item.upload:
                    self.start_upload(item)
                else:
                    self.start_download(item)
        finally:
            self.pumping = False
        if not self.active:
            if self.last_download:
                path, self.last_download = self.last_download, None
                self.window.visit_local(path.parent, select=path.name)
            completed = sum(entry.state == "Complete" for entry in self.entries)
            self.summary.setText(f"{completed} of {len(self.entries)} complete")
            self.controls()

    def finish(self, state, reason=""):
        item = self.active
        self.status(item, state, reason)
        if state == "Complete":
            self.table.item(item.row, 3).setText("100%")
            if not item.upload:
                self.last_download = item.local
        elif state == "Failed" or reason:
            self.toggle.setChecked(True)
            self.table.selectRow(item.row)
        self.active = None
        message = reason or f"{item.local.name} · {state.lower()}"
        self.window.transfer_status.setText(message if len(message) <= 90 else message[:87] + "…")
        self.advance()

    def start_upload(self, item):
        w = self.window
        if not item.local.is_file():
            self.finish("Failed", "Local file unavailable.")
            return
        self.status(item, "Checking")
        def checked(existing):
            if not self.valid(item):
                self.finish("Skipped", "Destination changed. Select files again.")
                return
            if existing and (existing["is_dir"] or existing.get("is_link")):
                self.finish("Skipped", "Remote folder or symbolic link.")
                return
            if existing and QMessageBox.question(
                    w, "Replace remote file?",
                    literal(f"A file already exists at {readable(item.remote)}. Replace it with {item.local.name}?"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self.finish("Skipped")
                return
            if not self.valid(item) or w.transfer_cancelled:
                self.finish("Cancelled")
                return
            self.status(item, "Uploading")
            w.run_transfer(lambda client, progress: client.upload(str(item.local), item.remote, progress,
                                                                 overwrite=existing is not None),
                           lambda _: self.finish("Complete"), "Uploading…")
        w.run_transfer(lambda client, _: client.remote_entry(item.remote), checked, "Checking upload destination…")

    def start_download(self, item):
        w = self.window
        # Save As authorises replacement once. Always recheck on retry.
        approved, item.save_as = item.save_as, False
        try:
            w.workspace.check_output_path(item.local, "download")
        except (OSError, ValueError, RuntimeError) as exc:
            self.finish("Skipped", str(exc))
            return
        if not approved and os.path.lexists(item.local):
            if item.local.is_symlink() or not item.local.is_file():
                self.finish("Skipped", "Local folder or symbolic link.")
                return
            approved = QMessageBox.question(
                w, "Replace local file?", literal(f"Replace {item.local} with the file from {item.host.name}?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
            if not approved:
                self.finish("Skipped")
                return
        if not self.valid(item) or w.transfer_cancelled:
            self.finish("Cancelled")
            return
        self.status(item, "Downloading")
        def download(client, progress):
            if approved:
                return client.download(item.remote, str(item.local), progress)
            return client.download(item.remote, str(item.local), progress, overwrite=False)
        w.run_transfer(download, lambda _: self.finish("Complete"), "Downloading…")
