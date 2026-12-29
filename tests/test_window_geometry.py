"""Simulate display layout changes without a second physical monitor."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QMargins, QRect, QSize
from PySide6.QtWidgets import QApplication, QWidget

from pint_terminal.window_geometry import _fit, restore_position, save_position, watch_window


def test_fitting_uses_greatest_overlap_then_primary_after_unplug():
    primary = QRect(0, 0, 1280, 680)
    left = QRect(-1920, -200, 1920, 1040)
    margins = QMargins(5, 30, 5, 5)
    minimum = QSize(350, 260)
    window = QRect(-800, -100, 1000, 600)
    placed = _fit(window, [primary, left], minimum, margins)
    assert placed == QRect(-1005, -100, 1000, 600)
    assert _fit(placed, [primary, left], minimum, margins) == placed
    right = QRect(1280, 0, 1600, 900)
    assert _fit(placed, [primary, right], minimum, margins) == QRect(5, 30, 1000, 600)


def test_reduced_logical_area_allows_for_title_bar_and_minimum():
    work_area = [QRect(100, 50, 1000, 600)]
    margins = QMargins(5, 30, 5, 5)
    large = QRect(140, 70, 1600, 900)
    assert _fit(large, work_area, QSize(350, 260), margins) == QRect(105, 80, 990, 565)
    assert _fit(large, work_area, QSize(1100, 720), margins) == QRect(105, 80, 1100, 720)


@pytest.fixture
def window():
    app = QApplication.instance() or QApplication([])
    widget = QWidget()
    yield widget
    widget.close()
    widget.deleteLater()
    app.sendPostedEvents(widget, QEvent.DeferredDelete)


def test_malformed_position_keeps_default_window(window):
    before = save_position(window)
    for invalid in (None, {}, "1234", [10, 42], [0, 0, True, 100], [0, 0, 300, -1],
                    [1.5, 30, 400, 250], [2**40, 0, 400, 300]):
        restore_position(window, invalid)
        assert save_position(window) == before


def test_recheck_after_show_and_while_minimised(window):
    restore_position(window, [2000, -1000, 5000, 3000])
    window.show()
    QApplication.processEvents()
    area = window.screen().availableGeometry()
    assert area.contains(window.frameGeometry())
    normal = save_position(window)
    window.showMaximized()
    QApplication.processEvents()
    assert save_position(window) == normal
    window.showMinimized()
    QApplication.processEvents()
    watch_window(window).check()
    assert window.isMinimized()
    assert save_position(window) == normal


def test_scale_change_rechecks_after_move_but_ordinary_moves_stay_put(window):
    watcher = watch_window(window)
    assert watcher is watch_window(window)
    restore_position(window, [20, 30, 200, 150])
    window.show()
    QApplication.processEvents()
    assert save_position(window) == [20, 30, 200, 150]
    window.move(window.screen().availableGeometry().bottomRight())
    assert not watcher.isActive()
    QApplication.sendEvent(window, QEvent(QEvent.DevicePixelRatioChange))
    assert watcher.isActive()
    watcher.stop()
    watcher.check()
    assert window.screen().availableGeometry().contains(window.frameGeometry())
