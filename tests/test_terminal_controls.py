"""Actual Qt shortcut routing for a terminal session's editing controls."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QStackedWidget

from pint_terminal.app import SessionPane
from pint_terminal.models import Host
from pint_terminal.recordings import RecordStore
from pint_terminal.vault import Workspace


@pytest.fixture
def session(tmp_path):
    app = QApplication.instance() or QApplication([])
    workspace = Workspace.create(tmp_path / "shortcuts.pint", "test passphrase")
    store = RecordStore(workspace.recordings_path, workspace.key)
    pane = SessionPane(SimpleNamespace(workspace=workspace, store=store), Host(name="Demo", address="192.0.2.1"), demo=True)
    pane.resize(1100, 600)
    pane.show()
    pane.activateWindow()
    pane.terminal.setFocus()
    app.processEvents()
    yield app, pane
    pane.stop_and_wait()
    pane.close()
    pane.deleteLater()
    app.processEvents()
    store.close()


def finish_find(app, pane):
    for _ in range(1000):
        app.processEvents()
        if not pane.terminal._find_timer.isActive():
            return
    pytest.fail("Terminal search did not finish")


def test_terminal_find_keyboard_navigation_and_close(session):
    app, pane = session
    inputs = []
    pane.terminal.set_connected(True)
    pane.terminal.input_ready.connect(inputs.append)
    QTest.keyClick(pane.terminal, Qt.Key_F, Qt.ControlModifier)
    app.processEvents()
    assert pane.find_bar.isVisible()
    assert pane.find_input.hasFocus()
    QTest.keyClicks(pane.find_input, "Gi1/0")
    finish_find(app, pane)
    first = pane.terminal._selection_start
    assert pane.terminal.selected_text() == "Gi1/0"
    QTest.keyClick(pane.find_input, Qt.Key_Return)
    finish_find(app, pane)
    assert pane.terminal._selection_start > first
    QTest.keyClick(pane.find_input, Qt.Key_Return, Qt.ShiftModifier)
    finish_find(app, pane)
    assert pane.terminal._selection_start == first
    QTest.keyClick(pane.find_input, Qt.Key_Escape)
    app.processEvents()
    assert pane.find_bar.isHidden()
    assert pane.terminal.hasFocus()
    assert inputs == []
    QTest.keyClick(pane.terminal, Qt.Key_A, Qt.ControlModifier)
    assert "Local demonstration" in pane.terminal.selected_text()
    assert "Gi1/0/4" in pane.terminal.selected_text()
    assert inputs == []


def test_terminal_shortcut_is_inactive_on_another_page(session):
    app, pane = session
    stack = QStackedWidget()
    stack.addWidget(pane)
    other = QLineEdit()
    stack.addWidget(other)
    stack.show()
    stack.setCurrentWidget(other)
    stack.activateWindow()
    other.setFocus()
    app.processEvents()
    QTest.keyClick(other, Qt.Key_F, Qt.ControlModifier)
    app.processEvents()
    assert pane.find_bar.isHidden()
    assert other.hasFocus()
    stack.removeWidget(pane)
    pane.setParent(None)
    stack.close()
    stack.deleteLater()
