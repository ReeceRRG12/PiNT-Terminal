"""File browser item sorting and desktop integration."""

from datetime import datetime
import ntpath
import os
import sys

from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import QTableWidgetItem


def reveal_file(path):
    """Ask the native file manager to select a local file without opening it."""
    if sys.platform == "darwin":
        started, _ = QProcess.startDetached("/usr/bin/open", ["-R", path])
    elif sys.platform == "win32":
        explorer = ntpath.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")
        started, _ = QProcess.startDetached(explorer, ["/select,", ntpath.normpath(path)])
    else:
        return False
    return started


def format_size(size):
    """Keep byte counts sortable while displaying a compact value."""
    if size < 1024:
        return f"{size} B"
    for unit in ("KiB", "MiB", "GiB", "TiB", "PiB"):
        size /= 1024
        if size < 1024 or unit == "PiB":
            return f"{size:.1f} {unit}"


def format_modified(timestamp):
    if timestamp is None:
        return "Unknown"
    try:
        return datetime.fromtimestamp(timestamp).strftime("%d %b %Y %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "Unknown"


class TransferFileItem(QTableWidgetItem):
    def __init__(self, text, value, *, parent=False, unknown=False):
        super().__init__(text)
        self.value = value
        self.rank = -1 if parent else (1 if unknown else 0)

    def __lt__(self, other):
        if not isinstance(other, TransferFileItem):
            return super().__lt__(other)
        if self.rank != other.rank:
            # Keep the parent link first and unavailable dates last in either
            # direction. Qt reverses the comparator for descending order.
            descending = self.tableWidget().horizontalHeader().sortIndicatorOrder() == Qt.DescendingOrder
            return self.rank > other.rank if descending else self.rank < other.rank
        return self.value < other.value
