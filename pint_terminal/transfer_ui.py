"""Chronological and numeric sorting for the file browser."""

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidgetItem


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
